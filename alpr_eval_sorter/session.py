"""Draft workflow v2. Legacy scan and safe file primitives stay in core.py."""
import copy
import csv
import hashlib
import io
import json
import os
import threading
import uuid
from collections import Counter
from pathlib import Path

from . import __version__
from .core import SortingSession as LegacySession, atomic_write, json_bytes, now, validate_bucket_name, FIELDS
from .draft import DraftWriter
from .packages import MISSING_INVENTORY, inventory_complete

SCHEMA = "alpr.eval_sorting_session.v2"
DRAFT_SCHEMA = "alpr.eval_sorting_draft.v1"
COPY_JOURNAL = ".sorter-copy-v2.json"
AUDIT_FIELDS = (*FIELDS, "exported_bucket", "export_status")


class SortingSession(LegacySession):
    def __init__(self, output):
        super().__init__(output)
        self._init_runtime()

    def _init_runtime(self):
        self.draft = {}
        self.mutex = threading.RLock()
        self.writer = None
        self.exporting = self.closed = self.pending_copy = False

    @classmethod
    def scan(cls, *args, **kwargs):
        # Reuse the established exclusion/hash scan without changing its policy.
        legacy = LegacySession.scan(*args, **kwargs)
        session = cls.__new__(cls)
        session.__dict__.update(legacy.__dict__)  # transfer sole ownership of log/OS lock
        session._init_runtime()
        try:
            session._convert_v1(backup=False)
            session._start_writer()
            session._write_manifests()
            return session
        except BaseException:
            session._dispose()
            raise

    def _dispose(self):
        if self.writer:
            self.writer.stop()
        super().close()
        self.closed = True

    def close(self):
        if not self.closed:
            self.flush()  # a failed save keeps the window and its OS lock alive
            self._dispose()

    def _initialize_draft(self):
        self.pool = tuple(i for i, row in enumerate(self.state["records"]) if row["decision"] == "unlabeled")
        self.positions = {index: pos for pos, index in enumerate(self.pool)}
        self.draft = {"schema": DRAFT_SCHEMA, "session_id": self.state["session_id"], "revision": 0,
                      "buckets": list(self.state["buckets"]), "labels": {}, "cursor": self.pool[0] if self.pool else None,
                      "history": [], "events": [], "exports": {}, "last_export": None, "label_times": {}, "copy_status": "never"}
        self._recount()

    def _recount(self):
        self._scan_counts = Counter(row["decision"] for row in self.state["records"])
        self._bucket_counts = Counter(self.draft["labels"].values())
        self._changes, self._stale = set(), set()
        for key in self.draft["labels"].keys() | self.draft["exports"].keys():
            self._update_export_difference(key)

    def _update_export_difference(self, key):
        label, exported = self.draft["labels"].get(key), self.draft["exports"].get(key)
        different = label != (exported["bucket"] if exported else None)
        for collection, include in ((self._changes, different), (self._stale, different and bool(exported))):
            collection.add(key) if include else collection.discard(key)

    def _write_initial(self):
        data = json_bytes(self.state)
        self.draft["session_sha256"] = hashlib.sha256(data).hexdigest()
        self.draft["counts"] = self.counts()
        atomic_write(self.output / "sorting_draft.json", json_bytes(self.draft))
        atomic_write(self.output / "sorting_session.json", data)

    def _start_writer(self):
        self.writer = DraftWriter(self._snapshot, lambda data: atomic_write(self.output / "sorting_draft.json", json_bytes(data)),
                                  self.log.exception, self.draft["revision"])

    def _snapshot(self):
        with self.mutex:
            result = copy.deepcopy(self.draft)
            result["counts"] = self.counts()
            return result

    def _changed(self):
        self.draft["revision"] += 1
        self.draft["updated_at"] = now()
        self.writer.request(self.draft["revision"])

    @property
    def save_status(self):
        return self.writer.status if self.writer else "saved"

    def flush(self):
        if self.writer:
            with self.mutex:
                revision = self.draft["revision"]
            self.writer.flush(revision)

    @classmethod
    def resume(cls, output):
        session = cls(output)
        try:
            raw = (session.output / "sorting_session.json").read_bytes()
            session.state = json.loads(raw)
            state = session.state
            if Path(state["output_dir"]).resolve() != session.output:
                raise ValueError("Przeniesiono output sesji; przywróć jego pierwotną lokalizację")
            source = Path(state["source_dir"]).resolve()
            if source == session.output or source in session.output.parents or session.output in source.parents:
                raise ValueError("Sesja ma nakładające się katalogi source/output")
            if state.get("schema") == "alpr.eval_sorting_session.v1" and state.get("version") == 1:
                session._convert_v1(backup=True)
            elif state.get("schema") == SCHEMA and state.get("version") == 2:
                session._initialize_draft()
                session.draft = json.loads((session.output / "sorting_draft.json").read_text(encoding="utf-8"))
                if session.draft.get("session_sha256") != hashlib.sha256(raw).hexdigest():
                    raise ValueError("Szkic nie odpowiada zapisanemu skanowi")
            else:
                raise ValueError("Nieobsługiwana wersja sesji")
            session._validate_draft()
            session.state["inventory_complete"] = inventory_complete(session.state["packages"])
            from .experiment import independence_status
            session.state["independence"] = independence_status(session.state["packages"],
                session.state["split_filter"], session.state.get("experiment_contract"))
            session.pending_copy = (session.output / COPY_JOURNAL).exists()
            session._recount()
            session._start_writer()
            if session.draft.get("copy_status") == "in_progress":
                session.draft["copy_status"] = "interrupted"
                session._changed()
            session.log.info("Wznowiono szkic %s", state["session_id"])
            return session  # Resume performs no image operations.
        except BaseException:
            session.log.exception("Nie udało się wznowić szkicu")
            session._dispose()
            raise

    def _convert_v1(self, *, backup):
        old = copy.deepcopy(self.state)
        if old.get("pending_cleanup") or (self.output / ".sorter-copy.json").exists():
            raise ValueError("Sesja v1 ma przerwaną operację plikową. Dokończ ją w wersji 1.0 przed otwarciem szkicu")
        if backup:
            target = self.output / "sorting_session.v1.backup.json"
            if not target.exists():
                with target.open("xb") as stream:
                    stream.write((self.output / "sorting_session.json").read_bytes())
        for row in self.state["records"]:
            if row["decision"] in {"pending", "bucket", "rejected"}:
                row.update(decision="unlabeled", bucket_name="", output_path="")
                row.pop("owned_copy", None)
        self.state.update(schema=SCHEMA, version=2, program_version=__version__)
        for key in ("queue", "history", "events", "counts", "pending_cleanup", "owned_bucket_dirs"):
            self.state.pop(key, None)
        self._initialize_draft()
        self.draft["legacy_events"] = old.get("events", [])
        for i, row in enumerate(old["records"]):
            if row["decision"] == "bucket":
                if not row.get("owned_copy"):
                    raise ValueError("Stara sesja nie potwierdza własności kopii")
                self.draft["labels"][str(i)] = row["bucket_name"]
                self.draft["exports"][str(i)] = {**row["owned_copy"], "bucket": row["bucket_name"]}
                self.draft["history"].append({"index": i, "before": "", "after": row["bucket_name"]})
        if old.get("queue"):
            self.draft["cursor"] = old["queue"][0]
        self._recount()
        self._write_initial()

    def _validate_draft(self):
        draft = self.draft
        if draft.get("schema") != DRAFT_SCHEMA or draft.get("session_id") != self.state["session_id"]:
            raise ValueError("Szkic należy do innej sesji")
        names = [validate_bucket_name(name) for name in draft["buckets"]]
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("Powtórzone nazwy koszyków w szkicu")
        for key, label in draft["labels"].items():
            if int(key) not in self.positions or str(int(key)) != key or label not in names:
                raise ValueError("Szkic zawiera nieprawidłową etykietę lub wykluczony obraz")
        for key, owned in draft["exports"].items():
            if int(key) not in self.positions or owned["sha256"] != self.state["records"][int(key)]["candidate_sha256"]:
                raise ValueError("Nieprawidłowy zapis kopii obrazu")
            self._path(owned["relative"])
        if draft["cursor"] not in self.positions and (self.pool or draft["cursor"] is not None):
            raise ValueError("Nieprawidłowa pozycja w szkicu")

    @property
    def buckets(self):
        return self.draft["buckets"]

    @property
    def current_index(self):
        return self.draft["cursor"]

    @property
    def position(self):
        return self.positions.get(self.current_index, -1)

    @property
    def current(self):
        return self.record(self.current_index) if self.current_index is not None else None

    def record(self, index):
        row = dict(self.state["records"][index])
        key = str(index)
        label, exported = self.draft["labels"].get(key, ""), self.draft["exports"].get(key)
        if index in self.positions:
            row.update(decision="labeled" if label else "unlabeled", bucket_name=label)
        row.update(output_path=str(self.output / exported["relative"]) if exported else "",
                   exported_bucket=exported["bucket"] if exported else "",
                   export_status=("outdated" if key in self._changes else "copied") if exported else ("not_copied" if label else "skipped"))
        row["timestamp"] = self.draft.get("label_times", {}).get(key, row["timestamp"])
        return row

    def counts(self):
        with self.mutex:
            return {"total": len(self.state["records"]), "eligible": len(self.pool), "labeled": len(self.draft["labels"]),
                    "unlabeled": len(self.pool) - len(self.draft["labels"]), "copied": len(self.draft["exports"]),
                    "copy_changes": len(self._changes), "stale_copies": len(self._stale),
                    **{k: self._scan_counts[k] for k in ("excluded_model_overlap", "duplicate_candidate", "unreadable")},
                    "buckets": {name: self._bucket_counts[name] for name in self.buckets}}

    def go_to(self, position):
        with self.mutex:
            if self.pool:
                index = self.pool[max(0, min(len(self.pool) - 1, int(position)))]
                if index != self.current_index:
                    self.draft["cursor"] = index
                    self._changed()
            return self.current_index

    def navigate(self, delta):
        return self.go_to(self.position + delta)

    def _editable(self):
        if self.exporting or self.closed:
            raise ValueError("Poczekaj na zakończenie kopiowania lub zapisu sesji")

    def assign(self, bucket):
        """Label in O(1), without copying, filesystem checks or advancing."""
        with self.mutex:
            self._editable()
            if bucket and bucket not in self.buckets:
                raise ValueError("Nieznany koszyk")
            if self.current_index is None:
                return
            key = str(self.current_index)
            before = self.draft["labels"].get(key, "")
            if before == bucket:
                return
            self.draft["history"].append({"index": self.current_index, "before": before, "after": bucket})
            self._set_label(key, bucket)
            self.draft["events"].append({"action": "label" if bucket else "clear_label", "index": self.current_index,
                                         "before": before, "after": bucket, "timestamp": now()})
            self._changed()

    def _set_label(self, key, label):
        self.draft.setdefault("label_times", {})[key] = now()
        old = self.draft["labels"].get(key, "")
        if old:
            self._bucket_counts[old] -= 1
        if label:
            self.draft["labels"][key] = label
            self._bucket_counts[label] += 1
        else:
            self.draft["labels"].pop(key, None)
        self._update_export_difference(key)

    def clear_label(self):
        self.assign("")

    def reject(self):
        self.clear_label()  # compatibility alias; no rejected decisions in v2

    def undo(self):
        with self.mutex:
            self._editable()
            if self.draft["history"]:
                entry = self.draft["history"].pop()
                self._set_label(str(entry["index"]), entry["before"])
                self.draft["cursor"] = entry["index"]
                self.draft["events"].append({"action": "undo_label", **entry, "timestamp": now()})
                self._changed()

    def add_bucket(self, name):
        with self.mutex:
            self._editable()
            validate_bucket_name(name)
            if name.casefold() in {n.casefold() for n in self.buckets}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self._path(name)
            self.buckets.append(name)
            self._changed()

    def rename_bucket(self, old, new):
        with self.mutex:
            self._editable()
            validate_bucket_name(new)
            if new.casefold() in {n.casefold() for n in self.buckets if n != old}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self._path(new)
            self.buckets[self.buckets.index(old)] = new
            for key, label in list(self.draft["labels"].items()):
                if label == old:
                    self._set_label(key, new)
            for entry in self.draft["history"]:
                for field in ("before", "after"):
                    if entry[field] == old:
                        entry[field] = new
            self.draft["events"].append({"action": "rename_bucket", "before": old, "after": new, "timestamp": now()})
            self._changed()

    def delete_bucket(self, name):
        with self.mutex:
            self._editable()
            if self._bucket_counts[name]:
                raise ValueError("Można usunąć tylko pusty koszyk")
            self.buckets.remove(name)
            # Undo must never resurrect a removed bucket.
            self.draft["history"] = [e for e in self.draft["history"] if name not in (e["before"], e["after"])]
            self._changed()

    def preview_source(self, index):
        row = self.state["records"][index]
        source = Path(row["source_path"])
        if not source.resolve().is_relative_to(Path(self.state["source_dir"]).resolve()):
            raise ValueError("Źródło prowadzi poza skanowany katalog")
        return source.read_bytes(), row["candidate_sha256"]

    def _begin_journal(self, payload):
        atomic_write(self.output / COPY_JOURNAL, json_bytes({"session_id": self.state["session_id"], **payload}))
        self.pending_copy = True

    def _finish_journal(self):
        journal = self.output / COPY_JOURNAL
        if not journal.exists():
            return
        pending = json.loads(journal.read_text(encoding="utf-8"))
        if pending["session_id"] != self.state["session_id"] or int(pending["key"]) not in self.positions:
            raise ValueError("Dziennik kopiowania należy do innej sesji lub obrazu")
        key, old = pending["key"], pending.get("old")
        old_path = self._owned_path(old) if old else None
        if pending["action"] == "copy":
            owned = pending["owned"]
            if owned["sha256"] != self.state["records"][int(key)]["candidate_sha256"]:
                raise ValueError("Nieprawidłowy SHA w dzienniku kopiowania")
            target = self._owned_path(owned)
            temporary = self._owned_path({**owned, "relative": pending["temporary"]})
            if not target.exists():
                if not temporary.exists():
                    raise ValueError("Brak pliku przerwanego kopiowania")
                self._promote(temporary, target)
            elif temporary.exists():
                temporary.unlink()
            with self.mutex:
                if self.draft["exports"].get(key) != owned:
                    self.draft["events"].append({"action": "copy_file", "index": int(key), "bucket": owned["bucket"],
                                                 "output_relative_path": owned["relative"], "timestamp": now()})
                self.draft["exports"][key] = owned
                self._update_export_difference(key)
                self._changed()
            self.flush()
        elif pending["action"] == "remove":
            with self.mutex:
                if key in self.draft["exports"]:
                    self.draft["events"].append({"action": "remove_copy", "index": int(key),
                                                 "output_relative_path": old["relative"], "timestamp": now()})
                self.draft["exports"].pop(key, None)
                self._update_export_difference(key)
                self._changed()
            self.flush()
        else:
            raise ValueError("Nieznana operacja dziennika kopiowania")
        if old_path and old_path.exists():
            self._owned_path(old).unlink()
        journal.unlink()
        self.pending_copy = False

    def copy_labeled(self, progress=None, cancelled=None):
        """The only v2 action creating/removing images in bucket directories."""
        from .experiment import require_copy_independence
        with self.mutex:
            self._editable()
            require_copy_independence(self.state,
                [self.state["records"][int(key)] for key in self.draft["labels"].keys() | self.draft["exports"].keys()])
            if not self.state["inventory_complete"]:
                raise ValueError(MISSING_INVENTORY)
            self.exporting = True
            desired = dict(self.draft["labels"])
            self.draft["copy_status"] = "in_progress"
            self._changed()
        try:
            self.flush()
            for owned in list(self.draft["exports"].values()):
                self._owned_path(owned)
            for n, key in enumerate(desired, 1):
                if cancelled and cancelled():
                    raise InterruptedError("Kopiowanie anulowane; szkic jest zachowany")
                self._source_bytes(self.state["records"][int(key)])
                if progress:
                    progress(n, len(desired), "Sprawdzanie źródeł")
            self._finish_journal()
            copied = removed = unchanged = 0
            keys = sorted(desired.keys() | self.draft["exports"].keys(), key=int)
            for n, key in enumerate(keys, 1):
                if cancelled and cancelled():
                    raise InterruptedError("Kopiowanie anulowane; można je wznowić tym samym przyciskiem")
                old, label = self.draft["exports"].get(key), desired.get(key)
                if old and old["bucket"] == label and self._owned_path(old).exists():
                    unchanged += 1
                elif label:
                    row = self.state["records"][int(key)]
                    data = self._source_bytes(row)
                    directory = self._path(label)
                    directory.mkdir(exist_ok=True)
                    relative = (Path(label) / f"{Path(row['source_path']).stem[:70]}_{row['candidate_sha256'][:12]}_{uuid.uuid4().hex[:10]}{Path(row['source_path']).suffix}").as_posix()
                    temporary_relative = (Path(label) / f".sorter-{uuid.uuid4().hex}.tmp").as_posix()
                    with self._path(temporary_relative).open("xb") as stream:
                        st = os.fstat(stream.fileno())
                        identity = [st.st_dev, st.st_ino]
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    owned = {"relative": relative, "sha256": row["candidate_sha256"], "identity": identity, "bucket": label}
                    self._begin_journal({"action": "copy", "key": key, "owned": owned, "temporary": temporary_relative, "old": old})
                    self._finish_journal()
                    copied += 1
                    removed += bool(old)
                elif old:
                    self._begin_journal({"action": "remove", "key": key, "old": old})
                    self._finish_journal()
                    removed += 1
                if progress:
                    progress(n, len(keys), "Kopiowanie do koszyków")
            result = {"copied": copied, "removed": removed, "unchanged": unchanged, "labeled": len(desired),
                      "skipped": len(self.pool) - len(desired), "timestamp": now()}
            with self.mutex:
                self.draft["last_export"] = result
                self.draft["copy_status"] = "completed"
                self.draft["events"].append({"action": "copy_labeled", **result})
                self._changed()
            self.flush()
            self._write_manifests()
            return result
        except BaseException:
            self.log.exception("Kopiowanie nie zostało ukończone; szkic zachowany")
            with self.mutex:
                self.draft["copy_status"] = "interrupted"
                self._changed()
            try:
                self.flush()
                self._write_manifests()
            except Exception:
                self.log.exception("Nie udało się zapisać informacji o przerwanym kopiowaniu")
            raise
        finally:
            with self.mutex:
                self.exporting = False

    def _write_manifests(self):
        records = [self.record(i) for i in range(len(self.state["records"]))]
        audit = {"schema": "alpr.eval_sorting_manifest.v2", "session_id": self.state["session_id"],
                 "experiment_contract": self.state.get("experiment_contract"), "independence": self.state.get("independence"),
                 "inventory_complete": self.state["inventory_complete"], "split_filter": self.state["split_filter"],
                 "counts": self.counts(), "records": records, "events": self.draft["events"], "last_export": self.draft["last_export"],
                 "copy_status": self.draft.get("copy_status", "never"), "pending_copy": self.pending_copy}
        atomic_write(self.output / "sorting_manifest.json", json_bytes(audit))
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=AUDIT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value for key, value in record.items()})
        atomic_write(self.output / "sorting_manifest.csv", stream.getvalue().encode("utf-8-sig"))
