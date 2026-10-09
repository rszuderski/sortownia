from copy import deepcopy

import pytest

from alpr_eval_sorter.experiment import independence_status, validate_contract
from alpr_eval_sorter.packages import read_package, sha256_file
from alpr_eval_sorter.session import SortingSession
from conftest import model_package


def contract_for(packages, scope="single_stage"):
    return {"schema": "alpr.eval_independence_contract.v1", "experiment_id": "fixture", "scope": scope,
            "required_models": [{"model_id": m["model_id"], "role": m["role"],
                "inventory_sha256": m["inventory_sha256"], "parent_model_ids": []}
                for p in packages for m in p["models"]]}


def test_original_root_cause_mz_only_cannot_certify_alpr(tmp_path, candidates):
    source, mz = candidates
    mt = read_package(model_package(tmp_path / "mt.alprmodel",
                                   {sha256_file(source / "1_nowy.png"): ["train"]}, role="plate"))
    contract = contract_for([mt, mz], "alpr_pipeline")
    assert not independence_status([mz], ["train", "val", "test"], contract)["ok"]
    assert not independence_status([mt, mz], ["val", "test"], contract)["ok"]
    assert independence_status([mt, mz], ["train", "val", "test"], contract)["ok"]
    session = SortingSession.scan(source, tmp_path / "out", [mt, mz], buckets=["DAY"], experiment_contract=contract)
    try:
        assert session.state["records"][1]["decision"] == "excluded_model_overlap"
        assert len(session.pool) == 1
        session.assign("DAY")
        session.copy_labeled()
        assert session.counts()["copied"] == 1
    finally:
        session.close()


def test_old_or_undeclared_session_can_label_but_never_copy(tmp_path, candidates):
    s = SortingSession.scan(candidates[0], tmp_path / "out", [candidates[1]], buckets=["DAY"])
    s.assign("DAY")
    s.close()
    s = SortingSession.resume(tmp_path / "out")
    try:
        assert not s.state["independence"]["ok"]
        with pytest.raises(ValueError, match="kontraktu"):
            s.copy_labeled()
        assert not (s.output / "DAY").exists()
    finally:
        s.close()


def test_missing_parent_inventory_and_changed_package_are_blocked(tmp_path, candidates):
    source, package = candidates
    contract = contract_for([package])
    bad = deepcopy(contract)
    bad["required_models"][0]["parent_model_ids"] = ["absent"]
    with pytest.raises(ValueError, match="rodowód"):
        validate_contract(bad)
    session = SortingSession.scan(source, tmp_path / "out", [package], buckets=["DAY"], experiment_contract=contract)
    try:
        session.assign("DAY")
        model_package(tmp_path / "model.alprmodel", {"a" * 64: ["train"]})
        with pytest.raises(ValueError, match="zmienił"):
            session.copy_labeled()
        assert not (session.output / "DAY").exists()
    finally:
        session.close()


def test_pipeline_contract_cannot_declare_just_mz(candidates):
    with pytest.raises(ValueError, match="MT i MZ"):
        validate_contract(contract_for([candidates[1]], "alpr_pipeline"))
