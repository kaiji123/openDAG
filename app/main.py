"""FastAPI app: JSON API + the single-page frontend in /static."""
from __future__ import annotations

import hmac
import json
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import alternatives, ask, backup, budget, canonical, config, db, export, monitor, pipeline, quantum
from .fetch import FetchError

@asynccontextmanager
async def lifespan(_app):
    # On hosts with ephemeral disks, rebuild the DB from the dataset committed to git.
    n = export.import_dataset()
    if n:
        print(f"Imported {n} approved DAGs from data/opendag.jsonl")
    m = canonical.import_mappings()
    if m:
        print(f"Imported {m} variable-name mappings from data/variable_mappings.json")
    a = alternatives.import_alternatives()
    if a:
        print(f"Imported {a} proposed alternatives from data/alternatives.jsonl")
    yield


app = FastAPI(title="OpenDAG", version=config.SCHEMA_VERSION, lifespan=lifespan)


@app.middleware("http")
async def observe(request: Request, call_next):
    """Every request runs the throttled checks; an unhandled error e-mails the owner and returns a plain 500."""
    monitor.tick()
    try:
        return await call_next(request)
    except Exception as e:
        monitor.server_error(f"{request.method} {request.url.path}", e)
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "Something went wrong on our side. It has been reported."}, status_code=500)
STATIC = Path(__file__).resolve().parent.parent / "static"

JOBS: Dict[str, dict] = {}
WORKERS = threading.Semaphore(2)  # at most 2 papers processed at once


class Submit(BaseModel):
    identifier: str


class Question(BaseModel):
    question: str
    include_drafts: bool = False


class Review(BaseModel):
    nodes: List[dict]
    edges: List[dict]
    suggestion_status: Dict[str, str] = {}


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")


def check_limits(request: Request) -> None:
    if config.ADMIN_TOKEN and request.headers.get("x-admin-token") == config.ADMIN_TOKEN:
        return
    now = time.time()
    if db.count_runs(now - 86400) >= config.DAILY_CAP:
        raise HTTPException(429, "OpenDAG has hit its daily processing cap. Please come back tomorrow, "
                                 "or browse the dataset meanwhile.")
    if db.count_runs(now - 3600, client_ip(request)) >= config.RATE_LIMIT_PER_HOUR:
        raise HTTPException(429, f"Limit reached: {config.RATE_LIMIT_PER_HOUR} new papers per hour. "
                                 "Already-processed papers are still free to view.")


def _worker(job_id: str, identifier: str) -> None:
    job = JOBS[job_id]
    with WORKERS:
        try:
            rec = pipeline.run(identifier, progress=lambda s: job.update(step=s))
            job.update(status="done", step="done", record_id=rec["id"])
            monitor.count("papers")
        except FetchError as e:
            job.update(status="error", error=str(e))
        except budget.BudgetExceeded as e:
            monitor.budget_paused(str(e))
            job.update(status="error", error=str(e))
        except Exception as e:  # surface a readable message, keep the server alive
            monitor.server_error("paper processing", e)
            job.update(status="error", error=f"Pipeline failed: {e}")


@app.get("/api/config")
def get_config():
    return {
        "model_fast": config.MODEL_FAST,
        "model_reason": config.MODEL_REASON,
        "rate_limit_per_hour": config.RATE_LIMIT_PER_HOUR,
    }


@app.post("/api/submit")
def submit(body: Submit, request: Request):
    try:
        cached = pipeline.lookup_cached(body.identifier)
    except FetchError as e:
        raise HTTPException(400, str(e))
    if cached:
        return {"record_id": cached["id"], "cached": True}
    check_limits(request)
    try:
        budget.check(0.10)  # a paper's worst case is a few cents; stop well before the budget runs out
    except budget.BudgetExceeded as e:
        monitor.budget_paused(str(e))
        raise HTTPException(503, str(e))
    db.log_run(client_ip(request))
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"status": "running", "step": "queued", "record_id": None, "error": None}
    threading.Thread(target=_worker, args=(job_id, body.identifier), daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Unknown job")
    return job


def _record(rec_id: str) -> dict:
    rec = db.get_record(rec_id)
    if not rec:
        raise HTTPException(404, "Record not found")
    return rec


@app.get("/api/records/{rec_id}")
def get_record(rec_id: str):
    return _record(rec_id)


@app.get("/api/records/{rec_id}/network")
def record_network(rec_id: str):
    return export.record_network(_record(rec_id), db.list_records("approved"))


@app.get("/api/compare")
def compare(variable: str, a: str, b: str):
    """Two papers side by side for one merged variable (Network › Compare connections)."""
    if a == b:
        raise HTTPException(400, "Choose two different papers.")
    table = export._mapping()
    return {"variable": variable,
            "papers": [export.paper_perspective(variable, _record(rec_id), table) for rec_id in (a, b)]}


class Split(BaseModel):
    label: str
    canonical: str


def _require_admin(request: Request, action: str) -> None:
    given = request.headers.get("x-admin-token") or ""
    if not config.ADMIN_TOKEN or not hmac.compare_digest(given.encode(), config.ADMIN_TOKEN.encode()):
        raise HTTPException(403, f"{action} needs the admin token.")


@app.get("/api/admin/backup")
def make_backup(request: Request):
    """Every record in full (drafts and pre-edit snapshots too) and the name mappings."""
    _require_admin(request, "Downloading a backup")
    return backup.make()


@app.post("/api/admin/restore")
async def restore_backup(request: Request):
    _require_admin(request, "Restoring a backup")
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(400, "The backup is not valid JSON.")
    try:
        return backup.restore(data)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/variables/split")
def split_variable(body: Split, request: Request):
    """Reviewer action: move one original label out of a wrongly merged variable."""
    _require_admin(request, "Splitting a merge changes the shared dataset, so it")
    k = canonical.key(body.label)
    used = next(((n.get("label"), n.get("role", "other")) for r in db.list_records() for n in r["dag"]["nodes"]
                 if canonical.key(n.get("label") or "") == k), None)
    if not used:
        raise HTTPException(404, "No paper uses that variable name.")
    previous = export.canonical_for(used[0], used[1], export._mapping())
    try:
        return canonical.split(used[0], body.canonical, previous)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.put("/api/records/{rec_id}")
def review(rec_id: str, body: Review):
    rec = _record(rec_id)
    if rec["status"] == "approved":
        if (rec.get("review") or {}).get("by") != "ai":
            raise HTTPException(409, "Approved records are locked.")
        rec["status"] = "draft"  # a person is re-reviewing an AI-reviewed record
    bad = {v for v in body.suggestion_status.values()} - {"accepted", "rejected", "suggested"}
    if bad:
        raise HTTPException(400, f"Invalid status: {bad}")
    try:
        return pipeline.update(rec, body.nodes, body.edges, body.suggestion_status)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/records/{rec_id}/approve")
def approve(rec_id: str):
    rec = _record(rec_id)
    if rec["status"] == "approved" and (rec.get("review") or {}).get("by") != "ai":
        return rec
    try:
        return pipeline.approve(rec, reviewed_by="human")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/records/{rec_id}/dagitty", response_class=PlainTextResponse)
def dagitty(rec_id: str):
    return _record(rec_id)["dagitty"]


@app.get("/api/dataset")
def dataset(include_drafts: bool = False):
    recs = db.list_records(None if include_drafts else "approved")
    return [export.summary(r) for r in recs]


@app.get("/api/dataset/insights")
def dataset_insights(include_drafts: bool = False):
    return export.insights(db.list_records(None if include_drafts else "approved"))


@app.get("/api/dataset/network")
def dataset_network(include_drafts: bool = False):
    return export.network(db.list_records(None if include_drafts else "approved"))


@app.post("/api/ask")
def ask_dataset(body: Question, request: Request):
    q = body.question.strip()
    if len(q) < 3:
        raise HTTPException(400, "Please type a question.")
    if len(q) > 300:
        raise HTTPException(400, "Please keep questions under 300 characters.")
    records = db.list_records(None if body.include_drafts else "approved")
    if not records:
        raise HTTPException(400, "There are no approved papers to ask about yet. Tick “show drafts” to include drafts.")
    ip = client_ip(request)
    is_admin = config.ADMIN_TOKEN and request.headers.get("x-admin-token") == config.ADMIN_TOKEN
    now = time.time()
    if not is_admin:
        if db.count_runs(now - 86400, kind="ask") >= config.ASK_DAILY_CAP:
            raise HTTPException(429, "The question limit for today has been reached. Please try again tomorrow.")
        if db.count_runs(now - 3600, ip, kind="ask") >= config.ASK_PER_HOUR:
            raise HTTPException(429, f"Limit reached: {config.ASK_PER_HOUR} questions per hour.")
    try:
        result, cached = ask.answer(q, records)
    except budget.BudgetExceeded as e:
        monitor.budget_paused(str(e))
        raise HTTPException(503, str(e))
    except Exception as e:
        monitor.server_error("ask the dataset", e)
        raise HTTPException(502, f"The model couldn't answer right now ({e}). Please try again.")
    if not cached:
        db.log_run(ip, kind="ask")
        monitor.count("asks")
    result.pop("usage", None)
    return result


# ---------- Quantum Nodes 3.0 ----------

def _quantum_inputs(include_drafts: bool):
    return db.list_records(None if include_drafts else "approved"), export._mapping(), alternatives.list_all()


@app.get("/api/quantum")
def quantum_summary(include_drafts: bool = False):
    """Quantum Nodes, the disagreement screen, effect directions, competing questions and the model card."""
    return quantum.summary(*_quantum_inputs(include_drafts))


@app.get("/api/quantum/variable")
def quantum_variable(name: str, include_drafts: bool = False):
    try:
        return quantum.variable_report(name, *_quantum_inputs(include_drafts))
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.get("/api/quantum/timeline")
def quantum_timeline(include_drafts: bool = False):
    return quantum.timeline(*_quantum_inputs(include_drafts))


@app.get("/api/quantum/model")
def quantum_model(include_drafts: bool = False):
    records, table, _alts = _quantum_inputs(include_drafts)
    return {"model_card": quantum.MODEL_CARD, "calibration": quantum.calibration_for(records, table),
            "n_papers": len(records)}


@app.get("/api/records/{rec_id}/competing")
def record_competing(rec_id: str):
    """Every DAG for this paper's research question, compared, with adjustment checked across them."""
    rec = _record(rec_id)
    others = db.list_records("approved")
    return quantum.competing(rec, others, alternatives.list_all(), export._mapping())


@app.get("/api/records/{rec_id}/impact")
def record_impact(rec_id: str):
    """Knowledge update: what this paper changes (drafts: would change) in the approved dataset."""
    return quantum.impact(_record(rec_id), db.list_records("approved"), export._mapping())


@app.get("/api/alternatives")
def list_alternatives(record: Optional[str] = None, variable: Optional[str] = None):
    return alternatives.list_all(record_id=record, variable=variable)


@app.get("/api/alternatives/{alt_id}")
def get_alternative(alt_id: str):
    alt = alternatives.get(alt_id)
    if not alt or alt["status"] == "rejected":
        raise HTTPException(404, "No such alternative.")
    rec = _record(alt["record_id"])
    try:
        dag = alternatives.apply(rec, alt["changes"])
    except ValueError as e:
        dag = None
        alt = {**alt, "stale": str(e)}
    return {**alt, "dag": dag}


@app.post("/api/alternatives/preview")
def preview_alternative(body: dict):
    """Check a proposal without saving it: the alternative DAG, or why it does not fit."""
    rec = _record(str(body.get("record_id") or ""))
    try:
        return {"dag": alternatives.apply(rec, body.get("changes") or {})}
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/alternatives")
def propose_alternative(body: dict, request: Request):
    """A researcher proposes an alternative reading of one paper's DAG. Never edits the paper."""
    is_admin = config.ADMIN_TOKEN and request.headers.get("x-admin-token") == config.ADMIN_TOKEN
    ip, now = client_ip(request), time.time()
    if not is_admin:
        if db.count_runs(now - 86400, kind="alternative") >= config.ALT_DAILY_CAP:
            raise HTTPException(429, "Today's limit for proposed alternatives has been reached. Please try again tomorrow.")
        if db.count_runs(now - 3600, ip, kind="alternative") >= config.ALT_PER_HOUR:
            raise HTTPException(429, f"Limit reached: {config.ALT_PER_HOUR} proposals per hour.")
    try:
        alt = alternatives.create(body)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except FileExistsError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:   # pydantic's ValidationError is a ValueError
        errors = getattr(e, "errors", None)
        msg = "; ".join(str(x.get("msg", "")).removeprefix("Value error, ") for x in errors()) if errors else str(e)
        raise HTTPException(400, msg)
    db.log_run(ip, kind="alternative")
    return alt


class Moderation(BaseModel):
    status: str
    note: str = ""


@app.post("/api/alternatives/{alt_id}/status")
def moderate_alternative(alt_id: str, body: Moderation, request: Request):
    _require_admin(request, "Accepting or rejecting an alternative")
    try:
        return alternatives.moderate(alt_id, body.status, body.note)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/dataset.jsonl")
def dataset_jsonl():
    lines = [json.dumps(export.public_record(r)) for r in db.list_records("approved")]
    return Response("\n".join(lines) + "\n", media_type="application/x-ndjson",
                    headers={"Content-Disposition": "attachment; filename=opendag.jsonl"})


@app.get("/api/dataset.dagitty", response_class=PlainTextResponse)
def dataset_dagitty():
    parts = []
    for r in db.list_records("approved"):
        parts.append(f"// {r['id']}: {r['paper'].get('title','')} (doi:{r['paper'].get('doi')})\n{r['dagitty']}")
    return PlainTextResponse("\n\n".join(parts) + "\n",
                             headers={"Content-Disposition": "attachment; filename=opendag.dagitty.txt"})


@app.get("/api/budget")
def budget_status():
    """How much of the AI budget is used (Nemotron from the ledger, Tavily from Tavily's own usage API)."""
    return budget.status()


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
