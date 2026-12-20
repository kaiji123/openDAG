"""Reviewer checks of single arrows against the paper's own text, and the ancestry of each assumption.

A review records what the paper says about one arrow of one record revision:
- supports: a passage states this direction;
- opposite: a passage states the other direction;
- reconstruction: the paper does not state it; the arrow is OpenDAG's reconstruction (say so explicitly);
- not_found: nothing in the paper supports either direction.

Published records are never edited. Reviews are kept beside them (SQLite table arrow_reviews,
exported to data/arrow_reviews.jsonl) and applied as an overlay when the network, the screens and
the model read the data, so an arrow with a checked passage counts as quoted evidence.

Passages follow the copyright rule (at most 20 words) and must occur in the paper: either as a
candidate from the methods scan (data/source_review.json) or in the full text fetched from Europe PMC
at review time. The full text is read in memory and never stored. The references cited in the
passage's paragraph are kept with it, which traces each assumption to the sources behind it.
"""
from __future__ import annotations

import copy
import itertools
import json
import re
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple

import networkx as nx
from pydantic import BaseModel, Field, field_validator

from . import ancestry, db, export

VERDICTS = ("supports", "opposite", "reconstruction", "not_found")
VERDICT_LABEL = {"supports": "Passage supports this direction", "opposite": "Passage supports the opposite direction",
                 "reconstruction": "Reconstruction: not stated in the paper", "not_found": "No support found in the paper"}
SCAN = Path(__file__).resolve().parents[1] / "data" / "source_review.json"
EXPORT = Path(__file__).resolve().parents[1] / "data" / "arrow_reviews.jsonl"


class Review(BaseModel):
    source: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=200)
    verdict: Literal["supports", "opposite", "reconstruction", "not_found"]
    quote: str = Field(default="", max_length=240)
    reviewer: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=500)
    revision: Optional[int] = None

    @field_validator("quote", "reviewer", "note")
    @classmethod
    def _squash(cls, v):
        return " ".join(str(v or "").split())


def _ensure() -> None:
    db.conn().execute("""CREATE TABLE IF NOT EXISTS arrow_reviews (
        seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, record_id TEXT NOT NULL, payload TEXT NOT NULL)""")


def all_reviews(record_id: Optional[str] = None) -> List[dict]:
    _ensure()
    sql = "SELECT payload FROM arrow_reviews" + (" WHERE record_id=?" if record_id else "") + " ORDER BY seq"
    return [json.loads(r[0]) for r in db.conn().execute(sql, (record_id,) if record_id else ())]


def _insert(row: dict) -> None:
    _ensure()
    with db.transaction():
        db.conn().execute("INSERT OR IGNORE INTO arrow_reviews (id, record_id, payload) VALUES (?, ?, ?)",
                          (row["id"], row["record_id"], json.dumps(row, ensure_ascii=False)))


# ---------- candidate passages and the paper's text ----------

@lru_cache(maxsize=1)
def _scan() -> dict:
    return json.loads(SCAN.read_text()) if SCAN.is_file() else {}


def candidates(record: dict, source: str = "", target: str = "") -> List[dict]:
    """Sentences from the methods scan that mention both variables of an arrow (either direction)."""
    rows = _scan().get(record["paper"].get("pmcid") or "", {}).get("arrows", [])
    pair = {source, target}
    return [{"quote": r["candidate"], "section": r.get("section", ""), "paragraph": r.get("paragraph"),
             "cited_pmids": r.get("paragraph_pmids", []), "source": r["source"], "target": r["target"]}
            for r in rows if not source or {r["source"], r["target"]} == pair]


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[‐-―]", "-", text or "").casefold().split())


@lru_cache(maxsize=8)
def paragraphs(pmcid: str) -> Tuple[dict, ...]:
    """Every body paragraph of the open-access full text, with its section and the PubMed IDs it cites.

    Held in memory only (a small cache for consecutive reviews of one paper); never written to disk.
    """
    from lxml import etree
    from . import fetch
    xml = fetch._get(f"{fetch.EPMC}/{pmcid}/fullTextXML", as_json=False)
    if not xml:
        raise LookupError(f"Europe PMC has no full text for {pmcid}.")
    root = etree.fromstring(xml.encode() if isinstance(xml, str) else xml,
                            etree.XMLParser(no_network=True, resolve_entities=False))
    refs = {ref.get("id"): [x.text for x in ref.findall('.//pub-id[@pub-id-type="pmid"]') if (x.text or "").isdigit()]
            for ref in root.findall(".//back/ref-list//ref")}
    out = []
    for number, p in enumerate(root.findall(".//body//p"), 1):
        headings = ["".join(t.itertext()) for sec in p.iterancestors("sec") for t in sec.findall("title")]
        cited = sorted({pmid for el in p.findall('.//xref[@ref-type="bibr"]')
                        for rid in (el.get("rid") or "").split() for pmid in refs.get(rid, [])})
        out.append({"text": " ".join("".join(p.itertext()).split()), "section": " / ".join(reversed(headings)),
                    "paragraph": number, "cited_pmids": cited})
    return tuple(out)


def locate(record: dict, quote: str) -> Optional[dict]:
    """Where the passage occurs in the paper, or None. Checks the methods scan first (no network)."""
    q = _norm(quote)
    for c in candidates(record):
        if q and q in _norm(c["quote"]):
            return {"section": c["section"], "paragraph": c["paragraph"], "cited_pmids": c["cited_pmids"],
                    "checked": "methods scan of the open-access XML"}
    pmcid = record["paper"].get("pmcid")
    if not pmcid:
        return None
    for p in paragraphs(pmcid):
        if q and q in _norm(p["text"]):
            return {"section": p["section"], "paragraph": p["paragraph"], "cited_pmids": p["cited_pmids"],
                    "checked": "Europe PMC full text"}
    return None


# ---------- submitting ----------

def submit(record: dict, review: Review) -> dict:
    revision = record.get("revision", 1)
    if review.revision is not None and review.revision != revision:
        raise ValueError("The diagram has changed since you opened it. Reload before reviewing.")
    if not any(e["source"] == review.source and e["target"] == review.target for e in record["dag"]["edges"]):
        raise LookupError("This diagram has no such arrow.")
    found = None
    if review.verdict in ("supports", "opposite"):
        words = len(review.quote.split())
        if not 3 <= words <= 20:
            raise ValueError("Quote 3 to 20 words from the paper (OpenDAG never stores longer passages).")
        try:
            found = locate(record, review.quote)
        except Exception as e:   # Europe PMC unreachable: refuse rather than store an unchecked quote
            raise ConnectionError(f"Couldn't check the passage against the paper right now ({e}). Try again later.")
        if not found:
            raise ValueError("That passage was not found in the paper's text. Copy it exactly, at most 20 words.")
    elif review.quote:
        raise ValueError("Leave the passage empty when the paper does not state the arrow.")
    row = {"id": uuid.uuid4().hex[:12], "record_id": record["id"], "revision": revision,
           "source": review.source, "target": review.target, "verdict": review.verdict,
           "quote": review.quote, **(found or {"section": "", "paragraph": None, "cited_pmids": [], "checked": ""}),
           "reviewer": review.reviewer or "Anonymous", "note": review.note,
           "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _insert(row)
    return row


def latest(record: dict, reviews: Optional[List[dict]] = None) -> Dict[Tuple[str, str], dict]:
    """The newest review of each arrow, for the record's current revision only."""
    out = {}
    rev = record.get("revision", 1)
    for r in (reviews if reviews is not None else all_reviews(record["id"])):
        if r["record_id"] == record["id"] and r.get("revision", 1) == rev:
            out[(r["source"], r["target"])] = r
    return out


# ---------- the overlay ----------

def overlay(records: List[dict]) -> List[dict]:
    """Copies of the records with reviewed arrows applied. The stored records are untouched.

    supports: the arrow becomes quoted evidence (origin "extracted" with the passage).
    opposite: the arrow is reversed with the passage, unless that would create a cycle.
    reconstruction: marked as OpenDAG's reconstruction. not_found: origin left unknown, marked unsupported.
    """
    reviews = all_reviews()
    if not reviews:
        return records
    by_record: Dict[str, List[dict]] = {}
    for r in reviews:
        by_record.setdefault(r["record_id"], []).append(r)
    out = []
    for rec in records:
        mine = latest(rec, by_record.get(rec["id"], []))
        if not mine:
            out.append(rec)
            continue
        rec = copy.deepcopy(rec)
        edges = rec["dag"]["edges"]
        for e in list(edges):
            r = mine.get((e["source"], e["target"]))
            if not r:
                continue
            mark = {"verdict": r["verdict"], "by": r["reviewer"], "id": r["id"], "cited_pmids": r.get("cited_pmids", [])}
            if r["verdict"] == "supports":
                e.update(origin="extracted", quote=r["quote"], ai_suggested=False, review=mark)
            elif r["verdict"] == "reconstruction":
                e.update(origin="reconstructed", quote="", review=mark)
            elif r["verdict"] == "not_found":
                e.update(origin="unknown", quote="", review=mark)
            elif r["verdict"] == "opposite":
                g = nx.DiGraph([(x["source"], x["target"]) for x in edges if x is not e])
                g.add_edge(e["target"], e["source"])
                if nx.is_directed_acyclic_graph(g) and not any(
                        x["source"] == e["target"] and x["target"] == e["source"] for x in edges):
                    e.update(source=e["target"], target=e["source"], origin="extracted", quote=r["quote"],
                             ai_suggested=False, review={**mark, "reversed": True})
                else:
                    e.update(origin="unknown", quote="", review={**mark, "reversed": False})
        out.append(rec)
    return out


# ---------- ancestry of each assumption ----------

def assumption_ancestry(records: List[dict], table: dict) -> dict:
    """For each merged arrow with a checked passage: which papers state it, what they cite, and how
    the supporting papers are related (a shared cited source, the same data, shared references)."""
    reviews = all_reviews()
    by_id = {r["id"]: r for r in records}
    arrows: Dict[Tuple[str, str], List[dict]] = {}
    checkable = lambda rec: [e for e in rec["dag"]["edges"] if not e.get("ai_suggested")]   # AI suggestions are not the paper's
    reviewed_edges, total_edges = 0, sum(len(checkable(r)) for r in records)
    for rec in records:
        nodes = {n["id"]: n for n in rec["dag"]["nodes"]}
        name = lambda i: export.canonical_for(nodes[i].get("label") or i, nodes[i].get("role", "other"), table)
        mine = latest(rec, [r for r in reviews if r["record_id"] == rec["id"]])
        reviewed_edges += sum(1 for e in checkable(rec) if (e["source"], e["target"]) in mine)
        for (s, t), r in mine.items():
            if r["verdict"] not in ("supports", "opposite") or s not in nodes or t not in nodes:
                continue
            a, b = (name(s), name(t)) if r["verdict"] == "supports" else (name(t), name(s))
            arrows.setdefault((a, b), []).append({
                "paper": {"id": rec["id"], "title": rec["paper"].get("title"), "year": rec["paper"].get("year")},
                "quote": r["quote"], "section": r.get("section"), "cited_pmids": r.get("cited_pmids", []),
                "reviewer": r["reviewer"], "cohorts": ancestry.cohorts(rec)})
    out = []
    for (a, b), support in sorted(arrows.items()):
        links = []
        for x, y in itertools.combinations(support, 2):
            ra, rb = by_id[x["paper"]["id"]], by_id[y["paper"]["id"]]
            common = sorted(set(x["cited_pmids"]) & set(y["cited_pmids"]))
            same_data = ancestry.shared_data(ra, rb)
            refs = ancestry.compare(ra, rb)
            kinds = []
            if common:
                kinds.append("repeated assumption: both passages cite " + ", ".join(f"PMID {p}" for p in common))
            if same_data:
                kinds.append("reused data: " + ", ".join(same_data))
            if refs["a_cites_b"] or refs["b_cites_a"]:
                kinds.append("one paper cites the other")
            if refs["shared"]:
                kinds.append(f"shared methods literature: {len(refs['shared'])} shared references")
            links.append({"a": x["paper"]["id"], "b": y["paper"]["id"], "relations": kinds,
                          "independent": not (common or same_data or refs["a_cites_b"] or refs["b_cites_a"])})
        independent = len(support) - sum(1 for l in links if not l["independent"]) if links else len(support)
        out.append({"arrow": [a, b], "support": support, "links": links, "n_papers": len(support),
                    "independent_lines": max(1, independent) if support else 0})
    out.sort(key=lambda r: (-r["n_papers"], r["arrow"]))
    return {"arrows": out, "reviewed_edges": reviewed_edges, "total_edges": total_edges,
            "reviews": len(reviews), "verdict_labels": VERDICT_LABEL}


# ---------- export, import, backup ----------

def export_reviews(path: Path = EXPORT) -> int:
    rows = all_reviews()
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    return len(rows)


def import_reviews(path: Path = EXPORT, rows: Optional[list] = None) -> int:
    """Startup: fill an empty table from the repository. Restore: add rows whose id is new."""
    if rows is None:
        p = Path(path)
        if not p.is_file() or all_reviews():
            return 0
        rows = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    n = 0
    for r in rows:
        if isinstance(r, dict) and r.get("id") and r.get("record_id") and r.get("verdict") in VERDICTS:
            _insert(r)
            n += 1
    return n


# ---------- review queue ----------

TIER_LABEL = {1: "Arrows touching a Quantum Node", 2: "Other arrows in papers that use a Quantum Node",
              3: "Everything else"}


def queue(records: List[dict], table: dict) -> dict:
    """Arrows still to check, most useful first.

    Tier 1: arrows touching a Quantum Node (a variable papers treat differently), where a checked passage can
    turn a difference into evidence. Tier 2: the rest of the papers that use one. Tier 3: everything else.
    Within a paper, arrows with candidate passages from the methods scan come first.
    """
    from . import disagreement
    views = {r["id"]: disagreement.paper_view(r, table) for r in records}
    quantum = set(disagreement.quantum_nodes(list(views.values())))
    reviews = all_reviews()
    papers = []
    for rec in records:
        nodes = {n["id"]: n for n in rec["dag"]["nodes"]}
        name = lambda i: export.canonical_for(nodes[i].get("label") or i, nodes[i].get("role", "other"), table)
        done = latest(rec, [r for r in reviews if r["record_id"] == rec["id"]])
        scan = candidates(rec)
        uses = sorted(quantum & set(views[rec["id"]]["vars"]))
        rows = []
        for e in rec["dag"]["edges"]:
            s, t = e["source"], e["target"]
            if s not in nodes or t not in nodes or e.get("ai_suggested"):
                continue
            touches = sorted({name(s), name(t)} & quantum)
            tier = 1 if touches else 2 if uses else 3
            n_cand = sum(1 for c in scan if {c["source"], c["target"]} == {s, t})
            r = done.get((s, t))
            rows.append({"source": s, "target": t, "source_label": nodes[s].get("label") or s,
                         "target_label": nodes[t].get("label") or t, "tier": tier, "quantum": touches,
                         "candidates": n_cand, "origin": e.get("origin") or "unknown",
                         "review": {"verdict": r["verdict"], "by": r["reviewer"]} if r else None})
        rows.sort(key=lambda x: (x["review"] is not None, x["tier"], -x["candidates"], x["source_label"].lower()))
        open_rows = [x for x in rows if not x["review"]]
        papers.append({"id": rec["id"], "title": rec["paper"].get("title") or rec["id"], "year": rec["paper"].get("year"),
                       "tier": min((x["tier"] for x in open_rows), default=min((x["tier"] for x in rows), default=3)),
                       "quantum": uses, "total": len(rows), "reviewed": len(rows) - len(open_rows), "arrows": rows})
    papers.sort(key=lambda p: (p["reviewed"] == p["total"], p["tier"], -len(p["quantum"]), p["title"].lower()))
    total = sum(p["total"] for p in papers)
    reviewed = sum(p["reviewed"] for p in papers)
    tiers = {k: {"label": v, "open": sum(1 for p in papers for a in p["arrows"] if a["tier"] == k and not a["review"]),
                 "total": sum(1 for p in papers for a in p["arrows"] if a["tier"] == k)} for k, v in TIER_LABEL.items()}
    return {"total": total, "reviewed": reviewed, "tiers": tiers, "quantum": sorted(quantum), "papers": papers,
            "verdict_labels": VERDICT_LABEL}


# ---------- comments and agreement between reviewers ----------

def arrow_comments(record_id: str, source: str, target: str) -> List[dict]:
    """Comments left on this arrow in Alternative DAGs (app/quantum.py), oldest first."""
    from . import quantum
    out = []
    for e in quantum.entries(record_id):
        ch = e.get("change") or {}
        if ch.get("action") == "comment" and {ch.get("node"), ch.get("target")} == {source, target}:
            out.append({"id": e["id"], "text": ch.get("reason", ""), "author": ch.get("author") or "Anonymous",
                        "reference": ch.get("reference", ""), "revision": e.get("revision"),
                        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e.get("created") or 0))})
    return out


def cohen_kappa(pairs: List[Tuple[str, str]]) -> Optional[float]:
    """Agreement beyond chance between two raters over the four verdicts. None when undefined."""
    n = len(pairs)
    if not n:
        return None
    observed = sum(a == b for a, b in pairs) / n
    expected = sum((sum(a == v for a, _ in pairs) / n) * (sum(b == v for _, b in pairs) / n) for v in VERDICTS)
    return None if expected == 1 else round((observed - expected) / (1 - expected), 3)


def agreement(records: List[dict]) -> dict:
    """Arrows checked by two different named reviewers: how often they agree, and Cohen's kappa.

    Each reviewer's newest verdict per arrow counts; the first two reviewers of an arrow form the pair.
    Anonymous reviews are left out, since two of them cannot be told apart.
    """
    current = {r["id"]: r.get("revision", 1) for r in records}
    titles = {r["id"]: r["paper"].get("title") or r["id"] for r in records}
    by_arrow: Dict[Tuple[str, str, str], Dict[str, dict]] = {}
    for r in all_reviews():
        who = (r.get("reviewer") or "").strip()
        if r["record_id"] not in current or r.get("revision", 1) != current[r["record_id"]] or who.lower() in ("", "anonymous"):
            continue
        by_arrow.setdefault((r["record_id"], r["source"], r["target"]), {})[who.casefold()] = r
    pairs, papers, differ = [], {}, []
    for (rid, s, t), people in by_arrow.items():
        if len(people) < 2:
            continue
        first, second = sorted(people.values(), key=lambda r: r["created"])[:2]
        pair = (first["verdict"], second["verdict"])
        pairs.append(pair)
        papers.setdefault(rid, []).append(pair)
        if pair[0] != pair[1]:
            differ.append({"record": {"id": rid, "title": titles[rid]}, "source": s, "target": t,
                           "a": {"reviewer": first["reviewer"], "verdict": first["verdict"]},
                           "b": {"reviewer": second["reviewer"], "verdict": second["verdict"]}})
    return {"arrows": len(pairs), "agree": sum(a == b for a, b in pairs),
            "kappa": cohen_kappa(pairs),
            "papers": [{"id": k, "title": titles[k], "arrows": len(v), "agree": sum(a == b for a, b in v),
                        "kappa": cohen_kappa(v)} for k, v in sorted(papers.items(), key=lambda kv: titles[kv[0]])],
            "disagreements": differ, "verdict_labels": VERDICT_LABEL}
