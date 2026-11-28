import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from alpr_eval_sorter.packages import INVENTORY_SCHEMA, read_package, sha256_file


@pytest.fixture(autouse=True)
def isolated_project_home(tmp_path, monkeypatch):
    """GUI tests must never replace the user's last project or autosave there."""
    monkeypatch.setenv('ALPR_SORTER_PROJECT_HOME', str(tmp_path/'project_settings'))


def experiment_contract(package):
    """Explicit single-stage scope for the existing MZ sorter fixtures."""
    return {"schema": "alpr.eval_independence_contract.v1", "experiment_id": "MZ-test-only",
            "scope": "single_stage", "required_models": [
                {"model_id": m["model_id"], "role": m["role"], "inventory_sha256": m["inventory_sha256"],
                 "parent_model_ids": []} for m in package["models"]]}


def image(path, color):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 180), color).save(path)
    return path


def model_package(path, scenes, *, role="character", inventory=True, unresolved=0):
    payload = {"schema": INVENTORY_SCHEMA, "dataset_id": "DS-fixture", "role": role,
               "source_scene_hashes": [{"sha256": sha, "splits": splits} for sha, splits in sorted(scenes.items())],
               "artifact_hashes": [{"sha256": "f" * 64, "split": "train", "kind": "crop"}],
               "sample_count": len(scenes) + unresolved, "unresolved_source_count": unresolved,
               "unresolved_dataset_count": 0, "status": "partial" if unresolved else "complete"}
    manifest = {"schema": "alpr.model.v1", "model_id": role, "role": role, "name": f"Model {role}",
                "training": {"dataset_id": "DS-fixture"}}
    data = json.dumps(payload).encode()
    if inventory:
        manifest["training_source_inventory"] = {"schema": INVENTORY_SCHEMA, "file": "training_source_hashes.json",
            "sha256": hashlib.sha256(data).hexdigest(), "source_scene_hash_count": len(scenes), "artifact_hash_count": 1}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        if inventory:
            archive.writestr("training_source_hashes.json", data)
    return path


def bundle(path, children):
    manifest = {"schema": "alpr.package.v1", "package_id": "full-package", "models": {}}
    with zipfile.ZipFile(path, "w") as archive:
        for child in children:
            with zipfile.ZipFile(child) as source:
                data = source.read("manifest.json")
                model = json.loads(data)
                role = model["role"]
            pkg, side = f"models/{role}/model.alprmodel", f"models/{role}/manifest.json"
            archive.write(child, pkg)
            archive.writestr(side, data)
            manifest["models"][role] = {"package_file": pkg, "manifest_file": side, "model_id": model["model_id"],
                "role": role, "sha256": {pkg: sha256_file(child), side: hashlib.sha256(data).hexdigest()}}
        archive.writestr("manifest.json", json.dumps(manifest))
    return path


@pytest.fixture
def candidates(tmp_path):
    root = tmp_path / "źródła"
    known = image(root / "0_znany.png", "red")
    image(root / "1_nowy.png", "green")
    image(root / "2_nowy.png", "blue")
    (root / "3_duplikat.png").write_bytes((root / "1_nowy.png").read_bytes())
    (root / "4_uszkodzony.jpg").write_bytes(b"not an image")
    package = model_package(tmp_path / "model.alprmodel", {sha256_file(known): ["train"]})
    return root, read_package(package)
