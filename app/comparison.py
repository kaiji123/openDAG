"""Conservative screening of potential disagreements across approved papers.

Different roles or opposite arrows alone are descriptive. A review flag additionally
requires matching study metadata, two paper excerpts and the same variable name in both papers
(a merged name can hide two different variables). Pairs drawing on the same cohort are flagged
with shared_data: they disagree about assumptions, but they are not independent evidence.
No evidence is pooled.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import re



def normalized(value):
    value = " ".join(str(value or "").casefold().split()).strip(" .")
    if value in {"", "na", "n/a", "unknown", "not reported", "not stated", "unspecified", "other"}:
        return ""
    return value


def context(record):
    study = record.get("study") or {}
    exposure = study.get("exposure") or {}
    outcome = study.get("outcome") or {}
    return {name: normalized(value) for name, value in (
        ("exposure", exposure.get("name")), ("outcome", outcome.get("name")),
        ("exposure definition", exposure.get("definition")), ("outcome definition", outcome.get("definition")),
        ("population", study.get("population")), ("design", study.get("study_design")),
        ("follow-up", study.get("follow_up")),
    )}


DEMONYMS = {"french": "france", "british": "uk", "english": "england", "danish": "denmark", "swedish": "sweden",
            "dutch": "netherlands", "german": "germany", "spanish": "spain", "italian": "italy", "japanese": "japan",
            "chinese": "china", "korean": "korea", "canadian": "canada", "american": "usa", "taiwanese": "taiwan",
            "norwegian": "norway", "finnish": "finland", "australian": "australia"}
POPULATION_STOP = {"in", "the", "from", "of", "and", "a", "an", "with", "at", "who", "were", "was"}


def _population_words(text):
    words = (DEMONYMS.get(w, w) for w in re.findall(r"[a-z0-9]+", text))
    return frozenset(w for w in words if w not in POPULATION_STOP)


def _years(text):
    m = re.fullmatch(r"(?:median |mean |up to )?(\d+(?:\.\d+)?)\s*(years?|yrs?|months?|weeks?|days?)", text)
    if not m:
        return None
    unit = m.group(2)
    return float(m.group(1)) / (1 if unit.startswith("y") else 12 if unit.startswith("m") else 52 if unit.startswith("w") else 365)


def same_value(field, x, y):
    """Exact match, except that a follow-up of the same length and a population described with the
    same words (in any order, with demonyms read as countries) count as the same."""
    if x == y:
        return True
    if field == "follow-up":
        dx, dy = _years(x), _years(y)
        return bool(dx and dy and abs(dx - dy) <= 0.05 * max(dx, dy))
    if field == "population":
        wx, wy = _population_words(x), _population_words(y)
        return bool(wx) and wx == wy
    return False


def compare_context(a, b):
    left, right = context(a), context(b)
    missing = [k for k in left if not left[k] or not right[k]]
    different = [k for k in left if k not in missing and not same_value(k, left[k], right[k])]
    duplicate = a["id"] == b["id"] or any(
        normalized(a["paper"].get(key)) and normalized(a["paper"].get(key)) == normalized(b["paper"].get(key))
        for key in ("pmcid", "doi", "pmid"))
    return {"missing": missing, "different": different, "duplicate": duplicate,
            "approved": all(r.get("status") == "approved" for r in (a, b))}


FILLER = {"level", "levels", "status", "score", "total", "use", "history", "of", "the", "at", "baseline",
          "self", "reported", "and", "or", "in"}


def name_tokens(label):
    """Words that carry the meaning of a variable name: no units, brackets or filler."""
    text = re.sub(r"\(.*?\)", " ", str(label or "").casefold())
    return frozenset(w for w in re.findall(r"[a-z0-9]+", text) if w not in FILLER)


def same_name(left, right):
    """Do two papers name a merged variable the same way? "Smoking" and "smoking status" do;
    "Sleep duration" and "Sleep quality" do not, so a disagreement between them may be a bad merge."""
    left = {name_tokens(x) for x in ([left] if isinstance(left, str) else left)}
    right = {name_tokens(x) for x in ([right] if isinstance(right, str) else right)}
    return bool(left & right)


def _supported_role(item):
    if item["source"] != "paper":
        return False
    role, label, text = item["role"], item["label"], item.get("snippet") or ""
    if role not in ("confounder", "mediator", "collider") or not label.strip():
        return False
    return bool(re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", text, re.I)
                and re.search(r"\b" + role + r"s?\b", text, re.I)
                and not re.search(r"\b(?:not|never|no|neither|without|unlikely)\b", text, re.I))


def annotate(records, nodes, links):
    """Group by complete context before comparing. Preserve minority pairs and their IDs."""
    groups = defaultdict(list)
    loose = ("population", "follow-up")   # compared pairwise with same_value below
    for rec in records:
        ctx = context(rec)
        if rec.get("status") == "approved" and all(ctx.values()):
            groups[tuple(v for k, v in ctx.items() if k not in loose)].append(rec)
    by_id = {n["id"]: n for n in nodes}
    for n in nodes:
        n["disagreements"] = []
    if not any(len(group) > 1 for group in groups.values()):
        return
    roles, arrows = defaultdict(lambda: defaultdict(set)), defaultdict(set)
    names = defaultdict(lambda: defaultdict(set))   # paper -> variable -> its own labels
    for node in nodes:
        for p in node["papers"]:
            for item in p["evidence"]:
                names[p["id"]][node["id"]].add(item["label"])
                if _supported_role(item):
                    roles[p["id"]][node["id"]].add(item["role"])
    for link in links:
        if link["has_reverse"]:
            for src in link["sources"]:
                if src["origin"] == "extracted" and src["quote"].strip():
                    arrows[src["id"]].add((link["source"], link["target"]))
    from .ancestry import shared_data
    alike = lambda i, j, var: same_name(names[i][var], names[j][var])
    for group in groups.values():
        for a, b in combinations(group, 2):
            check = compare_context(a, b)
            if check["duplicate"] or check["different"]:
                continue
            i, j = a["id"], b["id"]
            reasons = defaultdict(list)
            for var in sorted(roles[i].keys() & roles[j].keys()):
                ra, rb = roles[i][var], roles[j][var]
                if ra.isdisjoint(rb) and alike(i, j, var):
                    reasons[var].append(" / ".join(sorted(ra)) + " vs " + " / ".join(sorted(rb)))
            for x, y in sorted(arrows[i]):
                if ((y, x) in arrows[j] and (y, x) not in arrows[i] and (x, y) not in arrows[j]
                        and alike(i, j, x) and alike(i, j, y)):
                    for var in (x, y):
                        reasons[var].append(f"{x} → {y} vs {y} → {x}")
            for var, differences in reasons.items():
                by_id[var]["disagreements"].append({"a": i, "b": j, "differences": differences,
                                                    "shared_data": shared_data(a, b)})


def ppi_effect_pair(records, nodes):
    """Curated comparison of two published cohort estimates for PPI use and diabetes."""
    contrasts = (
        ("10.1097/md.0000000000004195", "0.80", "0.73-0.88"),
        ("10.1111/bcp.15182", "1.69", "1.36-2.10"),
    )
    pair = []
    for doi, estimate, interval in contrasts:
        for record in records:
            effect = (record.get("study") or {}).get("reported_effect") or {}
            if (record.get("status") == "approved" and (record["paper"].get("doi") or "").lower() == doi
                    and effect.get("measure") == "HR" and effect.get("adjusted")
                    and effect.get("value") == estimate and effect.get("ci") == interval):
                pair.append(record["id"])
                break
    if len(pair) == 2:
        for node in nodes:
            exposed = {p["id"] for p in node["papers"] if "exposure" in p["roles"]}
            if exposed.issuperset(pair):
                node["effect_pair"] = {"a": pair[0], "b": pair[1], "summary":
                    "PPI use and new diabetes showed opposite associations. The Taiwanese upper GI disease "
                    "cohort reported an adjusted HR of 0.80 (95% CI 0.73–0.88). The Rotterdam cohort "
                    "reported 1.69 (1.36–2.10). The populations, prescription windows and diabetes definitions differ."}
