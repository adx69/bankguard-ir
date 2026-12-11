"""Simulation truth must stay out of the application."""

import ast
import json
from pathlib import Path

import pytest

import bankguard
from bankguard.core import db
from bankguard.core.models import Source
from bankguard.ingest.service import import_dir, import_lines
from bankguard.ml.features import MODEL_FEATURES
from bankguard.simulation import generator as sim

ROOT = Path(bankguard.__file__).parent
MAY_SEE_TRUTH = {"simulation", "evaluation", "cli.py"}


def test_application_never_imports_simulation_or_evaluation():
    for path in ROOT.rglob("*.py"):
        part = path.relative_to(ROOT).parts[0]
        if part in MAY_SEE_TRUTH:
            continue
        source = path.read_text(encoding="utf-8")
        assert "evaluation_only" not in source and "truth.json" not in source, path
        for node in ast.walk(ast.parse(source)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import | ast.ImportFrom) else []
            module = getattr(node, "module", None) or ""
            joined = " ".join([module, *names]) if names else ""
            assert "simulation" not in joined and "evaluation" not in joined, f"{path}: {joined}"


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    home = tmp_path_factory.mktemp("sim")
    w = sim.generate("demo", 7)
    sim.write(w, home)
    return w, home


def test_app_inputs_carry_no_labels(world):
    w, home = world
    text = "\n".join(p.read_text() for p in (home / "data").iterdir())
    words = {s[0] for s in sim.SCENARIOS} | set(sim.LOOKALIKES) | {sim.UNAUTHORIZED, sim.LEGITIMATE, sim.PROCESSING}
    words |= {"case-", "fam-", "malicious", "scenario"} | set(w.activity.values())
    assert not [x for x in words if x in text]
    assert not words & set(MODEL_FEATURES)


def test_generator_is_seeded(world, tmp_path):
    w, home = world
    sim.write(sim.generate("demo", 7), tmp_path)
    for path in (home / "data").iterdir():
        assert path.read_bytes() == (tmp_path / "data" / path.name).read_bytes()
    assert sim.generate("demo", 8).cases != w.cases


def test_variants_stay_in_one_split_and_case_users_are_unique():
    w = sim.generate("small", 3)
    splits: dict[str, set[str]] = {}
    for c in w.cases:
        splits.setdefault(c["family"], set()).add(c["split"])
    assert all(len(s) == 1 for s in splits.values())
    assert len({c["user"] for c in w.cases}) == len(w.cases)


def test_label_field_is_quarantined(conn, world):
    line = json.loads((world[1] / "data" / "auth.ndjson").read_text().splitlines()[0])
    result = import_lines(conn, Source.AUTH, [json.dumps({**line, "rid": "z", "label": "fraud"})], "x")
    assert result.quarantined == 1


def test_importing_the_same_files_twice_changes_nothing(conn, world):
    import_dir(conn, world[1] / "data")
    first = [e.event_id for e in db.all_events(conn)]
    again = import_dir(conn, world[1] / "data")
    assert [e.event_id for e in db.all_events(conn)] == first
    assert all(r.accepted == 0 and r.quarantined == 0 and r.duplicates == r.lines for r in again)
