"""The target trial each observational paper emulates, and the design risks it exposes.

Writing down the randomised trial a study would ideally be (Hernán & Robins) makes timing explicit:
who is eligible, which treatment strategies are compared, when follow-up starts (time zero), and
which contrast is estimated. Misalignment of eligibility, treatment assignment and time zero is what
produces immortal time and prevalent-user bias.

A first specification is drafted from the record (population, exposure and outcome definitions,
follow-up, design), with no model call. Reviewers correct and save it; each field says whether it was
drafted, reviewed or is unknown. The checks read the drafted or reviewed text and are prompts to look.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from . import db

FIELDS = {
    "eligibility": "Eligibility criteria",
    "strategies": "Treatment strategies compared",
    "assignment": "Treatment assignment",
    "time_zero": "Time zero (start of follow-up)",
    "follow_up": "Follow-up",
    "outcome": "Outcome",
    "contrast": "Causal contrast",
    "analysis": "Analysis",
}
EXPORT = Path(__file__).resolve().parents[1] / "data" / "target_trials.json"

TREATMENT = re.compile(r"\b(?:use\b|users?\b|prescri|treat|therap|drugs?\b|medication|exposure to|initiat|dose|dosing|"
                       r"inhibitor|statin|aspirin|gabapentin|opioid|varenicline|bupropion|vaccin|surgery)", re.I)
NEW_USER = re.compile(r"\b(?:new.?users?|initiat|incident (?:use|users?)|first (?:prescription|dispensing|use)|washout|"
                      r"no (?:prior|previous) use|naive)", re.I)
POST_BASELINE = re.compile(r"\b(?:ever\b|during follow.?up|cumulative|duration|at least \d|≥\s*\d+\s*(?:days?|months?|prescriptions?)|"
                           r"defined daily dose|ddds?\b|within \d+|after (?:diagnosis|discharge|transplant)|during the study|"
                           r"over the follow.?up|number of prescriptions|time.?varying)", re.I)
TIME_ZERO = re.compile(r"\b(?:baseline|index date|time zero|cohort entry|date of (?:diagnosis|discharge|enrol|entry|transplant)|"
                       r"start of follow.?up|enrol(?:l)?ment)\b", re.I)


class Spec(BaseModel):
    eligibility: str = Field(default="", max_length=600)
    strategies: str = Field(default="", max_length=600)
    assignment: str = Field(default="", max_length=600)
    time_zero: str = Field(default="", max_length=600)
    follow_up: str = Field(default="", max_length=600)
    outcome: str = Field(default="", max_length=600)
    contrast: str = Field(default="", max_length=600)
    analysis: str = Field(default="", max_length=600)
    reviewer: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=500)

    @field_validator("*")
    @classmethod
    def _squash(cls, v):
        return " ".join(str(v or "").split())


def _ensure() -> None:
    db.conn().execute("""CREATE TABLE IF NOT EXISTS target_trials (
        seq INTEGER PRIMARY KEY, record_id TEXT NOT NULL, payload TEXT NOT NULL)""")


def history(record_id: Optional[str] = None) -> List[dict]:
    _ensure()
    sql = "SELECT payload FROM target_trials" + (" WHERE record_id=?" if record_id else "") + " ORDER BY seq"
    return [json.loads(r[0]) for r in db.conn().execute(sql, (record_id,) if record_id else ())]


def draft(record: dict) -> Dict[str, Optional[str]]:
    """A first specification from what the record already says. None means the record does not say."""
    s = record.get("study") or {}
    exp, out = s.get("exposure") or {}, s.get("outcome") or {}
    design = s.get("study_design") or "other"
    adjusted = [n.get("label") for n in record["dag"]["nodes"] if n.get("adjusted")]
    exp_text = " ".join(x for x in (exp.get("name"), exp.get("definition")) if x)
    effect = s.get("reported_effect") or {}
    zero = None
    for text in (exp.get("definition"), s.get("population"), s.get("follow_up")):
        m = TIME_ZERO.search(text or "")
        if m:
            zero = f"{m.group(0)[:1].upper()}{m.group(0)[1:]} (from: “{(text or '')[:140]}”)"
            break
    return {
        "eligibility": s.get("population") or None,
        "strategies": (f"{exp_text}, compared with not having it (comparator not recorded)" if exp_text else None),
        "assignment": ("Randomised" if design == "RCT" else
                       f"Not randomised: emulated by adjusting for {len(adjusted)} baseline "
                       f"{'variable' if len(adjusted) == 1 else 'variables'}" if adjusted else "Not randomised; no adjustment recorded"),
        "time_zero": zero,
        "follow_up": s.get("follow_up") or None,
        "outcome": " ".join(x for x in (out.get("name"), f"({out['definition']})" if out.get("definition") else "") if x) or None,
        "contrast": None,
        "analysis": (" ".join(str(x) for x in (effect.get("measure"), "adjusted" if effect.get("adjusted") else "unadjusted",
                                                f"in a {design} design") if x) if effect.get("measure") else None),
    }


def spec(record: dict) -> dict:
    """The newest reviewed specification over the draft, field by field, with each field's source."""
    drafted = draft(record)
    saved = history(record["id"])
    latest = saved[-1] if saved else None
    fields = {}
    for key, label in FIELDS.items():
        if latest and latest.get(key):
            fields[key] = {"label": label, "value": latest[key], "source": "reviewer"}
        elif drafted.get(key):
            fields[key] = {"label": label, "value": drafted[key], "source": "drafted from the record"}
        else:
            fields[key] = {"label": label, "value": None, "source": "unknown"}
    return {"fields": fields, "reviewed_by": latest.get("reviewer") if latest else None,
            "reviewed_at": latest.get("created") if latest else None, "history": len(saved)}


def checks(record: dict, fields: dict) -> List[dict]:
    """Design risks visible from the specification. Prompts to look, not verdicts."""
    s = record.get("study") or {}
    exp = s.get("exposure") or {}
    exp_text = " ".join(x for x in (exp.get("name"), exp.get("definition"), fields["strategies"]["value"] or "") if x)
    elig = " ".join(x for x in (s.get("population"), fields["eligibility"]["value"] or "") if x)
    design = s.get("study_design") or "other"
    out = []
    treatment = bool(TREATMENT.search(exp_text))
    if treatment and not NEW_USER.search(exp_text + " " + elig):
        out.append({"kind": "prevalent_users", "title": "Prevalent users",
                    "text": "The exposure is a treatment, and nothing says follow-up starts when it is begun. If current users "
                            "were included, people who tolerated it and survived early use are over-represented. "
                            "A new-user (initiator) design avoids this."})
    if POST_BASELINE.search(exp_text) and design != "RCT":
        out.append({"kind": "immortal_time", "title": "Immortal time",
                    "text": "The exposure is defined with information gathered after follow-up starts (duration, cumulative "
                            "dose, ever use or a minimum number of prescriptions). People must survive long enough to qualify, "
                            "so unless time zero, eligibility and assignment are aligned, the exposed group gains event-free time."})
    if not fields["time_zero"]["value"]:
        out.append({"kind": "time_zero", "title": "Time zero not stated",
                    "text": "The record does not say when follow-up starts relative to eligibility and treatment assignment. "
                            "In a trial these coincide; state it before interpreting the estimate."})
    if design == "case-control":
        out.append({"kind": "case_control", "title": "Exposure window",
                    "text": "In a (nested) case-control design the target trial is emulated through the controls' sampling. "
                            "Check that exposure is measured in the same window before the index date for cases and controls, "
                            "and excludes use caused by early symptoms of the outcome."})
    if design == "cross-sectional":
        out.append({"kind": "temporality", "title": "No temporal order",
                    "text": "Exposure and outcome are measured together, so the design cannot show that the exposure came first."})
    return out   # an unstated contrast shows as an unknown field, not as a risk: records never capture it


def report(record: dict) -> dict:
    sp = spec(record)
    return {**sp, "checks": checks(record, sp["fields"]), "field_labels": FIELDS}


def save(record: dict, body: Spec) -> dict:
    data = body.model_dump()
    if not any(data[k] for k in FIELDS):
        raise ValueError("Fill in at least one field of the specification.")
    row = {**data, "record_id": record["id"], "revision": record.get("revision", 1),
           "reviewer": data["reviewer"] or "Anonymous", "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _ensure()
    with db.transaction():
        db.conn().execute("INSERT INTO target_trials (record_id, payload) VALUES (?, ?)",
                          (record["id"], json.dumps(row, ensure_ascii=False)))
    return row


def overview(records: List[dict]) -> dict:
    """Every paper's checks, for a dataset-wide view."""
    rows = []
    counts: Dict[str, int] = {}
    for r in records:
        rep = report(r)
        for c in rep["checks"]:
            counts[c["title"]] = counts.get(c["title"], 0) + 1
        rows.append({"id": r["id"], "title": r["paper"].get("title") or r["id"], "year": r["paper"].get("year"),
                     "design": (r.get("study") or {}).get("study_design"), "reviewed_by": rep["reviewed_by"],
                     "checks": [c["title"] for c in rep["checks"]]})
    return {"papers": rows, "counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
            "reviewed": sum(1 for r in rows if r["reviewed_by"])}


def export_specs(path: Path = EXPORT) -> int:
    rows = history()
    Path(path).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    return len(rows)


def import_specs(path: Path = EXPORT, rows: Optional[list] = None) -> int:
    if history():
        return 0
    if rows is None:
        p = Path(path)
        if not p.is_file():
            return 0
        rows = json.loads(p.read_text())
    _ensure()
    n = 0
    with db.transaction():
        for r in rows:
            if isinstance(r, dict) and r.get("record_id"):
                db.conn().execute("INSERT INTO target_trials (record_id, payload) VALUES (?, ?)",
                                  (r["record_id"], json.dumps(r, ensure_ascii=False)))
                n += 1
    return n
