import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from alpr_eval_sorter import session as module
from alpr_eval_sorter.core import SortingSession as LegacySession
from alpr_eval_sorter.session import COPY_JOURNAL, SortingSession
from alpr_eval_sorter.packages import read_package
from conftest import experiment_contract
from conftest import model_package


def start(tmp_path, candidates):
    return SortingSession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=["DAY", "NIGHT"],
                               experiment_contract=experiment_contract(candidates[1]))


def test_labels_navigation_and_resume_never_copy(tmp_path, candidates):
    before = {p.name: p.read_bytes() for p in candidates[0].iterdir()}
    s = start(tmp_path, candidates)
    assert s.pool == (1, 2)
    s.assign("DAY")
    assert s.position == 0
    s.navigate(1)
    s.assign("NIGHT")
    s.navigate(-1)
    assert s.current["bucket_name"] == "DAY"
    s.clear_label()
    assert s.position == 0 and s.current["bucket_name"] == ""
    s.undo()
    assert s.current["bucket_name"] == "DAY"
    s.go_to(100)
    assert s.position == 1
    assert not list(s.output.rglob("*.png"))
    s.close()
    s = SortingSession.resume(tmp_path / "output")
    try:
        assert s.position == 1 and s.current["bucket_name"] == "NIGHT"
        assert s.counts()["buckets"] == {"DAY": 1, "NIGHT": 1}
        assert not list(s.output.rglob("*.png"))
        assert before == {p.name: p.read_bytes() for p in candidates[0].iterdir()}
    finally:
        s.close()


def test_explicit_copy_skips_unlabeled_and_is_idempotent(tmp_path, candidates):
    s = start(tmp_path, candidates)
    try:
        s.assign("DAY")
        result = s.copy_labeled()
        assert result["copied"] == 1 and result["skipped"] == 1
        target = Path(s.current["output_path"])
        before = target.stat().st_ino
        assert s.copy_labeled()["unchanged"] == 1
        assert target.stat().st_ino == before
        assert len(list(s.output.rglob("*.png"))) == 1
        audit = json.loads((s.output / "sorting_manifest.json").read_text(encoding="utf-8"))
        assert audit["records"][1]["decision"] == "labeled"
        assert audit["records"][2]["decision"] == "unlabeled"
        assert audit["records"][2]["export_status"] == "skipped"
        assert audit["records"][0]["decision"] == "excluded_model_overlap"
        assert audit["records"][3]["decision"] == "duplicate_candidate"
    finally:
        s.close()


def test_relabel_clear_and_undo_change_files_only_at_copy_cta(tmp_path, candidates):
    s = start(tmp_path, candidates)
    try:
        s.assign("DAY")
        s.copy_labeled()
        first = Path(s.current["output_path"])
        user_file = first.parent / "user.txt"
        user_file.write_text("keep")
        s.assign("NIGHT")
        s.flush()
        assert first.exists() and not (s.output / "NIGHT").exists()
        assert s.counts()["stale_copies"] == 1
        s.copy_labeled()
        second = Path(s.current["output_path"])
        assert second.exists() and not first.exists() and user_file.read_text() == "keep"
        s.clear_label()
        assert second.exists()
        s.undo()
        assert s.current["bucket_name"] == "NIGHT" and second.exists()
        s.clear_label()
        assert s.copy_labeled()["removed"] == 1
        assert not second.exists() and user_file.exists()
    finally:
        s.close()


def test_changed_source_or_owned_copy_blocks_export(tmp_path, candidates):
    s = start(tmp_path, candidates)
    try:
        s.assign("DAY")
        source = Path(s.current["source_path"])
        original = source.read_bytes()
        source.write_bytes(b"changed")
        with pytest.raises(ValueError, match="zmienił"):
            s.copy_labeled()
        assert s.current["bucket_name"] == "DAY" and s.counts()["copied"] == 0
        source.write_bytes(original)
        s.copy_labeled()
        target = Path(s.current["output_path"])
        target.write_bytes(b"user change")
        s.clear_label()
        with pytest.raises(ValueError, match="zmieniona"):
            s.copy_labeled()
        assert target.read_bytes() == b"user change"
    finally:
        s.close()


def test_legacy_inventory_allows_draft_but_blocks_copy(tmp_path, candidates):
    package = read_package(model_package(tmp_path / "legacy.alprmodel", {}, inventory=False))
    s = SortingSession.scan(candidates[0], tmp_path / "output", [package], buckets=["DAY"])
    try:
        s.assign("DAY")
        s.flush()
        with pytest.raises(ValueError, match="Brak dokładnego"):
            s.copy_labeled()
        assert not list(s.output.rglob("*.png"))
    finally:
        s.close()


def test_legacy_session_import_preserves_images_until_explicit_copy(tmp_path, candidates):
    old = LegacySession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=["DAY", "NIGHT"],
                             experiment_contract=experiment_contract(candidates[1]))
    old.assign("DAY")
    target = Path(old.state["records"][1]["output_path"])
    old.close()
    s = SortingSession.resume(tmp_path / "output")
    try:
        assert (s.output / "sorting_session.v1.backup.json").exists()
        assert s.counts()["buckets"]["DAY"] == 1 and target.exists()
        s.go_to(0)
        s.clear_label()
        s.flush()
        assert target.exists()
        s.copy_labeled()
        assert not target.exists()
    finally:
        s.close()


def test_slow_save_does_not_block_navigation_or_labels(tmp_path, candidates, monkeypatch):
    s = start(tmp_path, candidates)
    entered, release = threading.Event(), threading.Event()
    original = module.atomic_write
    def delayed(path, data):
        if path.name == "sorting_draft.json":
            entered.set()
            release.wait(5)
        original(path, data)
    monkeypatch.setattr(module, "atomic_write", delayed)
    try:
        s.assign("DAY")
        assert entered.wait(2)
        started = time.perf_counter()
        for i in range(1000):
            s.go_to(i % 2)
            s.assign("NIGHT" if i % 3 else "DAY")
        elapsed = time.perf_counter() - started
        assert elapsed < 0.5, elapsed
        assert s.save_status == "saving"
    finally:
        release.set()
        s.close()


def test_save_failure_keeps_unsaved_draft_and_retry_works(tmp_path, candidates, monkeypatch):
    s = start(tmp_path, candidates)
    original = module.atomic_write
    def fail(path, data):
        if path.name == "sorting_draft.json":
            raise OSError("disk full")
        original(path, data)
    monkeypatch.setattr(module, "atomic_write", fail)
    s.assign("DAY")
    try:
        with pytest.raises(OSError, match="Nie zapisano szkicu"):
            s.close()
        assert not s.closed and s.current["bucket_name"] == "DAY"
    finally:
        monkeypatch.setattr(module, "atomic_write", original)
        s.close()
    s = SortingSession.resume(tmp_path / "output")
    assert s.current["bucket_name"] == "DAY"
    s.close()


def test_crash_during_final_copy_is_recovered_only_by_cta(tmp_path, candidates):
    s = start(tmp_path, candidates)
    s.assign("DAY")
    s.close()
    script = """
import os, sys
from alpr_eval_sorter.session import SortingSession
s = SortingSession.resume(sys.argv[1])
promote = s._promote
def crash(temporary, target):
    promote(temporary, target)
    os._exit(9)
s._promote = crash
s.copy_labeled()
"""
    p = subprocess.run([sys.executable, "-c", script, str(tmp_path / "output")], capture_output=True, timeout=15)
    assert p.returncode == 9, p.stderr
    s = SortingSession.resume(tmp_path / "output")
    try:
        assert s.pending_copy and (s.output / COPY_JOURNAL).exists()
        assert s.counts()["copied"] == 0
        assert len(list(s.output.rglob("*.png"))) == 1
        s.copy_labeled()
        assert s.counts()["copied"] == 1
        assert not (s.output / COPY_JOURNAL).exists()
        assert len(list(s.output.rglob("*.png"))) == 1
    finally:
        s.close()


def test_bucket_rename_updates_draft_but_defers_folder_changes(tmp_path, candidates):
    s = start(tmp_path, candidates)
    try:
        s.assign("DAY")
        s.copy_labeled()
        first = Path(s.current["output_path"])
        s.rename_bucket("DAY", "SŁOŃCE")
        assert s.current["bucket_name"] == "SŁOŃCE" and first.exists()
        s.copy_labeled()
        assert not first.exists() and Path(s.current["output_path"]).parent.name == "SŁOŃCE"
    finally:
        s.close()


def test_cancelled_batch_keeps_partial_audit_and_remaining_labels(tmp_path, candidates):
    s = start(tmp_path, candidates)
    try:
        s.assign("DAY")
        s.navigate(1)
        s.assign("NIGHT")
        cancelled = threading.Event()
        def progress(done, total, phase):
            if phase == "Kopiowanie do koszyków" and done == 1:
                cancelled.set()
        with pytest.raises(InterruptedError):
            s.copy_labeled(progress=progress, cancelled=cancelled.is_set)
        assert s.counts()["labeled"] == 2 and s.counts()["copied"] == 1
        assert s.draft["copy_status"] == "interrupted"
        audit = json.loads((s.output / "sorting_manifest.json").read_text(encoding="utf-8"))
        assert audit["copy_status"] == "interrupted" and audit["counts"]["copied"] == 1
        assert s.copy_labeled()["copied"] == 1
        assert s.draft["copy_status"] == "completed"
        assert len(list(s.output.rglob("*.png"))) == 2
    finally:
        s.close()


def test_atomic_draft_write_retries_transient_windows_file_lock(tmp_path, monkeypatch):
    from alpr_eval_sorter import core

    target = tmp_path / "draft.json"
    target.write_bytes(b"old")
    original = core.os.replace
    attempts = []
    def locked_twice(source, destination):
        attempts.append(destination)
        if len(attempts) < 3:
            error = PermissionError("temporary sharing violation")
            error.winerror = 32
            raise error
        original(source, destination)
    monkeypatch.setattr(core.os, "replace", locked_twice)
    core.atomic_write(target, b"new")
    assert len(attempts) == 3 and target.read_bytes() == b"new"
    assert list(tmp_path.iterdir()) == [target]
