"""An experiment's required models are independent of the packages selected in UI."""
import copy
import hashlib
import json
import re
from pathlib import Path

from .packages import SPLITS, MISSING_INVENTORY, inventory_complete, overlap_index, read_package

SCHEMA = "alpr.eval_independence_contract.v1"


def validate_contract(contract):
    if not isinstance(contract, dict) or contract.get("schema") != SCHEMA or not contract.get("experiment_id"):
        raise ValueError("Brak kontraktu eksperymentu z pełną listą wymaganych modeli i rodziców.")
    required = contract.get("required_models")
    if not isinstance(required, list) or not required:
        raise ValueError("Kontrakt nie zawiera wymaganych modeli.")
    ids = set()
    for model in required:
        if (not model.get("model_id") or model["model_id"] in ids
                or model.get("role") not in {"plate", "character", "vehicle"}
                or not re.fullmatch(r"[0-9a-f]{64}", str(model.get("inventory_sha256", "")))
                or not isinstance(model.get("parent_model_ids"), list)):
            raise ValueError("Niejednoznaczny model, SHA inventory lub brak jawnej listy rodziców.")
        ids.add(model["model_id"])
    by_id = {row["model_id"]: row for row in required}
    def visit(identity, chain):
        if identity not in ids or identity in chain:
            raise ValueError("Niepełny lub cykliczny rodowód w kontrakcie eksperymentu.")
        for parent in by_id[identity]["parent_model_ids"]:
            visit(parent, chain | {identity})
    for identity in ids:
        visit(identity, set())
    if contract.get("scope") == "alpr_pipeline":
        if not {"plate", "character"} <= {row["role"] for row in required}:
            raise ValueError("Eksperyment ALPR wymaga MT i MZ, także modeli rodzicielskich.")
    elif contract.get("scope") == "single_stage":
        if len({row["role"] for row in required}) != 1:
            raise ValueError("Zakres single_stage wymaga jednej roli modeli.")
    else:
        raise ValueError("Kontrakt wymaga scope: alpr_pipeline lub single_stage.")
    return contract


def read_contract(path):
    return validate_contract(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def independence_status(packages, splits, contract):
    try:
        validate_contract(contract)
        if set(splits) != set(SPLITS):
            raise ValueError("Niezależny EVAL wymaga kontroli train, val i test.")
        if not inventory_complete(packages):
            raise ValueError("Niekompletne inventory źródłowych scen modeli.")
        available = {}
        for package in packages:
            for model in package["models"]:
                previous = available.get(model["model_id"])
                if previous and (previous["inventory_sha256"], previous["role"]) != (model["inventory_sha256"], model["role"]):
                    raise ValueError("Sprzeczne inventory tego samego modelu.")
                available[model["model_id"]] = model
        for expected in contract["required_models"]:
            actual = available.get(expected["model_id"])
            if actual is None:
                raise ValueError("Brak wymaganego modelu: " + expected["model_id"])
            if any(actual.get(key) != expected[key] for key in ("role", "inventory_sha256")):
                raise ValueError("Tożsamość inventory nie zgadza się z kontraktem: " + expected["model_id"])
        digest = hashlib.sha256(json.dumps(contract, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")).encode("utf-8")).hexdigest()
        return {"ok": True, "status": "PASS", "contract_sha256": digest,
                "experiment_id": contract["experiment_id"], "required_models": len(contract["required_models"]),
                "scope": contract["scope"],
                "message": f"{contract['experiment_id']}: {contract['scope']}, {len(contract['required_models'])} modeli; "
                           "cały kontrakt i train/val/test sprawdzone po SHA scen. "
                           "Zakres niezależności ograniczony do jawnego kontraktu."}
    except (ValueError, TypeError, KeyError) as exc:
        return {"ok": False, "status": "INCOMPLETE", "message": str(exc)}


def require_copy_independence(state, records):
    """Recheck immutable package bytes and candidates before any copy/journal replay."""
    if state.get("local_training_scope") is not None:
        if state.get("experiment_contract") is not None:
            raise ValueError("Nie łącz ścisłego kontraktu v1 z lokalnym zakresem B")
        from .local_training import require_local_copy
        return require_local_copy(state, records)
    if not inventory_complete(state["packages"]):
        raise ValueError(MISSING_INVENTORY)
    status = independence_status(state["packages"], state["split_filter"], state.get("experiment_contract"))
    if not status["ok"]:
        raise ValueError(status["message"] + " Kopiowanie zablokowane; szkic można zachować.")
    packages = [read_package(package["path"]) for package in state["packages"]]
    if packages != state["packages"]:
        raise ValueError("Pakiet zmienił się od skanowania; potrzebna nowa sesja.")
    index = overlap_index(packages, SPLITS)
    if any(row.get("candidate_sha256") in index for row in records):
        raise ValueError("TRAIN/EVAL overlap: zaznaczona scena występuje w źródłach wymaganego modelu.")
    return copy.deepcopy(status)
