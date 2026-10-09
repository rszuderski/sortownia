import os
import subprocess
import sys

import pytest

from alpr_eval_sorter.core import SortingSession
from conftest import experiment_contract


def test_process_crash_after_copy_recovers_exact_decision(tmp_path, candidates):
    output = tmp_path / "output"
    session = SortingSession.scan(candidates[0], output, [candidates[1]], buckets=["DAY"],
                                   experiment_contract=experiment_contract(candidates[1]))
    session.close()
    script = """
import os, sys
from alpr_eval_sorter import core
s = core.SortingSession.resume(sys.argv[1])
original = core.atomic_write
def crash(path, data):
    if path.name == 'sorting_session.json':
        os._exit(9)
    original(path, data)
core.atomic_write = crash
s.assign('DAY')
"""
    result = subprocess.run([sys.executable, "-c", script, str(output)], timeout=20, capture_output=True)
    assert result.returncode == 9, result.stderr.decode(errors="replace")
    assert (output / ".sorter-copy.json").exists()
    session = SortingSession.resume(output)
    try:
        assert session.counts()["buckets"] == {"DAY": 1}
        assert session.counts()["pending"] == 1
        assert not (output / ".sorter-copy.json").exists()
        assert len(list((output / "DAY").iterdir())) == 1
        session.undo()
        assert not list((output / "DAY").iterdir())
    finally:
        session.close()


def test_log_hardlink_cannot_modify_input(tmp_path, candidates):
    source = candidates[0] / "1_nowy.png"
    before = source.read_bytes()
    output = tmp_path / "output"
    output.mkdir()
    os.link(source, output / "eval_sorter.log")
    with pytest.raises(ValueError, match="dowiązaniami"):
        SortingSession.scan(candidates[0], output, [candidates[1]])
    assert source.read_bytes() == before
