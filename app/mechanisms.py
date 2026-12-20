"""Data-generating mechanisms: how each variable came to be in the data, and what that implies.

Epidemiology data mix biology with decisions about who is tested, treated, recorded and included.
A reviewer tags each merged variable with one mechanism (below). Untagged variables get a suggestion
from name rules, always labelled as such. The tags drive a few structural checks on a paper's
diagram; they are prompts to look, not verdicts.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from . import db, export

MECHANISMS = {
    "biology": "Biology",
    "behaviour": "Behaviour or environment",
    "clinical_decision": "Clinical decision (treatment, test ordering)",
    "recorded": "Recorded diagnosis or measurement",
    "access": "Healthcare access",
    "selection": "Selection into the data",
}
# First match wins (healthcare access before clinical decisions: "Healthcare access / use" is access);
# a reviewer's tag always overrides these suggestions.
RULES = [
    ("selection", r"\b(?:participat|enrol|response rate|loss to follow|attrition|survivors?\b|eligib|consent|inclusion)"),
    ("access", r"\b(?:insurance|access|visits?\b|utili[sz]ation|health ?care use|distance to|coverage|region|urban|rural|pharmacies)"),
    ("clinical_decision", r"\b(?:use\b|users?\b|prescri|treatment|therap|drugs?\b|medication|statins?|aspirin|ppis?\b|proton.pump|"
                          r"gabapentin|opioid|varenicline|bupropion|surgery|transplant|screening|testing|vaccin|anticoagul|"
                          r"sedative|antidepress|benzodiazepine|adjuvant|nsaids?|inhibitors?\b|antagonists?\b|methadone|buprenorphine)"),
    ("recorded", r"\b(?:diagnos|icd|recorded|registry|hospitali[sz]ation|admission|claims?\b|incident|history of|code[sd]?\b|"
                 r"mortality|death|fracture|arrest|dementia|stroke|ckd|zoster|score\b|self-rated|suicide|self-harm)"),
    ("behaviour", r"\b(?:smok|alcohol|diet|food|coffee|tea\b|sugar|physical activity|activity|exercise|sleep|education|"
                  r"qualification|income|occupation|marital|social|socioeconomic|deprivation|ethnic|race\b|pm10|pollution|black carbon|"
                  r"stressors?|quit attempts?)"),
    ("biology", r"\b(?:age\b|sex\b|gender|genetic|apoe|blood pressure|hypertension|bmi\b|body mass|weight|cholesterol|glucose|"
                r"egfr|kidney|renal|frailty|cognition|stage|severity|comorbid|charlson|diabetes|cancer|cardiovascular|"
                r"depress|cognitive|sepsis|infection|shock|disease|syndrome|obesity|lung|pain|glomerular|proteinuria|"
                r"magnesium|iron\b|hla\b|neuroticism)"),
]
EXPORT = Path(__file__).resolve().parents[1] / "data" / "variable_tags.json"


class Tag(BaseModel):
    variable: str = Field(min_length=1, max_length=200)
    mechanism: str
    reviewer: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=500)

    @field_validator("mechanism")
    @classmethod
    def _known(cls, v):
        if v not in MECHANISMS:
            raise ValueError("Choose one of: " + ", ".join(MECHANISMS))
        return v

    @field_validator("variable", "reviewer", "note")
    @classmethod
    def _squash(cls, v):
        return " ".join(str(v or "").split())


def _ensure() -> None:
    db.conn().execute("""CREATE TABLE IF NOT EXISTS variable_tags (
        seq INTEGER PRIMARY KEY, variable TEXT NOT NULL, payload TEXT NOT NULL)""")


def history() -> List[dict]:
    _ensure()
    return [json.loads(r[0]) for r in db.conn().execute("SELECT payload FROM variable_tags ORDER BY seq")]


def reviewed() -> Dict[str, dict]:
    """The newest reviewer tag per merged variable."""
    return {t["variable"]: t for t in history()}


def suggest(name: str) -> Optional[str]:
    low = (name or "").lower()
    return next((m for m, pat in RULES if re.search(pat, low)), None)


def tag_for(name: str, tags: Optional[Dict[str, dict]] = None) -> Optional[dict]:
    tags = reviewed() if tags is None else tags
    if name in tags:
        t = tags[name]
        return {"mechanism": t["mechanism"], "label": MECHANISMS[t["mechanism"]], "source": "reviewer",
                "by": t.get("reviewer") or "Anonymous", "note": t.get("note", "")}
    m = suggest(name)
    return {"mechanism": m, "label": MECHANISMS[m], "source": "name rules"} if m else None


def save(tag: Tag) -> dict:
    _ensure()
    row = {**tag.model_dump(), "reviewer": tag.reviewer or "Anonymous",
           "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    with db.transaction():
        db.conn().execute("INSERT INTO variable_tags (variable, payload) VALUES (?, ?)",
                          (row["variable"], json.dumps(row, ensure_ascii=False)))
    return row


def record_report(record: dict, table: dict) -> dict:
    """Each variable's mechanism in one paper, and the checks the mechanisms suggest."""
    tags = reviewed()
    nodes = record["dag"]["nodes"]
    name = {n["id"]: export.canonical_for(n.get("label") or n["id"], n.get("role", "other"), table) for n in nodes}
    rows = []
    for n in nodes:
        t = tag_for(name[n["id"]], tags)
        rows.append({"id": n["id"], "label": n.get("label") or n["id"], "variable": name[n["id"]],
                     "role": n.get("role"), "adjusted": bool(n.get("adjusted")), "tag": t})
    by = {r["id"]: (r["tag"] or {}).get("mechanism") for r in rows}
    present = set(by.values())
    parents = {}
    for e in record["dag"]["edges"]:
        parents.setdefault(e["target"], set()).add(e["source"])
    exp = next((r for r in rows if r["role"] == "exposure"), None)
    out = next((r for r in rows if r["role"] == "outcome"), None)
    checks = []
    for r in rows:
        if r["adjusted"] and by[r["id"]] == "selection":
            checks.append({"kind": "selection", "variables": [r["label"]],
                           "text": f"Adjusting for {r['label']} (selection into the data) can open a collider path between "
                                   "the exposure and the outcome. Check whether both affect it."})
    for end in (exp, out):
        if end and by[end["id"]] == "recorded" and "access" not in present:
            checks.append({"kind": "recording", "variables": [end["label"]],
                           "text": f"{end['label']} is a recorded diagnosis or measurement. Whether it gets recorded depends on "
                                   "healthcare access and testing, which this diagram does not include."})
    if exp and by[exp["id"]] == "clinical_decision":
        reasons = [rows_by["label"] for rows_by in rows if rows_by["id"] in parents.get(exp["id"], set())
                   and by[rows_by["id"]] in ("biology", "recorded")]
        checks.append({"kind": "indication", "variables": [exp["label"]] + reasons,
                       "text": f"{exp['label']} is a clinical decision, so the reasons for it can confound (confounding by indication). "
                               + (f"The diagram includes {len(reasons)} health-related causes of it: {', '.join(reasons[:6])}."
                                  if reasons else "No health-related cause of it is drawn in the diagram.")})
    counts = {}
    for r in rows:
        m = (r["tag"] or {}).get("mechanism")
        if m:
            counts[m] = counts.get(m, 0) + 1
    return {"variables": rows, "checks": checks, "counts": counts, "mechanisms": MECHANISMS,
            "reviewed": sum(1 for r in rows if r["tag"] and r["tag"]["source"] == "reviewer")}


def export_tags(path: Path = EXPORT) -> int:
    rows = history()
    Path(path).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    return len(rows)


def import_tags(path: Path = EXPORT, rows: Optional[list] = None) -> int:
    """Startup: fill an empty table from the repository. Restore: append the backup's rows if empty."""
    if history():
        return 0
    if rows is None:
        p = Path(path)
        if not p.is_file():
            return 0
        rows = json.loads(p.read_text())
    n = 0
    _ensure()
    with db.transaction():
        for r in rows:
            if isinstance(r, dict) and r.get("variable") and r.get("mechanism") in MECHANISMS:
                db.conn().execute("INSERT INTO variable_tags (variable, payload) VALUES (?, ?)",
                                  (r["variable"], json.dumps(r, ensure_ascii=False)))
                n += 1
    return n
