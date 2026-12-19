"""Download a full backup from a running OpenDAG, or restore one into it.

Render's free plan wipes the disk on every redeploy. Take a backup before deploying and restore it after:

    ADMIN_TOKEN=... python -m scripts.backup download https://opendag.onrender.com backup.json
    ADMIN_TOKEN=... python -m scripts.backup restore  https://opendag.onrender.com backup.json

The backup holds every record in full (drafts and pre-edit snapshots too) and the variable-name
mappings. Keep it out of git: it can contain unreviewed drafts.
"""
import json
import os
import sys

import httpx

if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("download", "restore"):
        sys.exit(__doc__)
    action, base, path = sys.argv[1], sys.argv[2].rstrip("/"), sys.argv[3]
    token = os.environ.get("ADMIN_TOKEN")
    if not token:
        sys.exit("Set ADMIN_TOKEN in the environment.")
    headers = {"X-Admin-Token": token}
    if action == "download":
        r = httpx.get(f"{base}/api/admin/backup", headers=headers, timeout=120)
        r.raise_for_status()
        data = r.json()
        with open(path, "w") as f:
            json.dump(data, f)
        drafts = sum(rec.get("status") == "draft" for rec in data["records"])
        print(f"Saved {len(data['records'])} records ({drafts} drafts) and {len(data['mappings'])} mappings to {path}")
    else:
        with open(path) as f:
            data = json.load(f)
        r = httpx.post(f"{base}/api/admin/restore", headers=headers, json=data, timeout=120)
        r.raise_for_status()
        print(r.json())
