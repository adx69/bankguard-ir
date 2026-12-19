"""Build one labelled synthetic world end to end: generate, import, train the anomaly model, rebuild."""

import json
import shutil
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .. import pipeline
from ..core import db, timeutil
from ..core.settings import Settings
from ..detect.rules import detect
from ..ingest.service import import_dir
from ..ml import model as ml
from ..simulation import generator


@dataclass
class World:
    settings: Settings
    analysis: pipeline.Analysis
    truth: dict
    periods: dict[str, tuple[str, str]]  # UTC bounds
    record_of: dict[str, str]  # event_id -> "source:record_id"

    def label(self, incident: pipeline.Incident) -> int:
        """1 when any record in the incident belongs to a malicious activity. Evaluation side only."""
        activity, bad = self.truth["activity_of_record"], set(self.truth["malicious_activities"])
        return int(any(activity.get(self.record_of.get(e.event_id, "")) in bad for e in incident.context.events))

    def period(self, at: str) -> str:
        return next((k for k, (lo, hi) in self.periods.items() if lo <= at < hi), "after")


def utc(text: str) -> str:
    return timeutil.to_utc_text(timeutil.parse_aware(text))


def build_world(home: Path, profile: str, seed: int) -> World:
    shutil.rmtree(home, ignore_errors=True)
    world = generator.generate(profile, seed)
    generator.write(world, home)
    settings = Settings(home=home, ollama_model=None)
    with db.session(settings.db_path) as conn:
        import_dir(conn, settings.data_dir)
        pipeline.rebuild(conn, None, "Not trained yet")
        events = db.all_events(conn)
    raw = json.loads((settings.data_dir / "periods.json").read_text(encoding="utf-8"))
    model = ml.train(list(detect(events).features.values()), raw, pipeline.excluded_payments(events), seed=seed)
    model.save(settings.model_dir)
    with db.session(settings.db_path) as conn:
        analysis = pipeline.rebuild(conn, model)
    with closing(db.connect(settings.db_path)) as conn:
        record_of = dict(conn.execute("SELECT event_id, source || ':' || source_record_id FROM events").fetchall())
    truth = json.loads((home / "evaluation_only" / "truth.json").read_text(encoding="utf-8"))
    periods = {k: (utc(raw[k][0]), utc(raw[k][1])) for k in ("reference", "validation", "test")}
    return World(settings, analysis, truth, periods, record_of)
