"""Evidence pack: complete, linked, checksummed, and refused when a link does not resolve."""

import json

import pytest

from bankguard.core import db
from bankguard.investigate.runs import load_run, start_run
from bankguard.playbooks import pack, playbook
from bankguard.playbooks.policy import _md, load_policy, render, section
from helpers import confirmation, dispute, enrolment, habit, make_case, takeover


@pytest.fixture
def case(tmp_path):
    return make_case(tmp_path, *habit(), *takeover(), enrolment("sms_otp"), confirmation("denied"), dispute())


def test_pack_has_every_file_and_matching_checksums(case):
    settings, incident = case
    run = start_run(settings, incident)
    with db.session(settings.db_path) as conn:
        folder = pack.export(conn, settings, run.run_id)
    manifest = json.loads((folder / "manifest.json").read_text())
    assert set(manifest["files"]) == set(pack.FILES)
    assert {"contracts", "rules", "scoring", "policy", "templates"} <= set(manifest["versions"])
    assert "not tamper-proof" in manifest["note"]
    assert pack.verify(folder) == []
    assert folder.with_suffix(".zip").exists()
    (folder / "findings.json").write_text("{}")
    assert pack.verify(folder) == ["findings.json does not match its checksum"]


def test_every_step_links_to_policy_and_finding_and_every_finding_to_records(case):
    settings, incident = case
    run = start_run(settings, incident)
    with db.session(settings.db_path) as conn:
        files = pack.contents(conn, settings, run.run_id)
    book = json.loads(files["playbook.json"])
    timeline = {e["event_id"] for e in json.loads(files["timeline.json"])["events"]}
    findings = {f["finding_id"]: f for f in json.loads(files["findings.json"])["findings"]}
    assert book["steps"]
    for step in book["steps"]:
        assert section(step["section_id"]) is not None
        assert step["finding_ids"] and set(step["finding_ids"]) <= set(findings)
    for f in findings.values():
        assert f["event_ids"] and set(f["event_ids"]) <= timeline


def test_unknowns_say_what_was_checked(case):
    settings, incident = case
    run = start_run(settings, incident, overlay="removed")
    book = playbook.build(run)
    step = next(s for s in book.steps if s.section_id == "DP-6")
    assert step.unknowns and all(u.explanation for u in step.unknowns)
    assert any(u.checked_queries for u in step.unknowns)
    assert "Checked:" in playbook.markdown(book)


def test_replay_record_is_marked_hypothetical(case):
    settings, incident = case
    run = start_run(settings, incident, overlay="approved")
    with db.session(settings.db_path) as conn:
        events = json.loads(pack.contents(conn, settings, run.run_id)["timeline.json"])["events"]
    fake = [e for e in events if e["hypothetical_replay_record"]]
    assert len(fake) == 1 and fake[0]["attrs"]["response"] == "approved" and fake[0]["raw_record"] is None


def test_fabricated_citation_blocks_export(case):
    settings, incident = case
    run = start_run(settings, incident)
    body = run.model_copy(deep=True)
    body.findings[0].event_ids = ["evt_not_in_this_case"]
    with db.session(settings.db_path) as conn:
        conn.execute("UPDATE runs SET body=? WHERE run_id=?", (body.model_dump_json(), run.run_id))
        with pytest.raises(pack.ExportBlocked, match="outside this case"):
            pack.export(conn, settings, run.run_id)
    assert not settings.export_dir.exists() or not list(settings.export_dir.iterdir())


def test_altered_step_text_is_caught(case):
    settings, incident = case
    run = start_run(settings, incident)
    book = playbook.build(run)
    book.steps[0].text = "Refund the customer immediately."
    book.steps[0].section_id = "DP-99"
    problems = playbook.check_links(book, run, {e for f in run.findings for e in f.event_ids})
    assert any("not from the approved policy" in p or "does not exist" in p for p in problems)


def test_earlier_exports_and_runs_are_kept(case):
    settings, incident = case
    run = start_run(settings, incident)
    with db.session(settings.db_path) as conn:
        a = pack.export(conn, settings, run.run_id)
        b = pack.export(conn, settings, run.run_id)
        assert a != b and a.exists() and b.exists()
        assert load_run(conn, run.run_id).outcome == run.outcome


def test_only_approved_templates_render_and_record_text_is_neutralised():
    with pytest.raises(ValueError, match="approved"):
        render("../../etc/passwd")
    assert _md("<script>x</script> | `rm`") == "\\<script\\>x\\</script\\> \\| \\`rm\\`"
    assert load_policy()["version"].startswith("policy-")
