"""Audit schema 1.0 records for confounder roles inferred from adjustment alone (see app/audit.py).

Dry run by default: prints every correction and the Quantum Nodes the audit would remove, and writes
nothing. With --apply it saves the corrected records (each keeps its pre-audit diagram and log in
role_audit). Then run scripts.export_dataset to update data/opendag.jsonl.

Usage: python -m scripts.audit_roles [--apply]
"""
import copy
import sys

from app import audit, db, export, pipeline


def multi_role(records) -> set:
    """Variables with more than one known causal role across papers (the "Multiple roles" filter)."""
    return {n["id"] for n in export.network(records)["nodes"]
            if len(set(n["role_counts"]) - {"unknown", "other"}) > 1}


if __name__ == "__main__":
    apply = "--apply" in sys.argv
    records = db.list_records()
    before = multi_role([r for r in records if r["status"] == "approved"])
    audited, total = [], 0
    for rec in records:
        trial = copy.deepcopy(rec)
        fixes = audit.audit_roles(trial)
        if not fixes:
            continue
        total += len(fixes)
        audited.append(trial)
        print(f"{rec['id']} {len(fixes):3d} role(s) → unknown   {rec['paper'].get('title', '')[:70]}")
        for f in fixes:
            print(f"      {f['label']}: {f['reason']}  “{f['snippet'][:80]}”")
    changed = {r["id"]: r for r in audited}
    after = multi_role([changed.get(r["id"], r) for r in records if r["status"] == "approved"])
    print(f"\n{total} corrections in {len(audited)} of {len(records)} records.")
    print(f"Multiple-roles variables: {len(before)} before, {len(after)} after.")
    for name in sorted(before - after):
        print(f"  no longer multiple roles: {name}")
    if not apply:
        print("\nDry run: nothing written. Re-run with --apply to save.")
        sys.exit(0)
    for rec in audited:
        pipeline._refresh_derived(rec)
        db.save_record(rec, action="role audit", expected=rec.get("revision", 1))
    print(f"\nSaved {len(audited)} records. Run python -m scripts.export_dataset to update data/opendag.jsonl.")
