"""Server-rendered analyst interface. Same services as the CLI; no external requests of any kind."""

import json
import secrets
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import __version__, cases, pipeline
from ..analytics import backtest, drift, summary
from ..core import db, money, timeutil
from ..core.models import Source
from ..core.settings import Settings, load_config
from ..ingest.adapters import BadRecord
from ..ingest.service import import_lines, parse_line
from ..investigate import policy as planner
from ..investigate.engine import Run
from ..investigate.evidence import BUNDLES
from ..investigate.runs import list_runs, load_run, start_run
from ..ml import model as ml
from ..network import neighbourhood, rings
from ..playbooks import pack, playbook
from ..playbooks.policy import load_policy
from ..ranking import learned
from . import charts
from .benchmark import load_results

HERE = Path(__file__).parent
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
REPLAYS = {"approved": "approved", "denied": "denied", "removed": "removed"}
DISPUTE_REASONS = {"not_recognised": "I do not recognise this payment", "duplicate_charge": "I was charged twice",
                   "wrong_amount": "The amount is wrong"}


class NoData(Exception):
    """The database has not been created yet."""


def feature_label(name: str) -> str:
    """Readable names for the learned scorecard's features."""
    kind, _, key = name.partition(":")
    scoring, rules = load_config("scoring"), load_config("rules")["rules"]
    if kind == "factor":
        return f"Score factor: {scoring['factors'][key]['title'].lower()}"
    if kind == "deduction":
        return f"Deduction: {scoring['deductions'][key]['title'].lower()}"
    if kind == "rule":
        return f"Alert: {rules[key]['title'].lower()}" if key in rules else f"Alert {key}"
    if kind == "behaviour":
        return f"Behaviour: {key.replace('_', ' ')}"
    return {"anomaly:max": "Highest anomaly score", "anomaly:none": "No payment could be scored",
            "amount:log10": "Amount (log scale)", "alerts:log": "Number of alerts (log scale)",
            "span:log_hours": "Time span (log hours)", "disputed": "Customer disputed a payment"}.get(name, name)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    token = secrets.token_urlsafe(24)  # per process; forms carry it and posts must return it
    app = FastAPI(title="BankGuard-IR", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))
    templates = Jinja2Templates(directory=HERE / "templates")
    env = templates.env
    env.globals.update(money=money.show, when=timeutil.show, version=__version__, token=token,
                       bundles=BUNDLES, actions=cases.ACTIONS, outcomes=cases.OUTCOMES,
                       outcome_title=playbook.outcome_title, rules=load_config("rules")["rules"], feature_label=feature_label,
                       slot_need={(h, slot["id"]): slot["need"] for h, spec in load_config("contracts")["hypotheses"].items()
                                  for slot in spec["slots"]})
    env.filters["risk"] = lambda r: ">99%" if r >= 0.995 else "<1%" if r < 0.005 else f"{100 * r:.0f}%"
    env.filters["pretty"] = lambda raw: json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            site = request.headers.get("sec-fetch-site")
            origin = request.headers.get("origin")
            if site not in (None, "same-origin", "none") or (
                    origin and origin != "null" and urlsplit(origin).netloc != request.headers.get("host")):
                return Response("Cross-site form posts are refused.", status_code=403, media_type="text/plain")
        response = await call_next(request)
        response.headers.update({"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                                 "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY",
                                 "Cache-Control": "no-store"})
        return response

    def page(request: Request, name: str, code: int = 200, **ctx) -> HTMLResponse:
        return templates.TemplateResponse(request, name, ctx, status_code=code)

    def conn() -> sqlite3.Connection:
        if not settings.db_path.exists():
            raise NoData()
        return db.connect(settings.db_path)

    def check_token(value: str) -> None:
        if not secrets.compare_digest(value or "", token):
            raise HTTPException(403, "This form has expired. Reload the page and try again.")

    @app.exception_handler(NoData)
    async def no_data(request: Request, exc: NoData):
        return page(request, "empty.html", 200, title="No data yet", home=str(settings.home))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return page(request, "error.html", exc.status_code, title="Something went wrong", status=exc.status_code,
                    message=exc.detail if isinstance(exc.detail, str) else "Request failed")

    @app.exception_handler(LookupError)
    async def not_found(request: Request, exc: LookupError):
        return page(request, "error.html", 404, title="Not found", status=404, message=str(exc).strip("'\""))

    # --- queue ------------------------------------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def queue(request: Request, disputed: str = "", rule: str = "", min_score: str = "0", sort: str = "score"):
        try:
            floor = max(0.0, min(100.0, float(min_score or 0)))
        except ValueError:
            floor = 0.0
        card, card_problem = learned.load()
        sorts = [*cases.SORTS, *(["learned"] if card else [])]
        f = cases.QueueFilter(disputed=disputed == "1", rule=rule or None, min_score=floor,
                              sort=sort if sort in sorts else "score")
        with closing(conn()) as c:
            if f.sort == "learned":  # a second opinion: every matching incident is scored, then cut to the limit
                every = cases.queue(c, replace(f, limit=10**6))
                risk = {r["incident_id"]: card.score(r).risk for r in every}
                rows = sorted(every, key=lambda r: (-risk[r["incident_id"]], r["incident_id"]))[:f.limit]
            else:
                rows = cases.queue(c, f)
                risk = {r["incident_id"]: card.score(r).risk for r in rows} if card else {}
            counts = pipeline.stage_counts(c)
            ctx = {"rows": rows, "counts": counts, "filter": f, "rule_choices": cases.rule_ids(c), "risk": risk,
                   "card_problem": card_problem,
                   "as_of": db.get_meta(c, "as_of"), "model_status": db.get_meta(c, "model_status"),
                   "runs": dict(c.execute("SELECT incident_id, COUNT(*) FROM runs GROUP BY incident_id").fetchall())}
        sort_links = {k: "/?" + urlencode({"disputed": disputed, "rule": rule, "min_score": min_score, "sort": k})
                      for k in sorts}
        return page(request, "queue.html", title="Incident queue", sort_links=sort_links, **ctx)

    # --- workspace --------------------------------------------------------------------------------------------
    @app.get("/incidents/{incident_id}", response_class=HTMLResponse)
    def workspace(request: Request, incident_id: str, run: str = "", error: str = "", notice: str = ""):
        with closing(conn()) as c:
            incident = cases.load_incident(c, incident_id)
            runs = list_runs(c, incident_id)
            current = next((r for r in runs if r.run_id == run), runs[-1] if runs else None)
            raw = {r.event.event_id: cases.raw_record(c, r.event) for r in incident.timeline}
            decided = cases.decisions(c, incident_id)
            net = neighbourhood.neighbourhood(c, incident.entities, incident.row["first_at"])
        card, card_problem = learned.load()
        tree, tree_problem = planner.load()
        book = playbook.build(current) if current else None
        replay_ids = {e.event_id for e in current.replay_events} if current else set()
        gaps = sorted((f for f in incident.score["factors"] if f["max"] - f["points"] >= 0.5),
                      key=lambda f: f["points"] - f["max"])  # largest gap first, as Score.why_not_higher
        return page(request, "workspace.html", title=incident.row["title"], i=incident, runs=runs, run=current, gaps=gaps,
                    raw=raw, decisions=decided, book=book, error=error, notice=notice, replay_ids=replay_ids, net=net,
                    opinion=card.score(incident.row) if card else None, card=card, card_problem=card_problem,
                    tree_ready=tree is not None, tree_problem=tree_problem,
                    findings_by_id={f.finding_id: f for f in current.findings} if current else {},
                    agent_ready=bool(settings.ollama_model), agent_model=settings.ollama_model)

    @app.post("/incidents/{incident_id}/runs")
    def investigate(incident_id: str, token: str = Form(""), mode: str = Form("deterministic"),
                    replay: str = Form(""), parent: str = Form("")):
        check_token(token)
        if mode not in ("deterministic", "local_agent", "learned_tree") or (replay and replay not in REPLAYS):
            raise HTTPException(400, "Unknown investigation option")
        tree, tree_problem = planner.load() if mode == "learned_tree" else (None, None)
        if mode == "learned_tree" and tree is None:
            return _back(incident_id, error=tree_problem)
        try:
            run = start_run(settings, incident_id, mode="local_agent" if tree else mode, overlay=REPLAYS.get(replay),
                            parent=parent or None, model=tree)
        except ValueError as exc:
            return _back(incident_id, error=str(exc))
        except RuntimeError as exc:  # a run that fails its own validation is never shown as findings
            return _back(incident_id, error=f"The investigation stopped: {exc}")
        return _back(incident_id, run=run.run_id)

    @app.get("/incidents/{incident_id}/compare", response_class=HTMLResponse)
    def compare(request: Request, incident_id: str, a: str = "", b: str = ""):
        with closing(conn()) as c:
            incident = cases.load_incident(c, incident_id)
            runs = list_runs(c, incident_id)
        by_id = {r.run_id: r for r in runs}
        base = by_id.get(a) or next((r for r in reversed(runs) if r.overlay is None), None)
        other = by_id.get(b) or next((r for r in reversed(runs) if r.overlay is not None and r is not base), None)
        rows = _diff(base, other) if base and other else []
        return page(request, "compare.html", title="Compare runs", i=incident, runs=runs, a=base, b=other, rows=rows)

    @app.post("/incidents/{incident_id}/decisions")
    def decide(incident_id: str, token: str = Form(""), action: str = Form(""), reason: str = Form(""),
               analyst: str = Form(""), outcome: str = Form(""), run_id: str = Form("")):
        check_token(token)
        try:
            with db.session(settings.db_path) as c:
                cases.record_decision(c, incident_id, run_id or None, action, reason, analyst, outcome or None)
        except ValueError as exc:
            return _back(incident_id, run=run_id, error=str(exc), anchor="decide")
        return _back(incident_id, run=run_id, notice="Decision recorded. The run itself was not changed.",
                     anchor="decisions")

    @app.post("/runs/{run_id}/export")
    def export(run_id: str, token: str = Form("")):
        check_token(token)
        with closing(conn()) as c:
            run = load_run(c, run_id)
            try:
                folder = pack.export(c, settings, run_id)
            except pack.ExportBlocked as exc:
                return _back(run.incident_id, run=run_id, error=str(exc), anchor="export")
        return FileResponse(folder.with_suffix(".zip"), media_type="application/zip",
                            filename=folder.with_suffix(".zip").name)

    @app.get("/runs/{run_id}/playbook.md")
    def playbook_md(run_id: str):
        with closing(conn()) as c:
            run = load_run(c, run_id)
        return Response(playbook.markdown(playbook.build(run)), media_type="text/plain; charset=utf-8")

    # --- disputes ---------------------------------------------------------------------------------------------
    @app.get("/disputes/new", response_class=HTMLResponse)
    def dispute_form(request: Request, error: str = ""):
        with closing(conn()) as c:
            as_of = db.get_meta(c, "as_of")
        default = timeutil.local(as_of).strftime("%Y-%m-%dT%H:%M") if as_of else ""
        return page(request, "dispute.html", title="Record a dispute", reasons=DISPUTE_REASONS, default_at=default,
                    error=error, values={})

    @app.post("/disputes", response_class=HTMLResponse)
    def dispute_submit(request: Request, token: str = Form(""), customer: str = Form(""), payment_ref: str = Form(""),
                       reason: str = Form(""), statement: str = Form(""), filed_at: str = Form("")):
        check_token(token)
        values = {"customer": customer, "payment_ref": payment_ref, "reason": reason, "statement": statement,
                  "filed_at": filed_at}

        def again(message: str) -> HTMLResponse:
            return page(request, "dispute.html", 400, title="Record a dispute", reasons=DISPUTE_REASONS,
                        default_at=filed_at, error=message, values=values)

        try:
            at = datetime.fromisoformat(filed_at).replace(tzinfo=ZoneInfo("Asia/Kolkata"))
        except ValueError:
            return again("Enter when the dispute was filed, as a date and time")
        record = {"dispute_id": f"FORM-{secrets.token_hex(6)}", "received_at": at.isoformat(),
                  "filed_at": at.isoformat(), "tz": "Asia/Kolkata", "payment_ref": payment_ref.strip(),
                  "customer": customer.strip(), "reason": reason, "statement": statement}
        line = json.dumps(record, ensure_ascii=False)
        try:
            event = parse_line(Source.DISPUTE, line)
        except BadRecord as exc:
            return again(f"The dispute was not saved: {exc}")
        with db.session(settings.db_path) as c:
            paid = c.execute("SELECT MIN(occurred_at) FROM events WHERE payment_id=? AND user_id=? AND type LIKE 'payment_%'",
                             (event.payment_id, event.user_id)).fetchone()[0]
            if paid is None:
                return again("No payment with that reference exists for that customer")
            if event.occurred_at < paid:
                return again("A dispute cannot be filed before the payment was made")
            import_lines(c, Source.DISPUTE, [line], "dispute-form")
            model, status = _model(settings)
            pipeline.rebuild(c, model, status)
            row = c.execute("SELECT incident_id FROM incidents WHERE disputed=1 AND EXISTS (SELECT 1 FROM "
                            "json_each(json_extract(score_body,'$.disputed_payments')) WHERE value=?)",
                            (event.payment_id,)).fetchone()
        if row is None:
            raise HTTPException(500, "The dispute was saved but no incident holds it")
        return _back(row["incident_id"], notice="Dispute recorded and the queue was rebuilt. Raw record kept as submitted.")

    # --- reference pages --------------------------------------------------------------------------------------
    @app.get("/events/{event_id}", response_class=HTMLResponse)
    def event(request: Request, event_id: str):
        with closing(conn()) as c:
            found = cases.events_by_id(c, [event_id])
            if event_id not in found:
                raise LookupError(f"No record {event_id}")
            e = found[event_id]
            raw = cases.raw_record(c, e)
        return page(request, "event.html", title=f"Record {event_id}", e=e, raw=raw)

    @app.get("/benchmark", response_class=HTMLResponse)
    def benchmark(request: Request):
        results, problem = load_results(settings.results_dir)
        return page(request, "benchmark.html", title="Benchmark", results=results, problem=problem,
                    results_dir=str(settings.results_dir))

    @app.get("/network", response_class=HTMLResponse)
    def network(request: Request):
        with closing(conn()) as c:
            if not c.execute("SELECT 1 FROM incidents LIMIT 1").fetchone():
                raise NoData
            found = rings.rings(c)
        return page(request, "network.html", title="Payment rings", rings=found,
                    drawings={r.ring_id: rings.draw(r) for r in found[:12]})

    @app.get("/monitoring", response_class=HTMLResponse)
    def monitoring(request: Request):
        model, status = _model(settings)
        with closing(conn()) as c:
            m = drift.monitor(c, model, None if model else status)
        card, card_problem = learned.load()
        tree, tree_problem = planner.load()
        psi_chart = score_chart = None
        if m.features:
            cfg = m.config
            psi_chart = charts.bars([(f.feature, f.psi or 0.0) for f in m.features], digits=3, value_head="PSI",
                                    refs=[(cfg["psi_moderate"], "moderate"), (cfg["psi_major"], "major")])
        if m.scores:
            e = m.scores.edges
            cats = [f"{e[i]:.2f}" for i in range(len(e) - 1)]
            pos = (m.scores.threshold - e[0]) / (e[-1] - e[0]) * len(cats) if e[-1] > e[0] else 0
            score_chart = charts.columns(cats, [("Reference", [100 * v for v in m.scores.reference]),
                                                ("Recent", [100 * v for v in m.scores.recent])], unit="%",
                                         refs=[(pos, f"threshold {m.scores.threshold:.2f}")])
        return page(request, "monitoring.html", title="Model monitoring", m=m, card=card, card_problem=card_problem,
                    tree=tree, tree_problem=tree_problem, psi_chart=psi_chart, score_chart=score_chart)

    @app.get("/analytics", response_class=HTMLResponse)
    def analytics(request: Request, days: str = "all"):
        with closing(conn()) as c:
            if not c.execute("SELECT 1 FROM incidents LIMIT 1").fetchone():
                raise NoData
            s = summary.summary(c, days)
        titles = load_config("rules")["rules"]
        day_chart = charts.columns([d[5:] for d, _, _ in s.per_day],
                                   [("Disputed", [float(x) for _, _, x in s.per_day]),
                                    ("Alert only", [float(n - x) for _, n, x in s.per_day])], stacked=True) if s.per_day else None
        rule_chart = charts.bars([(titles.get(r, {}).get("title", r), n) for r, n in s.by_rule], value_head="Alerts")
        score_chart = charts.columns([b for b, _ in s.score_bins], [("Incidents", [float(n) for _, n in s.score_bins])])
        outcome_chart = charts.bars([(playbook.outcome_title(o), n) for o, n in s.outcomes], value_head="Runs") if s.outcomes else None
        names = {"deterministic": "Deterministic", "learned_tree": "Learned check-picker",
                 "local_agent": "Local model", "fallback": "Fallback to deterministic"}
        return page(request, "analytics.html", title="Analytics", s=s, day_chart=day_chart, rule_chart=rule_chart,
                    score_chart=score_chart, outcome_chart=outcome_chart, mode_names=names)

    @app.get("/backtest", response_class=HTMLResponse)
    def backtest_lab(request: Request, rule: str = ""):
        rules = load_config("rules")["rules"]
        rule_id = rule if rule in rules else ""
        params = backtest.tunable(rule_id) if rule_id else {}
        given = {k: v for k, v in request.query_params.items() if k in params}  # another rule's fields are ignored
        bt, problems, day_chart, incident_of = None, [], None, {}
        if rule_id and given:
            variant, problems = backtest.parse(rule_id, given)
            if not problems:
                with closing(conn()) as c:
                    bt = backtest.run(c, rule_id, variant)
                    shown = {x.alert.trigger_event_id for x in bt.added + bt.removed}
                    for row in c.execute("SELECT incident_id, score_body FROM incidents"):
                        for event_id in shown & set(json.loads(row["score_body"])["event_ids"]):
                            incident_of[event_id] = row["incident_id"]
                if bt.days:
                    day_chart = charts.columns([d[5:] for d, _, _ in bt.days],
                                               [("Current", [float(a) for _, a, _ in bt.days]),
                                                ("Variant", [float(b) for _, _, b in bt.days])])
        return page(request, "backtest.html", title="Rule backtesting", rules=rules, rule_id=rule_id, params=params,
                    given=given, bt=bt, problems=problems, day_chart=day_chart, incident_of=incident_of,
                    window=load_config("analytics")["backtest"]["dispute_window_days"])

    @app.get("/policies", response_class=HTMLResponse)
    def policies(request: Request):
        return page(request, "policies.html", title="Response policy", policy=load_policy())

    @app.get("/healthz")
    def health():
        return {"status": "ok", "version": __version__, "data": settings.db_path.exists()}

    return app


def _model(settings: Settings) -> tuple[ml.AnomalyModel | None, str]:
    try:
        return ml.load(settings.model_dir), "available"
    except ml.ModelUnavailable as exc:
        return None, str(exc)


def _back(incident_id: str, anchor: str = "", **query: str) -> RedirectResponse:
    q = urlencode({k: v for k, v in query.items() if v})
    return RedirectResponse(f"/incidents/{incident_id}{'?' + q if q else ''}{'#' + anchor if anchor else ''}",
                            status_code=303)


def _diff(a: Run, b: Run) -> list[dict]:
    """One row per claim type, with what each run found."""
    fa = {f.predicate: f for f in a.findings}
    fb = {f.predicate: f for f in b.findings}
    rows = []
    for p in sorted(set(fa) | set(fb)):
        x, y = fa.get(p), fb.get(p)
        change = "same" if x and y and x.event_ids == y.event_ids else "only in A" if x and not y else \
                 "only in B" if y and not x else "different records"
        rows.append({"predicate": p, "a": x, "b": y, "change": change})
    return rows
