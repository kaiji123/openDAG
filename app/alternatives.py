"""Researcher-proposed alternative causal states: a fork of one paper's DAG with named changes.

A proposal never edits the paper's record. It stores the base record id and a list of changes (a
covariate's role, its adjustment, arrows added, removed or reversed). The alternative diagram is
rebuilt from the current record whenever it is read, and it is checked for cycles when proposed.

The paper's exposure and outcome are fixed by its research question, so a proposal cannot change
them or give another variable either role: that would be a different study, not a different reading.

Status: "proposed" (shown, labelled unreviewed), "accepted" (a reviewer with the admin token agrees it
is a reasonable reading, not that it is right) or "rejected" (hidden from public lists and exports).
"""
from __future__ import annotations

import copy
import json
import re
import time
import uuid
from pathlib import Path
from typing import List, Optional

import networkx as nx
from pydantic import BaseModel, Field, field_validator

from . import db, export
from .schemas import Role

SUBJECT = ("exposure", "outcome")
PERSPECTIVES = ("epidemiologist", "clinician", "statistician", "patient or public", "other researcher")
STATUSES = ("proposed", "accepted", "rejected")
ORCID = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")


class EdgeRef(BaseModel):
    source: str
    target: str


class RoleChange(BaseModel):
    node: str
    role: Role


class AdjustChange(BaseModel):
    node: str
    adjusted: bool


class Changes(BaseModel):
    roles: List[RoleChange] = Field(default_factory=list, max_length=20)
    adjusted: List[AdjustChange] = Field(default_factory=list, max_length=20)
    add: List[EdgeRef] = Field(default_factory=list, max_length=20)
    remove: List[EdgeRef] = Field(default_factory=list, max_length=40)
    reverse: List[EdgeRef] = Field(default_factory=list, max_length=20)


class Author(BaseModel):
    name: str
    affiliation: str = ""
    perspective: str = "other researcher"
    orcid: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        v = " ".join(str(v or "").split())
        if not 2 <= len(v) <= 80:
            raise ValueError("Give your name (2 to 80 characters).")
        return v

    @field_validator("affiliation")
    @classmethod
    def _affiliation(cls, v):
        return " ".join(str(v or "").split())[:120]

    @field_validator("perspective")
    @classmethod
    def _perspective(cls, v):
        v = str(v or "").strip().lower()
        return v if v in PERSPECTIVES else "other researcher"

    @field_validator("orcid")
    @classmethod
    def _orcid(cls, v):
        v = str(v or "").strip().removeprefix("https://orcid.org/").upper()
        if v and not ORCID.match(v):
            raise ValueError("ORCID iDs look like 0000-0002-1825-0097.")
        return v


class Proposal(BaseModel):
    record_id: str
    changes: Changes
    rationale: str
    citation: str = ""
    author: Author

    @field_validator("rationale")
    @classmethod
    def _rationale(cls, v):
        v = " ".join(str(v or "").split())
        if not 20 <= len(v) <= 1500:
            raise ValueError("Explain the alternative in 20 to 1,500 characters.")
        return v

    @field_validator("citation")
    @classmethod
    def _citation(cls, v):
        v = str(v or "").strip()
        if not v:
            return ""
        if len(v) > 300 or not re.match(r"^(10\.\d{4,9}/\S+|https?://\S+|doi:10\.\S+|PMC\d+|PMID:?\s*\d+)$", v, re.I):
            raise ValueError("Cite a DOI (10.xxxx/...), a PMCID, a PMID or a web address.")
        return v


def apply(record: dict, changes: dict) -> dict:
    """The alternative DAG: the record's current diagram with the proposal's changes.

    Raises ValueError for a change that does not fit the diagram (unknown variable, an exposure or
    outcome change, an arrow that is not there) or a result with a cycle.
    """
    ch = Changes.model_validate(changes)
    nodes = copy.deepcopy(record["dag"]["nodes"])
    by_id = {n["id"]: n for n in nodes}
    label = lambda i: by_id[i].get("label") or i

    def node(nid: str) -> dict:
        if nid not in by_id:
            raise ValueError(f"The paper's diagram has no variable '{nid}'.")
        return by_id[nid]

    changed = 0
    for rc in ch.roles:
        n = node(rc.node)
        if n.get("role") in SUBJECT or rc.role in SUBJECT:
            raise ValueError(f"{label(rc.node)}: the exposure and outcome are fixed by the paper's research question.")
        if n.get("role") == rc.role:
            raise ValueError(f"{label(rc.node)} is already a {rc.role.replace('_', ' ')} in this paper.")
        n["proposed_from"] = n.get("role")
        n["role"] = rc.role
        n["proposed"] = True
        changed += 1
    for ac in ch.adjusted:
        n = node(ac.node)
        if n.get("role") in SUBJECT:
            raise ValueError(f"{label(ac.node)}: the exposure and outcome cannot be adjusted for.")
        if bool(n.get("adjusted")) == ac.adjusted:
            raise ValueError(f"{label(ac.node)} is already {'adjusted' if ac.adjusted else 'not adjusted'} for.")
        n["adjusted"] = ac.adjusted
        n["proposed"] = True
        changed += 1

    edges = [dict(e) for e in record["dag"]["edges"]]
    keys = {(e["source"], e["target"]) for e in edges}
    for ref in ch.remove + ch.reverse:
        if (ref.source, ref.target) not in keys:
            raise ValueError(f"The paper has no arrow {ref.source} → {ref.target}.")
    drop = {(r.source, r.target) for r in ch.remove}
    flip = {(r.source, r.target) for r in ch.reverse}
    if drop & flip:
        raise ValueError("An arrow cannot be removed and reversed at once.")
    out = []
    for e in edges:
        k = (e["source"], e["target"])
        if k in drop:
            changed += 1
            continue
        if k in flip:
            if (e["target"], e["source"]) in keys:
                raise ValueError(f"The paper already has {e['target']} → {e['source']}.")
            e = {"source": e["target"], "target": e["source"], "origin": "proposal", "ai_suggested": False,
                 "quote": "", "reversed": True}
            changed += 1
        out.append(e)
    have = {(e["source"], e["target"]) for e in out}
    for ref in ch.add:
        node(ref.source), node(ref.target)
        if ref.source == ref.target:
            raise ValueError("An arrow needs two different variables.")
        if (ref.source, ref.target) in have:
            raise ValueError(f"The paper already has {label(ref.source)} → {label(ref.target)}.")
        out.append({"source": ref.source, "target": ref.target, "origin": "proposal", "ai_suggested": False,
                    "quote": "", "added": True})
        have.add((ref.source, ref.target))
        changed += 1
    if not changed:
        raise ValueError("Propose at least one change to the diagram.")
    g = nx.DiGraph(list(have))
    if not nx.is_directed_acyclic_graph(g):
        cycle = [label(s) for s, _t in nx.find_cycle(g)]
        raise ValueError("The alternative has a cycle: " + " → ".join(cycle + cycle[:1]))
    return {"nodes": nodes, "edges": out}


def touched_variables(record: dict, changes: dict, table: Optional[dict] = None) -> List[str]:
    """Merged (canonical) names of every variable a proposal changes."""
    table = export._mapping() if table is None else table
    by_id = {n["id"]: n for n in record["dag"]["nodes"]}
    ids = set()
    for rc in changes.get("roles", []) + changes.get("adjusted", []):
        ids.add(rc["node"])
    for key in ("add", "remove", "reverse"):
        for ref in changes.get(key, []):
            ids.update((ref["source"], ref["target"]))
    names = {export.canonical_for(by_id[i].get("label") or i, by_id[i].get("role", "other"), table)
             for i in ids if i in by_id}
    return sorted(names)


def describe(record: dict, changes: dict) -> List[str]:
    """The changes in words, with the paper's own variable names."""
    by_id = {n["id"]: n for n in record["dag"]["nodes"]}
    name = lambda i: (by_id.get(i) or {}).get("label") or i
    out = [f"{name(c['node'])}: {(by_id.get(c['node']) or {}).get('role', 'unknown').replace('_', ' ')} → "
           f"{c['role'].replace('_', ' ')}" for c in changes.get("roles", [])]
    out += [f"{name(c['node'])}: {'now adjusted for' if c['adjusted'] else 'no longer adjusted for'}"
            for c in changes.get("adjusted", [])]
    out += [f"Reverse {name(r['source'])} → {name(r['target'])}" for r in changes.get("reverse", [])]
    out += [f"Remove {name(r['source'])} → {name(r['target'])}" for r in changes.get("remove", [])]
    out += [f"Add {name(r['source'])} → {name(r['target'])}" for r in changes.get("add", [])]
    return out


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _save(alt: dict) -> None:
    with db._lock:
        db.conn().execute(
            """INSERT INTO alternatives (id, record_id, status, data, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET status=excluded.status, data=excluded.data,
               updated_at=excluded.updated_at""",
            (alt["id"], alt["record_id"], alt["status"], json.dumps(alt), time.time(), time.time()))
        db.conn().commit()


def create(payload: dict) -> dict:
    p = Proposal.model_validate(payload)
    record = db.get_record(p.record_id)
    if not record or record.get("status") != "approved":
        raise LookupError("Alternatives can only be proposed for approved papers.")
    changes = p.changes.model_dump()
    apply(record, changes)   # raises ValueError if it does not fit or has a cycle
    same = json.dumps(changes, sort_keys=True)
    for other in list_all(record_id=p.record_id):
        if json.dumps(other["changes"], sort_keys=True) == same:
            raise FileExistsError(f"The same alternative was already proposed by {other['author']['name']}.")
    alt = {
        "id": uuid.uuid4().hex[:10], "record_id": p.record_id, "status": "proposed",
        "created_at": _now(), "author": p.author.model_dump(), "rationale": p.rationale,
        "citation": p.citation, "changes": changes, "summary": describe(record, changes),
        "variables": touched_variables(record, changes),
        "base": {"title": record["paper"].get("title"), "year": record["paper"].get("year")},
        "moderation": None,
    }
    _save(alt)
    return alt


def get(alt_id: str) -> Optional[dict]:
    row = db.conn().execute("SELECT data FROM alternatives WHERE id=?", (alt_id,)).fetchone()
    return json.loads(row["data"]) if row else None


def list_all(record_id: Optional[str] = None, variable: Optional[str] = None,
             include_rejected: bool = False) -> List[dict]:
    q, args = "SELECT data FROM alternatives", []
    if record_id:
        q += " WHERE record_id=?"
        args.append(record_id)
    rows = [json.loads(r["data"]) for r in db.conn().execute(q + " ORDER BY created_at", args).fetchall()]
    if not include_rejected:
        rows = [a for a in rows if a["status"] != "rejected"]
    if variable:
        rows = [a for a in rows if variable in a.get("variables", [])]
    return rows


def moderate(alt_id: str, status: str, note: str = "") -> dict:
    if status not in STATUSES:
        raise ValueError(f"Status must be one of: {', '.join(STATUSES)}.")
    alt = get(alt_id)
    if not alt:
        raise LookupError("No such alternative.")
    alt["status"] = status
    alt["moderation"] = {"at": _now(), "note": " ".join(str(note or "").split())[:500]}
    _save(alt)
    return alt


def export_alternatives(path: str = "data/alternatives.jsonl") -> int:
    """Proposed and accepted alternatives, for the open dataset. Rejected ones stay in backups only."""
    rows = list_all()
    Path(path).write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in rows))
    return len(rows)


def import_alternatives(path: str = "data/alternatives.jsonl", rows: Optional[list] = None) -> int:
    """Load alternatives into an empty table (startup), or merge a backup's rows (restore)."""
    if rows is None:
        p = Path(path)
        if not p.exists() or db.conn().execute("SELECT COUNT(*) FROM alternatives").fetchone()[0]:
            return 0
        rows = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    n = 0
    for alt in rows:
        if isinstance(alt, dict) and alt.get("id") and alt.get("record_id") and alt.get("status") in STATUSES:
            _save(alt)
            n += 1
    return n
