"""Freeze a versioned release of the open dataset, ready for a DOI.

Usage:
  python -m scripts.export_dataset              # first, so data/ holds the current approved records
  python -m scripts.release 1.2.0 --notes "Arrow reviews for the coffee papers"
  python -m scripts.release --check             # verify data/ against the latest manifest

Writes data/releases/<version>/manifest.json (SHA-256 of every data file and of every record, counts,
schema version) and adds a section to data/CHANGELOG.md listing records added, changed and removed
since the previous release. CITATION.cff and .zenodo.json carry the version, so Zenodo's GitHub
integration can mint a DOI for the tagged release. Git tags are left to the maintainer: the script
prints the command. Nothing is downloaded and no record is edited.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RELEASES = DATA / "releases"
CHANGELOG = DATA / "CHANGELOG.md"
# What a release contains. Derived files (screen reports, the methods scan) are included because the
# app reads them; the release pins exactly what readers of that version saw.
INCLUDE = ["opendag.jsonl", "variable_mappings.json", "arrow_reviews.jsonl", "variable_tags.json", "target_trials.json", "citation_index.json",
           "source_review.json", "cases/*.json", "validation/*.json", "dags/*"]
VERSION = re.compile(r"^\d+\.\d+\.\d+$")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(data: Path = DATA) -> dict:
    out = {}
    for pattern in INCLUDE:
        for p in sorted(data.glob(pattern)):
            if p.is_file():
                out[p.relative_to(data).as_posix()] = {"sha256": sha256(p), "bytes": p.stat().st_size}
    return out


def records(data: Path = DATA) -> dict:
    """Each approved record's id → a hash of its canonical JSON, and its title."""
    path = data / "opendag.jsonl"
    out = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                body = json.dumps(rec, sort_keys=True, ensure_ascii=False).encode()
                out[rec["id"]] = {"sha256": hashlib.sha256(body).hexdigest(), "title": rec["paper"].get("title") or rec["id"]}
    return out


def latest(releases: Path = RELEASES):
    found = []
    for m in releases.glob("*/manifest.json"):
        v = m.parent.name
        if VERSION.match(v):
            found.append((tuple(int(x) for x in v.split(".")), m))
    return json.loads(max(found)[1].read_text()) if found else None


def diff(before, after):
    old, new = (before or {}).get("records", {}), after
    return {"added": sorted(set(new) - set(old)), "removed": sorted(set(old) - set(new)),
            "changed": sorted(k for k in set(new) & set(old) if new[k]["sha256"] != old[k]["sha256"])}


def changelog_section(version, date, changes, recs, previous, notes, counts):
    title = lambda k: recs.get(k, previous.get("records", {}).get(k, {}) if previous else {}).get("title", k)
    lines = [f"## {version} ({date})", ""]
    if notes:
        lines += [notes, ""]
    lines.append(f"{counts['records']} approved records, {counts['arrow_reviews']} arrow reviews, "
                 f"{counts['variable_mappings']} variable-name mappings.")
    if previous:
        lines.append(f"Compared with {previous['version']}:")
    for key, label in (("added", "Added"), ("changed", "Changed"), ("removed", "Removed")):
        if changes[key]:
            lines += ["", f"{label}:"] + [f"- `{k}` {title(k)}" for k in changes[key]]
    if previous and not any(changes.values()):
        lines += ["", "No record changed."]
    return "\n".join(lines) + "\n"


def count_lines(path: Path) -> int:
    return sum(1 for line in path.read_text().splitlines() if line.strip()) if path.is_file() else 0


def write_citation(version, date, root: Path = ROOT):
    cff = root / "CITATION.cff"
    text = cff.read_text() if cff.is_file() else (
        "cff-version: 1.2.0\n"
        "message: \"If you use the OpenDAG dataset, please cite it as below.\"\n"
        "title: \"OpenDAG: an open dataset of causal diagrams reconstructed from epidemiology papers\"\n"
        "type: dataset\n"
        "authors:\n  - name: \"OpenDAG contributors\"\n"
        "license: CC-BY-4.0\n"
        "repository-code: \"https://github.com/kaiji123/openDAG\"\n"
        "version: \"0.0.0\"\ndate-released: \"1970-01-01\"\n")
    text = re.sub(r'(?m)^version: .*$', f'version: "{version}"', text)
    text = re.sub(r'(?m)^date-released: .*$', f'date-released: "{date}"', text)
    cff.write_text(text)
    zen = root / ".zenodo.json"
    meta = json.loads(zen.read_text()) if zen.is_file() else {
        "title": "OpenDAG: an open dataset of causal diagrams reconstructed from epidemiology papers",
        "upload_type": "dataset", "license": "cc-by-4.0", "creators": [{"name": "OpenDAG contributors"}],
        "description": "Causal diagrams (DAGs) reconstructed from open-access epidemiology papers, with AI critique, "
                       "reviewer checks and provenance for every role and arrow.",
        "keywords": ["causal inference", "DAG", "epidemiology", "open data"]}
    meta["version"] = version
    meta["publication_date"] = date
    zen.write_text(json.dumps(meta, indent=2) + "\n")


def release(version, notes="", data: Path = DATA, root: Path = ROOT, today=None) -> dict:
    if not VERSION.match(version):
        raise ValueError("Use a semantic version such as 1.2.0.")
    releases = data / "releases"
    target = releases / version / "manifest.json"
    if target.exists():
        raise FileExistsError(f"Release {version} already exists. Choose a new version.")
    previous = latest(releases)
    if previous and tuple(map(int, version.split("."))) <= tuple(map(int, previous["version"].split("."))):
        raise ValueError(f"{version} is not newer than the latest release, {previous['version']}.")
    recs = records(data)
    if not recs:
        raise ValueError("data/opendag.jsonl has no records. Run python -m scripts.export_dataset first.")
    date = today or time.strftime("%Y-%m-%d", time.gmtime())
    sys.path.insert(0, str(root))
    from app import config
    counts = {"records": len(recs), "arrow_reviews": count_lines(data / "arrow_reviews.jsonl"),
              "variable_mappings": len(json.loads((data / "variable_mappings.json").read_text()))
              if (data / "variable_mappings.json").is_file() else 0}
    changes = diff(previous, recs)
    manifest = {"version": version, "date": date, "schema_version": config.SCHEMA_VERSION, "license": "CC-BY-4.0",
                "previous": previous["version"] if previous else None, "notes": notes, "counts": counts,
                "changes": changes, "files": files(data), "records": recs}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")
    section = changelog_section(version, date, changes, recs, previous, notes, counts)
    log = data / "CHANGELOG.md"
    head = "# OpenDAG dataset changelog\n\nEach release pins every file and record by SHA-256 in data/releases/<version>/manifest.json.\n\n"
    body = log.read_text()[len(head):] if log.is_file() and log.read_text().startswith(head) else ""
    log.write_text(head + section + ("\n" + body if body else ""))
    write_citation(version, date, root)
    return manifest


def check(data: Path = DATA) -> list:
    """Files and records that differ from the latest release (empty when data/ matches it)."""
    manifest = latest(data / "releases")
    if not manifest:
        return ["No release yet."]
    problems = []
    now = files(data)
    for path, meta in manifest["files"].items():
        if path not in now:
            problems.append(f"missing: {path}")
        elif now[path]["sha256"] != meta["sha256"]:
            problems.append(f"changed: {path}")
    problems += [f"new: {p}" for p in sorted(set(now) - set(manifest["files"]))]
    return problems


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("version", nargs="?")
    ap.add_argument("--notes", default="")
    ap.add_argument("--check", action="store_true", help="compare data/ with the latest release")
    args = ap.parse_args()
    if args.check:
        problems = check()
        print("\n".join(problems) or "data/ matches the latest release.")
        sys.exit(1 if problems and problems != ["No release yet."] else 0)
    if not args.version:
        ap.error("give a version, e.g. 1.2.0, or --check")
    m = release(args.version, args.notes)
    c = m["changes"]
    print(f"Release {m['version']}: {m['counts']['records']} records, {len(m['files'])} files pinned "
          f"(added {len(c['added'])}, changed {len(c['changed'])}, removed {len(c['removed'])}).")
    print(f"Wrote data/releases/{m['version']}/manifest.json, data/CHANGELOG.md, CITATION.cff and .zenodo.json.")
    print(f"Next: commit, then  git tag -a data-v{m['version']} -m \"OpenDAG dataset {m['version']}\" && git push origin data-v{m['version']}")
    print("With Zenodo's GitHub integration enabled, publishing a GitHub release from that tag mints the DOI.")
