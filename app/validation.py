"""Validate the disagreement screens against hand-labelled study pairs (data/validation/screen_pairs.json).

Two screens are scored:
- "potential disagreement" (app/comparison.py): the Network filter. Requires identical study context,
  quoted roles or arrows on both sides and the same variable name.
- "context-aware" (app/disagreement.py): the Quantum Nodes screen; a pair counts as flagged when its
  verdict is "candidate disagreement".

For each, a confusion matrix against the labels, the false positives and missed pairs by case, and
whether the shared cohort was reported. No model calls; the scores only move when code or labels do.
"""
from __future__ import annotations

import contextlib
import copy
import json
from pathlib import Path
from typing import Dict, List

from . import ancestry, disagreement, export
from .graph import slug

CASES = Path(__file__).resolve().parents[1] / "data" / "validation" / "screen_pairs.json"
DATASET = Path(__file__).resolve().parents[1] / "data" / "opendag.jsonl"
SCREENS = ("potential", "context_aware")
SCREEN_LABEL = {"potential": "Potential disagreement (Network filter)",
                "context_aware": "Context-aware screen (Quantum Nodes)"}


def build(case_id: str, side: str, spec: dict, defaults: dict) -> dict:
    s = {**defaults, **spec}
    nodes = [{"id": "exposure", "label": s["exposure"], "role": "exposure"},
             {"id": "outcome", "label": s["outcome"], "role": "outcome"}]
    for c in s.get("covariates", []):
        nodes.append({"id": slug(c["label"]), "label": c["label"], "role": c.get("role", "unknown"),
                      "snippet": c.get("snippet", ""), "adjusted": bool(c.get("adjusted")),
                      "ai_suggested": bool(c.get("ai"))})
    ids = {n["label"]: n["id"] for n in nodes}
    edges = [{"source": "exposure", "target": "outcome", "origin": "reconstructed", "quote": ""}]
    for a in s.get("arrows", []):
        origin = a.get("origin", "extracted")
        edges.append({"source": ids[a["from"]], "target": ids[a["to"]], "origin": origin,
                      "quote": a.get("quote", "") if origin == "extracted" else "",
                      "ai_suggested": origin == "ai_suggested"})
    return {
        "id": f"{case_id}-{side}", "status": s.get("status", "approved"), "schema_version": "1.1",
        "paper": {"title": f"{case_id} ({side})", "year": "2024", "doi": s.get("doi", f"10.0000/{case_id}-{side}")},
        "study": {"study_design": s["design"], "population": s["population"], "follow_up": s["follow_up"],
                  "exposure": {"name": s["exposure"], "definition": s["exposure_definition"]},
                  "outcome": {"name": s["outcome"], "definition": s["outcome_definition"]}},
        "dag": {"nodes": nodes, "edges": edges}, "critique": {"missing_confounders": []},
    }


@contextlib.contextmanager
def _rules_only():
    """Score with the hand-written name rules, never the database's stored model mappings."""
    saved = export._mapping
    export._mapping = lambda: {}
    try:
        yield
    finally:
        export._mapping = saved


def screen(variable: str, a: dict, b: dict) -> dict:
    with _rules_only():
        nodes = export.network([a, b])["nodes"]
    name = export.canonical_for(variable, "confounder", {})
    potential = next((n["disagreements"] for n in nodes if n["id"] == name and n.get("disagreements")), [])
    va, vb = disagreement.paper_view(a, {}), disagreement.paper_view(b, {})
    row = disagreement.screen_pair(name, va, vb) if name in va["vars"] and name in vb["vars"] else None
    return {
        "potential": {"flag": bool(potential), "shared": bool(potential and potential[0].get("shared_data"))},
        "context_aware": {"flag": bool(row and row["verdict"] == "candidate"),
                          "verdict": row["verdict"] if row else "no difference",
                          "shared": bool(row and row["context"]["shared_data"])},
        "shared_data": ancestry.shared_data(a, b),
    }


def load(path: Path = CASES) -> List[dict]:
    spec = json.loads(path.read_text())
    out = []
    for case in spec["cases"]:
        a = build(case["id"], "a", case["a"], spec["defaults"])
        b = build(case["id"], "b", case["b"], spec["defaults"])
        out.append({**case, "pair": (a, b), "real": False})
    real = {}
    if DATASET.is_file():
        real = {r["id"]: r for r in map(json.loads, DATASET.read_text().splitlines()) if r}
    for case in spec.get("real_pairs", []):
        if all(k in real for k in case["records"]):
            out.append({**case, "pair": tuple(copy.deepcopy(real[k]) for k in case["records"]), "real": True})
    return out


def _score(rows: List[dict], key: str) -> dict:
    tp = [r for r in rows if r["expected"]["flag"] and r["result"][key]["flag"]]
    fp = [r for r in rows if not r["expected"]["flag"] and r["result"][key]["flag"]]
    fn = [r for r in rows if r["expected"]["flag"] and not r["result"][key]["flag"]]
    tn = len(rows) - len(tp) - len(fp) - len(fn)
    shared = [r for r in tp if r["expected"]["shared_data"]]
    return {
        "label": SCREEN_LABEL[key], "tp": len(tp), "fp": len(fp), "fn": len(fn), "tn": tn,
        "precision": round(len(tp) / (len(tp) + len(fp)), 3) if tp or fp else None,
        "recall": round(len(tp) / (len(tp) + len(fn)), 3) if tp or fn else None,
        "false_positives": [{"id": r["id"], "description": r["description"]} for r in fp],
        "missed": [{"id": r["id"], "description": r["description"]} for r in fn],
        "shared_reported": f"{sum(r['result'][key]['shared'] for r in shared)} of {len(shared)}",
    }


def run(path: Path = CASES) -> dict:
    rows = []
    for case in load(path):
        result = screen(case["variable"], *case["pair"])
        rows.append({k: case[k] for k in ("id", "category", "description", "variable", "expected", "real")}
                    | {"result": result})
    shared_ok = [r for r in rows if bool(r["result"]["shared_data"]) == r["expected"]["shared_data"]]
    by_category: Dict[str, dict] = {}
    for r in rows:
        c = by_category.setdefault(r["category"], {"cases": 0, **{k: 0 for k in SCREENS}})
        c["cases"] += 1
        for k in SCREENS:
            c[k] += r["result"][k]["flag"] == r["expected"]["flag"]
    return {
        "n_cases": len(rows), "n_real": sum(r["real"] for r in rows),
        "screens": {k: _score(rows, k) for k in SCREENS},
        "shared_data": {"correct": len(shared_ok), "of": len(rows),
                        "wrong": [r["id"] for r in rows if r not in shared_ok]},
        "by_category": by_category, "cases": rows,
        "note": ("Constructed pairs labelled by the maintainers plus real pairs from the dataset. They test the "
                 "rules each screen is meant to follow; they are not a sample of real disagreements, so the "
                 "scores do not estimate performance on new papers."),
    }
