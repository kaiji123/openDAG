"""Full backup and restore, for hosts whose disk is wiped on redeploy (Render's free plan).

data/opendag.jsonl only carries approved records, without their pre-edit snapshots. A backup carries
every record in full (drafts, original_dag, role_audit), the variable-name mappings, including
reviewer splits, and every proposed alternative (rejected ones too). It leaves out the rate-limit
log, which holds visitors' IP addresses.

Restore runs after startup has re-imported the committed dataset, so it merges: a backed-up record
replaces the current copy, except that an approved record is never replaced by an older draft of itself.
"""
from __future__ import annotations

import time

from . import alternatives, canonical, db

FORMAT = 1


def make() -> dict:
    mappings = sorted(canonical.lookup_all().values(), key=lambda r: r["raw_key"])
    return {
        "format": FORMAT,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "records": db.list_records(),
        "mappings": [{"label": m["raw_label"], "canonical": m["canonical"], "mesh": m.get("mesh"),
                      "mesh_id": m.get("mesh_id"), "source": m.get("source"), "previous": m.get("previous")}
                     for m in mappings],
        "alternatives": alternatives.list_all(include_rejected=True),
    }


def restore(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("Not an OpenDAG backup (unknown format).")
    restored, kept = 0, []
    for rec in data.get("records") or []:
        if not isinstance(rec, dict) or not rec.get("id") or "dag" not in rec or "paper" not in rec:
            raise ValueError("Backup contains a malformed record.")
        current = db.get_record(rec["id"])
        if current and current.get("status") == "approved" and rec.get("status") != "approved":
            kept.append(rec["id"])   # approved since the backup was taken: keep the approval
            continue
        db.save_record(rec)
        restored += 1
    rows = [m for m in data.get("mappings") or [] if m.get("label") and m.get("canonical")]
    current = canonical.lookup_all()
    # A reviewer's split always wins; otherwise keep what this server already has.
    canonical._save([m for m in rows if m.get("source") == "review" or canonical.key(m["label"]) not in current])
    alts = alternatives.import_alternatives(rows=data.get("alternatives") or [])
    return {"records": restored, "kept_newer_approval": kept, "mappings": len(rows), "alternatives": alts}
