# SQLite backups and review history

OpenDAG uses one SQLite file at `DB_PATH`. On Render Free the local file can disappear
on restart. Startup restores the committed dataset only. Before redeploying, use the
[backup and restore commands](../README.md#deployment) to preserve drafts and edits.

## Optional scheduled backups

Run from a trusted computer with persistent storage and the repository dependencies installed.
For example, with `ADMIN_TOKEN` set in the job environment, this cron entry downloads a backup nightly.

```cron
15 2 * * * cd /srv/openDAG && .venv/bin/python -m scripts.snapshot /private/opendag --server https://opendag.onrender.com --keep 30
```

The job writes a private file, checks the JSON and revision sequence, then rotates its own older
files. Empty exports fail before rotation. Monitor the job exit status and the age of the latest file.
Protect backup storage because drafts and historical edits can contain sensitive material.
Test recovery by setting `DB_PATH` to a new file, then running
`python -m scripts.snapshot --import-empty /path/to/backup.json`. Compare counts, history and mappings.
For a direct local backup, omit `--server` and set `DB_PATH` to the source file.
Application exports omit rate limits, cached responses, job state and spend entries. Keep the Upstash
budget ledger configured on hosted deployments.

## Review access and conflicts

Set a separate `REVIEW_TOKEN` to restrict record saves and approvals. The web editor sends it as
`X-Review-Token` over HTTPS. An unset value keeps the public demo editable. This shared credential
does not identify individuals. Use `ADMIN_TOKEN` separately for backups, restores and variable splits.
Records, drafts and their revision histories remain readable.

The editor sends the record revision on save and approval. A stale edit returns HTTP 409.
The history endpoint `GET /api/records/{id}/revisions` returns chronological saved diagrams,
decisions and actions. History starts when a record enters this storage version. Older pre-edit
snapshots remain in `original_dag` when available. Public JSONL exports carry only the current DAG
and existing audit metadata.

## Future PostgreSQL migration

The MVP runs on SQLite. The [PostgreSQL prototype](postgresql.patch) is an inactive
patch based on commit `833cd9f`. It is also saved locally on `future/postgresql`.
The patch preserves the optional connection pool, shared queries, revision locking,
snapshot import and storage tests. It requires no setup while testing SQLite.

When ready, try the patch on a separate branch in a clean checkout. Skip the patch
steps if you are already using the prototype branch.

```sh
git switch -c trial/postgresql
git apply --check docs/postgresql.patch
git apply docs/postgresql.patch
python -m pip install -r requirements-postgres.txt
```

Set `TEST_POSTGRES_URL` to a disposable database that permits creating test schemas.
Run `python -m pytest -q tests/test_storage.py`. Reconcile any changes made to
storage since the patch was saved before planning a production cutover.

For a migration rehearsal, leave `DATABASE_URL` unset and use `python -m scripts.snapshot`
to back up the SQLite file as described above. Then set `DATABASE_URL` to a fresh test
database and run `python -m scripts.snapshot --import-empty /path/to/backup.json`
before starting the app. Check drafts, approvals, mappings and revision history, then
restart and check again. Keep the original SQLite file. The app snapshot excludes
the local spend ledger, rate limits and caches. The prototype uses optional Python
dependencies that would also need to be installed in a future deployment image.
