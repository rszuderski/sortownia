"""Explicit image-SHA lists. Never harvest arbitrary hashes from JSON trees."""
import csv
import hashlib
import io
import json
import re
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
