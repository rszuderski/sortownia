"""Copy-only sorting, audit manifests and resumable sessions; no GUI imports."""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from . import __version__
from .packages import MISSING_INVENTORY, SPLITS, inventory_complete, overlap_index, sha256_file

SCHEMA = "alpr.eval_sorting_session.v1"
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
FIELDS = ("source_path", "source_relative_path", "candidate_sha256", "decision", "bucket_name",
          "output_path", "timestamp", "overlap_split", "overlap_package_ids", "overlap_model_ids", "overlap_roles")


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_write(path, data):
    path = Path(path)
    handle, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(5):
            try:
                os.replace(name, path)
                break
            except PermissionError as exc:
                # Windows readers/antivirus can briefly deny replacement. All
                # current UI saves use workers, so this bounded retry cannot
                # stall navigation. Persistent permission errors still surface.
                if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == 4:
                    raise
                time.sleep(0.02 * (2 ** attempt))
    finally:
        if os.path.exists(name):
            os.unlink(name)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def validate_bucket_name(name):
    if not isinstance(name, str) or not name or len(name) > 80 or name != name.strip():
        raise ValueError("Nazwa kubełka: 1–80 znaków, bez spacji na początku i końcu")
    if name.endswith(".") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name in {".", ".."}:
        raise ValueError("Nazwa kubełka zawiera znaki niedozwolone w Windows")
    stem = name.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} or re.fullmatch(r"(COM|LPT)[1-9¹²³]", stem):
        raise ValueError("Ta nazwa jest zarezerwowana przez Windows")
    if name.casefold().startswith(("sorting_", "eval_sorter", ".sorter")):
        raise ValueError("Ta nazwa jest zarezerwowana dla plików sesji")
    return name


class OutputLock:
    """OS lock released even after a process crash; the lock file is harmless."""
    def __init__(self, root, *, filename=".sorter.lock"):
        self.stream = (root / filename).open("a+b")
        if os.fstat(self.stream.fileno()).st_size == 0:
            self.stream.write(b"0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.stream.close()
            raise ValueError("Ten output jest otwarty w innym oknie sortowni") from exc

    def close(self):
        self.stream.close()


class SortingSession:
    def __init__(self, output):
        self.output = Path(output).resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        for name in (".sorter.lock", "eval_sorter.log"):
            path = self.output / name
            if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
                raise ValueError("Pliki techniczne outputu nie mogą być dowiązaniami")
        self.lock = OutputLock(self.output)
        self.log = logging.getLogger(f"eval_sorter.{uuid.uuid4().hex}")
        self.log.setLevel(logging.INFO)
        self.log.propagate = False
        try:
            handler = logging.FileHandler(self.output / "eval_sorter.log", encoding="utf-8")
        except BaseException:
            self.lock.close()
            raise
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        self.log.addHandler(handler)
        self.state = {}

    def close(self):
        for handler in list(self.log.handlers):
            handler.close()
            self.log.removeHandler(handler)
        self.lock.close()

    @classmethod
    def scan(cls, source, output, packages, splits=SPLITS, buckets=(), progress=None, cancelled=None, experiment_contract=None,
             local_training_scope=None, _exclusion_sources=()):
        source, output = Path(source).resolve(), Path(output).resolve()
        if not source.is_dir():
            raise ValueError("Katalog źródłowy nie istnieje")
        if source == output or source in output.parents or output in source.parents:
            raise ValueError("Katalog źródłowy i output muszą być rozłączne")
        if (output / "sorting_session.json").exists():
            raise ValueError("W tym output istnieje sesja — wybierz Wznów")
        names = [validate_bucket_name(name) for name in buckets]
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError("Nazwy kubełków muszą być unikalne")
        from .experiment import independence_status
        independence = independence_status(packages, splits, experiment_contract)
        if local_training_scope is not None:
            if experiment_contract is not None:
                raise ValueError("Nie łącz ścisłego kontraktu v1 z lokalnym zakresem B")
            from .local_training import verify_scope_sources, local_index, check_local_paths
            check_local_paths(local_training_scope, source, output)
            local_status = verify_scope_sources(packages, splits, local_training_scope)
            index = local_index(local_training_scope)
        else:
            index = overlap_index(packages, splits)
        session = cls(output)
        try:
            for filename in ("sorting_manifest.csv", "sorting_manifest.json", "sorting_session.json", ".sorter-copy.json"):
                if (output / filename).exists():
                    raise ValueError("Output zawiera wcześniejsze pliki sesji")
            candidates = sorted((p for p in source.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSIONS),
                                key=lambda p: (p.relative_to(source).as_posix().casefold(), str(p)))
            records, seen = [], set()
            for number, path in enumerate(candidates, 1):
                if cancelled and cancelled():
                    raise InterruptedError("Skanowanie anulowane")
                row = dict.fromkeys(FIELDS, "")
                row.update(source_path=str(path), source_relative_path=path.relative_to(source).as_posix(),
                           decision="pending", timestamp=now(), width=0, height=0,
                           overlap_split=[], overlap_package_ids=[], overlap_model_ids=[], overlap_roles=[])
                try:
                    if local_training_scope is not None:
                        # Preserve the B policy; make future denials unambiguous.
                        guard = ("protected_path" if "final_test" in {p.casefold() for p in path.resolve().parts}
                                 else "symlink" if path.is_symlink()
                                 else "hardlink" if path.stat().st_nlink > 1 else None)
                        if guard:
                            row["guard_reason"] = guard
                            raise ValueError("Chroniony obszar lub dowiązanie — nie odczytano obrazu")
                    if not path.resolve().is_relative_to(source):
                        raise ValueError("Dowiązanie prowadzi poza katalog źródłowy")
                    data = path.read_bytes()
                    sha = hashlib.sha256(data).hexdigest()
                    row["candidate_sha256"] = sha
                    hits = index.get(sha, [])
                    row.update(overlap_split=sorted({s for h in hits for s in h["splits"]}),
                               overlap_package_ids=sorted({h["package_id"] for h in hits}),
                               overlap_model_ids=sorted({h["model_id"] for h in hits}),
                               overlap_roles=sorted({h["role"] for h in hits}))
                    with Image.open(io.BytesIO(data)) as image:
                        image.load()
                        row.update(width=image.width, height=image.height)
                    if sha in seen:
                        row["decision"] = "duplicate_candidate"
                    elif hits:
                        row["decision"] = "excluded_model_overlap"
                    seen.add(sha)
                except Exception as exc:
                    row.update(decision="unreadable", error=str(exc))
                    session.log.exception("Nieczytelny kandydat: %s", path)
                records.append(row)
                if progress:
                    progress(number, len(candidates))
            state = {"schema": SCHEMA, "version": 1, "program_version": __version__,
                     "session_id": uuid.uuid4().hex, "created_at": now(), "source_dir": str(source),
                     "output_dir": str(output), "packages": copy.deepcopy(packages), "split_filter": sorted(splits),
                     "inventory_complete": inventory_complete(packages),
                     "experiment_contract": copy.deepcopy(experiment_contract), "independence": independence,
                     "buckets": names, "owned_bucket_dirs": [],
                     "records": records, "queue": [i for i, r in enumerate(records) if r["decision"] == "pending"],
                     "history": [], "events": [], "pending_cleanup": None}
            if _exclusion_sources:
                # The v2 adapter must retain its pins even if interrupted
                # between this first durable scan and draft initialization.
                state["exclusion_sources"] = copy.deepcopy(list(_exclusion_sources))
            if local_training_scope is not None:
                state["local_training_scope"] = copy.deepcopy(local_training_scope)
                state["local_training_status"] = {**local_status, "exact_overlap": "CHECKED",
                    "exact_excluded": sum(r["decision"] == "excluded_model_overlap" for r in records)}
            session._commit(state)
            session.log.info("Skanowanie zakończone: %s", state["counts"])
            return session
        except BaseException:
            session.log.exception("Skanowanie nie zostało ukończone")
            session.close()
            raise

    @classmethod
    def resume(cls, output):
        session = cls(output)
        try:
            session.state = json.loads((session.output / "sorting_session.json").read_text(encoding="utf-8"))
            state = session.state
            if state.get("schema") != SCHEMA or state.get("version") != 1:
                raise ValueError("Nieobsługiwana wersja sesji")
            if Path(state["output_dir"]).resolve() != session.output:
                raise ValueError("Przeniesiono output sesji; przywróć jego pierwotną lokalizację")
            source = Path(state["source_dir"]).resolve()
            if source == session.output or source in session.output.parents or session.output in source.parents:
                raise ValueError("Sesja ma nakładające się katalogi source/output")
            for name in state["buckets"]:
                validate_bucket_name(name)
            expected = {i for i, r in enumerate(state["records"]) if r["decision"] == "pending"}
            if set(state["queue"]) != expected or len(state["queue"]) != len(expected):
                raise ValueError("Niespójna kolejka sesji")
            state["inventory_complete"] = inventory_complete(state["packages"])
            from .experiment import independence_status
            state["independence"] = independence_status(state["packages"], state["split_filter"], state.get("experiment_contract"))
            if state.get("local_training_scope") is not None:
                from .local_training import scope_status
                state["local_training_status"].update(scope_status(state["packages"], state["split_filter"], state["local_training_scope"]))
            session._recover_assignment()
            session._finish_cleanup()
            session._write_manifests()
            session.log.info("Wznowiono sesję %s", state["session_id"])
            return session
        except BaseException:
            session.log.exception("Nie udało się wznowić sesji")
            session.close()
            raise

    @property
    def current(self):
        return self.state["records"][self.state["queue"][0]] if self.state["queue"] else None

    def counts(self, state=None):
        state = state if state is not None else self.state
        decisions = Counter(row["decision"] for row in state["records"])
        return {"total": len(state["records"]), **{k: decisions[k] for k in
                ("pending", "bucket", "rejected", "excluded_model_overlap", "duplicate_candidate", "unreadable")},
                "buckets": {name: sum(r["decision"] == "bucket" and r["bucket_name"] == name for r in state["records"])
                            for name in state["buckets"]}}

    def _commit(self, state):
        state["counts"] = self.counts(state)
        state["updated_at"] = now()
        atomic_write(self.output / "sorting_session.json", json_bytes(state))
        self.state = state  # primary commit; manifests can always be regenerated
        self._write_manifests()

    def _write_manifests(self):
        audit = {"schema": "alpr.eval_sorting_manifest.v1", "session_id": self.state["session_id"],
                 "experiment_contract": self.state.get("experiment_contract"), "independence": self.state.get("independence"),
                 "inventory_complete": self.state["inventory_complete"], "split_filter": self.state["split_filter"],
                 "counts": self.counts(), "records": self.state["records"], "events": self.state["events"]}
        if self.state.get("local_training_scope") is not None:
            audit.update(local_training_scope=self.state["local_training_scope"],
                         local_training_status=self.state["local_training_status"])
        atomic_write(self.output / "sorting_manifest.json", json_bytes(audit))
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for record in self.state["records"]:
            row = {key: json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value for key, value in record.items()}
            writer.writerow(row)
        atomic_write(self.output / "sorting_manifest.csv", stream.getvalue().encode("utf-8-sig"))

    def _path(self, relative):
        path = self.output / relative
        if not path.resolve().is_relative_to(self.output) or path.resolve() == self.output:
            raise ValueError("Ścieżka kopii wychodzi poza output")
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("Output nie może prowadzić przez dowiązanie")
        return path

    def add_bucket(self, name):
        validate_bucket_name(name)
        if name.casefold() in {n.casefold() for n in self.state["buckets"]}:
            raise ValueError("Kubełek o tej nazwie już istnieje")
        self._path(name)
        state = copy.deepcopy(self.state)
        state["buckets"].append(name)
        self._commit(state)

    def rename_bucket(self, old, new):
        validate_bucket_name(new)
        if self.counts()["buckets"][old]:
            raise ValueError("Nazwę można zmienić przed sortowaniem, gdy kubełek jest pusty")
        if new.casefold() in {n.casefold() for n in self.state["buckets"] if n != old}:
            raise ValueError("Kubełek o tej nazwie już istnieje")
        self._path(new)
        state = copy.deepcopy(self.state)
        state["buckets"][state["buckets"].index(old)] = new
        self._commit(state)

    def delete_bucket(self, name):
        if self.counts()["buckets"][name]:
            raise ValueError("Można usunąć tylko pusty kubełek")
        state = copy.deepcopy(self.state)
        state["buckets"].remove(name)
        self._commit(state)

    def _source_bytes(self, row):
        source = Path(row["source_path"])
        if self.state.get("local_training_scope") is not None and (
            "final_test" in {p.casefold() for p in source.resolve().parts}
            or source.is_symlink() or source.stat().st_nlink > 1):
            raise ValueError("Chroniony obszar lub dowiązanie — nie odczytano obrazu")
        if not source.resolve().is_relative_to(Path(self.state["source_dir"]).resolve()):
            raise ValueError("Źródło prowadzi poza skanowany katalog")
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != row["candidate_sha256"]:
            raise ValueError("Obraz źródłowy zmienił się od skanowania. Rozpocznij nową sesję")
        return data

    def assign(self, bucket):
        from .experiment import require_copy_independence
        require_copy_independence(self.state, [self.current] if self.current else [])
        if self._recover_assignment():
            return
        self._finish_cleanup()
        if not self.state["inventory_complete"]:
            raise ValueError(MISSING_INVENTORY)
        if bucket not in self.state["buckets"]:
            raise ValueError("Nieznany kubełek")
        if not self.current:
            return
        data = self._source_bytes(self.current)
        state = copy.deepcopy(self.state)
        index = state["queue"].pop(0)
        row = state["records"][index]
        directory = self._path(bucket)
        if not directory.exists():
            directory.mkdir()
            state["owned_bucket_dirs"].append(bucket)
        filename = f"{Path(row['source_path']).stem[:70]}_{row['candidate_sha256'][:12]}_{uuid.uuid4().hex[:10]}{Path(row['source_path']).suffix}"
        relative = (Path(bucket) / filename).as_posix()
        target = self._path(relative)
        temporary_relative = (Path(bucket) / (".sorter-" + uuid.uuid4().hex + ".tmp")).as_posix()
        temporary = self._path(temporary_relative)
        journal = self.output / ".sorter-copy.json"
        identity = None
        try:
            with temporary.open("xb") as stream:
                identity = [os.fstat(stream.fileno()).st_dev, os.fstat(stream.fileno()).st_ino]
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            owned = {"relative": relative, "sha256": row["candidate_sha256"], "identity": identity}
            atomic_write(journal, json_bytes({"session_id": state["session_id"], "index": index,
                                             "bucket": bucket, "temporary_relative": temporary_relative, "owned": owned}))
            self._promote(temporary, target)
            previous = copy.deepcopy(row)
            row.update(decision="bucket", bucket_name=bucket, output_path=str(target), timestamp=now(),
                       owned_copy=owned)
            state["history"].append({"index": index, "previous": previous})
            state["events"].append({"action": "assign", "index": index, "bucket": bucket,
                                    "candidate_sha256": row["candidate_sha256"], "output_path": str(target), "timestamp": now()})
            self._commit(state)
            journal.unlink()
            self.log.info("Przydzielono %s -> %s", row["source_relative_path"], bucket)
        except BaseException:
            # Never roll back a primary commit just because a CSV write failed.
            if self.state is not state and identity:
                for path in (temporary, target):
                    if path.exists():
                        st = path.stat()
                        if [st.st_dev, st.st_ino] == identity and path.read_bytes() == data[:st.st_size]:
                            path.unlink()
                if not target.exists() and not temporary.exists() and journal.exists():
                    journal.unlink()
            raise

    @staticmethod
    def _promote(temporary, target):
        # Windows rename fails if the destination exists. On POSIX use an
        # exclusive hard link instead of rename's overwrite semantics.
        if os.name == "nt":
            os.rename(temporary, target)
        else:
            os.link(temporary, target)
            temporary.unlink()

    def _recover_assignment(self):
        journal = self.output / ".sorter-copy.json"
        if not journal.exists():
            return False
        pending = json.loads(journal.read_text(encoding="utf-8"))
        if pending["session_id"] != self.state["session_id"]:
            raise ValueError("Dziennik kopiowania należy do innej sesji")
        owned, index = pending["owned"], pending["index"]
        from .experiment import require_copy_independence
        require_copy_independence(self.state, [self.state["records"][index]])
        target = self._owned_path(owned)
        temporary = self._owned_path({**owned, "relative": pending["temporary_relative"]})
        if not target.exists():
            if not temporary.exists():
                raise ValueError("Brak pliku przerwanego kopiowania")
            self._promote(temporary, target)
        elif temporary.exists():
            temporary.unlink()  # same recorded identity and content, verified above
        row = self.state["records"][index]
        if row.get("owned_copy") == owned and row["decision"] == "bucket":
            journal.unlink()
            return False
        if not self.state["queue"] or self.state["queue"][0] != index or row["decision"] != "pending":
            raise ValueError("Przerwane kopiowanie ma niespójną kolejkę")
        if pending["bucket"] not in self.state["buckets"] or owned["sha256"] != row["candidate_sha256"]:
            raise ValueError("Przerwane kopiowanie ma niespójną decyzję")
        state = copy.deepcopy(self.state)
        state["queue"].pop(0)
        state["history"].append({"index": index, "previous": copy.deepcopy(row)})
        state["records"][index].update(decision="bucket", bucket_name=pending["bucket"], output_path=str(target),
                                       timestamp=now(), owned_copy=owned)
        state["events"].append({"action": "assign_recovered", "index": index, "bucket": pending["bucket"],
                                "candidate_sha256": owned["sha256"], "output_path": str(target), "timestamp": now()})
        self._commit(state)
        journal.unlink()
        return True

    def reject(self):
        if self._recover_assignment():
            return
        self._finish_cleanup()
        if not self.current:
            return
        state = copy.deepcopy(self.state)
        index = state["queue"].pop(0)
        row = state["records"][index]
        state["history"].append({"index": index, "previous": copy.deepcopy(row)})
        row.update(decision="rejected", timestamp=now())
        state["events"].append({"action": "reject", "index": index, "candidate_sha256": row["candidate_sha256"], "timestamp": now()})
        self._commit(state)

    def _owned_path(self, owned):
        path = self._path(owned["relative"])
        if path.exists():
            st = path.stat()
            if [st.st_dev, st.st_ino] != owned["identity"] or sha256_file(path) != owned["sha256"]:
                raise ValueError("Kopia została zmieniona lub zastąpiona — Undo jej nie usunie")
        return path

    def _finish_cleanup(self):
        owned = self.state.get("pending_cleanup")
        if owned:
            path = self._owned_path(owned)
            if path.exists():
                path.unlink()
            state = copy.deepcopy(self.state)
            state["pending_cleanup"] = None
            self._commit(state)

    def undo(self):
        self._recover_assignment()
        self._finish_cleanup()
        if not self.state["history"]:
            return
        state = copy.deepcopy(self.state)
        entry = state["history"].pop()
        row = state["records"][entry["index"]]
        owned = row.get("owned_copy")
        if owned:
            self._owned_path(owned)  # validate before changing decisions
        state["records"][entry["index"]] = entry["previous"]
        state["queue"].insert(0, entry["index"])
        state["pending_cleanup"] = owned
        state["events"].append({"action": "undo", "index": entry["index"], "timestamp": now(),
                                "previous_decision": row["decision"], "previous_output_path": row["output_path"]})
        self._commit(state)
        self._finish_cleanup()
