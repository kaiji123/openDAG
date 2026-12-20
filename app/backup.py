"""Consistent record, revision and mapping backups for SQLite.

No request IPs, service credentials, spend ledger or response cache are exported.
"""
from __future__ import annotations

import time

from . import arrow_review, canonical, db, mechanisms, quantum, target_trial

FORMAT = 2


def make() -> dict:
    with db.transaction(write=False):
        mappings = sorted(canonical.lookup_all().values(), key=lambda r: r["raw_key"])
        records = db.list_records()
        return {
            "format": FORMAT,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "records": records,
            "perspectives": quantum.entries(),
            "arrow_reviews": arrow_review.all_reviews(),
            "variable_tags": mechanisms.history(),
            "target_trials": target_trial.history(),
            "history": {r["id"]: db.revisions(r) for r in records},
            "mappings": [{"label": m["raw_label"], "canonical": m["canonical"], "mesh": m.get("mesh"),
                          "mesh_id": m.get("mesh_id"), "source": m.get("source"), "previous": m.get("previous")}
                         for m in mappings],
        }


def validate(data):
    if not isinstance(data, dict) or data.get("format") not in (1, FORMAT):
        raise ValueError("Not an OpenDAG backup (unknown format).")
    if not isinstance(data.get("records"), list) or not isinstance(data.get("mappings"), list):
        raise ValueError("Expected record and mapping lists.")
    seen = set()
    for rec in data["records"]:
        if (not isinstance(rec, dict) or not isinstance(rec.get("id"), str) or not rec["id"]
                or rec["id"] in seen or not isinstance(rec.get("paper"), dict)
                or rec.get("status") not in ("approved", "draft") or not _diagram(rec.get("dag"))):
            raise ValueError("Backup contains a malformed or duplicate record.")
        seen.add(rec["id"])
        if data["format"] == FORMAT:
            histories = data.get("history")
            rows = histories.get(rec["id"]) if isinstance(histories, dict) else None
            if (not isinstance(rows, list) or not rows or len(rows) != rec.get("revision", 1)
                    or any(not isinstance(row, dict) or row.get("version") != i or not _diagram(row.get("dag"))
                           for i, row in enumerate(rows, 1))
                    or rows[-1] != db._snapshot(rec)):
                raise ValueError("Incomplete revision history for " + rec["id"])
    for row in data["mappings"]:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                                for k in ("label", "canonical")):
            raise ValueError("Malformed variable mapping.")


def _diagram(dag):
    return isinstance(dag, dict) and all(isinstance(dag.get(k), list) for k in ("nodes", "edges"))


def restore(data: dict) -> dict:
    validate(data)
    restored, kept = 0, []
    with db.transaction():
        for rec in data["records"]:
            current = db.get_record(rec["id"])
            if current and current["status"] == "approved" and rec["status"] != "approved":
                kept.append(rec["id"])
                continue
            history = data["history"][rec["id"]] if data["format"] == FORMAT else None
            db.save_record(dict(rec), action="restore", history=history)
            restored += 1
        current = canonical.lookup_all()
        rows = [m for m in data["mappings"] if m.get("source") == "review" or canonical.key(m["label"]) not in current]
        canonical._save(rows)
        quantum.restore(data.get("perspectives", []), data.get("history", {}), kept)
        reviews = arrow_review.import_reviews(rows=data.get("arrow_reviews") or [])
        mechanisms.import_tags(rows=data.get("variable_tags") or [])
        target_trial.import_specs(rows=data.get("target_trials") or [])
    return {"records": restored, "kept_newer_approval": kept, "mappings": len(rows), "arrow_reviews": reviews}
