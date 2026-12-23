"""FastAPI app: JSON API + the single-page frontend in /static."""
from __future__ import annotations

import hmac
import json
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Literal, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import adjustment, ancestry, ask, backup, budget, canonical, comparison, config, db, export, monitor, pipeline
from . import arrow_review, community, disagreement, mechanisms, quantum, target_trial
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
    tt = target_trial.import_specs()
    if tt:
        print(f"Imported {tt} target trial specifications from data/target_trials.json")
    t = mechanisms.import_tags()
    if t:
        print(f"Imported {t} variable mechanism tags from data/variable_tags.json")
    a = arrow_review.import_reviews()
    if a:
        print(f"Imported {a} arrow reviews from data/arrow_reviews.jsonl")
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
    revision: Optional[int] = None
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
        "review_token_required": bool(config.REVIEW_TOKEN),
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


@app.get("/api/records/{rec_id}/adjustment")
def adjustment_check(rec_id: str, include_ai: bool = False):
    return adjustment.screen(_record(rec_id)["dag"], include_ai)


@app.get("/api/records/{rec_id}/revisions")
def revision_history(rec_id: str):
    return db.revisions(_record(rec_id))


@app.get("/api/records/{rec_id}/network")
def record_network(rec_id: str):
    rec, = arrow_review.overlay([_record(rec_id)])
    return export.record_network(rec, arrow_review.overlay(db.list_records("approved")))


@app.get("/api/compare")
def compare(variable: str, a: str, b: str):
    """Two papers side by side for one merged variable (Network › Compare connections)."""
    if a == b:
        raise HTTPException(400, "Choose two different papers.")
    table = export._mapping()
    records = arrow_review.overlay([_record(a), _record(b)])
    context = comparison.compare_context(*records)
    network = export.network(records)
    signal = next((n["disagreements"] for n in network["nodes"] if n["id"] == variable), [])
    return {"variable": variable, "context": context, "citations": ancestry.compare(*records),
            "differences": signal[0]["differences"] if signal else [],
            "papers": [export.paper_perspective(variable, r, table) for r in records]}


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
    except db.RevisionConflict as e:
        raise HTTPException(409, str(e))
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


def _require_reviewer(request: Request):
    if config.REVIEW_TOKEN:
        given = request.headers.get("x-review-token", "")
        if not hmac.compare_digest(given.encode(), config.REVIEW_TOKEN.encode()):
            raise HTTPException(403, "A valid reviewer token is required to save or approve.")


def _check_revision(rec, revision):
    if revision is not None and revision != rec.get("revision", 1):
        raise HTTPException(409, "This record changed since you opened it. Reload before saving.")


@app.put("/api/records/{rec_id}")
def review(rec_id: str, body: Review, request: Request):
    _require_reviewer(request)
    rec = _record(rec_id)
    _check_revision(rec, body.revision)
    if rec["status"] == "approved":
        if (rec.get("review") or {}).get("by") != "ai":
            raise HTTPException(409, "Approved records are locked.")
        rec["status"] = "draft"  # a person is re-reviewing an AI-reviewed record
    bad = {v for v in body.suggestion_status.values()} - {"accepted", "rejected", "suggested"}
    if bad:
        raise HTTPException(400, f"Invalid status: {bad}")
    try:
        return pipeline.update(rec, body.nodes, body.edges, body.suggestion_status)
    except db.RevisionConflict as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/records/{rec_id}/approve")
def approve(rec_id: str, request: Request, revision: Optional[int] = None):
    _require_reviewer(request)
    rec = _record(rec_id)
    _check_revision(rec, revision)
    if rec["status"] == "approved" and (rec.get("review") or {}).get("by") != "ai":
        return rec
    try:
        return pipeline.approve(rec, reviewed_by="human")
    except db.RevisionConflict as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/records/{rec_id}/dagitty", response_class=PlainTextResponse)
def dagitty(rec_id: str):
    return _record(rec_id)["dagitty"]


@app.get("/api/dataset")
def dataset(include_drafts: bool = False):
    recs = db.list_records(None if include_drafts else "approved")
    return [export.summary(r) for r in recs]


@app.get("/api/cases/bmi")
def bmi_case():
    return json.loads((STATIC.parent / "data" / "cases" / "bmi.json").read_text())


@app.get("/api/dataset/citations")
def dataset_citations(include_drafts: bool = False):
    return ancestry.overview(db.list_records(None if include_drafts else "approved"))


@app.get("/api/dataset/insights")
def dataset_insights(include_drafts: bool = False):
    return export.insights(db.list_records(None if include_drafts else "approved"))


@app.get("/api/dataset/network")
def dataset_network(include_drafts: bool = False, through: Optional[int] = None, design: str = "",
                    evidence: Literal["all", "no_ai", "quoted"] = "all", audit_legacy: bool = False, country: str = ""):
    return export.scoped_network(arrow_review.overlay(db.list_records(None if include_drafts else "approved")),
                                 through=through, design=design, evidence=evidence, audit_legacy=audit_legacy,
                                 country=country)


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


# ---------- Quantum Nodes 3.0 (app/disagreement.py) ----------

def _approved_reviewed():
    """Approved records with reviewed arrows applied (app/arrow_review.py); stored records are unchanged."""
    return arrow_review.overlay(db.list_records("approved"))


def _reviewed(rec_id: str) -> dict:
    return arrow_review.overlay([_record(rec_id)])[0]


def _quantum_inputs(include_drafts: bool):
    records = arrow_review.overlay(db.list_records(None if include_drafts else "approved"))
    table = export._mapping()
    return records, table, disagreement.proposals(records, table)


@app.get("/api/quantum")
def quantum_summary(include_drafts: bool = False):
    """Quantum Nodes, the context-aware screen, effect directions, competing questions and the model card."""
    return disagreement.summary(*_quantum_inputs(include_drafts))


@app.get("/api/quantum/variable")
def quantum_variable(name: str, include_drafts: bool = False):
    try:
        return disagreement.variable_report(name, *_quantum_inputs(include_drafts))
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.get("/api/quantum/timeline")
def quantum_timeline(include_drafts: bool = False):
    return disagreement.timeline(*_quantum_inputs(include_drafts))


@app.get("/api/quantum/validation")
def quantum_validation():
    """Both disagreement screens scored against the hand-labelled pairs (data/validation/screen_pairs.json)."""
    from . import validation
    report = validation.run()
    report["cases"] = [{k: c[k] for k in ("id", "category", "description", "expected", "real", "result")}
                       for c in report["cases"]]
    return report


@app.get("/api/quantum/model")
def quantum_model(include_drafts: bool = False):
    records, table, _alts = _quantum_inputs(include_drafts)
    return {"model_card": disagreement.MODEL_CARD, "calibration": disagreement.calibration_for(records, table),
            "n_papers": len(records)}


@app.get("/api/records/{rec_id}/competing")
def record_competing(rec_id: str):
    """Every DAG for this paper's research question, compared, with adjustment checked across them."""
    rec = _reviewed(rec_id)
    approved = _approved_reviewed()
    table = export._mapping()
    return disagreement.competing(rec, approved, disagreement.proposals([rec, *approved], table), table)


@app.get("/api/records/{rec_id}/disagreements")
def record_disagreements(rec_id: str):
    """This paper against the approved papers: strict flags, screened differences and opposite arrows."""
    return disagreement.record_disagreements(_reviewed(rec_id), _approved_reviewed(), export._mapping())


@app.get("/api/records/{rec_id}/impact")
def record_impact(rec_id: str):
    """Knowledge update: what this paper changes (drafts: would change) in the approved dataset."""
    return disagreement.impact(_reviewed(rec_id), _approved_reviewed(), export._mapping())


@app.get("/api/records/{rec_id}/arrows")
def arrow_reviews(rec_id: str, source: str = "", target: str = ""):
    """Candidate passages from the methods scan and the reviews of one arrow (or all arrows)."""
    rec = _record(rec_id)
    rows = arrow_review.all_reviews(rec_id)
    if source:
        rows = [r for r in rows if {r["source"], r["target"]} == {source, target}]
    current = arrow_review.latest(rec, rows)
    comments = arrow_review.arrow_comments(rec_id, source, target) if source else []
    return {"revision": rec.get("revision", 1), "candidates": arrow_review.candidates(rec, source, target),
            "comments": comments,
            "reviews": rows, "current": [current[k] for k in current], "verdict_labels": arrow_review.VERDICT_LABEL}


@app.post("/api/records/{rec_id}/arrows")
def review_arrow(rec_id: str, body: arrow_review.Review, request: Request):
    """A reviewer records what the paper says about one arrow. The record itself is not edited."""
    _require_reviewer(request)
    rec = _record(rec_id)
    try:
        return arrow_review.submit(rec, body)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ConnectionError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/review/agreement")
def review_agreement():
    """How often two named reviewers who checked the same arrow agree, with Cohen's kappa."""
    return arrow_review.agreement(db.list_records("approved"))


@app.get("/api/review/queue")
def review_queue():
    """Arrows of approved papers still to check against their papers, most useful first."""
    return arrow_review.queue(db.list_records("approved"), export._mapping())


@app.get("/api/records/{rec_id}/mechanisms")
def record_mechanisms(rec_id: str):
    """How each variable of this paper came to be in the data, and the checks that suggests."""
    return mechanisms.record_report(_reviewed(rec_id), export._mapping())


@app.get("/api/records/{rec_id}/target-trial")
def record_target_trial(rec_id: str):
    """The trial this paper emulates (drafted from the record, corrected by reviewers) and its design risks."""
    return target_trial.report(_record(rec_id))


@app.post("/api/records/{rec_id}/target-trial")
def save_target_trial(rec_id: str, body: target_trial.Spec, request: Request):
    _require_reviewer(request)
    try:
        return target_trial.save(_record(rec_id), body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/target-trials")
def target_trials():
    """Design risks of every approved paper's target trial."""
    return target_trial.overview(db.list_records("approved"))


@app.get("/api/mechanisms/variable")
def variable_mechanism(name: str):
    return {"variable": name, "tag": mechanisms.tag_for(name), "mechanisms": mechanisms.MECHANISMS,
            "history": [t for t in mechanisms.history() if t["variable"] == name]}


@app.post("/api/mechanisms")
def tag_mechanism(body: mechanisms.Tag, request: Request):
    """A reviewer tags a merged variable with its data-generating mechanism (applies across papers)."""
    _require_reviewer(request)
    return mechanisms.save(body)


@app.get("/api/quantum/ancestry")
def assumption_ancestry():
    """Each reviewed assumption traced to its passages, cited sources, data and shared references."""
    return arrow_review.assumption_ancestry(db.list_records("approved"), export._mapping())


@app.get("/api/alternatives")
def list_alternatives(variable: Optional[str] = None, include_drafts: bool = False):
    """Alternative diagrams from Alternative DAGs, with the merged variables each one changes."""
    rows = _quantum_inputs(include_drafts)[2]
    return [{k: v for k, v in a.items() if k != "dag"} for a in rows if not variable or variable in a["variables"]]


# ---------- challenges and reviewer applications (app/community.py) ----------

def _community_limit(request: Request, kind: str, per_hour: int, per_day: Optional[int] = None) -> str:
    ip, now = client_ip(request), time.time()
    if per_day is not None and db.count_runs(now - 86400, kind=kind) >= per_day:
        raise HTTPException(429, "OpenDAG has received as many forms as it can take today. Please try again tomorrow. "
                                 "Download your form so you don't lose it.")
    if db.count_runs(now - 3600, ip, kind=kind) >= per_hour:
        raise HTTPException(429, "Too many tries from your connection. Please wait an hour and try again.")
    return ip


def _not_automated(website: str) -> None:
    if website.strip():
        raise HTTPException(400, "This looked like an automated form. Reload the page and try again.")


@app.exception_handler(community.Invalid)
async def _invalid_answers(_request: Request, exc: community.Invalid):
    return JSONResponse({"detail": str(exc), "fields": exc.fields}, status_code=422)


def _checked(body: community.Challenge, request: Request) -> dict:
    _not_automated(body.website)
    ip = _community_limit(request, "challenge-check", 60)      # a check can fetch the paper from Europe PMC
    db.log_run(ip, kind="challenge-check")
    try:
        return community.check_challenge(body)
    except LookupError as e:
        raise HTTPException(404, str(e))


def _email_submission(request: Request, prefix: str, subject: str, render, reply_to: str) -> dict:
    ip = _community_limit(request, "community", config.COMMUNITY_PER_HOUR, config.COMMUNITY_DAILY_CAP)
    ref = community.reference(prefix)
    if not monitor.send_submission(ref, f"{subject} {ref}", render(ref), reply_to):
        raise HTTPException(503, "It couldn't be sent, so OpenDAG hasn't received it. Your answers are still here: "
                                 "download a copy, then try again later.")
    db.log_run(ip, kind="community")
    monitor.count("submissions")
    return {"sent": True, "reference": ref}


@app.get("/api/community")
def community_options():
    return {**community.options(), "email_ready": monitor.inbox_ready()}


@app.post("/api/challenges/preview")
def preview_challenge(body: community.Challenge, request: Request):
    """Check the answers and the quote, and show exactly what would be sent. Nothing is sent or stored."""
    checked = _checked(body, request)
    letter = community.letter_paragraphs(checked) if body.where == "paper" else []
    return {"text": community.challenge_text(checked, site=str(request.base_url).rstrip("/")), "letter": letter,
            "letter_words": sum(len(p.split()) for p in letter),
            "quote_checked": bool(checked["passage"] and checked["passage"]["checked"])}


@app.post("/api/challenges/letter")
def challenge_letter(body: community.Challenge, request: Request):
    """A draft letter to the editor as a Word file, assembled from the person's own answers."""
    checked = _checked(body, request)
    try:
        data = community.letter_docx(checked)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="letter-draft-{checked["record"]["id"]}.docx"'})


@app.post("/api/challenges")
def send_challenge(body: community.Challenge, request: Request):
    checked = _checked(body, request)
    site = str(request.base_url).rstrip("/")
    return _email_submission(request, "CH", "Challenge", lambda ref: community.challenge_text(checked, ref, site),
                             checked["challenge"].email)


@app.post("/api/reviewers/apply")
def apply_to_review(body: community.Application, request: Request):
    _not_automated(body.website)
    ap = community.check_application(body)
    return _email_submission(request, "RV", "Reviewer application", lambda ref: community.application_text(ap, ref), ap.email)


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


FRESH = {"Cache-Control": "no-cache"}      # browsers keep a copy but check it on each visit, so a deploy shows at once


class FreshStatic(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(FRESH)
        return response


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers=FRESH)


app.mount("/static", FreshStatic(directory=STATIC), name="static")


@app.get("/api/records/{rec_id}/perspectives")
def perspectives(rec_id: str):
    with db.transaction(write=False):
        rec = _record(rec_id)
        rows = quantum.entries(rec_id)
        review = quantum.source_review(rec)
        if review:
            rec["source_review"] = review
        return {"record": rec, "entries": rows}


@app.post("/api/records/{rec_id}/perspectives")
def propose(rec_id: str, change: quantum.Proposal, request: Request):
    _require_reviewer(request)
    _record(rec_id)
    try:
        return quantum.submit(rec_id, change)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/records/{rec_id}/common-adjustment")
def common_adjustment(rec_id: str, models: List[str]):
    if not 1 <= len(models) <= 20 or len(set(models)) != len(models):
        raise HTTPException(400, "Select one to twenty distinct diagrams.")
    with db.transaction(write=False):
        rec = _record(rec_id)
        dags = {"": rec["dag"]}
        dags.update({e["id"]: e["dag"] for e in quantum.entries(rec_id)
                     if e["revision"] == rec.get("revision", 1) and e["dag"]})
    if any(key not in dags for key in models):
        raise HTTPException(409, "Reload to see the latest diagrams.")
    return {"result": quantum.common_adjustment([dags[k] for k in models])}
