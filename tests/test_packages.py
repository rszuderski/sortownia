import json
import zipfile

import pytest

from alpr_eval_sorter.packages import MISSING_INVENTORY, inventory_complete, overlap_index, read_package
from conftest import bundle, model_package


def test_single_model_inventory(tmp_path):
    p = read_package(model_package(tmp_path / "one.alprmodel", {"a" * 64: ["train", "val"]}))
    assert p["models"][0]["dataset_id"] == "DS-fixture"
    assert p["models"][0]["source_scene_hash_count"] == 1
    assert inventory_complete([p])
    assert "a" * 64 in overlap_index([p], ["val"])
    assert not overlap_index([p], ["test"])
    assert "f" * 64 not in overlap_index([p], ["train"])  # crop hashes never exclude scenes


def test_bundle_and_union(tmp_path):
    a = model_package(tmp_path / "a.alprmodel", {"a" * 64: ["train"]})
    b = model_package(tmp_path / "b.alprmodel", {"b" * 64: ["test"]}, role="plate")
    full = read_package(bundle(tmp_path / "full.alprmodel", [a, b]))
    extra = read_package(model_package(tmp_path / "extra.alprmodel", {"c" * 64: ["val"]}, role="vehicle"))
    assert len(full["models"]) == 2
    assert set(overlap_index([full, extra], ["train", "val", "test"])) == {c * 64 for c in "abc"}
    assert overlap_index([full], ["train"])["a" * 64][0]["package_id"] == "full-package"


@pytest.mark.parametrize("legacy,unresolved", [(True, 0), (False, 3)])
def test_legacy_and_partial_are_explicit(tmp_path, legacy, unresolved):
    result = read_package(model_package(tmp_path / "model.alprmodel", {"a" * 64: ["train"]}, inventory=not legacy, unresolved=unresolved))
    assert not inventory_complete([result])
    assert result["models"][0]["status_message"] == MISSING_INVENTORY


def rewrite(path, change):
    with zipfile.ZipFile(path) as source:
        files = {n: source.read(n) for n in source.namelist()}
    change(files)
    with zipfile.ZipFile(path, "w") as out:
        for name, data in files.items():
            out.writestr(name, data)


def test_tampered_inventory_fails(tmp_path):
    path = model_package(tmp_path / "a.alprmodel", {"a" * 64: ["train"]})
    rewrite(path, lambda files: files.update({"training_source_hashes.json": b"{}"}))
    with pytest.raises(ValueError, match="SHA-256"):
        read_package(path)


def test_tampered_child_fails(tmp_path):
    a = model_package(tmp_path / "a.alprmodel", {"a" * 64: ["train"]})
    b = model_package(tmp_path / "b.alprmodel", {"b" * 64: ["test"]}, role="plate")
    path = bundle(tmp_path / "full.alprmodel", [a, b])
    rewrite(path, lambda files: files.update({"models/character/model.alprmodel": b"wrong"}))
    with pytest.raises(ValueError, match="SHA"):
        read_package(path)


@pytest.mark.parametrize("name", ["../escape", "/absolute", "C:/absolute"])
def test_zip_traversal_rejected(tmp_path, name):
    path = model_package(tmp_path / "a.alprmodel", {"a" * 64: ["train"]})
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(name, "bad")
    with pytest.raises(ValueError, match="ścieżka"):
        read_package(path)


def test_invalid_counts_rejected(tmp_path):
    path = model_package(tmp_path / "a.alprmodel", {"a" * 64: ["train"]})
    def modify(files):
        root = json.loads(files["manifest.json"])
        root["training_source_inventory"]["source_scene_hash_count"] = 9
        files["manifest.json"] = json.dumps(root).encode()
    rewrite(path, modify)
    with pytest.raises(ValueError, match="liczniki"):
        read_package(path)
