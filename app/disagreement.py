"""Quantum Nodes 3.0: why papers disagree about a variable, and how much.

Everything here is computed from the stored records and the alternative diagrams proposed in
app/quantum.py (Alternative DAGs); nothing is saved. The pieces:

- paper_view: one paper's diagram in merged (canonical) variable names, with the evidence behind
  each role and arrow.
- context / screen_variable: a context-aware, conservative disagreement screen for every pair of papers
  that treat a variable differently. A difference only counts as a *candidate disagreement* when it is
  not explained by the research question, both sides rest on recorded evidence, and the settings are
  comparable.
- variable_metrics / compare_views: quantitative disagreement measures.
- effect_conflicts: papers on the same exposure whose reported effects point in opposite directions.
- The evidence-weighted model (MODEL_CARD): a Dirichlet-multinomial over what papers *record*, with
  credible intervals, validated and calibrated by leave-one-paper-out prediction.
- competing: DAGs for the same research question (papers and alternatives) side by side, with the
  backdoor criterion checked for every adjustment set in every DAG.
- snapshot / diff / timeline / impact: how the dataset's knowledge changes when evidence arrives.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import time
from typing import Dict, Iterable, List, Optional, Tuple

import networkx as nx

from . import ancestry, export, graph
from .comparison import same_name

KNOWN_ROLES = ("exposure", "outcome", "confounder", "mediator", "collider", "effect_modifier")
SUBJECT_ROLES = ("exposure", "outcome")
COVARIATE_ROLES = ("confounder", "mediator", "collider", "effect_modifier")
EDGE_STATES = ("forward", "backward", "none")   # for a pair (A, B) with A < B: A → B, B → A, no arrow

# How much one paper's statement counts, by what stands behind it. These are stated assumptions, not
# estimates; the model card publishes them and the calibration reports how well the result predicts.
ROLE_WEIGHT = {"paper": 1.0, "study_question": 1.0, "review_edit": 0.75, "proposal": 0.5,
               "adjustment_only": 0.5, "unverified": 0.5, "ai_suggested": 0.25}
EDGE_WEIGHT = {"extracted": 1.0, "reconstructed": 1.0, "review_edit": 0.75, "proposal": 0.5,
               "unknown": 0.5, "ai_suggested": 0.25}
ABSENT_WEIGHT = 0.25   # both variables in the diagram, no arrow between them: weak evidence of none
STRONG_ROLE = {"paper", "study_question", "review_edit"}
STRONG_EDGE = {"extracted", "reconstructed", "review_edit"}
ALPHA_GRID = (0.1, 0.25, 0.5, 1.0, 2.0, 4.0)
SHIFT = 0.15            # a probability change this large is reported as a knowledge update

ROLE_WORDS = {"mediator": r"\bmediat", "collider": r"\bcollider", "effect_modifier": r"\b(?:modif|interaction|effect measure)"}

SUPPORT_LABEL = {
    "paper": "passage in the paper", "study_question": "the paper's research question",
    "review_edit": "reviewer edit", "proposal": "researcher proposal",
    "adjustment_only": "adjustment list only", "unverified": "no supporting passage",
    "ai_suggested": "AI suggestion",
}

MODEL_CARD = {
    "name": "Evidence-weighted Dirichlet model of recorded causal assumptions",
    "what_it_is_not": ("It does not estimate the probability that one variable causes another. It estimates "
                       "what the next comparable paper in this dataset is likely to record, given what the "
                       "papers so far recorded."),
    "events": {
        "role": ("Among papers in this dataset that include the variable as a covariate (not as the study's "
                 "exposure or outcome), the role the next such paper records: confounder, mediator, collider "
                 "or effect modifier."),
        "arrow": ("Among papers in this dataset whose diagram includes both variables, whether the next such "
                  "paper draws A → B, B → A, or no arrow between them."),
    },
    "population": ("Approved OpenDAG records (drafts only when 'show drafts' is ticked), after variable names "
                   "are merged across papers. Researcher-proposed alternatives are shown beside the model, "
                   "never counted in it."),
    "assumptions": [
        "Papers are exchangeable: research question, population and time frame are not modelled. The "
        "disagreement screen, not the model, is where context is taken into account.",
        "A paper is one observation. Its weight depends on what stands behind its statement (table below); "
        "a paper recording two roles or both directions splits its weight between them.",
        "Being the study's exposure or outcome is fixed by the question, so those papers are reported "
        "separately and not counted as role evidence.",
        "Symmetric Dirichlet prior; its concentration is chosen by leave-one-paper-out log score.",
    ],
    "weights": {"role": ROLE_WEIGHT, "arrow": EDGE_WEIGHT, "absent_arrow": ABSENT_WEIGHT},
    "uncertainty": "90% equal-tailed credible intervals from each state's Beta marginal of the posterior.",
    "validation": ("Leave one paper out: predict what it recorded from the other papers, then score the "
                   "prediction (log score and Brier score) against a uniform guess, and check calibration by "
                   "comparing predicted probabilities with observed frequencies in five bins (expected "
                   "calibration error). Fewer than 30 held-out predictions are reported as too few to trust."),
}


# ---------- one paper in merged names ----------

def role_supported(label: str, role: str, quote: str) -> bool:
    if role == "confounder":
        return graph.confounder_supported(label, quote)
    pattern = ROLE_WORDS.get(role)
    return bool(pattern and quote and re.search(pattern, quote, re.I)
                and not re.search(r"\b(?:not|no|never)\b", quote, re.I))


def role_support(rec: dict, node: dict) -> str:
    """What stands behind a node's role: see SUPPORT_LABEL."""
    role = node.get("role")
    if node.get("proposed") or node.get("role_origin") == "proposed":
        return "proposal"
    if node.get("ai_suggested"):
        return "ai_suggested"
    if node.get("role_origin") == "review_edit" or export.node_source(rec, node) == "review_edit":
        return "review_edit"
    if role in SUBJECT_ROLES:
        return "study_question"
    if role_supported(node.get("label") or "", role, node.get("snippet") or ""):
        return "paper"
    return "adjustment_only" if role == "confounder" and node.get("adjusted") else "unverified"


def edge_origin(edge: dict, roles: Dict[str, str]) -> str:
    if edge.get("ai_suggested"):
        return "ai_suggested"
    origin = edge.get("origin") or "unknown"
    if origin == "proposed":   # Alternative DAGs (app/quantum.py)
        return "proposal"
    if origin == "unknown" and roles.get(edge["source"]) == "exposure" and roles.get(edge["target"]) == "outcome":
        return "reconstructed"   # schema 1.0 did not record it, but exposure → outcome is the study question
    return origin


COUNTRIES = {
    "United Kingdom": r"\b(?:uk|united kingdom|britain|british|england|scotland|scottish|wales|welsh)\b",
    "United States": r"\b(?:us|usa|united states|american|california|baltimore|medicare|medicaid)\b",
    "France": r"\b(?:france|french)\b", "Denmark": r"\b(?:denmark|danish|copenhagen)\b",
    "Sweden": r"\b(?:sweden|swedish|gothenburg|stockholm|ume[aå])\b", "Taiwan": r"\btaiwan",
    "Canada": r"\b(?:canada|canadian|ontario|quebec|alberta)\b", "Spain": r"\b(?:spain|spanish|catalan|catalonia)\b",
    "Netherlands": r"\b(?:netherlands|dutch|groningen|rotterdam|amsterdam|utrecht)\b",
    "Belgium": r"\b(?:belgium|belgian|leuven|ghent|antwerp|brussels)\b", "Germany": r"\b(?:germany|german)\b",
    "China": r"\b(?:china|chinese)\b", "Japan": r"\b(?:japan|japanese)\b", "Korea": r"\bkorea",
    "Australia": r"\baustralia", "Italy": r"\b(?:italy|italian)\b", "Norway": r"\b(?:norway|norwegian)\b",
    "Finland": r"\b(?:finland|finnish)\b", "Brazil": r"\bbrazil", "India": r"\bindia\b",
}
STOP = set("with from aged years year adults patients people participants among were that this their into "
           "over under older younger than those cohort study population diagnosed newly".split())


def countries(text: str) -> List[str]:
    return sorted(c for c, pat in COUNTRIES.items() if re.search(pat, text or "", re.I))


def follow_up_years(text: Optional[str]) -> Optional[float]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|months?|weeks?|days?)\b", str(text or ""), re.I)
    if not m:
        return None
    unit = m.group(2).lower()
    scale = 1 if unit.startswith("y") else 1 / 12 if unit.startswith("m") else 1 / 52 if unit.startswith("w") else 1 / 365
    return float(m.group(1)) * scale


def paper_view(rec: dict, table: dict) -> dict:
    study = rec.get("study") or {}
    nodes = rec["dag"]["nodes"]
    roles = {n["id"]: n.get("role") for n in nodes}
    canon, variables = {}, {}
    for n in nodes:
        raw = n.get("label") or n["id"]
        role = n.get("role") or "unknown"
        name = export.canonical_for(raw, role, table)
        canon[n["id"]] = name
        v = variables.setdefault(name, {"roles": {}, "labels": [], "adjusted": False, "node_ids": [], "snippets": []})
        v["labels"].append(raw)
        v["node_ids"].append(n["id"])
        v["adjusted"] |= bool(n.get("adjusted")) and role not in SUBJECT_ROLES
        if n.get("snippet"):
            v["snippets"].append(n["snippet"])
        if role in KNOWN_ROLES:
            support = role_support(rec, n)
            if role not in v["roles"] or ROLE_WEIGHT[support] > ROLE_WEIGHT[v["roles"][role]]:
                v["roles"][role] = support
    edges = {}
    for e in rec["dag"]["edges"]:
        s, t = canon.get(e["source"]), canon.get(e["target"])
        if not s or not t or s == t:
            continue
        origin = edge_origin(e, roles)
        if (s, t) not in edges or EDGE_WEIGHT.get(origin, 0.5) > EDGE_WEIGHT.get(edges[(s, t)], 0.5):
            edges[(s, t)] = origin
    pick = lambda role: next((canon[n["id"]] for n in nodes if n.get("role") == role), None) \
        or export.canonical_for((study.get(role) or {}).get("name") or "", role, table)
    population = study.get("population") or ""
    return {
        "id": rec["id"], "title": rec["paper"].get("title") or rec["id"], "year": rec["paper"].get("year"),
        "status": rec.get("status"), "schema_version": rec.get("schema_version"),
        "approved_at": rec.get("approved_at"), "created_at": rec.get("created_at"),
        "exposure": pick("exposure"), "outcome": pick("outcome"),
        "design": study.get("study_design") if study.get("study_design") not in (None, "", "other") else None,
        "population": population or None, "countries": countries(population),
        "cohorts": ancestry.cohorts(rec),
        "ids": {k: str(rec["paper"].get(k) or "").strip().lower() for k in ("doi", "pmcid", "pmid")},
        "follow_up": study.get("follow_up"), "follow_up_years": follow_up_years(study.get("follow_up")),
        "effect": effect_direction(study),
        "vars": variables, "edges": edges,
    }


def same_paper(a: dict, b: dict) -> bool:
    return a["id"] == b["id"] or any(a["ids"].get(k) and a["ids"].get(k) == b["ids"].get(k) for k in ("doi", "pmcid", "pmid"))


def ref(view: dict) -> dict:
    return {"id": view["id"], "title": view["title"], "year": view["year"], "status": view["status"]}


# ---------- context ----------

def _tokens(text: Optional[str]) -> set:
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in STOP}


def context(a: dict, b: dict) -> dict:
    """How comparable two papers' settings are. Each part is same / different / unknown, never guessed."""
    if a["exposure"] == b["exposure"] and a["outcome"] == b["outcome"]:
        question, q = "same", 1.0
    elif a["exposure"] == b["exposure"]:
        question, q = "shared exposure", 0.5
    elif a["outcome"] == b["outcome"]:
        question, q = "shared outcome", 0.5
    else:
        question, q = "different", 0.0
    if a["design"] and b["design"]:
        design, d = ("same", 1.0) if a["design"] == b["design"] else ("different", 0.0)
    else:
        design, d = "unknown", 0.5
    if a["countries"] and b["countries"]:
        setting, s = ("same country", 1.0) if set(a["countries"]) & set(b["countries"]) else ("different country", 0.0)
    else:
        ta, tb = _tokens(a["population"]), _tokens(b["population"])
        jac = len(ta & tb) / len(ta | tb) if ta and tb else None
        setting, s = ("similar population", 0.75) if jac is not None and jac >= 0.25 else ("unclear", 0.5)
    ya, yb = a["follow_up_years"], b["follow_up_years"]
    if ya and yb:
        timing, t = ("similar follow-up", 1.0) if max(ya, yb) / min(ya, yb) <= 2 else ("different follow-up", 0.0)
    else:
        timing, t = "unknown", 0.5
    return {"question": question, "design": design, "setting": setting, "timing": timing,
            "countries": [a["countries"], b["countries"]],
            "shared_data": sorted(set(a.get("cohorts", [])) & set(b.get("cohorts", []))),
            "similarity": round(0.4 * q + 0.2 * d + 0.25 * s + 0.15 * t, 2)}


# ---------- the disagreement screen ----------

VERDICTS = ("candidate", "context", "unverified", "explained")
VERDICT_LABEL = {
    "candidate": "Candidate disagreement",
    "context": "Different context",
    "unverified": "Weak evidence",
    "explained": "Explained by the question",
}
_RANK = {v: i for i, v in enumerate(reversed(VERDICTS))}


def _known(roles: dict) -> set:
    return set(roles) & set(KNOWN_ROLES)


def _setting_differs(ctx: dict) -> bool:
    return ctx["setting"] == "different country" or ctx["timing"] == "different follow-up"


def screen_pair(name: str, a: dict, b: dict) -> Optional[dict]:
    """Classify how two papers differ about one variable, or None if they do not differ."""
    if same_paper(a, b):
        return None   # one paper imported twice is not two perspectives
    va, vb = a["vars"][name], b["vars"][name]
    ra, rb = _known(va["roles"]), _known(vb["roles"])
    parts = []
    ctx = None
    if ra and rb and ra != rb:
        ctx = context(a, b)
        roles_text = f"{' and '.join(sorted(r.replace('_', ' ') for r in ra))} in one paper, " \
                     f"{' and '.join(sorted(r.replace('_', ' ') for r in rb))} in the other"
        subject = sorted((ra ^ rb) & set(SUBJECT_ROLES))
        if subject:
            owner = a if subject[0] in ra else b
            parts.append({"kind": "role", "verdict": "explained", "detail": roles_text,
                          "reason": f"{name} is the {subject[0]} of “{owner['title']}”, so its role there follows "
                                    "from that paper's research question."})
        ca, cb = ra & set(COVARIATE_ROLES), rb & set(COVARIATE_ROLES)
        if ca and cb and ca != cb:
            cov = ca ^ cb
            weak = [p["title"] for p, v in ((a, va), (b, vb))
                    if any(r in v["roles"] and v["roles"][r] not in STRONG_ROLE for r in cov)]
            if weak:
                verdict = "unverified"
                reason = ("The role rests on an adjustment list, an AI suggestion or no supporting passage in: "
                          + "; ".join(f"“{t}”" for t in weak) + ".")
            elif ctx["question"] != "same":
                verdict, reason = "context", "The papers ask different research questions, and a covariate's role is relative to the question."
            elif _setting_differs(ctx):
                verdict, reason = "context", f"Same question, but {ctx['setting'] if ctx['setting'] == 'different country' else ctx['timing']}."
            else:
                verdict, reason = "candidate", "Same research question, recorded passages on both sides, and no setting difference found."
            parts.append({"kind": "role", "verdict": verdict, "detail": roles_text, "reason": reason})
    for other in sorted({t for (s, t) in a["edges"] if s == name} | {s for (s, t) in a["edges"] if t == name}):
        for x, y in ((name, other), (other, name)):
            if (x, y) in a["edges"] and (y, x) in b["edges"]:
                ctx = ctx or context(a, b)
                oa, ob = a["edges"][(x, y)], b["edges"][(y, x)]
                detail = f"{x} → {y} in one paper, {y} → {x} in the other"
                if oa not in STRONG_EDGE or ob not in STRONG_EDGE:
                    verdict = "unverified"
                    reason = f"Arrow sources: {export_origin(oa)} and {export_origin(ob)}; neither direction is quoted from both papers."
                elif _setting_differs(ctx):
                    verdict, reason = "context", f"Opposite arrows, but {ctx['setting'] if ctx['setting'] == 'different country' else ctx['timing']}: timing can reverse which comes first."
                else:
                    verdict, reason = "candidate", "Opposite arrows, both recorded from the papers, comparable settings."
                parts.append({"kind": "arrow", "verdict": verdict, "detail": detail, "reason": reason,
                              "arrow": [x, y]})
    if not parts:
        return None
    renamed = {n for n in [name] + [p["arrow"][0] if p["arrow"][1] == name else p["arrow"][1] for p in parts if p.get("arrow")]
               if not same_name(a["vars"][n]["labels"], b["vars"][n]["labels"])}
    for p in parts:
        if p["verdict"] == "candidate" and renamed:
            p["verdict"] = "context"
            p["reason"] = ("The papers name it differently (" + "; ".join(
                f"“{a['vars'][n]['labels'][0]}” vs “{b['vars'][n]['labels'][0]}”" for n in sorted(renamed))
                + "), so the merge may join two different variables. Check the merge first.")
    ctx = ctx or context(a, b)
    drafts = [p["title"] for p in (a, b) if p["status"] != "approved"]
    for p in parts:
        if p["verdict"] == "candidate" and drafts:
            p["verdict"] = "unverified"
            p["reason"] = "Not yet reviewed: " + "; ".join(f"“{t}”" for t in drafts) + " is a draft."
    if ctx["shared_data"]:
        for p in parts:
            if p["verdict"] == "candidate":
                p["reason"] += f" Both use {', '.join(ctx['shared_data'])}: the same data read differently, not independent evidence."
    verdict = max((p["verdict"] for p in parts), key=_RANK.get)
    return {"a": ref(a), "b": ref(b), "verdict": verdict, "label": VERDICT_LABEL[verdict],
            "parts": parts, "context": ctx}


def export_origin(origin: str) -> str:
    return {"extracted": "paper excerpt", "reconstructed": "study question", "review_edit": "reviewer edit",
            "unknown": "origin unrecorded", "ai_suggested": "AI suggestion", "proposal": "researcher proposal"}.get(origin, origin)


def screen_variable(name: str, views: List[dict]) -> dict:
    papers = [v for v in views if name in v["vars"]]
    pairs, agree = [], 0
    for a, b in itertools.combinations(papers, 2):
        row = screen_pair(name, a, b)
        if row:
            pairs.append(row)
        elif _known(a["vars"][name]["roles"]) and _known(b["vars"][name]["roles"]):
            agree += 1
    pairs.sort(key=lambda p: (-_RANK[p["verdict"]], -p["context"]["similarity"]))
    counts = {v: sum(p["verdict"] == v for p in pairs) for v in VERDICTS}
    return {"pairs": pairs, "counts": counts, "agreeing_pairs": agree,
            "n_pairs": len(papers) * (len(papers) - 1) // 2}


# ---------- metrics ----------

def _shares(weights: Dict[str, float]) -> Dict[str, float]:
    total = sum(weights.values())
    return {k: v / total for k, v in weights.items()} if total else {}


def gini_simpson(shares: Dict[str, float]) -> float:
    """Chance that two papers drawn at random record different roles (0 = all agree)."""
    return round(1 - sum(p * p for p in shares.values()), 3) if shares else 0.0


def entropy_bits(shares: Dict[str, float]) -> float:
    return round(-sum(p * math.log2(p) for p in shares.values() if p > 0), 3) if shares else 0.0


def variable_metrics(name: str, views: List[dict]) -> dict:
    papers = [v for v in views if name in v["vars"]]
    role_papers = {}   # role -> paper count (a paper with two roles counts under both)
    split_all, split_cov = {}, {}
    known_sets = []
    for v in papers:
        roles = _known(v["vars"][name]["roles"])
        if not roles:
            continue
        known_sets.append(roles)
        for r in roles:
            role_papers[r] = role_papers.get(r, 0) + 1
            split_all[r] = split_all.get(r, 0) + 1 / len(roles)
        cov = roles & set(COVARIATE_ROLES)
        for r in cov:
            split_cov[r] = split_cov.get(r, 0) + 1 / len(cov)
    pairs = list(itertools.combinations(known_sets, 2))
    disjoint = sum(not (x & y) for x, y in pairs)
    arrows = []
    neighbors = set()
    for v in papers:
        for (s, t) in v["edges"]:
            if s == name:
                neighbors.add(t)
            elif t == name:
                neighbors.add(s)
    for w in sorted(neighbors):
        out = sum((name, w) in v["edges"] for v in papers)
        into = sum((w, name) in v["edges"] for v in papers)
        both = sum(1 for v in papers if w in v["vars"])
        arrows.append({"neighbor": w, "out": out, "in": into, "co_occur": both,
                       "conflict": round(min(out, into) / (out + into), 3) if out and into else 0.0})
    conflicts = [a for a in arrows if a["conflict"]]
    return {
        "variable": name, "n_papers": len(papers), "n_with_known_role": len(known_sets),
        "role_papers": role_papers,
        "role_diversity": gini_simpson(_shares(split_all)),
        "role_entropy_bits": entropy_bits(_shares(split_all)),
        "covariate_role_diversity": gini_simpson(_shares(split_cov)),
        "pairwise_role_disagreement": round(disjoint / len(pairs), 3) if pairs else 0.0,
        "subject_papers": sum(1 for s in known_sets if s & set(SUBJECT_ROLES)),
        "arrows": arrows,
        "direction_conflict": round(2 * max((a["conflict"] for a in arrows), default=0.0), 3),
        "conflicting_neighbors": [a["neighbor"] for a in conflicts],
    }


def compare_views(a: dict, b: dict) -> dict:
    """Structural difference between two diagrams on the variables they share."""
    shared = set(a["vars"]) & set(b["vars"])
    ea = {e for e in a["edges"] if e[0] in shared and e[1] in shared}
    eb = {e for e in b["edges"] if e[0] in shared and e[1] in shared}
    pairs = {tuple(sorted(e)) for e in ea | eb}
    reversed_, only_a, only_b = [], [], []
    for x, y in sorted(pairs):
        sa = (x, y) in ea, (y, x) in ea
        sb = (x, y) in eb, (y, x) in eb
        if sa == sb:
            continue
        if any(sa) and any(sb):
            reversed_.append([x, y] if sa[0] else [y, x])
        elif any(sa):
            only_a.append([x, y] if sa[0] else [y, x])
        else:
            only_b.append([x, y] if sb[0] else [y, x])
    union = ea | eb
    adj_a = {n for n in shared if a["vars"][n]["adjusted"]}
    adj_b = {n for n in shared if b["vars"][n]["adjusted"]}
    roles = [{"variable": n, "a": sorted(_known(a["vars"][n]["roles"])), "b": sorted(_known(b["vars"][n]["roles"]))}
             for n in sorted(shared) if _known(a["vars"][n]["roles"]) != _known(b["vars"][n]["roles"])]
    return {
        "shared_variables": len(shared), "union_variables": len(set(a["vars"]) | set(b["vars"])),
        "shd": len(reversed_) + len(only_a) + len(only_b),
        "edge_jaccard": round(len(ea & eb) / len(union), 3) if union else None,
        "adjustment_jaccard": round(len(adj_a & adj_b) / len(adj_a | adj_b), 3) if adj_a | adj_b else None,
        "reversed": reversed_, "only_a": only_a, "only_b": only_b, "role_differences": roles,
        "adjusted_only_a": sorted(adj_a - adj_b), "adjusted_only_b": sorted(adj_b - adj_a),
    }


# ---------- reported effect directions ----------

DIFF_MEASURE = re.compile(r"^(?:md|smd|rd|ard|beta|β|b|coef|coefficient|difference|meandifference|riskdifference)$", re.I)
RATIO_MEASURE = re.compile(r"(?:HR|OR|RR|IRR|PR|SIR|SMR|RATIO)$", re.I)


def effect_direction(study: dict) -> dict:
    eff = study.get("reported_effect") or {}
    measure = str(eff.get("measure") or "").strip()
    m = measure.replace(" ", "")
    null = 1.0 if RATIO_MEASURE.search(m) else 0.0 if DIFF_MEASURE.match(m) else None
    try:
        value = float(str(eff.get("value")).split()[0])
    except (TypeError, ValueError, IndexError):
        value = None
    ci = export._ci(eff.get("ci"))
    if null is None or ci is None:
        direction = "unknown"
    elif ci[0] > null:
        direction = "increase"
    elif ci[1] < null:
        direction = "decrease"
    else:
        direction = "null"
    return {"direction": direction, "measure": measure or None, "value": value,
            "ci": list(ci) if ci else None, "adjusted": bool(eff.get("adjusted"))}


def effect_conflicts(views: List[dict]) -> List[dict]:
    """Pairs of papers on the same exposure whose 95% CIs point in different directions.

    conflict: same exposure and outcome, one CI above the null and one below.
    inconsistent: same exposure and outcome, one CI excludes the null and the other does not.
    opposite outcomes: same exposure, different outcomes, opposite directions (not a contradiction:
    an exposure can raise one risk and lower another; shown so readers do not mistake it for one).
    """
    out = []
    by_exposure: Dict[str, List[dict]] = {}
    for v in views:
        if v["exposure"]:
            by_exposure.setdefault(v["exposure"], []).append(v)
    for exposure, group in by_exposure.items():
        for a, b in itertools.combinations(group, 2):
            da, db = a["effect"]["direction"], b["effect"]["direction"]
            if "unknown" in (da, db):
                continue
            same = a["outcome"] == b["outcome"]
            if {da, db} == {"increase", "decrease"}:
                kind = "conflict" if same else "opposite outcomes"
            elif da != db and same:
                kind = "inconsistent"
            elif same:
                kind = "consistent"
            else:
                continue
            out.append({"kind": kind, "exposure": exposure, "a": {**ref(a), "outcome": a["outcome"], **a["effect"]},
                        "b": {**ref(b), "outcome": b["outcome"], **b["effect"]}, "context": context(a, b)})
    rank = {"conflict": 0, "inconsistent": 1, "opposite outcomes": 2, "consistent": 3}
    out.sort(key=lambda r: (rank[r["kind"]], r["exposure"]))
    return out


# ---------- the evidence-weighted model ----------

def _betacf(a: float, b: float, x: float) -> float:
    tiny, qab, qap, qam = 1e-30, a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        for aa in (m * (b - m) * x / ((qam + m2) * (a + m2)), -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))):
            d = 1 + aa * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + aa / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return bt * _betacf(a, b, x) / a
    return 1 - bt * _betacf(b, a, 1 - x) / b


def beta_ppf(q: float, a: float, b: float) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if betainc(a, b, mid) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def posterior(observations: Iterable[Dict[str, float]], states: Tuple[str, ...], alpha: float,
              intervals: bool = True) -> dict:
    counts = {s: 0.0 for s in states}
    n = 0
    for obs in observations:
        n += 1
        for s, w in obs.items():
            counts[s] += w
    total = sum(counts.values()) + alpha * len(states)
    probs = {}
    for s in states:
        a = counts[s] + alpha
        row = {"p": round(a / total, 4), "weight": round(counts[s], 3)}
        if intervals:
            row["lo"], row["hi"] = round(beta_ppf(0.05, a, total - a), 4), round(beta_ppf(0.95, a, total - a), 4)
        probs[s] = row
    return {"states": probs, "n_papers": n, "effective_n": round(sum(counts.values()), 3), "alpha": alpha}


def role_observations(name: str, views: List[dict]) -> List[Tuple[str, Dict[str, float]]]:
    obs = []
    for v in views:
        roles = v["vars"].get(name, {}).get("roles", {})
        cov = [r for r in roles if r in COVARIATE_ROLES]
        if cov:
            obs.append((v["id"], {r: ROLE_WEIGHT[roles[r]] / len(cov) for r in cov}))
    return obs


def edge_state(view: dict, a: str, b: str) -> Optional[Dict[str, float]]:
    if a not in view["vars"] or b not in view["vars"]:
        return None
    fw, bw = view["edges"].get((a, b)), view["edges"].get((b, a))
    if fw and bw:
        return {"forward": EDGE_WEIGHT.get(fw, 0.5) / 2, "backward": EDGE_WEIGHT.get(bw, 0.5) / 2}
    if fw:
        return {"forward": EDGE_WEIGHT.get(fw, 0.5)}
    if bw:
        return {"backward": EDGE_WEIGHT.get(bw, 0.5)}
    return {"none": ABSENT_WEIGHT}


def arrow_pairs(views: List[dict]) -> List[Tuple[str, str]]:
    return sorted({tuple(sorted(e)) for v in views for e in v["edges"]})


def edge_observations(pair: Tuple[str, str], views: List[dict]) -> List[Tuple[str, Dict[str, float]]]:
    out = []
    for v in views:
        s = edge_state(v, *pair)
        if s:
            out.append((v["id"], s))
    return out


def _score(probs: Dict[str, float], observed: Dict[str, float]) -> Tuple[float, float, List[Tuple[float, float]]]:
    total = sum(observed.values())
    y = {s: w / total for s, w in observed.items()}
    log = sum(y.get(s, 0) * math.log(max(p, 1e-12)) for s, p in probs.items())
    brier = sum((p - y.get(s, 0)) ** 2 for s, p in probs.items())
    return log, brier, [(p, y.get(s, 0)) for s, p in probs.items()]


def _loo(groups: List[List[Tuple[str, Dict[str, float]]]], states: Tuple[str, ...], alpha: float) -> dict:
    logs, briers, pairs = [], [], []
    for obs in groups:
        if len(obs) < 2:
            continue
        for i, (_pid, held) in enumerate(obs):
            others = [o for j, (_q, o) in enumerate(obs) if j != i]
            if not sum(sum(o.values()) for o in others):
                continue
            post = posterior(others, states, alpha, intervals=False)
            probs = {s: post["states"][s]["p"] for s in states}
            log, brier, rel = _score(probs, held)
            logs.append(log)
            briers.append(brier)
            pairs.extend(rel)
    n = len(logs)
    if not n:
        return {"n": 0}
    bins = []
    for k in range(5):
        lo, hi = k / 5, (k + 1) / 5
        inside = [(p, y) for p, y in pairs if lo <= p < hi or (k == 4 and p == 1.0)]
        if inside:
            bins.append({"from": lo, "to": hi, "n": len(inside),
                         "predicted": round(sum(p for p, _ in inside) / len(inside), 3),
                         "observed": round(sum(y for _, y in inside) / len(inside), 3)})
    ece = sum(b["n"] * abs(b["predicted"] - b["observed"]) for b in bins) / len(pairs)
    return {"n": n, "log_score": round(sum(logs) / n, 4), "brier": round(sum(briers) / n, 4),
            "baseline_log_score": round(math.log(1 / len(states)), 4),
            "baseline_brier": round((1 - 1 / len(states)) ** 2 + (len(states) - 1) / len(states) ** 2, 4),
            "ece": round(ece, 4), "bins": bins}


def calibrate(views: List[dict]) -> dict:
    """Choose each model's prior concentration by leave-one-paper-out log score, and report validation."""
    names = sorted({n for v in views for n in v["vars"]})
    role_groups = [role_observations(n, views) for n in names]
    edge_groups = [edge_observations(p, views) for p in arrow_pairs(views)]
    out = {}
    for key, groups, states in (("role", role_groups, COVARIATE_ROLES), ("arrow", edge_groups, EDGE_STATES)):
        runs = {a: _loo(groups, states, a) for a in ALPHA_GRID}
        scored = {a: r for a, r in runs.items() if r["n"]}
        if not scored:
            out[key] = {"alpha": 1.0, "calibrated": False, "n": 0,
                        "note": "No variable has two papers to compare yet, so the default prior is used."}
            continue
        alpha = max(scored, key=lambda a: (scored[a]["log_score"], -abs(math.log(a))))
        best = scored[alpha]
        beats = best["log_score"] > best["baseline_log_score"]
        note = ("Predicts held-out papers better than a uniform guess." if beats
                else "Does not predict held-out papers better than a uniform guess: treat its numbers as descriptive.")
        if best["n"] < 30:
            note += f" Only {best['n']} held-out predictions: too few to trust the calibration."
        out[key] = {"alpha": alpha, "calibrated": True, "beats_baseline": beats, "note": note, **best,
                    "grid": [{"alpha": a, "log_score": r["log_score"]} for a, r in scored.items()]}
    return out


def role_model(name: str, views: List[dict], alpha: float) -> dict:
    obs = role_observations(name, views)
    post = posterior([o for _, o in obs], COVARIATE_ROLES, alpha)
    post["subject_papers"] = sum(1 for v in views if _known(v["vars"].get(name, {}).get("roles", {})) & set(SUBJECT_ROLES))
    post["sufficient"] = post["n_papers"] >= 2
    return post


def arrow_model(pair: Tuple[str, str], views: List[dict], alpha: float) -> dict:
    obs = edge_observations(pair, views)
    post = posterior([o for _, o in obs], EDGE_STATES, alpha)
    post["pair"] = list(pair)
    post["labels"] = {"forward": f"{pair[0]} → {pair[1]}", "backward": f"{pair[1]} → {pair[0]}", "none": "no arrow"}
    post["sufficient"] = post["n_papers"] >= 2
    return post


# ---------- caching ----------

_CACHE: Dict[str, object] = {}


def _fingerprint(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _cached(key: str, fn):
    if key not in _CACHE:
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = fn()
    return _CACHE[key]


def views_for(records: List[dict], table: dict) -> List[dict]:
    return [paper_view(r, table) for r in records]


def calibration_for(records: List[dict], table: dict) -> dict:
    return _cached("cal" + _fingerprint([r["id"] for r in records], [r["dag"] for r in records], table),
                   lambda: calibrate(views_for(records, table)))


# ---------- Quantum Nodes over the whole dataset ----------

def quantum_nodes(views: List[dict]) -> Dict[str, dict]:
    roles: Dict[str, set] = {}
    for v in views:
        for name, var in v["vars"].items():
            roles.setdefault(name, set()).update(_known(var["roles"]))
    edges = {e for v in views for e in v["edges"]}
    out = {}
    for name, rs in roles.items():
        reverse = sorted({t for (s, t) in edges if s == name and (t, s) in edges})
        if len(rs) > 1 or reverse:
            out[name] = {"roles": sorted(rs), "reverse": reverse}
    return out


def summary(records: List[dict], table: dict, alternatives: List[dict]) -> dict:
    views = views_for(records, table)
    cal = calibration_for(records, table)
    qn = quantum_nodes(views)
    rows = []
    totals = {v: 0 for v in VERDICTS}
    for name, info in sorted(qn.items()):
        scr = screen_variable(name, views)
        for v in VERDICTS:
            totals[v] += scr["counts"][v]
        m = variable_metrics(name, views)
        rows.append({"variable": name, **info, "metrics": {k: m[k] for k in (
            "n_papers", "role_papers", "role_diversity", "role_entropy_bits", "covariate_role_diversity",
            "pairwise_role_disagreement", "direction_conflict", "conflicting_neighbors")},
            "screen": scr["counts"], "n_pairs": scr["n_pairs"],
            "alternatives": sum(name in a.get("variables", []) for a in alternatives)})
    rows.sort(key=lambda r: (-r["screen"]["candidate"], -r["metrics"]["role_diversity"], r["variable"]))
    shared = sum(1 for n in {n for v in views for n in v["vars"]} if sum(n in v["vars"] for v in views) > 1)
    effects = effect_conflicts(views)
    return {
        "n_papers": len(views), "n_variables": len({n for v in views for n in v["vars"]}), "n_shared": shared,
        "n_arrows": len({e for v in views for e in v["edges"]}),
        "quantum": rows, "screen_totals": totals,
        "effects": effects,
        "questions": question_groups(views, alternatives),
        "reused_data": ancestry.reused_data(records),
        "alternatives": {"total": len(alternatives), "accepted": sum(a["status"] == "accepted" for a in alternatives)},
        "calibration": cal, "model_card": MODEL_CARD,
        "verdict_labels": VERDICT_LABEL,
    }


def question_groups(views: List[dict], alternatives: List[dict]) -> List[dict]:
    """Research questions that have more than one DAG: papers that share it, plus alternatives."""
    alt_by_record: Dict[str, int] = {}
    for a in alternatives:
        alt_by_record[a["record_id"]] = alt_by_record.get(a["record_id"], 0) + 1
    groups: Dict[Tuple[str, str], List[dict]] = {}
    for v in views:
        groups.setdefault((v["exposure"], v["outcome"]), []).append(v)
    out = []
    for (exp, outc), papers in groups.items():
        n_alt = sum(alt_by_record.get(p["id"], 0) for p in papers)
        if len(papers) + n_alt < 2:
            continue
        out.append({"exposure": exp, "outcome": outc, "papers": [ref(p) for p in papers], "alternatives": n_alt})
    related = []
    for key in ("exposure", "outcome"):
        by: Dict[str, List[dict]] = {}
        for v in views:
            by.setdefault(v[key], []).append(v)
        for name, papers in by.items():
            if len(papers) > 1 and len({(p["exposure"], p["outcome"]) for p in papers}) > 1:
                related.append({"shared": key, "variable": name, "papers": [{**ref(p), "exposure": p["exposure"],
                                "outcome": p["outcome"]} for p in papers]})
    return out + [{"related": r} for r in related]


def variable_report(name: str, records: List[dict], table: dict, alternatives: List[dict]) -> dict:
    views = views_for(records, table)
    if not any(name in v["vars"] for v in views):
        raise LookupError(f"No paper uses the variable '{name}'.")
    cal = calibration_for(records, table)
    metrics = variable_metrics(name, views)
    arrows = [arrow_model(tuple(sorted((name, a["neighbor"]))), views, cal["arrow"]["alpha"])
              for a in metrics["arrows"]]
    arrows.sort(key=lambda m: -m["n_papers"])
    return {
        "variable": name, "metrics": metrics, "screen": screen_variable(name, views),
        "model": {"roles": role_model(name, views, cal["role"]["alpha"]), "arrows": arrows,
                  "calibration": {k: {x: cal[k].get(x) for x in ("alpha", "calibrated", "beats_baseline", "n", "note")}
                                  for k in ("role", "arrow")}},
        "alternatives": [a for a in alternatives if name in a.get("variables", [])],
        "verdict_labels": VERDICT_LABEL, "support_labels": SUPPORT_LABEL,
    }


# ---------- competing DAGs and adjustment across them ----------

_dsep = getattr(nx, "is_d_separator", None) or getattr(nx, "d_separated")


def view_graph(view: dict) -> nx.DiGraph:
    g = nx.DiGraph()
    g.add_nodes_from(view["vars"])
    g.add_edges_from(view["edges"])
    return g


def _open(g: nx.DiGraph, path: List[str], z: set) -> bool:
    for i in range(1, len(path) - 1):
        p, m, n = path[i - 1], path[i], path[i + 1]
        if g.has_edge(p, m) and g.has_edge(n, m):   # collider
            if m not in z and not (nx.descendants(g, m) & z):
                return False
        elif m in z:
            return False
    return True


def open_backdoor_path(g: nx.DiGraph, x: str, y: str, z: set, cutoff: int = 8, limit: int = 5000) -> Optional[List[dict]]:
    """One backdoor path from x to y left open by z, as steps with their arrow directions."""
    und = g.to_undirected(as_view=True)
    for k, path in enumerate(nx.all_simple_paths(und, x, y, cutoff=cutoff)):
        if k >= limit:
            break
        if len(path) > 1 and g.has_edge(path[1], x) and _open(g, path, z):
            return [{"from": a, "to": b, "dir": "→" if g.has_edge(a, b) else "←"} for a, b in zip(path, path[1:])]
    return None


def backdoor(g: nx.DiGraph, x: str, y: str, z: Iterable[str]) -> dict:
    """Pearl's backdoor criterion for adjustment set z in diagram g."""
    z = list(z)
    if x not in g or y not in g:
        return {"valid": None, "reason": "This diagram lacks the exposure or the outcome."}
    if not nx.is_directed_acyclic_graph(g):
        return {"valid": None, "reason": "Merging variable names created a cycle in this diagram."}
    present = sorted({v for v in z if v in g and v not in (x, y)})
    ignored = sorted({v for v in z if v not in g})
    descendants = sorted(set(present) & nx.descendants(g, x))
    base = {"set": present, "ignored": ignored}
    if descendants:
        return {**base, "valid": False, "descendants": descendants,
                "reason": "Adjusts for a descendant of the exposure: " + ", ".join(descendants) + "."}
    h = g.copy()
    h.remove_edges_from(list(g.out_edges(x)))
    if _dsep(h, {x}, {y}, set(present)):
        return {**base, "valid": True, "reason": "Blocks every backdoor path."}
    path = open_backdoor_path(g, x, y, set(present))
    return {**base, "valid": False, "open_path": path,
            "reason": "Leaves a backdoor path open" + (": " + _path_text(path) if path else ".")}


def _path_text(path: List[dict]) -> str:
    out = path[0]["from"]
    for step in path:
        out += f" {step['dir']} {step['to']}"
    return out


def adjusted_set(view: dict) -> List[str]:
    return sorted(n for n, v in view["vars"].items() if v["adjusted"] and n not in (view["exposure"], view["outcome"]))


def proposals(records: List[dict], table: dict) -> List[dict]:
    """Alternative diagrams from app/quantum.py in the shape this module reads.

    Comments are left out, and so are proposals made against an earlier revision of the paper:
    their diagram no longer describes the current record.
    """
    from . import quantum
    current = {r["id"]: r for r in records}
    out = []
    for e in quantum.entries():
        rec, ch = current.get(e["record_id"]), e.get("change") or {}
        if not rec or ch.get("action") == "comment" or not e.get("dag") or e.get("revision") != rec.get("revision", 1):
            continue
        nodes = {n["id"]: n for n in rec["dag"]["nodes"]}
        name = lambda i: (nodes.get(i) or {}).get("label") or i
        if ch["action"] == "role":
            text = f"{name(ch['node'])}: {ROLE_TEXT(nodes.get(ch['node'], {}).get('role'))} → {ROLE_TEXT(ch['role'])}"
        else:
            text = f"{ch['action'].capitalize()} {name(ch['node'])} → {name(ch.get('target'))}"
        touched = [i for i in (ch.get("node"), ch.get("target")) if i in nodes]
        out.append({
            "id": e["id"], "record_id": e["record_id"], "status": "proposed", "dag": e["dag"],
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e.get("created") or 0)),
            "author": {"name": ch.get("author") or "Anonymous", "perspective": "public alias, unverified"},
            "rationale": ch.get("reason", ""), "citation": ch.get("reference", ""), "summary": [text],
            "parent": ch.get("parent") or None, "node": ch.get("node"),
            "variables": sorted({export.canonical_for(name(i), nodes[i].get("role", "other"), table) for i in touched}),
            "base": {"title": rec["paper"].get("title"), "year": rec["paper"].get("year")},
        })
    return out


def ROLE_TEXT(role) -> str:
    return str(role or "unknown").replace("_", " ")


def alternative_view(alt: dict, record: dict, table: dict) -> Optional[dict]:
    view = paper_view({**record, "dag": alt["dag"]}, table)
    view.update(id=f"alt:{alt['id']}", title=f"Alternative by {alt['author']['name']}", status=alt["status"])
    return view


def competing(record: dict, records: List[dict], alternatives: List[dict], table: dict) -> dict:
    """Every diagram for this paper's research question, compared with it, and adjustment across them."""
    base = paper_view(record, table)
    x, y = base["exposure"], base["outcome"]
    others = [paper_view(r, table) for r in records if r["id"] != record["id"]]
    same = [v for v in others if v["exposure"] == x and v["outcome"] == y]
    related = [v for v in others if v not in same and (v["exposure"] == x or v["outcome"] == y)]
    by_id = {r["id"]: r for r in records}
    by_id[record["id"]] = record
    alt_rows = []
    for a in alternatives:
        rec = by_id.get(a["record_id"])
        if not rec:
            continue
        v = alternative_view(a, rec, table)
        if v and v["exposure"] == x and v["outcome"] == y:
            alt_rows.append((a, v))

    def entry(v, kind, relation, alt=None):
        row = {"id": v["id"], "kind": kind, "relation": relation, "title": v["title"], "year": v["year"],
               "status": v["status"], "adjusted": adjusted_set(v),
               "acyclic": nx.is_directed_acyclic_graph(view_graph(v)),
               "n_variables": len(v["vars"]), "n_arrows": len(v["edges"])}
        if v is not base:
            row["vs_this_paper"] = compare_views(base, v)
        if alt:
            row.update(alternative={k: alt[k] for k in ("id", "author", "rationale", "citation", "status",
                                                          "created_at", "record_id", "base", "summary", "node") if k in alt})
        return row

    dags = [entry(base, "paper", "this paper")]
    dags += [entry(v, "paper", "same question") for v in same]
    dags += [entry(v, "alternative", "alternative" if a["record_id"] == record["id"] else "alternative for a paper with this question", a)
             for a, v in alt_rows]
    rel = sorted(related, key=lambda v: -len(set(v["vars"]) & set(base["vars"])))[:8]
    related_rows = [{**entry(v, "paper", "shared exposure" if v["exposure"] == x else "shared outcome"),
                     "question": {"exposure": v["exposure"], "outcome": v["outcome"]}} for v in rel]

    competitors = [base] + same + [v for _a, v in alt_rows]
    graphs = [view_graph(v) for v in competitors]
    sets = [{"from": v["id"], "label": "This paper's adjustment set" if v is base else f"Adjustment set of {v['title']}",
             "set": adjusted_set(v)} for v in competitors]
    seen = {json.dumps(s["set"]) for s in sets}
    every_desc = set().union(*(nx.descendants(g, x) for g in graphs if x in g and nx.is_directed_acyclic_graph(g)))
    candidates = [
        ("Union of all adjustment sets, minus descendants of the exposure" if len(graphs) > 1
         else "This paper's set, minus descendants of the exposure",
         sorted(set().union(*(set(s["set"]) for s in sets)) - every_desc - {x, y})),
        ("Parents of the exposure in " + ("this diagram" if len(graphs) == 1 else "any of these diagrams"),
         sorted(set().union(*(set(g.predecessors(x)) for g in graphs if x in g)) - every_desc - {x, y})),
    ]
    for label, cand in candidates:
        if json.dumps(cand) not in seen:
            sets.append({"from": None, "label": label, "set": cand})
            seen.add(json.dumps(cand))
    matrix = [[backdoor(g, x, y, s["set"]) for g in graphs] for s in sets]
    common = [s for s, row in zip(sets, matrix) if row and all(c["valid"] for c in row)]
    common.sort(key=lambda s: len(s["set"]))
    parents = [{"dag": v["id"], "set": sorted(set(g.predecessors(x)) - {y}) if x in g else []}
               for v, g in zip(competitors, graphs)]
    return {
        "question": {"exposure": x, "outcome": y},
        "dags": dags, "related": related_rows,
        "adjustment": {"dags": [d["id"] for d in dags], "sets": sets, "matrix": matrix,
                       "common": common[0] if common else None, "parents": parents},
    }


# ---------- knowledge updates ----------

def snapshot(views: List[dict], alpha_role: float = 1.0, alpha_edge: float = 1.0) -> dict:
    qn = quantum_nodes(views)
    roles = {}
    for name in {n for v in views for n in v["vars"]}:
        obs = role_observations(name, views)
        if obs:
            p = posterior([o for _, o in obs], COVARIATE_ROLES, alpha_role, intervals=False)
            roles[name] = {s: p["states"][s]["p"] for s in COVARIATE_ROLES} | {"_n": p["n_papers"]}
    edges = {}
    for pair in arrow_pairs(views):
        obs = edge_observations(pair, views)
        if obs:
            p = posterior([o for _, o in obs], EDGE_STATES, alpha_edge, intervals=False)
            edges["|".join(pair)] = {s: p["states"][s]["p"] for s in EDGE_STATES} | {"_n": p["n_papers"]}
    screens = {}
    for name in qn:
        for row in screen_variable(name, views)["pairs"]:
            screens[f"{name}|{row['a']['id']}|{row['b']['id']}"] = row["verdict"]
    effects = {f"{e['a']['id']}|{e['b']['id']}": e["kind"] for e in effect_conflicts(views)
               if e["kind"] in ("conflict", "inconsistent")}
    return {"quantum": qn, "roles": roles, "edges": edges, "screens": screens, "effects": effects,
            "n_papers": len(views)}


def _top(dist: dict, states) -> Tuple[str, float]:
    s = max(states, key=lambda k: dist[k])
    return s, dist[s]


def diff(before: dict, after: dict, new: Optional[dict] = None) -> List[dict]:
    """Knowledge updates between two snapshots. new: the view that was added, if one was."""
    events = []
    for name, info in after["quantum"].items():
        old = before["quantum"].get(name)
        if not old:
            why = []
            if len(info["roles"]) > 1:
                why.append("roles: " + ", ".join(r.replace("_", " ") for r in info["roles"]))
            if info["reverse"]:
                why.append("arrows both ways with " + ", ".join(info["reverse"]))
            events.append({"type": "new_quantum", "variable": name,
                           "text": f"{name} became a Quantum Node ({'; '.join(why)})."})
            continue
        added = sorted(set(info["roles"]) - set(old["roles"]))
        if added:
            events.append({"type": "new_role", "variable": name,
                           "text": f"{name} gained the role {', '.join(r.replace('_', ' ') for r in added)}."})
        rev = sorted(set(info["reverse"]) - set(old["reverse"]))
        if rev:
            events.append({"type": "new_reverse", "variable": name,
                           "text": f"Papers now draw arrows both ways between {name} and {', '.join(rev)}."})
    labels = lambda key: dict(zip(EDGE_STATES, (f"{key.split('|')[0]} → {key.split('|')[1]}",
                                                f"{key.split('|')[1]} → {key.split('|')[0]}", "no arrow")))
    for key, dist in after["edges"].items():
        old = before["edges"].get(key)
        if not old or old["_n"] < 1:
            continue
        lab = labels(key)
        if new:
            a, b = key.split("|")
            state = edge_state(new, a, b)
            if state:
                mine = max(state, key=state.get)
                was, was_p = _top(old, EDGE_STATES)
                if mine != "none" and was != mine and was_p >= 0.5 and old[mine] < 0.34:
                    events.append({"type": "challenge", "pair": [a, b],
                                   "text": f"Challenges an assumption: this paper draws {lab[mine]}, while earlier "
                                           f"papers mostly recorded {lab[was]} (P = {was_p:.2f})."})
        for s in ("forward", "backward"):
            if abs(dist[s] - old[s]) >= SHIFT:
                events.append({"type": "shift", "pair": key.split("|"),
                               "text": f"P({lab[s]}) moved from {old[s]:.2f} to {dist[s]:.2f} ({dist['_n']} papers)."})
    for name, dist in after["roles"].items():
        old = before["roles"].get(name)
        if not old:
            continue
        if new and name in new["vars"]:
            cov = [r for r in new["vars"][name]["roles"] if r in COVARIATE_ROLES]
            was, was_p = _top(old, COVARIATE_ROLES)
            for r in cov:
                if r != was and was_p >= 0.5 and old[r] < 0.25:
                    events.append({"type": "challenge", "variable": name,
                                   "text": f"Challenges an assumption: {name} is a {r.replace('_', ' ')} here, while "
                                           f"earlier papers mostly recorded a {was.replace('_', ' ')} (P = {was_p:.2f})."})
        for r in COVARIATE_ROLES:
            if abs(dist[r] - old[r]) >= SHIFT:
                events.append({"type": "shift", "variable": name,
                               "text": f"P({name} is a {r.replace('_', ' ')}) moved from {old[r]:.2f} to {dist[r]:.2f}."})
    for key, verdict in after["screens"].items():
        if verdict == "candidate" and before["screens"].get(key) != "candidate":
            name = key.split("|")[0]
            events.append({"type": "candidate", "variable": name,
                           "text": f"A pair of papers now passes the disagreement screen for {name}."})
    for key, kind in after["effects"].items():
        if before["effects"].get(key) != kind:
            events.append({"type": "effect", "text": f"Reported effects {'point in opposite directions' if kind == 'conflict' else 'disagree on whether there is an effect'} for the same question."})
    order = {"challenge": 0, "candidate": 1, "effect": 2, "new_quantum": 3, "new_role": 4, "new_reverse": 5, "shift": 6}
    events.sort(key=lambda e: order.get(e["type"], 9))
    return events


def _when(rec: dict) -> str:
    return rec.get("approved_at") or rec.get("created_at") or ""


def timeline(records: List[dict], table: dict, alternatives: List[dict]) -> dict:
    """Replay the dataset in approval order and list what each new paper or proposal changed."""
    def build():
        cal = calibration_for(records, table)
        ar, ae = cal["role"]["alpha"], cal["arrow"]["alpha"]
        ordered = sorted(records, key=_when)
        steps, views = [], []
        before = snapshot([], ar, ae)
        for rec in ordered:
            view = paper_view(rec, table)
            views.append(view)
            after = snapshot(views, ar, ae)
            steps.append({"kind": "paper", "at": _when(rec), "record": ref(view),
                          "events": diff(before, after, view)})
            before = after
        for a in alternatives:
            base = next((r for r in records if r["id"] == a["record_id"]), None)
            text = f"{a['author']['name']} ({a['author']['perspective']}) proposed an alternative diagram"
            if a.get("variables"):
                text += " changing " + ", ".join(a["variables"])
            steps.append({"kind": "alternative", "at": a["created_at"], "alternative": {
                "id": a["id"], "record_id": a["record_id"], "status": a["status"],
                "title": (base or {}).get("paper", {}).get("title") or a.get("base", {}).get("title")},
                "events": [{"type": "alternative", "text": text + "."}]})
        steps.sort(key=lambda s: s["at"], reverse=True)
        return {"steps": steps, "alpha": {"role": ar, "arrow": ae}}
    fp = _fingerprint([(r["id"], _when(r), r["dag"]) for r in records], table,
                      [(a["id"], a["status"]) for a in alternatives])
    return _cached("tl" + fp, build)


def impact(record: dict, approved: List[dict], table: dict) -> dict:
    """What adding this paper does (or did) to the dataset's Quantum Nodes and probabilities."""
    others = [r for r in approved if r["id"] != record["id"]]
    cal = calibration_for(others + [record], table)
    ar, ae = cal["role"]["alpha"], cal["arrow"]["alpha"]
    views = views_for(others, table)
    view = paper_view(record, table)
    events = diff(snapshot(views, ar, ae), snapshot(views + [view], ar, ae), view)
    return {"record": ref(view), "events": events, "compared_with": len(others),
            "approved": record.get("status") == "approved"}


# ---------- one record against the rest: potential disagreements and opposite arrows ----------

def _edge_details(rec: dict, table: dict) -> Dict[Tuple[str, str], List[dict]]:
    """Each arrow of a record in merged names, with the paper's own labels, origin and quote."""
    nodes = {n["id"]: n for n in rec["dag"]["nodes"]}
    roles = {i: n.get("role") for i, n in nodes.items()}
    canon = {i: export.canonical_for(n.get("label") or i, n.get("role", "other"), table) for i, n in nodes.items()}
    out: Dict[Tuple[str, str], List[dict]] = {}
    for e in rec["dag"]["edges"]:
        s, t = canon.get(e["source"]), canon.get(e["target"])
        if not s or not t or s == t:
            continue
        origin = edge_origin(e, roles)
        out.setdefault((s, t), []).append({
            "source_label": nodes[e["source"]].get("label") or e["source"],
            "target_label": nodes[e["target"]].get("label") or e["target"],
            "origin": origin, "origin_label": export_origin(origin),
            "quote": e.get("quote", "") if origin == "extracted" else ""})
    return out


def record_disagreements(record: dict, records: List[dict], table: dict) -> dict:
    """How this paper differs from the others: strict flags, screened differences and opposite arrows."""
    others = [r for r in records if r["id"] != record["id"]]
    base = paper_view(record, table)
    views = {r["id"]: paper_view(r, table) for r in others}
    by_id = {r["id"]: r for r in others}

    # The strict screen (Network › Potential disagreement) over this paper and the approved papers.
    with_this = [record] + others
    net = export.network(with_this)
    strict = []
    for n in net["nodes"]:
        for d in n.get("disagreements") or []:
            if record["id"] in (d["a"], d["b"]):
                other = d["b"] if d["a"] == record["id"] else d["a"]
                if other in views:
                    strict.append({"variable": n["id"], "paper": ref(views[other]),
                                   "differences": d["differences"], "shared_data": d.get("shared_data", [])})

    # Every difference about this paper's variables, classified by the context-aware screen.
    screened = []
    for name in sorted(base["vars"]):
        for v in views.values():
            if name in v["vars"]:
                row = screen_pair(name, base, v)
                if row:
                    screened.append({"variable": name, "paper": ref(v), "verdict": row["verdict"],
                                     "label": row["label"], "parts": row["parts"], "context": row["context"]})
    screened.sort(key=lambda r: (-_RANK[r["verdict"]], r["variable"], r["paper"]["title"]))

    # Arrows another paper draws the other way.
    mine = _edge_details(record, table)
    opposite = []
    for (s, t), details in sorted(mine.items()):
        rows = []
        for oid, v in views.items():
            if (t, s) not in v["edges"]:
                continue
            check = screen_pair(s, base, v)
            part = next((p for p in (check or {}).get("parts", []) if p.get("arrow") in ([s, t], [t, s])), None)
            rows.append({"paper": ref(v), "theirs": _edge_details(by_id[oid], table).get((t, s), []),
                         "verdict": part["verdict"] if part else "unverified",
                         "reason": part["reason"] if part else "",
                         "context": context(base, v)})
        if rows:
            rows.sort(key=lambda r: -_RANK[r["verdict"]])
            opposite.append({"arrow": [s, t], "this": details, "others": rows})
    counts = {v: sum(r["verdict"] == v for r in screened) for v in VERDICTS}
    return {"record": ref(base), "strict": strict, "screened": screened, "screened_counts": counts,
            "opposite": opposite, "compared_with": len(others), "verdict_labels": VERDICT_LABEL}
