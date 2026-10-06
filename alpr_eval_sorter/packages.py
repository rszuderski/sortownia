"""Read authenticated scene inventories without extracting archives to disk."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

INVENTORY_SCHEMA = "alpr.training_source_hashes.v1"
SPLITS = ("train", "val", "test")
MISSING_INVENTORY = "Brak dokładnego inventory SHA — overlap nie może być potwierdzony"


def sha256_file(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def _safe_name(value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError("Nieprawidłowa ścieżka wewnątrz pakietu")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Nieprawidłowa ścieżka wewnątrz pakietu")
    return value


def _inspect_zip(archive):
    entries = archive.infolist()
    if len(entries) > 640 or sum(e.file_size for e in entries) > 1024 * 1024 * 1024:
        raise ValueError("Pakiet przekracza limit rozmiaru")
    names = [_safe_name(e.filename) for e in entries]
    if len(names) != len(set(names)):
        raise ValueError("Powtórzony wpis ZIP")


def _read(archive, name, limit=32 * 1024 * 1024, checksum=None):
    name = _safe_name(name)
    if archive.getinfo(name).file_size > limit:
        raise ValueError(f"Zbyt duży plik w pakiecie: {name}")
    data = archive.read(name)
    if checksum is not None and hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError(f"Niezgodna suma SHA-256: {name}")
    return data


def _hash(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))


def _inventory(archive, manifest):
    training = manifest.get("training") or {}
    dataset_id = training.get("dataset_id") or (training.get("dataset") or {}).get("dataset_id") or ""
    row = {"model_id": manifest.get("model_id", ""), "role": manifest.get("role", ""),
           "name": manifest.get("name") or manifest.get("model_id", ""), "dataset_id": dataset_id,
           "inventory_sha256": "", "source_scene_hash_count": 0, "source_scene_hashes": [],
           "status": "unavailable", "status_message": MISSING_INVENTORY}
    ref = manifest.get("training_source_inventory")
    if ref is None:
        return row
    if not isinstance(ref, dict) or ref.get("schema") != INVENTORY_SCHEMA or not _hash(ref.get("sha256")):
        raise ValueError("Nieprawidłowe odwołanie do inventory SHA")
    data = _read(archive, ref.get("file"), checksum=ref["sha256"])
    inventory = json.loads(data)
    if inventory.get("schema") != INVENTORY_SCHEMA or inventory.get("role") != row["role"]:
        raise ValueError("Niezgodny schemat lub rola inventory")
    if dataset_id and inventory.get("dataset_id") != dataset_id:
        raise ValueError("Niezgodny dataset ID inventory")
    scenes = inventory.get("source_scene_hashes")
    artifacts = inventory.get("artifact_hashes")
    if not isinstance(scenes, list) or not isinstance(artifacts, list):
        raise ValueError("Brak list hashy w inventory")
    seen = set()
    for item in scenes:
        sha, splits = item.get("sha256"), item.get("splits")
        if not _hash(sha) or sha in seen or not isinstance(splits, list) or not splits or not set(splits) <= set(SPLITS):
            raise ValueError("Nieprawidłowy hash sceny lub split")
        seen.add(sha)
    for item in artifacts:
        if not _hash(item.get("sha256")) or item.get("split") not in SPLITS or item.get("kind") not in {"image", "crop"}:
            raise ValueError("Nieprawidłowy hash artefaktu")
    if ref.get("source_scene_hash_count") != len(scenes) or ref.get("artifact_hash_count") != len(artifacts):
        raise ValueError("Niezgodne liczniki inventory")
    unresolved = {}
    for key in ("unresolved_source_count", "unresolved_dataset_count", "enumeration_error_count"):
        value = inventory.get(key, 0)
        if type(value) is not int or value < 0:
            raise ValueError("Nieprawidłowy licznik brakujących źródeł")
        unresolved[key] = value
    status = inventory.get("status", "complete")
    if status not in {"complete", "partial", "unavailable"}:
        raise ValueError("Nieprawidłowy status inventory")
    if not scenes or any(unresolved.values()):
        status = "partial" if scenes else "unavailable"
    row.update(dataset_id=inventory.get("dataset_id", dataset_id), inventory_sha256=ref["sha256"],
               source_scene_hashes=scenes, source_scene_hash_count=len(scenes), status=status,
               status_message="Kompletne SHA źródeł datasetu" if status == "complete" else MISSING_INVENTORY,
               capture=inventory.get("capture", ""), **unresolved)
    return row


def read_package(path):
    """Read both schemas, verifying nested ZIP and copied child manifest hashes."""
    path = Path(path).resolve()
    with path.open("rb") as stream:
        before = path.stat()
        checksum = sha256_file(path)
        with zipfile.ZipFile(stream) as archive:
            _inspect_zip(archive)
            manifest = json.loads(_read(archive, "manifest.json", 16 * 1024 * 1024))
            schema = manifest.get("schema")
            result = {"path": str(path), "sha256": checksum, "schema": schema,
                      "name": manifest.get("name") or path.name,
                      "package_id": manifest.get("package_id") or manifest.get("model_id", ""), "models": []}
            if schema == "alpr.model.v1":
                result["models"].append(_inventory(archive, manifest))
            elif schema == "alpr.package.v1":
                if archive.getinfo("manifest.json").file_size > 2 * 1024 * 1024:
                    raise ValueError("Root manifest przekracza limit Androida 2 MiB")
                models = manifest.get("models") or {}
                if not {"plate", "character"} <= set(models):
                    raise ValueError("Pakiet ALPR wymaga MT i MZ")
                for role, ref in sorted(models.items()):
                    package_file = _safe_name(ref.get("package_file"))
                    manifest_file = _safe_name(ref.get("manifest_file"))
                    sha_map = ref.get("sha256") or {}
                    if not _hash(sha_map.get(package_file)) or not _hash(sha_map.get(manifest_file)):
                        raise ValueError("Brak sum SHA pakietu potomnego")
                    copied_manifest = json.loads(_read(archive, manifest_file, checksum=sha_map[manifest_file]))
                    with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024) as child_file:
                        with archive.open(package_file) as member:
                            shutil.copyfileobj(member, child_file)
                        child_file.seek(0)
                        actual = hashlib.file_digest(child_file, "sha256").hexdigest()
                        if actual != sha_map[package_file]:
                            raise ValueError("Niezgodna suma SHA pakietu potomnego")
                        child_file.seek(0)
                        with zipfile.ZipFile(child_file) as child:
                            _inspect_zip(child)
                            child_manifest = json.loads(_read(child, "manifest.json"))
                            if child_manifest != copied_manifest or child_manifest.get("schema") != "alpr.model.v1":
                                raise ValueError("Niespójny manifest potomny")
                            if child_manifest.get("role") != role or child_manifest.get("model_id") != ref.get("model_id"):
                                raise ValueError("Niespójna tożsamość modelu potomnego")
                            result["models"].append(_inventory(child, child_manifest))
            else:
                raise ValueError(f"Nieobsługiwany schemat pakietu: {schema}")
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("Pakiet zmienił się podczas odczytu")
    return result


def overlap_index(packages, splits):
    if not set(splits) <= set(SPLITS):
        raise ValueError("Nieprawidłowy filtr splitów")
    result = {}
    for package in packages:
        for model in package["models"]:
            for row in model["source_scene_hashes"]:
                selected = set(row["splits"]) & set(splits)
                if selected:
                    result.setdefault(row["sha256"], []).append({
                        "package_id": package["package_id"], "model_id": model["model_id"],
                        "role": model["role"], "splits": sorted(selected)})
    return result


def inventory_complete(packages):
    return bool(packages) and all(p["models"] and all(m["status"] == "complete" for m in p["models"]) for p in packages)
