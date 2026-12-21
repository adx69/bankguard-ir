"""Web interface on the demo profile: real stored data, escaping, guards and the analyst flow."""

import io
import json
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bankguard import pipeline
from bankguard.cli import main
from bankguard.core import db
from bankguard.core.settings import Settings
from bankguard.web.app import create_app

WEB = Path(__file__).parents[1] / "src" / "bankguard" / "web"


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    path = tmp_path_factory.mktemp("web")
    main(["--home", str(path), "seed"])
    main(["--home", str(path), "train"])
    return path


@pytest.fixture(scope="module")
def settings(home, tmp_path_factory):
    return Settings(home=home, ollama_model=None, results_dir=tmp_path_factory.mktemp("results"))


@pytest.fixture(scope="module")
def client(settings):
    return TestClient(create_app(settings))


@pytest.fixture(scope="module")
def hero(settings):
    with db.session(settings.db_path) as conn:
        return conn.execute("SELECT incident_id FROM incidents WHERE disputed=1 ORDER BY score DESC").fetchone()[0]


def token(html: str) -> str:
    return re.search(r'name="token" value="([^"]+)"', html).group(1)


def test_queue_shows_actual_stage_counts(client, settings):
    html = client.get("/").text
    with db.session(settings.db_path) as conn:
        counts = pipeline.stage_counts(conn)
    shown = [int(n) for n in re.findall(r'<span class="n">(\d+)</span>', html)]
    assert shown == [counts[k] for k in ("lines", "duplicates", "quarantined", "events", "alerts", "unique_alerts",
                                         "incidents", "disputed")]


def test_queue_filters_and_sorts(client, settings):
    with db.session(settings.db_path) as conn:
        disputed = conn.execute("SELECT COUNT(*) FROM incidents WHERE disputed=1").fetchone()[0]
    html = client.get("/?disputed=1").text
    assert f"{disputed} incident" in html and "Alert only" not in html
    scores = [float(s) for s in re.findall(r'<td class="num"><strong>([\d.]+)</strong>', client.get("/").text)]
    assert scores == sorted(scores, reverse=True)
    assert "No incidents match" in client.get("/?min_score=100").text


def test_workspace_shows_score_arithmetic_timeline_and_links(client, hero):
    html = client.get(f"/incidents/{hero}").text
    for text in ("Score breakdown", "Why not higher?", "Timeline and original records", "Links considered",
                 "No runs yet", "₹49,999.00", "02:13:00 IST"):
        assert text in html, text


def test_why_not_higher_lists_the_largest_gap_first(client, settings, hero):
    from bankguard.ranking.score import Score

    with db.session(settings.db_path) as conn:
        body = json.loads(conn.execute("SELECT score_body FROM incidents WHERE incident_id=?", (hero,)).fetchone()[0])
    expected = [f.title for f in Score.model_validate(body).why_not_higher]
    html = client.get(f"/incidents/{hero}").text
    section = html.split("Why not higher?")[1].split("</ul>")[0]
    shown = re.findall(r"<strong>([^<]+)</strong>:", section)
    assert shown == expected and shown


def test_workspace_network_is_context_with_a_text_equivalent(client, hero):
    section = client.get(f"/incidents/{hero}").text.split('id="network"')[1]
    assert "<svg" in section and "<table" in section and "does not change the score" in section
    assert "new to the bank" in section and "An address alone never joins incidents" in section
    assert "⚑" in section  # the walkthrough payee was also paid by a customer who disputed


def test_network_page_shows_the_mule_ring_around_the_walkthrough_case(client, settings, hero):
    html = client.get("/network").text
    with db.session(settings.db_path) as conn:
        user = json.loads(conn.execute("SELECT user_ids FROM incidents WHERE incident_id=?", (hero,)).fetchone()[0])[0]
    first_ring = html.split("<section")[1]
    assert user in first_ring and "⚑" in first_ring and "A ring is a lead, not evidence" in html
    assert f'href="/incidents/{hero}"' in first_ring


def test_untrusted_complaint_text_is_escaped(client, hero):
    html = client.get(f"/incidents/{hero}").text
    assert "<script>alert" not in html
    assert "&lt;script&gt;alert" in html


def test_every_response_sets_a_strict_policy_and_makes_no_external_reference(client, hero):
    for url in ("/", f"/incidents/{hero}", "/benchmark", "/policies", "/disputes/new", "/network", "/analytics",
                "/monitoring", "/backtest?rule=auth.failed_burst&threshold=6", "/static/style.css"):
        r = client.get(url)
        assert "default-src 'self'" in r.headers["content-security-policy"], url
        assert not re.search(r"(src|href|action)=\"(https?:)?//", r.text), url
    for path in WEB.rglob("*"):
        if path.suffix in {".html", ".css", ".js"}:
            assert not re.search(r"https?://|//cdn|@import|fonts\.", path.read_text()), path


def test_unknown_host_and_cross_site_posts_are_refused(client, hero):
    assert client.get("/", headers={"host": "evil.example"}).status_code == 400
    page = client.get(f"/incidents/{hero}").text
    assert client.post(f"/incidents/{hero}/runs", data={"token": token(page)},
                       headers={"origin": "http://evil.example"}).status_code == 403
    assert client.post(f"/incidents/{hero}/runs", data={"token": token(page)},
                       headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.post(f"/incidents/{hero}/runs", data={"token": "forged"}).status_code == 403


def test_run_replay_compare_decide_and_export(client, settings, hero):
    t = token(client.get(f"/incidents/{hero}").text)
    first = client.post(f"/incidents/{hero}/runs", data={"token": t, "mode": "deterministic"}, follow_redirects=False)
    run1 = first.headers["location"].split("run=")[1]
    html = client.get(first.headers["location"]).text
    assert "Evidence supports: possible unauthorized use" in html and "✓ Supported" in html
    second = client.post(f"/incidents/{hero}/runs", data={"token": t, "replay": "approved", "parent": run1},
                         follow_redirects=False)
    run2 = second.headers["location"].split("run=")[1]
    html = client.get(second.headers["location"]).text
    assert "Hypothetical replay record" in html and "✗ Conflict" in html
    assert "independent_denial" not in html and "A second record, separate from the dispute" in html

    compare = client.get(f"/incidents/{hero}/compare?a={run1}&b={run2}").text
    assert "Changed" in compare and "Possible unauthorized use" in compare and "Inconclusive" in compare

    bad = client.post(f"/incidents/{hero}/decisions", data={"token": t, "action": "approve", "reason": " ",
                                                         "analyst": "A. Analyst", "run_id": run1}, follow_redirects=True)
    assert "A reason is required" in bad.text
    ok = client.post(f"/incidents/{hero}/decisions", data={
        "token": t, "action": "override", "outcome": "inconclusive", "reason": "Customer called back <b>again</b>",
        "analyst": "A. Analyst", "run_id": run1}, follow_redirects=True)
    assert "Decision recorded" in ok.text and "&lt;b&gt;again" in ok.text
    with db.session(settings.db_path) as conn:
        outcomes = dict(conn.execute("SELECT run_id, outcome FROM runs WHERE incident_id=?", (hero,)).fetchall())
    assert outcomes[run1] == "unauthorized_use" and outcomes[run2] == "inconclusive"

    r = client.post(f"/runs/{run1}/export", data={"token": t})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        files = {Path(n).name: z.read(n) for n in z.namelist()}
    assert set(files) == {"timeline.json", "findings.json", "entities.json", "audit.json", "playbook.md",
                          "playbook.json", "manifest.json"}
    assert json.loads(files["audit.json"])["analyst_decisions"][0]["action"] == "override"
    timeline = json.loads(files["timeline.json"])
    assert all(e["raw_record"] for e in timeline["events"]), "imported records travel with their raw line"


def test_dispute_form_validates_and_rebuilds(client, settings):
    page = client.get("/disputes/new").text
    t = token(page)
    with db.session(settings.db_path) as conn:
        row = conn.execute("""SELECT payment_id, user_id, occurred_at FROM events WHERE type='payment_settled'
            AND payment_id NOT IN (SELECT payment_id FROM events WHERE type='dispute_opened') ORDER BY occurred_at DESC""").fetchone()
    bad = client.post("/disputes", data={"token": t, "customer": row["user_id"], "payment_ref": "PAY-nope",
                                         "reason": "not_recognised", "filed_at": "2026-03-21T10:00"})
    assert bad.status_code == 400 and "No payment with that reference" in bad.text
    early = client.post("/disputes", data={"token": t, "customer": row["user_id"], "payment_ref": row["payment_id"],
                                           "reason": "not_recognised", "filed_at": "2026-02-01T10:00"})
    assert early.status_code == 400 and "before the payment" in early.text
    ok = client.post("/disputes", data={"token": t, "customer": row["user_id"], "payment_ref": row["payment_id"],
                                        "reason": "not_recognised", "statement": "<img src=x onerror=alert(1)>",
                                        "filed_at": "2026-03-21T10:00"}, follow_redirects=True)
    assert ok.status_code == 200 and "Dispute recorded" in ok.text
    assert "<img src=x" not in ok.text and "&lt;img src=x" in ok.text
    with db.session(settings.db_path) as conn:
        raw = conn.execute("SELECT content FROM raw_records WHERE label='dispute-form'").fetchone()
    assert json.loads(raw["content"])["statement"] == "<img src=x onerror=alert(1)>"


def test_benchmark_shows_unavailable_without_results_and_nulls_as_unavailable(client, settings):
    assert "Unavailable" in client.get("/benchmark").text
    (settings.results_dir / "benchmark.json").write_text(json.dumps({
        "generated_at": "2026-03-21T00:00:00.000Z", "profile": "benchmark", "seed": 7, "caveat": "Synthetic.",
        "sections": [{"title": "Ranking", "columns": ["Rules", "Rules + ML"],
                      "rows": [{"metric": "PR-AUC", "values": [0.5, None], "note": "n=10"}]}]}))
    html = client.get("/benchmark").text
    assert "0.500" in html and "Unavailable" in html and "0.000" not in html


def test_empty_state_before_seeding(tmp_path):
    c = TestClient(create_app(Settings(home=tmp_path, ollama_model=None)))
    html = c.get("/").text
    assert "No data yet" in html and "bankguard seed" in html
    assert "No data yet" in c.get("/network").text
    assert "No data yet" in c.get("/analytics").text and "No data yet" in c.get("/monitoring").text


def test_learned_risk_is_a_labelled_second_opinion(client, hero):
    queue = client.get("/").text
    assert "Learned risk" in queue and "not a real fraud probability" in queue
    learned_rows = re.findall(r"/incidents/(inc_[0-9a-f]+)", client.get("/?sort=learned").text)
    assert learned_rows and hero in learned_rows[:5]
    page = client.get(f"/incidents/{hero}").text
    assert "Learned second opinion" in page and "changes neither the score above nor any outcome" in page
    assert "Largest contributions" in page


def test_learned_check_picker_runs_under_the_same_contracts(client, hero):
    t = token(client.get(f"/incidents/{hero}").text)
    done = client.post(f"/incidents/{hero}/runs", data={"token": t, "mode": "learned_tree"}, follow_redirects=True)
    assert "Learned check-picker chose checks" in done.text
    assert "Evidence supports: possible unauthorized use" in done.text
    assert client.post(f"/incidents/{hero}/runs", data={"token": t, "mode": "anything"}).status_code == 400


def test_analytics_counts_match_the_stored_tables(client, settings):
    html = client.get("/analytics").text
    with db.session(settings.db_path) as conn:
        incidents = conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
        alerts = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    tiles = dict(re.findall(r'tile-label">([^<]+)</div><div class="tile-value">([\d,]+)<', html))
    assert int(tiles["Incidents"].replace(",", "")) == incidents and int(tiles["Alerts"].replace(",", "")) == alerts
    assert html.count("Table view") >= 3 and html.count("<svg") == html.count("Table view")
    week = client.get("/analytics?days=7").text
    assert 'aria-current="true">Last 7 days' in week
    assert "Last 7 days" in client.get("/analytics?days=bogus").text  # unknown range falls back to all records


def test_monitoring_shows_drift_and_model_cards(client):
    html = client.get("/monitoring").text
    assert "Population stability index by feature" in html and "Table view" in html
    assert "Isolation Forest" in html and "Learned scorecard" in html and "Learned check-picker" in html
    assert "does not mean the model is wrong" in html


def test_backtest_reruns_one_rule_and_rejects_bad_values(client):
    form = client.get("/backtest?rule=auth.failed_burst").text
    assert 'name="threshold"' in form and "Result over" not in form
    same = client.get("/backtest?rule=auth.failed_burst&threshold=4").text
    assert "Alerts the variant adds: 0" in same and "Alerts the variant removes: 0" in same
    bad = client.get("/backtest?rule=auth.failed_burst&threshold=lots&window_minutes=1000").text
    assert "Not run" in bad and "not a whole number" in bad and "outside" in bad
    other = client.get("/backtest?rule=auth.failed_burst&min_history_logins=99").text
    assert "Result over" not in other  # a field from another rule does not start a run


def test_learned_risk_never_shows_certainty(client):
    cells = re.findall(r'<td class="num">([^<]*%)</td>', client.get("/").text)
    assert cells and "100%" not in cells and "0%" not in cells
