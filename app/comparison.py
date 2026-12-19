"""Conservative screening of potential disagreements across approved papers.

Different roles or opposite arrows alone are descriptive. A review flag additionally
requires matching study metadata and two paper excerpts. No evidence is pooled.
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


def compare_context(a, b):
    left, right = context(a), context(b)
    missing = [k for k in left if not left[k] or not right[k]]
    different = [k for k in left if k not in missing and left[k] != right[k]]
    duplicate = a["id"] == b["id"] or any(
        normalized(a["paper"].get(key)) and normalized(a["paper"].get(key)) == normalized(b["paper"].get(key))
        for key in ("pmcid", "doi", "pmid"))
    return {"missing": missing, "different": different, "duplicate": duplicate,
            "approved": all(r.get("status") == "approved" for r in (a, b))}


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
    for rec in records:
        key = tuple(context(rec).values())
        if rec.get("status") == "approved" and all(key):
            groups[key].append(rec)
    by_id = {n["id"]: n for n in nodes}
    for n in nodes:
        n["disagreements"] = []
    if not any(len(group) > 1 for group in groups.values()):
        return
    roles, arrows = defaultdict(lambda: defaultdict(set)), defaultdict(set)
    for node in nodes:
        for p in node["papers"]:
            for item in p["evidence"]:
                if _supported_role(item):
                    roles[p["id"]][node["id"]].add(item["role"])
    for link in links:
        if link["has_reverse"]:
            for src in link["sources"]:
                if src["origin"] == "extracted" and src["quote"].strip():
                    arrows[src["id"]].add((link["source"], link["target"]))
    for group in groups.values():
        for a, b in combinations(group, 2):
            if compare_context(a, b)["duplicate"]:
                continue
            i, j = a["id"], b["id"]
            reasons = defaultdict(list)
            for var in sorted(roles[i].keys() & roles[j].keys()):
                ra, rb = roles[i][var], roles[j][var]
                if ra.isdisjoint(rb):
                    reasons[var].append(" / ".join(sorted(ra)) + " vs " + " / ".join(sorted(rb)))
            for x, y in sorted(arrows[i]):
                if (y, x) in arrows[j] and (y, x) not in arrows[i] and (x, y) not in arrows[j]:
                    for var in (x, y):
                        reasons[var].append(f"{x} → {y} vs {y} → {x}")
            for var, differences in reasons.items():
                by_id[var]["disagreements"].append({"a": i, "b": j, "differences": differences})
