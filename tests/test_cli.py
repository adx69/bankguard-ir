"""The commands a new user runs, end to end on the demo profile."""

import json

import pytest

from bankguard.cli import main


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    path = tmp_path_factory.mktemp("home")
    main(["--home", str(path), "seed"])
    main(["--home", str(path), "train"])
    return path


def test_seed_refuses_to_overwrite_existing_data(home):
    with pytest.raises(SystemExit, match="--reset"):
        main(["--home", str(home), "seed"])


def test_walkthrough_case_is_ranked_first_and_replays_differ(home, capsys):
    truth = json.loads((home / "evaluation_only" / "truth.json").read_text())
    hero = next(c for c in truth["cases"] if c["case_id"] == "case-hero")
    main(["--home", str(home), "incidents", "--limit", "1"])
    line = capsys.readouterr().out
    assert "₹49,999.00" in line
    incident = line.split()[1]
    seen = {}
    for extra in ([], ["--replay-confirmation", "approved"], ["--replay-confirmation", "removed"]):
        main(["--home", str(home), "investigate", incident, "--json", *extra])
        run = json.loads(capsys.readouterr().out)
        assert run["payment_id"] == hero["payment_ref"]
        seen[run["overlay"]] = run["outcome"], len(run["conflicts"])
    assert seen == {None: ("unauthorized_use", 0), "approved": ("inconclusive", 1), "removed": ("inconclusive", 0)}


def test_results_do_not_depend_on_the_truth_file(home, capsys):
    main(["--home", str(home), "incidents"])
    before = capsys.readouterr().out
    truth = home / "evaluation_only" / "truth.json"
    hidden = truth.rename(truth.with_suffix(".hidden"))
    try:
        main(["--home", str(home), "train"])
        capsys.readouterr()
        main(["--home", str(home), "incidents"])
        assert capsys.readouterr().out == before
    finally:
        hidden.rename(truth)


def test_unknown_incident_is_a_clean_error(home, capsys):
    with pytest.raises(SystemExit):
        main(["--home", str(home), "investigate", "inc_nope"])
    assert "No incident" in capsys.readouterr().err
