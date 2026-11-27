"""Audited F5A local-training scope for the existing sorter, not model inventory.

The profile pins the already accepted native sources. It never changes packages,
claims producer-corpus coverage, or provides an alternative copy/session engine.
"""
import hashlib
import json
import zipfile
from pathlib import Path

from .packages import SPLITS, _hash, _read, read_package, sha256_file

PROFILE = {
    "id": "F5A04_DAY_LOCAL_MT_MZ_ULTRALYTICS_MP",
    "refs": {
        "day": ("Workspace/6_models/mobile_packages/alpr/ALPR_DAY_MT_MZ_TFLiteFP32_20261021.alprmodel", "b2821560755aa8fabe0d973efd176fbff4ccc992cf8b43f2f71e017a5211da12"),
        "mp": ("Workspace/6_models/mobile_packages/alpr/ALPR_20260907_2059_MP-MT-MZ_razem-16p0MB_experyment.alprmodel", "8ea54c0bb45a8401ad6471e2da5603c79e9f0f1cce8121ec03cd193bbae46632"),
        "mz_parent": ("Workspace/6_models/mobile_packages/char/MZ-261005-1035-D12C_EVAL_INVENTORY.alprmodel", "c50d99bffc033954992a10fbf42961f276ccd5854359ca1cca22e1f587ed1e88"),
        "mt_history": ("Workspace/5_training_runs/plates/training_history.json", "728d5e2a751e0902613c701276775d031991d14635bad3956241ec2e405e328f"),
        "mz_history": ("Workspace/5_training_runs/chars/training_history.json", "4eae94637fa0d6113c61263bd3d52549c8954b5208ec3b207e2ee8a087869d49"),
        "parent_history": ("Workspace/9_projects/train_yolo26n_pose_258740/5_training_runs/training_history.json", "8a2f9255f314d0df483355d05d7f89ff1ec72a0c4b397d70ff625d23ed9582ad"),
        "parent_audit": ("output/F5A_02_ODZYSKANIE_INVENTORY_20261103.md", "842bc653f1a24f5bc7a40a58982c471f8052c1153809004f9d01e1c0f6c3bb11"),
        "parent_log": ("Workspace/9_projects/train_yolo26n_pose_258740/5_training_runs/20260905_223437/_ipc/worker_stdout.log", "751bdfe337f6b154eccff2fc657b5b121b8432da4424780c4902381e7e137c20"),
        "mp_checkpoint": ("Workspace/6_models/base/detect/ultralytics/yolo26n.pt", "9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef"),
        "mp_metadata": ("Workspace/6_models/base/detect/ultralytics/yolo26n.pt.metadata.json", "70a076c44c6df2ef5caf7ae1c4037857fcb3be8210ef8e10f419711b9eb3c8dd"),
        "plate_checkpoint": ("Workspace/5_training_runs/plates/20261009_082038/train/weights/best.pt", "25636b5d97d9562f7381b719fbb5ec63ecd7630e16d31a824438171d889978cf"),
        "character_checkpoint": ("Workspace/5_training_runs/chars/20261007_215302/train/weights/best.pt", "631bb1453554cdb6b15eca724baa392e2acffb350899107f892dc11f937dbbf8"),
        "plate_parent_checkpoint": ("Workspace/9_projects/train_yolo26n_pose_258740/5_training_runs/20260905_223437/train/weights/best.pt", "982daa589e67b5db801444fb6c525c8a052a55a9c1890a971ee2ab026b3a11c9"),
        "character_parent_checkpoint": ("Workspace/5_training_runs/chars/20261005_095712/train/weights/best.pt", "3c55e519dc94bf62e4b6e0ddcef898487d21a00df26d45dca2c02e552bd54da4"),
    },
    "counts": {"plate": 990, "character": 1004, "shared": 969, "union": 1025},
    "union_sha256": "dcf3497778da20fe431b80f0affbe558b806747c16d1d0679d6d1283535add72",
    "parent_rows_sha256": "51bd56052b016c495ce6035ecb7b5d421dfaa5accc8c0f7fff9b48c9ba767fef",
    "parent_split": "5e742aaaa5e69e8335419b3a015fcc826f188a3fedbe8f3973543761c9cc22aa",
    "parent_input_split": "9e9ff53b53ebe64aaccd3cd7b5ded92800354a6bfc7556b0bde996493ed1d726",
    "alias_count": 2,
}
MODELS = {"plate": ("plate-20261009_082038", "20261009_082038", "DS-MT-9D0896491A"),
          "character": ("character-20261007_215302", "20261007_215302", "DS-MZ-5384A6835F")}
PARENTS = {"plate": ("plate-20260905_223437", "20260905_223437", "DS-MT-FC1A2BF3BD"),
           "character": ("character-20261005_095712", "20261005_095712", "DS-MZ-020C480CE8")}
CLAIM = "Rozłączność względem udokumentowanych lokalnych zbiorów MT/MZ"
# Keep CLAIM in the byte-pinned F5A/04 scope unchanged for saved v2 drafts.
EXACT_CLAIM = "Rozłączność względem znanych lokalnych SHA pełnych scen MT/MZ"
LIMITATION = "Dane zewnętrznego pretrainingu Ultralytics poza zakresem oceny"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _need(condition, message):
    if not condition:
        raise ValueError("F5A B: " + message)


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _manifest(package, role):
    with zipfile.ZipFile(package["path"]) as archive:
        root = json.loads(_read(archive, "manifest.json"))
        if root["schema"] == "alpr.model.v1":
            _need(root["role"] == role, "Niezgodna rola modelu")
            return root
        ref = root["models"][role]
        return json.loads(_read(archive, ref["manifest_file"], checksum=ref["sha256"][ref["manifest_file"]]))


def verify_external_mp(manifest, metadata, checkpoint_sha):
    """Explicit F5A/04 origin declaration plus byte-pinned catalogue evidence."""
    tr = manifest.get("training") or {}
    _need(not tr.get("run_id") and not tr.get("dataset_id") and not tr.get("parent_run_id")
          and not tr.get("lineage"), "Udokumentowany lokalny trening MP — sprzeczność z zakresem")
    source = metadata.get("extra", {}).get("source", {})
    _need(source.get("kind") == "ultralytics_catalog" and source.get("model_key") == "yolo26n"
          and source.get("asset_name") == "yolo26n.pt", "Niepotwierdzone pochodzenie MP Ultralytics")
    _need(_hash(checkpoint_sha) and manifest.get("source", {}).get("checkpoint_sha256") == checkpoint_sha,
          "Niezgodny SHA checkpointu MP")
    variants = [v for v in manifest.get("variants", []) if v.get("id") == "ncnn-fp32"
                and v.get("runtime") == "ncnn" and v.get("precision") == "fp32"]
    _need(len(variants) == 1 and variants[0].get("files") and
          all(_hash(variants[0].get("sha256", {}).get(f)) for f in variants[0]["files"]),
          "Brak przypiętego wariantu MP NCNN FP32")
    return {"model_id": manifest["model_id"], "classification": "externally_pretrained/no_local_training",
            "basis": "F5A/04: decyzja operatora oraz zweryfikowany import Ultralytics",
            "checkpoint_sha256": checkpoint_sha, "variant_id": "ncnn-fp32",
            "artifact_sha256": variants[0]["sha256"], "producer_inventory": "OUTSIDE_LOCAL_SCOPE"}


def _inventory(payload, role, dataset_id):
    _need(payload.get("schema") == "alpr.training_source_hashes.v1" and payload.get("role") == role
          and payload.get("dataset_id") == dataset_id and payload.get("status") == "complete",
          "Brak kompletnego snapshotu własnego datasetu " + dataset_id)
    _need(all(payload.get(k, 0) == 0 for k in
              ("unresolved_source_count", "unresolved_dataset_count", "enumeration_error_count")),
          "Nierozliczone źródła lokalnego datasetu")
    rows = payload.get("source_scene_hashes")
    _need(isinstance(rows, list) and rows, "Brak SHA pełnych scen")
    seen, splits = set(), set()
    for row in rows:
        _need(_hash(row.get("sha256")) and row["sha256"] not in seen and
              isinstance(row.get("splits"), list) and row["splits"] and set(row["splits"]) <= set(SPLITS),
              "Błędny SHA sceny lub split")
        seen.add(row["sha256"])
        splits.update(row["splits"])
    _need(splits == set(SPLITS), "Niepełne train/val/test")
    return rows


def load_f5a_scope(day_path):
    """Native GUI importer of the already audited sources; no candidate scan."""
    day_path = Path(day_path).resolve()
    root = day_path.parents[4]
    _need(day_path == root / PROFILE["refs"]["day"][0], "Wybierz paczkę DAY z biblioteki Desktop")
    sources = {}
    for key, (relative, expected) in PROFILE["refs"].items():
        path = root / relative
        _need(path.is_file(), "Brak źródła: " + str(path))
        before = path.stat()
        actual = sha256_file(path)
        after = path.stat()
        _need(actual == expected and (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
              "Źródło zmieniło się lub ma inny SHA: " + str(path))
        sources[key] = {"path": str(path), "sha256": actual}
    packages = [read_package(sources[key]["path"]) for key in ("day", "mp", "mz_parent")]
    day, mp, mz_parent = packages
    external = verify_external_mp(_manifest(mp, "vehicle"), _json(sources["mp_metadata"]["path"]),
                                  sources["mp_checkpoint"]["sha256"])
    _need(external["model_id"] == "vehicle-yolo26n", "Niezgodny model ID MP")
    histories = {role: _json(sources[key]["path"])["runs"] for role, key in
                 (("plate", "mt_history"), ("character", "mz_history"))}
    parent_mt = _json(sources["parent_history"]["path"])["runs"][PARENTS["plate"][1]]
    local_models, sets = [], {}
    for role, (model_id, run_id, dataset_id) in MODELS.items():
        run = histories[role][run_id]
        parent_id, parent_run_id, parent_ds = PARENTS[role]
        manifest = _manifest(day, role)
        parent_manifest = _manifest(mp if role == "plate" else mz_parent, role)
        _need(manifest["model_id"] == model_id and parent_manifest["model_id"] == parent_id,
              "Brak znanego rodzica lub niespójne model ID")
        for raw, ref in ((manifest, role + "_checkpoint"), (parent_manifest, role + "_parent_checkpoint")):
            _need(raw.get("source", {}).get("checkpoint_sha256") == sources[ref]["sha256"],
                  "Model i checkpoint nie są zgodne")
        _need(run.get("parent_run_id") == parent_run_id and
              run.get("input_checkpoint_snapshot", {}).get("sha256") == sources[role + "_parent_checkpoint"]["sha256"] and
              run.get("output_checkpoint_snapshot", {}).get("best_checkpoint_sha256") == sources[role + "_checkpoint"]["sha256"],
              "Niespójny lokalny rodowód runu")
        frozen = run["training_dataset_snapshot"].get("training_source_hash_inventory", {})
        rows = _inventory(frozen, role, dataset_id)
        packaged = next(m for m in day["models"] if m["role"] == role)
        _need(rows == packaged["source_scene_hashes"], "Sceny snapshotu i paczki nie są zgodne")
        lineage = {r["run_id"]: r for r in manifest["training"]["lineage"]}
        _need(lineage[parent_run_id]["dataset_id"] == parent_ds and
              lineage[parent_run_id]["output_checkpoint_sha256"] == sources[role + "_parent_checkpoint"]["sha256"],
              "Nierozliczony lokalny rodzic")
        if role == "plate":
            _need(parent_mt["training_dataset_snapshot"]["dataset_id"] == parent_ds and
                  parent_mt["output_checkpoint_snapshot"]["best_checkpoint_sha256"] == sources["plate_parent_checkpoint"]["sha256"] and
                  parent_mt["training_dataset_snapshot"]["split_sha256"] == PROFILE["parent_split"] and
                  parent_mt["training_dataset_input_snapshot"]["split_sha256"] == PROFILE["parent_input_split"] and
                  parent_mt["dataset_preparation"]["status"] == "verified_historical_jpeg_repair" and
                  parent_mt["dataset_preparation"]["worker_log_sha256"] == sources["parent_log"]["sha256"] and
                  digest(rows) == PROFILE["parent_rows_sha256"], "Brak zweryfikowanego dowodu rodzica MT")
        else:
            parent_row = next(m for m in mz_parent["models"] if m["role"] == role)
            _need(parent_row["status"] == "complete" and parent_row["dataset_id"] == parent_ds and
                  parent_row["source_scene_hashes"] == rows and
                  histories[role][parent_run_id]["training_dataset_snapshot"]["dataset_id"] == parent_ds and
                  histories[role][parent_run_id]["output_checkpoint_snapshot"]["best_checkpoint_sha256"] == sources["character_parent_checkpoint"]["sha256"],
                  "Brak kompletnego dowodu rodzica MZ")
        for identity, run_identity, ds in ((model_id, run_id, dataset_id), (parent_id, parent_run_id, parent_ds)):
            local_models.append({"model_id": identity, "run_id": run_identity, "role": role,
                                 "dataset_id": ds, "source_scene_hashes": rows})
        sets[role] = {r["sha256"] for r in rows}
    union = sets["plate"] | sets["character"]
    counts = {"plate": len(sets["plate"]), "character": len(sets["character"]),
              "shared": len(sets["plate"] & sets["character"]), "union": len(union)}
    _need(counts == PROFILE["counts"] and digest(sorted(union)) == PROFILE["union_sha256"],
          "Niezgodna suma lokalnych SHA")
    aliases = parent_mt["dataset_preparation"].get("changed_files", [])
    _need(len(aliases) == PROFILE["alias_count"] and
          all(a.get("original_sha256") in union and a.get("current_sha256") in union for a in aliases),
          "Nierozliczone wersje JPEG")
    scope = {"profile": PROFILE["id"], "day_path": str(day_path), "sources": sources,
             "package_sha256": [p["sha256"] for p in packages], "local_models": local_models,
             "external_mp": external, "counts": counts, "known_aliases": aliases,
             "claim": CLAIM, "limitation": LIMITATION, "full_independence": "NOT_ASSESSED"}
    _need(all(sha256_file(ref["path"]) == ref["sha256"] for ref in sources.values()),
          "Źródło zmieniło się podczas odczytu")
    scope["sha256"] = digest(scope)
    return packages, scope


def scope_status(packages, splits, scope):
    try:
        _need(isinstance(scope, dict) and scope.get("profile") == PROFILE["id"] and
              scope.get("sha256") == digest({k: v for k, v in scope.items() if k != "sha256"}),
              "Niezgodny profil lub zapis lokalnego zakresu")
        _need(set(splits) == set(SPLITS), "Lokalny zakres wymaga train/val/test")
        _need([p["sha256"] for p in packages] == scope["package_sha256"],
              "Konfiguracja modeli zmieniła się — wczytaj zakres ponownie")
        return {"ok": True, "status": "LOCAL_SCOPE_VERIFIED", "scope_sha256": scope["sha256"],
                "similarity": "NOT_ASSESSED",
                "message": f"{EXACT_CLAIM}: MT {scope['counts']['plate']}, MZ {scope['counts']['character']}, "
                           f"wspólnych {scope['counts']['shared']}, suma {scope['counts']['union']} SHA. {LIMITATION}."}
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return {"ok": False, "status": "STOP", "message": str(exc)}


def verify_scope_sources(packages, splits, scope):
    status = scope_status(packages, splits, scope)
    _need(status["ok"], status["message"])
    current_packages, current_scope = load_f5a_scope(scope["day_path"])
    _need(current_packages == packages and current_scope == scope, "Źródła lub zakres zmieniły się od weryfikacji")
    return status


def local_index(scope):
    result = {}
    for model in scope["local_models"]:
        for row in model["source_scene_hashes"]:
            result.setdefault(row["sha256"], []).append({"package_id": PROFILE["id"],
                "model_id": model["model_id"], "role": model["role"], "splits": row["splits"]})
    return result


def check_local_paths(scope, source, output):
    root = Path(scope["day_path"]).parents[4].resolve()
    for path in (Path(source).resolve(), Path(output).resolve()):
        _need("final_test" not in {p.casefold() for p in path.parts}, "Chroniony final_test")
        _need(path != root and root not in path.parents and path not in root.parents,
              "Kandydaci i output B muszą być poza repozytorium Desktop i jego chronionymi danymi")


def review_valid(review, row, scope):
    return bool(review and review.get("reviewed") is True and review.get("note", "").strip()
                and review.get("candidate_sha256") == row["candidate_sha256"]
                and review.get("scope_sha256") == scope["sha256"])


def require_local_copy(state, records):
    scope = state["local_training_scope"]
    check_local_paths(scope, state["source_dir"], state["output_dir"])
    status = verify_scope_sources(state["packages"], state["split_filter"], scope)
    _need(state.get("local_training_status", {}).get("exact_overlap") == "CHECKED",
          "Brak zakończonej kontroli exact-overlap kandydatów")
    index = local_index(scope)
    for row in records:
        _need(row.get("decision") == "unlabeled" and _hash(row.get("candidate_sha256")),
              "Obraz niekwalifikowany do selekcji")
        _need(row.get("candidate_sha256") not in index, "TRAIN/EVAL overlap lokalnej sceny")
    return status
