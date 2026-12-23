"""Hand-authored cases and the benchmark harness."""

import json
import math
from collections import defaultdict

import pytest

from bankguard.core.settings import Settings, load_config
from bankguard.evaluation import benchmark
from bankguard.evaluation.cases import NO_DISPUTE, all_cases, run_all


def test_hand_authored_cases_have_matched_pairs():
    cases = all_cases()
    assert len(cases) >= 12
    assert len({c.case_id for c in cases}) == len(cases)
    families = defaultdict(list)
    for c in cases:
        families[c.family].append(c)
    pairs = [f for f in families.values() if len(f) >= 2]
    assert len(pairs) >= 5
    for family in pairs:
        bases = [c for c in family if not c.changed]
        assert len(bases) == 1, f"{family[0].family} needs one base case; the others name their changed fact"
    expected = {c.expected for c in cases}
    assert expected >= {"unauthorized_use", "legitimate_device_change", "processing_error", "inconclusive", NO_DISPUTE}
    for c in cases:
        known = {e.source_record_id for e in c.events}
        assert set(c.support) <= known, f"{c.case_id} expects a record it does not contain"


def test_only_documented_limitations_miss_and_every_run_is_reviewable():
    results = run_all()
    misses = {r.case_id for r in results if not r.correct}
    limited = {r.case_id for r in results if r.known_limitation}
    assert misses == limited, "a miss that is not documented, or a documented limitation that now passes"
    for r in results:
        assert r.validation_problems == []
        assert r.tool_calls <= 10 and r.bundles <= 2 and r.latency_ms < 30_000
        assert r.separate_ok
        assert r.headline


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    home, out = tmp_path_factory.mktemp("bench"), tmp_path_factory.mktemp("results")
    result = benchmark.run(Settings(home=home, ollama_model=None), out, seed=3, log=lambda *_: None, profile="small",
                           stress=False)
    return result, out


def test_benchmark_writes_results_the_view_can_read(small):
    result, out = small
    saved = json.loads((out / "benchmark.json").read_text())
    assert saved["sections"] and (out / "benchmark.md").exists()
    assert "Do not edit by hand" in (out / "benchmark.md").read_text()
    for section in saved["sections"]:
        for row in section["rows"]:
            assert len(row["values"]) == len(section["columns"])
            for v in row["values"]:
                assert v is None or isinstance(v, (int, str)) or (isinstance(v, float) and math.isfinite(v))


def test_missing_local_model_is_unavailable_not_zero(small):
    result, _ = small
    inv = result["investigation"]
    assert inv["local_agent"] is None and inv["local_agent_status"].startswith("Unavailable")
    table = next(s for s in result["sections"] if s["title"].startswith("Investigation"))
    assert table["columns"] == ["Deterministic", "Learned tree", "Local agent"]
    assert all(row["values"][2] is None for row in table["rows"])
    assert inv["learned_tree"]["cases"] == inv["deterministic"]["cases"]
    assert inv["learned_tree"]["unsupported_claims"] == 0 and inv["learned_tree"]["tool_calls_max"] <= 10


def test_learned_rankers_are_scored_on_the_same_incidents(small):
    result, _ = small
    rk = result["ranking"]
    assert rk["learned"]["points"]["incidents"] == rk["learned"]["scorecard"]["incidents"] == rk["rules_ml"]["incidents"]
    assert rk["learned"]["gbdt"] is None and rk["learned"]["gbdt_status"].startswith("Unavailable")
    assert result["stress_test"] is None


def test_stress_test_reports_each_model_on_an_unseen_world(tmp_path):
    cfg = {**load_config("evaluation"), "stress_profile": "small", "stress_seed": 5}
    out = benchmark.stress_test(tmp_path, cfg, None, cfg["labels"], log=lambda *_: None)
    assert out["ranking"]["points"]["incidents"] == out["ranking"]["scorecard"]["incidents"] > 0
    assert out["deterministic"]["unsupported_claims"] == 0 == out["learned_tree"]["unsupported_claims"]


def test_benchmark_counts_add_up(small):
    result, _ = small
    det = result["investigation"]["deterministic"]
    assert det["cases"] == result["split_sizes"]["test"] == len(det["rows"])
    assert sum(sum(v.values()) for v in det["confusion"].values()) == det["cases"]
    assert det["unsupported_claims"] == 0 and det["citation_validity"] == 1.0
    assert det["tool_calls_max"] <= 10 and det["bundles_max"] <= 2
    g = result["grouping"]
    assert g["pairs_correct"] <= min(g["pairs_predicted"], g["pairs_actual"])


def test_readme_block_is_regenerated_from_results(small, tmp_path):
    result, _ = small
    readme = tmp_path / "README.md"
    readme.write_text(f"intro\n{benchmark.README_START}\nstale 0.999\n{benchmark.README_END}\noutro\n")
    assert benchmark.sync_readme(readme, result)
    text = readme.read_text()
    assert "stale" not in text and text.startswith("intro") and text.endswith("outro\n")
    assert f"{result['investigation']['deterministic']['macro_f1']:.3f}" in text
    assert "| Local-model agent | unavailable |" in text
    assert not benchmark.sync_readme(tmp_path / "missing.md", result)


def test_readme_data_block_is_regenerated_when_its_markers_exist(small, tmp_path):
    result, _ = small
    readme = tmp_path / "README.md"
    readme.write_text(f"{benchmark.DATA_START}\nSTALE-DATA\n{benchmark.DATA_END}\n{benchmark.README_START}\n{benchmark.README_END}\n")
    assert benchmark.sync_readme(readme, result)
    text = readme.read_text()
    assert "STALE-DATA" not in text and f"{result['stage_counts']['events']:,} events" in text
    assert all(f"(`{i['source']}`)" in text for i in result["imports"])


def test_readme_agent_row_shows_measured_figures_when_a_model_ran(small):
    result, _ = small
    det = result["investigation"]["deterministic"]
    ran = {**result, "investigation": {**result["investigation"], "local_agent": {
        **det, "modes": {"local_agent": det["cases"] - 1, "fallback": 1}, "fallback_rate": 1 / det["cases"]}}}
    row = next(line for line in benchmark.readme_block(ran).splitlines() if line.startswith("| Local-model agent"))
    assert f"| {det['macro_f1']:.3f} |" in row and f"{det['cases'] - 1} of {det['cases']} runs" in row
