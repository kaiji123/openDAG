"""Audit schema 1.0 records for causal roles inferred from adjustment alone.

Schema 1.0 extraction labelled every adjusted covariate a "confounder". Schema 1.1 keeps a confounder
role only when the paper's own passage names the variable and calls it a confounder
(graph.confounder_supported). This applies the same rule to 1.0 records, using the stored snippet
because the paper text is not kept.

Each audited record keeps the diagram as it was (role_audit.dag_before) and one log entry per
correction. Running it twice changes nothing. AI-suggested nodes are left alone: they are already
marked as suggestions.
"""
from __future__ import annotations

import copy
import time
from typing import List

from . import graph

RULE = "1.1 confounder rule: the passage must name the variable and call it a confounder"


def audit_roles(rec: dict) -> List[dict]:
    """Correct unsupported confounder roles in place. Returns this run's corrections (empty if none)."""
    if rec.get("schema_version") != "1.0" or rec.get("role_audit"):
        return []
    before = copy.deepcopy(rec["dag"])
    corrections = []
    for n in rec["dag"]["nodes"]:
        if n.get("role") != "confounder" or n.get("ai_suggested"):
            continue
        if graph.confounder_supported(n.get("label"), n.get("snippet")):
            continue
        n["role"] = "unknown"
        corrections.append({
            "node": n["id"], "label": n.get("label"), "from": "confounder", "to": "unknown",
            "adjusted": bool(n.get("adjusted")), "snippet": n.get("snippet") or "",
            "reason": "adjustment only" if n.get("adjusted") else "no passage calls it a confounder",
        })
    if corrections:
        rec["role_audit"] = {"rule": RULE, "audited_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                             "dag_before": before, "corrections": corrections}
    return corrections
