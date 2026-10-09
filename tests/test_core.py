import csv
import json
from pathlib import Path

import pytest

from alpr_eval_sorter import core
from alpr_eval_sorter.core import SortingSession, validate_bucket_name
from alpr_eval_sorter.packages import read_package, sha256_file
from conftest import model_package, experiment_contract


def start(tmp_path, candidates, splits=("train", "val", "test")):
    source, package = candidates
    return SortingSession.scan(source, tmp_path / "output", [package], splits, ["DAY", "NIGHT"],
                               experiment_contract=experiment_contract(package))


def test_scan_exclusion_duplicate_unreadable_and_split_filter(tmp_path, candidates):
    session = start(tmp_path, candidates)
    try:
        assert session.counts() == {"total": 5, "pending": 2, "bucket": 0, "rejected": 0,
                "excluded_model_overlap": 1, "duplicate_candidate": 1, "unreadable": 1, "buckets": {"DAY": 0, "NIGHT": 0}}
        known = session.state["records"][0]
        assert known["overlap_split"] == ["train"]
        assert known["overlap_roles"] == ["character"]
        assert known["overlap_model_ids"] == ["character"]
    finally:
        session.close()
    session = SortingSession.scan(candidates[0], tmp_path / "off", [candidates[1]], ["val", "test"])
    try:
        assert session.counts()["excluded_model_overlap"] == 0
        assert session.counts()["pending"] == 3
    finally:
        session.close()


def test_copy_reject_undo_resume_and_audit(tmp_path, candidates):
    before = {str(p): p.read_bytes() for p in candidates[0].iterdir()}
    session = start(tmp_path, candidates)
    session.assign("DAY")
    first = session.state["records"][1]
    target = Path(first["output_path"])
    assert sha256_file(target) == first["candidate_sha256"]
    assert session.counts()["buckets"]["DAY"] == 1
    session.reject()
    assert not (session.output / "REJECTED").exists()
    session.undo()
    assert session.current["source_relative_path"] == "2_nowy.png"
    session.assign("NIGHT")
    second = Path(session.state["records"][2]["output_path"])
    session.undo()
    assert not second.exists() and target.exists()
    session.close()
    session = SortingSession.resume(tmp_path / "output")
    try:
        assert session.state["split_filter"] == ["test", "train", "val"]
        assert session.state["packages"][0]["sha256"] == candidates[1]["sha256"]
        assert session.counts()["buckets"] == {"DAY": 1, "NIGHT": 0}
        assert session.current["source_relative_path"] == "2_nowy.png"
        session.assign("NIGHT")
        assert session.current is None
        audit = json.loads((session.output / "sorting_manifest.json").read_text(encoding="utf-8"))
        assert {e["action"] for e in audit["events"]} == {"assign", "reject", "undo"}
        assert len(audit["records"]) == 5
        with (session.output / "sorting_manifest.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 5 and set(core.FIELDS) <= set(rows[0])
        assert json.loads(rows[0]["overlap_package_ids"]) == ["character"]
        assert before == {str(p): p.read_bytes() for p in candidates[0].iterdir()}
    finally:
        session.close()


def test_undo_preserves_changed_copy_and_unrelated_files(tmp_path, candidates):
    session = start(tmp_path, candidates)
    try:
        session.assign("DAY")
        target = Path(session.state["records"][1]["output_path"])
        target.write_bytes(b"user change")
        user_file = target.parent / "user.txt"
        user_file.write_text("keep")
        with pytest.raises(ValueError, match="zmieniona"):
            session.undo()
        assert target.read_bytes() == b"user change" and user_file.read_text() == "keep"
        assert session.counts()["buckets"]["DAY"] == 1
    finally:
        session.close()


def test_source_changed_since_scan_blocks_copy(tmp_path, candidates):
    session = start(tmp_path, candidates)
    try:
        Path(session.current["source_path"]).write_bytes(b"changed")
        with pytest.raises(ValueError, match="zmienił"):
            session.assign("DAY")
        assert session.counts()["pending"] == 2
    finally:
        session.close()


@pytest.mark.parametrize("name", ["CON", "NUL.txt", "COM1", "LPT².log", "a/b", "../bad", "x.", " x", "x ", "", "DAY:NIGHT", "a?", "sorting_session.json"])
def test_unsafe_bucket_names(name):
    with pytest.raises(ValueError):
        validate_bucket_name(name)


def test_bucket_management(tmp_path, candidates):
    session = start(tmp_path, candidates)
    try:
        session.add_bucket("ŚWIATŁO")
        session.rename_bucket("ŚWIATŁO", "ZMIERZCH")
        session.delete_bucket("ZMIERZCH")
        with pytest.raises(ValueError, match="istnieje"):
            session.add_bucket("day")
        session.assign("DAY")
        with pytest.raises(ValueError, match="pusty"):
            session.delete_bucket("DAY")
    finally:
        session.close()


def test_incomplete_inventory_cannot_claim_clean_dataset(tmp_path, candidates):
    path = model_package(tmp_path / "legacy.alprmodel", {}, inventory=False)
    session = SortingSession.scan(candidates[0], tmp_path / "output", [read_package(path)], buckets=["DAY"])
    try:
        with pytest.raises(ValueError, match="Brak dokładnego"):
            session.assign("DAY")
        assert not session.state["inventory_complete"]
    finally:
        session.close()


def test_concurrent_output_and_rescan_protection(tmp_path, candidates):
    session = start(tmp_path, candidates)
    try:
        with pytest.raises(ValueError, match="innym oknie"):
            SortingSession.resume(session.output)
        with pytest.raises(ValueError, match="istnieje sesja"):
            start(tmp_path, candidates)
    finally:
        session.close()


@pytest.mark.parametrize("mode", ["same", "inside", "parent"])
def test_source_output_must_be_disjoint(tmp_path, candidates, mode):
    source = candidates[0]
    output = {"same": source, "inside": source / "out", "parent": tmp_path}[mode]
    with pytest.raises(ValueError, match="rozłączne"):
        SortingSession.scan(source, output, [candidates[1]])


def test_failed_primary_commit_rolls_back_only_owned_copy(tmp_path, candidates, monkeypatch):
    session = start(tmp_path, candidates)
    original = core.atomic_write
    def fail(path, data):
        if path.name == "sorting_session.json":
            raise OSError("disk full")
        original(path, data)
    monkeypatch.setattr(core, "atomic_write", fail)
    try:
        with pytest.raises(OSError):
            session.assign("DAY")
        assert session.counts()["pending"] == 2
        assert not list((session.output / "DAY").iterdir())
    finally:
        session.close()


def test_resume_regenerates_manifests_after_secondary_write_failure(tmp_path, candidates, monkeypatch):
    session = start(tmp_path, candidates)
    original = core.atomic_write
    def fail(path, data):
        if path.name == "sorting_manifest.csv":
            raise OSError("CSV unavailable")
        original(path, data)
    monkeypatch.setattr(core, "atomic_write", fail)
    with pytest.raises(OSError):
        session.assign("DAY")
    target = Path(session.state["records"][1]["output_path"])
    assert target.exists()
    session.close()
    monkeypatch.setattr(core, "atomic_write", original)
    resumed = SortingSession.resume(tmp_path / "output")
    try:
        assert resumed.counts()["buckets"]["DAY"] == 1
        assert target.exists()
    finally:
        resumed.close()
