"""Explicit image-SHA lists. Never harvest arbitrary hashes from JSON trees."""
import csv
import hashlib
import io
import json
import re
import os
import copy
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

SCHEMA = "alpr.image_exclusion_source.v1"
HASH = re.compile(r"[0-9a-fA-F]{64}")
IMAGE_FIELDS = ("candidate_sha256", "source_image_sha256", "source_file_sha256",
                "image_sha256", "photo_sha256")
ID_FIELDS = ("source_image_id", "image_id")


def image_hash(value):
    if not isinstance(value, str) or not HASH.fullmatch(value.strip()):
        raise ValueError("Nieprawidłowy SHA-256 fotografii: wymagane 64 znaki szesnastkowe.")
    return value.strip().lower()


def _record(value, *, generic=True):
    if isinstance(value, str):
        return image_hash(value)
    if not isinstance(value, dict):
        raise ValueError("Pozycja wykazu nie jest SHA ani rekordem fotografii.")
    values = [image_hash(value[k]) for k in IMAGE_FIELDS if value.get(k) not in (None, "")]
    if generic and value.get("sha256") not in (None, ""):
        if not values and (any(k in value for k in ("model_id", "package_id", "archive_path"))
                           or value.get("kind") in ("crop", "model", "archive", "manifest")):
            raise ValueError("SHA modelu lub archiwum nie jest SHA fotografii.")
        values.append(image_hash(value["sha256"]))
    for key in ID_FIELDS:
        identity = value.get(key, "")
        if isinstance(identity, str) and identity.startswith("img-sha256-"):
            values.append(image_hash(identity[len("img-sha256-"):]))
    if not values or len(set(values)) != 1:
        raise ValueError("Brak jednoznacznego SHA fotografii lub sprzeczność z identyfikatorem img-sha256.")
    return values[0]


def _json_rows(data):
    if isinstance(data, list):
        return "JSON: lista fotografii", data, True
    if not isinstance(data, dict):
        raise ValueError("Nieobsługiwany wykaz JSON.")
    schema = data.get("schema")
    if schema in ("alpr.eval_sorting_manifest.v1", "alpr.eval_sorting_manifest.v2"):
        records = data.get("records")
        if not isinstance(records, list):
            raise ValueError("Manifest Sortowni nie zawiera listy records.")
        if not all(isinstance(r, dict) for r in records):
            raise ValueError("Nieprawidłowy rekord manifestu Sortowni.")
        # A sorter manifest also contains scanned but never copied candidates.
        rows = [r for r in records if r.get("output_path") and
                (r.get("export_status") in ("copied", "outdated") if schema.endswith(".v2")
                 else r.get("decision") == "bucket")]
        return schema, rows, False
    if schema == "alpr.training_source_hashes.v1":
        return schema, data.get("source_scene_hashes"), True
    if schema == "alpr.f5a.a2.mapping.v1":
        return schema, data.get("exposures"), False
    if schema == "alpr.photo_reference.v3":
        images = data.get("images")
        if not isinstance(images, dict):
            raise ValueError("Referencja fotografii nie zawiera rejestru images.")
        return schema, list(images.values()), False
    if schema not in (None, "alpr.image_exclusions.v1"):
        raise ValueError("Nieobsługiwany schemat JSON. Nie odczytano SHA modeli, manifestów ani archiwów.")
    for key in ("images", "photos", "source_scene_hashes"):
        if key in data:
            return "JSON: " + key, data[key], True
    raise ValueError("JSON nie zawiera jawnej listy fotografii (images/photos/source_scene_hashes).")


def read_list(path):
    path = Path(path).resolve(strict=True)
    if path.is_dir():
        return read_folder(path)
    if not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Wykaz musi być plikiem do 64 MiB.")
    before = stamp(path)
    raw = path.read_bytes()
    if stamp(path) != before:
        raise ValueError("Wykaz zmienił się podczas odczytu. Dodaj go ponownie.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Wykaz musi mieć kodowanie UTF-8.") from exc
    ext = path.suffix.lower()
    if ext == ".json":
        fmt, rows, generic = _json_rows(json.loads(text))
    elif ext == ".csv":
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        names = {str(n).strip().lower().replace("-", "") for n in reader.fieldnames or ()}
        if not names.intersection((*IMAGE_FIELDS, *ID_FIELDS, "sha256")):
            raise ValueError("CSV nie ma kolumny SHA fotografii, np. candidate_sha256 lub sha256.")
        rows = []
        try:
            for row in reader:
                if None in row:
                    raise ValueError("Nieprawidłowa liczba kolumn CSV.")
                rows.append({k.strip().lower().replace("-", ""): v for k, v in row.items()})
        except csv.Error as exc:
            raise ValueError("Nieprawidłowy CSV wykazu fotografii: " + str(exc)) from exc
        fmt, generic = "CSV: SHA fotografii", True
    elif ext == ".txt":
        rows = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        fmt, generic = "TXT: SHA-256 w wierszach", True
    else:
        raise ValueError("Obsługiwane wykazy: JSON, CSV i TXT.")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Wykaz nie zawiera fotografii do wykluczenia.")
    hashes = []
    for number, row in enumerate(rows, 1):
        try:
            hashes.append(_record(row, generic=generic))
        except ValueError as exc:
            raise ValueError(f"Pozycja {number}: {exc}") from exc
    return {"schema": SCHEMA, "path": str(path), "file_sha256": hashlib.sha256(raw).hexdigest(),
            "format": fmt, "row_count": len(hashes), "image_count": len(set(hashes)),
            "hashes": sorted(set(hashes))}


def index(sources):
    result = {}
    for source in sources:
        if source.get("schema") != SCHEMA or not isinstance(source.get("hashes"), list):
            raise ValueError("Nieprawidłowy zapis wykazu wykluczeń.")
        image_hash(source.get("file_sha256"))
        if len(set(source["hashes"])) != source.get("image_count"):
            raise ValueError("Niezgodna liczba SHA w zapisanym wykazie.")
        for value in source["hashes"]:
            result.setdefault(image_hash(value), []).append(source["path"])
    return result


def stamp(path):
    path = Path(path)
    if path.is_dir():
        return tuple((p.relative_to(path).as_posix(), *stamp(p)) for p in _folder_images(path))
    s = path.stat()
    return s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino


def _folder_images(root):
    paths = sorted((p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS),
                   key=lambda p: p.relative_to(root).as_posix())
    for path in paths:
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("Wcześniejszy zbiór zawiera dowiązanie poza folder fotografii: " + str(path))
    return paths


def read_folder(path):
    """Pin original-photo bytes; use the same exclusion index and recheck gate."""
    path = Path(path).resolve(strict=True)
    before = stamp(path)
    if not before:
        raise ValueError("W wybranym folderze nie ma fotografii do wykluczenia.")
    files = []
    for relative, *_metadata in before:
        photo = path / relative
        data = photo.read_bytes()
        try:
            with Image.open(io.BytesIO(data)) as image:
                image.load()
        except Exception as exc:
            raise ValueError("Nie można odczytać fotografii wcześniejszego zbioru: " + relative) from exc
        files.append(dict(relative_path=relative, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data)))
    if stamp(path) != before:
        raise ValueError("Folder fotografii zmienił się podczas odczytu. Wczytaj go ponownie.")
    hashes = sorted({f["sha256"] for f in files})
    pin = hashlib.sha256(json.dumps(files, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    return dict(schema=SCHEMA, path=str(path), kind="photo_folder", file_sha256=pin,
                format="Folder oryginalnych fotografii", row_count=len(files), image_count=len(hashes), hashes=hashes, files=files)


def verify(sources):
    """Byte pin and parsed image population must both match the saved scan."""
    current = [read_list(source["path"]) for source in sources]
    if current != sources:
        raise ValueError("Wykaz wykluczeń zmienił się. Użyj „Sprawdź wykazy ponownie”; etykiety są zachowane.")
    return index(current)


def source_id(source):
    """Stable source identity; display names never enter the byte-pinned record."""
    path = os.path.normcase(str(Path(source["path"]).resolve()))
    return "source-" + hashlib.sha256(path.encode("utf-8")).hexdigest()


def validate_source_labels(labels, sources):
    known = {source_id(s) for s in sources}
    if not isinstance(labels, dict):
        raise ValueError("Nieprawidłowy zapis nazw zbiorów.")
    for key, name in labels.items():
        if key not in known or not isinstance(name, str) or not name.strip() or len(name) > 160 or any(c in name for c in "\r\n\t"):
            raise ValueError("Nazwa musi dotyczyć wczytanego zbioru i mieć od 1 do 160 znaków w jednym wierszu.")
    return {key: name.strip() for key, name in labels.items()}


def source_names(sources, labels=None):
    labels = labels or {}
    names = []
    for source in sources:
        path = Path(source["path"])
        default = f"{path.parent.name or path.anchor} / {path.name}"
        names.append(labels.get(source_id(source), default))
    totals = Counter(name.casefold() for name in names)
    return {source_id(s): name + (f" [{i + 1}]" if totals[name.casefold()] > 1 else "")
            for i, (s, name) in enumerate(zip(sources, names))}


def overlap_summary(sources):
    """Counts from cached hashes: duplicate entries and shared distinct SHA differ."""
    counts = Counter(h for source in sources for h in set(source["hashes"]))
    total = sum(counts.values())
    return {"sources": len(sources), "sum_counts": total, "union": len(counts),
            "excess_entries": total - len(counts), "shared_unique_sha": sum(n >= 2 for n in counts.values())}


def _stamp_digest(path):
    return hashlib.sha256(json.dumps(stamp(path), ensure_ascii=False).encode("utf-8")).hexdigest()


def _training_view(context):
    """Use the established strict/local B verifiers; never synthesize training GT."""
    from .packages import SPLITS
    packages, splits = context["packages"], context["splits"]
    scope = context.get("local_training_scope")
    if scope is not None:
        from .local_training import verify_scope_sources, local_index
        verify_scope_sources(packages, splits, scope)
        hashes = sorted(local_index(scope))
        pins = copy.deepcopy(scope["sources"])
        name = "MT/MZ (B) — znane lokalne źródła"
        identity = "training-" + scope["sha256"]
        detail = {"profile": scope["profile"], "scope_sha256": scope["sha256"], "counts": scope["counts"]}
    else:
        from .experiment import require_copy_independence
        state = {"packages": packages, "split_filter": splits, "experiment_contract": context.get("experiment_contract")}
        checked = require_copy_independence(state, [])
        models = [m for p in packages for m in p["models"] if m["role"] in ("plate", "character")]
        if not models:
            raise ValueError("Brak zweryfikowanych źródłowych SHA MT/MZ w aktywnym kontrakcie.")
        hashes = sorted({row["sha256"] for m in models for row in m["source_scene_hashes"]})
        pins = {str(i): {"path": p["path"], "sha256": p["sha256"]} for i, p in enumerate(packages)}
        identity = "training-" + checked["contract_sha256"]
        name = "MT/MZ — źródła aktywnego kontraktu"
        detail = {"contract_sha256": checked["contract_sha256"], "models": [m["model_id"] for m in models]}
    if set(splits) != set(SPLITS) or not hashes:
        raise ValueError("Porównanie MT/MZ wymaga zweryfikowanych źródeł dla train, val i test.")
    return {"id": identity, "name": name, "kind": "training", "path": None, "hashes": hashes,
            "image_count": len(hashes), "pins": pins, "scope": detail,
            "limitation": "Znane lokalne SHA MT/MZ; zewnętrzny pretraining i podobne ujęcia poza zakresem."}


class DatasetComparison:
    """Read-only set audit. It neither changes selection nor copies source photos."""

    def __init__(self, sources, labels=None, training_context=None):
        self.sources = copy.deepcopy(list(sources))
        self.labels = validate_source_labels(labels or {}, self.sources)
        if len({source_id(s) for s in self.sources}) != len(self.sources):
            raise ValueError("Ten sam wykaz lub folder dodano więcej niż raz.")
        self.training_context = copy.deepcopy(training_context)
        self.guard = {s["path"]: _stamp_digest(s["path"]) for s in self.sources}
        verify(self.sources)
        names = source_names(self.sources, self.labels)
        self.views = [{"id": source_id(s), "name": names[source_id(s)], "path": s["path"],
                       "kind": "folder" if s.get("kind") == "photo_folder" else "sha_list",
                       "hashes": sorted(set(s["hashes"])), "image_count": s["image_count"],
                       "file_sha256": s["file_sha256"], "format": s["format"]} for s in self.sources]
        self.training = None
        if training_context is not None:
            profile = training_context.get("local_training_scope")
            pins = profile["sources"].values() if profile is not None else training_context["packages"]
            self.guard.update({p["path"]: _stamp_digest(p["path"]) for p in pins})
            self.training = _training_view(training_context)
            self.views.append(self.training)
        self.sets = {v["id"]: set(v["hashes"]) for v in self.views}
        self.by_id = {v["id"]: v for v in self.views}
        self.paths = {v["id"]: {} for v in self.views}
        for source in self.sources:
            self._read_path_metadata(source)
        self.verified_at = datetime.now(timezone.utc).isoformat()
        # Initialization runs in the audit worker. Check the whole interval.
        if any(_stamp_digest(path) != pin for path, pin in self.guard.items()):
            raise ValueError("Źródła zmieniły się podczas odczytu audytu.")
        self._status = dict(ok=True, status="VERIFIED_SNAPSHOT", message="Zapisany audyt źródeł; ponowna kontrola przy eksporcie.")
        self.require_current()

    def close(self):
        pass  # no watcher, timer or worker owns this read-only snapshot

    def current_status(self):
        return dict(self._status)

    def require_current(self, *, full=False):
        if not self._status["ok"]:
            raise ValueError(self._status["message"])
        if full:
            try:
                if any(_stamp_digest(path) != pin for path,pin in self.guard.items()):
                    raise ValueError("Źródła zmieniły się od odczytu audytu.")
                verify(self.sources)
                if self.training_context is not None and _training_view(self.training_context) != self.training:
                    raise ValueError("Źródła MT/MZ zmieniły się. Porównaj zbiory ponownie.")
                if any(_stamp_digest(path) != pin for path,pin in self.guard.items()):
                    raise ValueError("Źródła zmieniły się podczas eksportu audytu.")
            except (ValueError, OSError) as exc:
                self._status = dict(ok=False, status="STALE", message=str(exc)+" Sprawdź źródła ponownie.")
                raise

    def matrix(self):
        return [[len(self.sets[a["id"]] & self.sets[b["id"]]) for b in self.views] for a in self.views]

    def intersection(self, first, second):
        self.require_current()
        return sorted(self.sets[first] & self.sets[second])

    def comparison(self, compared_id, f4_source_id=None):
        self.require_current()
        if compared_id not in self.sets or self.by_id[compared_id]["kind"] == "training":
            raise ValueError("Wybierz zbiór fotografii do porównania.")
        references = [v for v in self.views if v["id"] != compared_id]
        if f4_source_id is not None and f4_source_id not in {r["id"] for r in references if r["kind"] != "training"}:
            raise ValueError("Wykaz F4 musi należeć do zakresu odniesienia, nie do porównywanego zbioru.")
        union = set().union(*(self.sets[v["id"]] for v in references))
        selected = self.sets[compared_id]
        collision = sorted(selected & union)
        absent = sorted(selected - union)
        return {"compared_source_id": compared_id, "compared_source_name": self.by_id[compared_id]["name"],
                "reference_source_ids": [v["id"] for v in references], "reference_union_count": len(union),
                "compared_count": len(selected), "collision_count": len(collision), "not_in_union_count": len(absent),
                "collision_sha256": collision, "not_in_union_sha256": absent,
                "f4": {"status": "USER_DESIGNATED_SOURCE" if f4_source_id else "NOT_VERIFIED",
                       "source_id": f4_source_id, "collision_count": len(selected & self.sets[f4_source_id]) if f4_source_id else None},
                "training": {"status": "INCLUDED_VERIFIED_SCOPE" if self.training else "NOT_INCLUDED",
                             "known_sha_count": self.training["image_count"] if self.training else None}}

    def _read_path_metadata(self, source):
        target = self.paths[source_id(source)]
        if source.get("kind") == "photo_folder":
            for item in source["files"]:
                target.setdefault(item["sha256"], []).append(str(Path(source["path"]) / item["relative_path"]))
            return
        path = Path(source["path"])
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source["file_sha256"]:
            raise ValueError("Wykaz zmienił się przed odczytem ścieżek.")
        if path.suffix.lower() == ".json":
            _, rows, generic = _json_rows(json.loads(raw.decode("utf-8-sig")))
        elif path.suffix.lower() == ".csv":
            text = raw.decode("utf-8-sig")
            try: dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
            except csv.Error: dialect = csv.excel
            rows = [{k.strip().lower().replace("-", ""): v for k, v in row.items()}
                    for row in csv.DictReader(io.StringIO(text), dialect=dialect)]
            generic = True
        else:
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            digest = _record(row, generic=generic)
            for key in ("output_path", "source_path", "photo_path"):
                value = row.get(key)
                if isinstance(value, str) and value.strip():
                    candidate = Path(value)
                    if not candidate.is_absolute():
                        candidate = path.parent / candidate
                    target.setdefault(digest, []).append(str(candidate))

    def locations(self, digest, ids=None, *, _check_current=True):
        """Show only explicit paths. Hash each returned file; never search by name."""
        if _check_current:
            self.require_current()
        found = []
        for identity in ids or self.sets:
            if digest not in self.sets[identity]:
                continue
            candidates = sorted(set(self.paths[identity].get(digest, [])))
            if not candidates:
                found.append({"source_id": identity, "source_name": self.by_id[identity]["name"],
                              "path": None, "status": "NO_PATH", "message": "brak ścieżki"})
            for name in candidates:
                try:
                    data = Path(name).read_bytes()
                    matched = hashlib.sha256(data).hexdigest() == digest
                    status, message = ("VERIFIED", "SHA zgodne") if matched else ("SHA_MISMATCH", "inne SHA — bez podglądu")
                except OSError:
                    status, message = "UNAVAILABLE", "plik niedostępny — bez podglądu"
                found.append({"source_id": identity, "source_name": self.by_id[identity]["name"],
                              "path": name, "status": status, "message": message})
        if _check_current:
            self.require_current()
        return found

    def preview_bytes(self, path, digest):
        self.require_current()
        if not any(path in entries.get(digest, []) for entries in self.paths.values()):
            raise ValueError("Ścieżka nie pochodzi z odczytanego źródła.")
        data = Path(path).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("SHA zdjęcia jest inne — podgląd zablokowany.")
        self.require_current()
        return data

    def export(self, root, compared_id, f4_source_id=None):
        from .core import atomic_write, json_bytes
        self.require_current(full=True)
        comparison = self.comparison(compared_id, f4_source_id)
        records = []
        for digest in sorted(self.sets[compared_id]):
            references = [v for v in self.views if v["id"] != compared_id and digest in self.sets[v["id"]]]
            locations = self.locations(digest, _check_current=False)
            photo_paths = [f["path"] for f in locations if f["source_id"] == compared_id and f["status"] == "VERIFIED"]
            records.append({"sha256": digest, "source_id": compared_id, "source_name": self.by_id[compared_id]["name"],
                            "source_path": self.by_id[compared_id]["path"], "verified_photo_paths": photo_paths,
                            "photo_path_status": "VERIFIED" if photo_paths else "NO_VERIFIED_PATH",
                            "reference_source_ids": [v["id"] for v in references], "reference_source_names": [v["name"] for v in references],
                            "collision_status": "COLLISION" if references else "NOT_IN_REFERENCE_UNION", "locations": locations})
        self.require_current(full=True)
        report = {"schema": "alpr.source_set_audit.v1", "verified_at": self.verified_at,
                  "exported_at": datetime.now(timezone.utc).isoformat(), "status": "VERIFIED_IN_STATED_SCOPE",
                  "sources": self.views, "source_labels": self.labels, "source_pins": self.sources,
                  "matrix": self.matrix(), "summary": overlap_summary(self.sources), "comparison": comparison,
                  "records": records, "limitations": ["Brak identycznego SHA nie wyklucza podobnych ujęć.",
                      "Nie oceniono nieznanego pretrainingu."] + ([] if f4_source_id else ["F4: brak potwierdzonego wykazu; wynik nie oznacza pełnej niezależności."])}
        directory = Path(root) / ("audyt_zbiorow_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8])
        directory.mkdir(parents=True, exist_ok=False)
        files = {"json": "audyt_zbiorow.json", "csv": "audyt_zbiorow.csv", "no_collision": "sha_bez_kolizji.txt", "collision": "sha_kolizje.txt"}
        stream = io.StringIO(newline="")
        fields = [k for k in records[0] if k != "locations"] if records else ["sha256", "collision_status"]
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader()
        for row in records:
            writer.writerow({k: json.dumps(row[k], ensure_ascii=False) if isinstance(row[k], list) else row[k] for k in fields})
        atomic_write(directory / files["csv"], stream.getvalue().encode("utf-8-sig"))
        report["list_exports"] = {}
        for key, hashes in (("no_collision", comparison["not_in_union_sha256"]), ("collision", comparison["collision_sha256"])):
            content = "\n".join(hashes) + "\n" if hashes else "# Pusty wykaz: brak fotografii w tej kategorii; nie ma źródła do dodania.\n"
            atomic_write(directory / files[key], content.encode("utf-8"))
            report["list_exports"][key] = {"file": files[key], "count": len(hashes), "import_status": "SUPPORTED_SHA_TXT" if hashes else "EMPTY_NO_SOURCE_TO_ADD"}
        self.require_current()
        atomic_write(directory / files["json"], json_bytes(report))
        return {"directory": str(directory), "files": files, "comparison": comparison}
