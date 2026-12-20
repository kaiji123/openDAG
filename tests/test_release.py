"""Dataset releases: checksums, a changelog of record changes, and citation metadata."""
import json
import shutil
from pathlib import Path

import pytest

from scripts import release

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def repo(tmp_path):
    data = tmp_path / "data"
    (data / "dags").mkdir(parents=True)
    shutil.copy(ROOT / "data" / "variable_mappings.json", data)
    lines = (ROOT / "data" / "opendag.jsonl").read_text().splitlines()[:3]
    (data / "opendag.jsonl").write_text("\n".join(lines) + "\n")
    return tmp_path, data, lines


def test_first_release_pins_files_and_records(repo):
    root, data, lines = repo
    m = release.release("1.0.0", "First", data=data, root=root, today="2026-12-20")
    assert m["counts"]["records"] == 3 and m["previous"] is None
    assert m["files"]["opendag.jsonl"]["sha256"] == release.sha256(data / "opendag.jsonl")
    assert set(m["records"]) == {json.loads(l)["id"] for l in lines}
    assert (data / "CHANGELOG.md").read_text().count("## 1.0.0 (2026-12-20)") == 1
    assert 'version: "1.0.0"' in (root / "CITATION.cff").read_text()
    assert json.loads((root / ".zenodo.json").read_text())["version"] == "1.0.0"
    assert release.check(data) == []


def test_next_release_lists_added_changed_and_removed(repo):
    root, data, lines = repo
    release.release("1.0.0", data=data, root=root, today="2026-12-20")
    recs = [json.loads(l) for l in lines]
    recs[0]["paper"]["title"] = "Edited title"
    removed = recs.pop(1)["id"]
    extra = json.loads((ROOT / "data" / "opendag.jsonl").read_text().splitlines()[5])
    (data / "opendag.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs + [extra]))
    assert "changed: opendag.jsonl" in release.check(data)
    with pytest.raises(ValueError, match="not newer"):
        release.release("0.9.0", data=data, root=root)
    m = release.release("1.1.0", data=data, root=root, today="2026-12-21")
    assert m["changes"] == {"added": [extra["id"]], "removed": [removed], "changed": [recs[0]["id"]]}
    log = (data / "CHANGELOG.md").read_text()
    assert log.index("## 1.1.0") < log.index("## 1.0.0") and "Edited title" in log
    with pytest.raises(FileExistsError):
        release.release("1.1.0", data=data, root=root)
