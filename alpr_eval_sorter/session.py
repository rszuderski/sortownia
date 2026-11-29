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
from .packages import MISSING_INVENTORY, inventory_complete, read_package, overlap_index, sha256_file
from . import exclusions
from .scan_summary import summarize
from . import presentation_profile

SCHEMA = "alpr.eval_sorting_session.v2"
DRAFT_SCHEMA = "alpr.eval_sorting_draft.v1"
COPY_JOURNAL = ".sorter-copy-v2.json"
AUDIT_FIELDS = (*FIELDS, "exported_bucket", "export_status")
PHOTO_DIRECTORY = "fotografie"
DEFAULT_TAGS = ("mała tablica", "silna perspektywa", "rozmycie", "niedoświetlenie",
                "odblaski lub prześwietlenie", "przesłonięcie lub ucięcie", "zabrudzenie",
                "tablica dwurzędowa", "brak tablic")


def validate_tag_name(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 60 or any(c in name for c in "\r\n\t"):
        raise ValueError("Nazwa cechy musi mieć od 1 do 60 znaków w jednym wierszu.")
    return name.strip()


def validate_target(value):
    if value is not None and (type(value) is not int or value < 1):
        raise ValueError("Cel zbioru musi być dodatnią liczbą zdjęć albo pozostać pusty.")
    return value


class SortingSession(LegacySession):
    def __init__(self, output):
        super().__init__(output)
        self._init_runtime()

    def _init_runtime(self):
        self.draft = {}
        self.mutex = threading.RLock()
        self.writer = None
        self.exporting = self.closed = self.pending_copy = False
        self.updating_models = False
        self._exclusion_check = None
        self._exclusion_stamps = None

    @classmethod
    def scan(cls, *args, exclusion_sources=(), source_labels=None, selection_mode="buckets", tags=None, selection_target=None, **kwargs):
        # Reuse the established exclusion/hash scan without changing its policy.
        if selection_mode not in ("buckets", "multilabel"):
            raise ValueError("Nieznany sposób wyboru fotografii.")
        validate_target(selection_target)
        catalog = [validate_tag_name(n) for n in (DEFAULT_TAGS if tags is None else tags)]
        if len(catalog) > 10 or len({n.casefold() for n in catalog}) != len(catalog):
            raise ValueError("Podaj najwyżej 10 różnych cech fotografii.")
        sources = copy.deepcopy(list(exclusion_sources))
        names = exclusions.validate_source_labels(source_labels or {}, sources)
        exclusions.verify(sources)
        if selection_mode == "multilabel":
            # Feature names are descriptions, never filesystem paths.
            if len(args) >= 5:
                args = (*args[:4], [PHOTO_DIRECTORY], *args[5:])
            else:
                kwargs["buckets"] = [PHOTO_DIRECTORY]
        legacy = LegacySession.scan(*args, _exclusion_sources=sources, **kwargs)
        session = cls.__new__(cls)
        session.__dict__.update(legacy.__dict__)  # transfer sole ownership of log/OS lock
        session._init_runtime()
        try:
            if names:
                session.state["source_labels"] = names
            if selection_mode == "multilabel":
                session.state.update(selection_mode=selection_mode, tag_catalog=catalog,
                                     selection_target=selection_target, buckets=[PHOTO_DIRECTORY])
            session._convert_v1(backup=False)
            session._start_writer()
            session.check_exclusions(force=True)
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
        self._base_pool = tuple(i for i, row in enumerate(self.state["records"]) if row["decision"] == "unlabeled")
        self.pool = self._base_pool
        self.positions = {index: pos for pos, index in enumerate(self.pool)}
        self.draft = {"schema": DRAFT_SCHEMA, "session_id": self.state["session_id"], "revision": 0,
                      "buckets": list(self.state["buckets"]), "labels": {}, "cursor": self.pool[0] if self.pool else None,
                      "history": [], "events": [], "exports": {}, "last_export": None, "label_times": {}, "copy_status": "never"}
        if self.multilabel:
            # labels retains the established selection/copy journal contract;
            # scene tags never choose a directory or imply selection.
            self.draft.update(tags={}, tag_catalog=list(self.state["tag_catalog"]),
                              selection_target=self.state.get("selection_target"))
        if self.state.get("local_training_scope") is not None:
            self.draft["local_reviews"] = {}
        if self.state.get("exclusion_sources"):
            self.draft["exclusion_sources"] = copy.deepcopy(self.state["exclusion_sources"])
            self.draft["exclusions_checked_at"] = now()
        if self.state.get("source_labels"):
            self.draft["source_labels"] = dict(self.state["source_labels"])
        self._filter_exclusions(reset_cursor=True)
        self._recount()

    @property
    def exclusion_sources(self):
        return self.draft.get("exclusion_sources", self.state.get("exclusion_sources", []))

    @property
    def source_labels(self):
        return self.draft.get("source_labels", self.state.get("source_labels", {}))

    def set_source_label(self, identity, name):
        with self.mutex:
            self._editable()
            labels = dict(self.source_labels)
            labels[identity] = name
            labels = exclusions.validate_source_labels(labels, self.exclusion_sources)
            if labels != self.source_labels:
                self.draft["source_labels"] = labels
                self.draft["events"].append({"action": "rename_source", "source_id": identity, "name": labels[identity], "timestamp": now()})
                self._changed()

    def _filter_exclusions(self, *, reset_cursor=False):
        index = exclusions.index(self.exclusion_sources)
        self._exclusion_unique_sha = len(index)
        self._exclusion_hashes = frozenset(index)
        self._excluded = {i: index[row["candidate_sha256"]] for i, row in enumerate(self.state["records"])
                          if row.get("candidate_sha256") in index}
        self._model_excluded = {i for i in self._base_pool if self._qualified_record(i)["decision"] != "unlabeled"}
        self.pool = tuple(i for i in self._base_pool if i not in self._excluded and i not in self._model_excluded)
        self.positions = {index: pos for pos, index in enumerate(self.pool)}
        self._external_primary_count = sum(i in self._excluded and i not in self._model_excluded for i in self._base_pool)
        self._scan_reasons = summarize((self._qualified_record(i) for i in range(len(self.state["records"]))), self._excluded)
        # Retain an existing classified cursor, including a newly excluded one.
        if reset_cursor and self.draft.get("cursor") not in self._base_pool:
            self.draft["cursor"] = self.pool[0] if self.pool else None
        elif reset_cursor and not self.draft["labels"] and self.draft.get("revision", 0) == 0:
            self.draft["cursor"] = self.pool[0] if self.pool else None

    def check_exclusions(self, *, force=False):
        # A pin is a verified snapshot, not a claim of continuous observation.
        # No periodic disk checks: preparation/resume/recheck/export workers only.
        if not force:
            return dict(self._exclusion_check or {"ok": False, "status": "NOT_VERIFIED",
                "message": "Źródła wymagają sprawdzenia. Wybór jest zachowany."})
        self._exclusion_check = dict(ok=False, status="NOT_VERIFIED", message="Trwa sprawdzanie źródeł.")
        try:
            paths = [s["path"] for s in self.exclusion_sources]
            source = self.draft.get("model_supplement", {}).get("contract_source")
            if source:
                paths.append(source["path"])
            before = tuple(exclusions.stamp(path) for path in paths)
            exclusions.verify(self.exclusion_sources)
            if source and sha256_file(source["path"]) != source["sha256"]:
                raise ValueError("Kontrakt zmienił się od kontroli. Uzupełnij kontrakt ponownie.")
            if tuple(exclusions.stamp(path) for path in paths) != before:
                raise ValueError("Źródła zmieniły się podczas weryfikacji.")
            self._exclusion_stamps = before
            self._exclusion_check = dict(ok=True, status="VERIFIED_SNAPSHOT",
                message="Używany jest sprawdzony indeks. Źródła zostaną sprawdzone ponownie przy zapisie zbioru.", verified_at=now())
        except (OSError, ValueError) as exc:
            self._exclusion_check = {"ok": False, "status": "NOT_VERIFIED",
                "message": "Źródła wymagają ponownego sprawdzenia: " + str(exc)}
        return dict(self._exclusion_check)

    def recheck_exclusions(self):
        with self.mutex:
            self._editable()
            if not self.exclusion_sources:
                return
            fresh = [exclusions.read_list(s["path"]) for s in self.exclusion_sources]
            # One atomic draft snapshot: sources, derived pool and retained labels.
            self.draft["exclusion_sources"] = fresh
            self.draft["exclusions_checked_at"] = now()
            self._filter_exclusions(reset_cursor=True)
            self._recount()
            self._exclusion_check = self._exclusion_stamps = None
            self.check_exclusions(force=True)
            self.draft["events"].append({"action": "recheck_exclusions", "timestamp": now(),
                "sources": [{"path": s["path"], "file_sha256": s["file_sha256"], "image_count": s["image_count"]} for s in fresh]})
            self._changed()
        self.flush()
        self._write_manifests()

    def exclusion_reasons(self, index):
        row = self._qualified_record(index)
        reasons = ["Wykaz: " + path for path in self._excluded.get(index, [])]
        if row["decision"] == "excluded_model_overlap":
            reasons.append("Inventory modelu: " + ", ".join(row["overlap_model_ids"]) + " / " + ", ".join(row["overlap_split"]))
        elif row["decision"] == "duplicate_candidate":
            reasons.append("Powtórzony SHA w katalogu kandydatów.")
        elif row["decision"] == "unreadable":
            from .scan_summary import reason, LABELS
            kind = reason(row)
            reasons.append(LABELS[kind] + ": " + row.get("error", "błąd integralności"))
        return reasons

    def copy_exclusion_issue(self):
        if any(int(key) in self._model_excluded for key in self.draft["labels"]):
            return "Wybrany obraz nie przeszedł ponownej kontroli. Otwórz „Wykluczone…” i zastąp go; etykieta pozostaje w historii."
        status = self.check_exclusions()
        if not status["ok"]:
            return status["message"]
        if self.multilabel and self.draft.get("selection_target") is not None:
            selected = sum(int(k) in self.positions for k in self.draft["labels"])
            target_count = self.draft["selection_target"]
            if selected != target_count:
                return f"Wybrano {selected} zdjęć, a cel wynosi {target_count}. Zmień wybór lub cel w etapie 3; pusty cel znosi limit."
        if not self.exclusion_sources:
            return ""
        status = self.check_exclusions()
        if not status["ok"]:
            return status["message"]
        if any(int(key) in self._excluded for key in self.draft["labels"]):
            return "Oznaczony obraz jest wykluczony. Usuń jego etykietę w „Wykluczone…”; wcześniejsza klasyfikacja pozostaje w historii."
        target = next((n for n in self.buckets if n.casefold() == "f6_nowe"), None) if not self.multilabel else None
        if target and (len(self.draft["labels"]) != 60 or any(v != target for v in self.draft["labels"].values())):
            return "F6_NOWE wymaga dokładnie 60 dopuszczonych fotografii w jednym koszyku."
        return ""

    def _require_exclusions(self, records=(), *, full=True):
        status = self.check_exclusions(force=full)
        if not status["ok"]:
            raise ValueError(status["message"])
        if any(row.get("candidate_sha256") in self._exclusion_hashes for row in records):
            raise ValueError("Wybrana fotografia występuje w wykazie wykluczeń. Kopiowanie zablokowane.")

    def _recount(self):
        self._scan_counts = Counter(self._qualified_record(i)["decision"] for i in range(len(self.state["records"])))
        self._bucket_counts = Counter(self.draft["labels"].values())
        self._recount_tags()
        self._changes, self._stale = set(), set()
        for key in self.draft["labels"].keys() | self.draft["exports"].keys():
            self._update_export_difference(key)

    def _update_export_difference(self, key):
        label, exported = self.draft["labels"].get(key), self.draft["exports"].get(key)
        different = label != (exported["bucket"] if exported else None)
        if self.multilabel and label and exported:
            different = different or self.draft["tags"].get(key, []) != exported.get("tags", [])
        for collection, include in ((self._changes, different), (self._stale, different and bool(exported))):
            collection.add(key) if include else collection.discard(key)

    def _write_initial(self):
        data = json_bytes(self.state)
        self.draft["session_sha256"] = hashlib.sha256(data).hexdigest()
        self.draft["counts"] = self.counts()
        atomic_write(self.output / "sorting_draft.json", json_bytes(self.draft))
        atomic_write(self.output / "sorting_session.json", data)

    def _qualified_record(self, index):
        row = dict(self.state["records"][index])
        supplement = self.draft.get("model_supplement")
        if supplement:
            checked = supplement["records"][index]
            row.update({key: checked[key] for key in ("overlap_split", "overlap_package_ids", "overlap_model_ids", "overlap_roles")})
            if checked["source_error"]:
                row.update(decision="unreadable", error=checked["source_error"])
            elif row["decision"] == "unlabeled" and row["overlap_model_ids"]:
                row["decision"] = "excluded_model_overlap"
        return row

    def _apply_model_supplement(self):
        supplement = self.draft.get("model_supplement")
        if not supplement:
            return
        if (supplement.get("schema") != "alpr.eval_model_supplement.v1" or
                supplement.get("session_sha256") != self.draft["session_sha256"] or
                len(supplement["records"]) != len(self.state["records"]) or
                any(r["candidate_sha256"] != old["candidate_sha256"] for r, old in zip(supplement["records"], self.state["records"]))):
            raise ValueError("Uzupełnienie modeli nie odpowiada skanowi sesji.")
        if not all(p in supplement["packages"] for p in self.state["packages"]):
            raise ValueError("Uzupełnienie nie zachowało wcześniejszych pakietów.")
        self.state["packages"] = copy.deepcopy(supplement["packages"])
        self.state["experiment_contract"] = copy.deepcopy(supplement["experiment_contract"])
        self.state["inventory_complete"] = inventory_complete(self.state["packages"])
        from .experiment import independence_status
        self.state["independence"] = independence_status(self.state["packages"], self.state["split_filter"], self.state["experiment_contract"])

    def supplement_models(self, package_paths=(), contract_path=None, progress=None, cancelled=None):
        """Add evidence to this draft; never relabel, copy or rewrite the base scan.

        One atomic draft replacement commits models AND all requalification
        results. A crash therefore leaves either the old or the new state.
        """
        from .experiment import read_contract
        with self.mutex:
            self._editable()
            if self.pending_copy or self.draft.get("copy_status") == "interrupted":
                raise ValueError("Najpierw zakończ przerwane kopiowanie; nie zmieniono modeli ani etykiet.")
            if self.state.get("local_training_scope") is not None:
                raise ValueError("Nie zmieniaj lokalnego zakresu F5A (B) na pełny kontrakt w aktywnej sesji.")
            self.updating_models = True
        stopped = False
        try:
            self.flush()
            self.writer.stop(); stopped = True
            backup = self._path("session_backup_" + uuid.uuid4().hex)
            backup.mkdir()
            for name in ("sorting_session.json", "sorting_draft.json", "sorting_manifest.json", "sorting_manifest.csv"):
                path = self.output / name
                if path.exists():
                    with (backup / name).open("xb") as stream:
                        stream.write(path.read_bytes()); stream.flush(); os.fsync(stream.fileno())
            packages = [read_package(p["path"]) for p in self.state["packages"]]
            if packages != self.state["packages"]:
                raise ValueError("Wcześniejszy pakiet zmienił się. Nie zastąpiono jego tożsamości.")
            for path in package_paths:
                package = read_package(path)
                if not any(p["sha256"] == package["sha256"] for p in packages):
                    packages.append(package)
            contract = copy.deepcopy(self.state.get("experiment_contract"))
            pin = copy.deepcopy(self.draft.get("model_supplement", {}).get("contract_source"))
            if contract_path:
                path = str(Path(contract_path).resolve()); checksum = sha256_file(path)
                fresh = read_contract(path)
                if sha256_file(path) != checksum:
                    raise ValueError("Kontrakt zmienił się podczas odczytu.")
                if contract is not None and fresh != contract:
                    raise ValueError("Sesja ma już inny kontrakt. Nie zastąpiono jego wymagań.")
                contract = fresh; pin = {"path": path, "sha256": checksum}
            exclusions.verify(self.exclusion_sources)
            index = overlap_index(packages, self.state["split_filter"])
            records = []
            for i, row in enumerate(self.state["records"]):
                if cancelled and cancelled():
                    raise InterruptedError("Kontrola anulowana; poprzedni stan i etykiety są zachowane.")
                error = ""
                try:
                    self._source_bytes(row)  # unchanged source/integrity verifier
                except (OSError, ValueError) as exc:
                    error = str(exc)
                hits = index.get(row["candidate_sha256"], [])
                records.append(dict(candidate_sha256=row["candidate_sha256"], source_error=error,
                    overlap_split=sorted({s for h in hits for s in h["splits"]}),
                    overlap_package_ids=sorted({h["package_id"] for h in hits}),
                    overlap_model_ids=sorted({h["model_id"] for h in hits}),
                    overlap_roles=sorted({h["role"] for h in hits})))
                if progress: progress(i + 1, len(self.state["records"]))
            exclusions.verify(self.exclusion_sources)
            if any(sha256_file(p["path"]) != p["sha256"] for p in packages):
                raise ValueError("Pakiet zmienił się podczas kontroli kandydatów.")
            if pin and sha256_file(pin["path"]) != pin["sha256"]:
                raise ValueError("Kontrakt zmienił się od kontroli.")
            with self.mutex:
                old_state, old_draft = self.state, self.draft
                self.state, self.draft = copy.deepcopy(self.state), copy.deepcopy(self.draft)
                try:
                    self.draft["model_supplement"] = dict(schema="alpr.eval_model_supplement.v1",
                        session_sha256=self.draft["session_sha256"], packages=packages, experiment_contract=contract,
                        contract_source=pin, records=records, checked_at=now(), backup_path=str(backup))
                    self._apply_model_supplement(); self._filter_exclusions(); self._recount()
                    blocked = sorted(int(k) for k in self.draft["labels"] if int(k) not in self.positions)
                    self.draft["events"].append(dict(action="supplement_models", timestamp=now(),
                        checked_candidates=len(records), retained_labels=len(self.draft["labels"]),
                        excluded_label_indices=blocked, backup_path=str(backup), independence=copy.deepcopy(self.state["independence"])))
                    self.draft["revision"] += 1; self.draft["updated_at"] = now()
                    self.draft["counts"] = self.counts()
                    atomic_write(self.output / "sorting_draft.json", json_bytes(self.draft))
                except BaseException:
                    self.state, self.draft = old_state, old_draft
                    self._filter_exclusions(); self._recount()
                    raise
            self.check_exclusions(force=True)
            try:
                self._write_manifests()
            except OSError as exc:
                raise OSError("Uzupełnienie i etykiety zapisano w szkicu, ale nie odświeżono manifestów. Ponów uzupełnienie po usunięciu błędu zapisu.") from exc
            return dict(backup_path=str(backup), checked=len(records), excluded_labels=blocked,
                        independence=copy.deepcopy(self.state["independence"]))
        finally:
            if stopped: self._start_writer()
            self.updating_models = False

    def _start_writer(self):
        self.writer = DraftWriter(self._snapshot, lambda data: atomic_write(self.output / "sorting_draft.json", json_bytes(data)),
                                  self.log.exception, self.draft["revision"])

    def _snapshot(self):
        with self.mutex:
            # These large evidence blocks are immutable after publication; all
            # updates replace the whole block. Copy only mutable operator data.
            immutable = {"exclusion_sources", "model_supplement", "legacy_events"}
            # Published history/events/tag lists/export records are immutable.
            # Rename/edit paths replace entries; writer owns the outer container.
            containers = {"history", "events", "tags", "exports", "labels", "label_times", "tag_catalog", "buckets"}
            result = {k: v if k in immutable else v.copy() if k in containers else copy.deepcopy(v)
                      for k, v in self.draft.items()}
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
            session._apply_model_supplement()
            session._filter_exclusions()
            session._validate_draft()
            session.check_exclusions(force=True)
            session.state["inventory_complete"] = inventory_complete(session.state["packages"])
            from .experiment import independence_status
            session.state["independence"] = independence_status(session.state["packages"],
                session.state["split_filter"], session.state.get("experiment_contract"))
            if session.state.get("local_training_scope") is not None:
                from .local_training import scope_status
                session.state["local_training_status"].update(scope_status(session.state["packages"],
                    session.state["split_filter"], session.state["local_training_scope"]))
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
        if old.get("queue") and old["queue"][0] in self.positions:
            self.draft["cursor"] = old["queue"][0]
        self._recount()
        self._write_initial()

    def _validate_draft(self):
        draft = self.draft
        exclusions.validate_source_labels(self.source_labels, self.exclusion_sources)
        if draft.get("schema") != DRAFT_SCHEMA or draft.get("session_id") != self.state["session_id"]:
            raise ValueError("Szkic należy do innej sesji")
        if [s["path"] for s in self.exclusion_sources] != [s["path"] for s in self.state.get("exclusion_sources", [])]:
            raise ValueError("Szkic nie zachował wykazów wykluczeń zarejestrowanych podczas skanu.")
        names = [validate_bucket_name(name) for name in draft["buckets"]]
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError("Powtórzone nazwy koszyków w szkicu")
        if self.state.get("selection_mode", "buckets") not in ("buckets", "multilabel"):
            raise ValueError("Nieobsługiwany sposób wyboru zapisany w sesji.")
        if self.multilabel:
            if names != [PHOTO_DIRECTORY]:
                raise ValueError("W trybie wielu cech fotografie muszą trafiać do jednego katalogu.")
            catalog = [validate_tag_name(n) for n in draft["tag_catalog"]]
            if len(catalog) > 10 or len({n.casefold() for n in catalog}) != len(catalog):
                raise ValueError("Nieprawidłowa lista cech w szkicu.")
            validate_target(draft.get("selection_target"))
            for key, values in draft["tags"].items():
                if (str(int(key)) != key or int(key) not in self._base_pool or not isinstance(values, list)
                        or len(values) != len(set(values)) or any(v not in catalog for v in values)):
                    raise ValueError("Cechy nie odpowiadają fotografii lub liście cech w sesji.")
        for key, label in draft["labels"].items():
            if int(key) not in self._base_pool or str(int(key)) != key or label not in names:
                raise ValueError("Szkic zawiera nieprawidłową etykietę lub wykluczony obraz")
        for key, owned in draft["exports"].items():
            if int(key) not in self._base_pool or owned["sha256"] != self.state["records"][int(key)]["candidate_sha256"]:
                raise ValueError("Nieprawidłowy zapis kopii obrazu")
            self._path(owned["relative"])
            if self.multilabel and (owned["bucket"] != PHOTO_DIRECTORY or Path(owned["relative"]).parts[0] != PHOTO_DIRECTORY):
                raise ValueError("Zapis kopii nie odpowiada wspólnemu folderowi fotografii.")
        if draft["cursor"] not in self._base_pool and (self.pool or draft["cursor"] is not None):
            raise ValueError("Nieprawidłowa pozycja w szkicu")
        if self.state.get("local_training_scope") is not None:
            for key, review in draft.get("local_reviews", {}).items():
                if (str(int(key)) != key or int(key) not in self._base_pool or
                    review.get("candidate_sha256") != self.state["records"][int(key)]["candidate_sha256"] or
                    review.get("scope_sha256") != self.state["local_training_scope"]["sha256"]):
                    raise ValueError("Ocena ręczna nie odpowiada obrazowi lub zakresowi B")

    @property
    def buckets(self):
        return self.draft["buckets"]

    @property
    def multilabel(self):
        return self.state.get("selection_mode", "buckets") == "multilabel"

    @property
    def classification_names(self):
        return self.draft["tag_catalog"] if self.multilabel else self.buckets

    def _recount_tags(self):
        self._tag_counts = Counter(tag for key, values in self.draft.get("tags", {}).items()
                                   if key in self.draft["labels"] and int(key) in self.positions for tag in values)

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
        row = self._qualified_record(index)
        key = str(index)
        label, exported = self.draft["labels"].get(key, ""), self.draft["exports"].get(key)
        if index in self.positions:
            row.update(decision="labeled" if label else "unlabeled", bucket_name=label)
        elif index in self._base_pool and index in self._excluded:
            row.update(decision="excluded_external_list", bucket_name=label)
        elif index in self._model_excluded:
            row["bucket_name"] = label
        row.update(output_path=str(self.output / exported["relative"]) if exported else "",
                   exported_bucket=exported["bucket"] if exported else "",
                   export_status=("outdated" if key in self._changes else "copied") if exported else ("not_copied" if label else "skipped"))
        row["timestamp"] = self.draft.get("label_times", {}).get(key, row["timestamp"])
        if exported and exported.get("presentation_transform"):
            row["presentation_transform"] = exported["presentation_transform"]
        if self.multilabel:
            row.update(selected=bool(label), tags=list(self.draft["tags"].get(key, [])),
                       selection_mode="multilabel", tag_scope="photograph")
        if self.exclusion_sources or self.draft.get("model_supplement"):
            row.update(image_id="img-sha256-" + row["candidate_sha256"] if row["candidate_sha256"] else "",
                       exclusion_reasons=self.exclusion_reasons(index),
                       exclusion_sources=list(self._excluded.get(index, [])),
                       retained_excluded_label=bool(label and index not in self.positions))
        if self.state.get("local_training_scope") is not None:
            from .local_training import EXACT_CLAIM, review_valid
            review = self.draft.get("local_reviews", {}).get(key, {})
            reviewed = review_valid(review, row, self.state["local_training_scope"])
            row.update(local_reviewed=reviewed,
                       local_review_note=review.get("note", ""), local_scope_sha256=self.state["local_training_scope"]["sha256"],
                       scene_classification_basis=("OPERATOR_SCENE_TAGS" if row.get("tags") else "OPERATOR_SELECTION" if label else "NOT_CLASSIFIED") if self.multilabel else ("OPERATOR_BUCKET_LABEL" if label else "NOT_CLASSIFIED"),
                       visual_similarity_status="LEGACY_OPERATOR_REVIEW_RECORDED" if reviewed else "NOT_ASSESSED",
                       local_training_claim=EXACT_CLAIM,
                       external_pretraining_limit=self.state["local_training_scope"]["limitation"])
        return row

    def counts(self):
        with self.mutex:
            counts = {"total": len(self.state["records"]), "eligible": len(self.pool), "labeled": len(self.draft["labels"]),
                    "unlabeled": len(self.pool) - sum(int(k) in self.positions for k in self.draft["labels"]), "copied": len(self.draft["exports"]),
                    "copy_changes": len(self._changes), "stale_copies": len(self._stale),
                    **{k: self._scan_counts[k] for k in ("excluded_model_overlap", "duplicate_candidate", "unreadable")},
                    "buckets": {name: self._bucket_counts[name] for name in self.buckets}}
            if self.multilabel:
                counts.update(selected_unique=len({self.state["records"][int(k)]["candidate_sha256"] for k in self.draft["labels"]}),
                              selected_allowed=sum(int(k) in self.positions for k in self.draft["labels"]),
                              tags={name: self._tag_counts[name] for name in self.classification_names},
                              selection_target=self.draft.get("selection_target"))
            if self.exclusion_sources or self.draft.get("model_supplement"):
                counts.update(excluded_external_list=self._external_primary_count,
                    external_file_hits=len(self._excluded), excluded_total=len(self.state["records"]) - len(self.pool),
                    selected_allowed=sum(int(k) in self.positions for k in self.draft["labels"]),
                    retained_excluded_labels=sum(int(k) not in self.positions for k in self.draft["labels"]),
                    exclusion_unique_sha=self._exclusion_unique_sha)
            counts["scan_reasons"] = dict(self._scan_reasons)
            return counts

    def set_local_review(self, note, reviewed):
        with self.mutex:
            self._editable()
            if self.state.get("local_training_scope") is None or self.current_index is None:
                raise ValueError("Brak bieżącego obrazu w lokalnym zakresie B")
            note = note.strip()
            if reviewed and not note:
                raise ValueError("Wpisz źródło zdjęcia i wynik ręcznej kontroli podobieństw")
            key = str(self.current_index)
            entry = {"candidate_sha256": self.current["candidate_sha256"],
                     "scope_sha256": self.state["local_training_scope"]["sha256"],
                     "reviewed": bool(reviewed), "note": note, "timestamp": now()}
            previous = self.draft.get("local_reviews", {}).get(key, {})
            if all(previous.get(k) == entry[k] for k in ("candidate_sha256", "scope_sha256", "reviewed", "note")):
                return
            self.draft.setdefault("local_reviews", {})[key] = entry
            self.draft["events"].append({"action": "local_source_review", "index": self.current_index, **entry})
            self._changed()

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

    def inspect_excluded(self, index):
        with self.mutex:
            self._editable()
            if index not in self._base_pool or index in self.positions:
                raise ValueError("To nie jest fotografia wykluczona po zapisaniu szkicu.")
            self.draft["cursor"] = index
            self._changed()

    def _editable(self):
        if self.exporting or self.closed or self.updating_models:
            raise ValueError("Poczekaj na zakończenie kopiowania lub zapisu sesji")

    def assign(self, bucket, *, index=None):
        """Label in O(1), without copying, filesystem checks or advancing."""
        with self.mutex:
            self._editable()
            if bucket and bucket not in self.buckets:
                raise ValueError("Nieznany koszyk")
            target = self.current_index if index is None else index
            if target is None:
                return
            if target not in self._base_pool:
                raise ValueError("Nie można etykietować obrazu wykluczonego podczas skanowania.")
            if bucket and (target not in self.positions or not self.check_exclusions()["ok"]):
                raise ValueError("Obraz jest wykluczony lub wykazy wymagają ponownego sprawdzenia.")
            key = str(target)
            before = self.draft["labels"].get(key, "")
            if before == bucket:
                return
            self.draft["history"].append({"index": target, "before": before, "after": bucket})
            self._set_label(key, bucket)
            self.draft["events"].append({"action": "label" if bucket else "clear_label", "index": target,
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
        self._recount_tags()
        self._update_export_difference(key)

    def toggle_selection(self):
        with self.mutex:
            self._editable()
            if not self.multilabel:
                raise ValueError("W trybie koszyków wybierz koszyk klawiszem 1–9 lub 0.")
            if self.current_index is not None:
                self.assign("" if str(self.current_index) in self.draft["labels"] else PHOTO_DIRECTORY)

    def _set_tags(self, key, values):
        if values:
            self.draft["tags"][key] = list(values)
        else:
            self.draft["tags"].pop(key, None)
        self.draft["label_times"][key] = now()
        self._recount_tags()
        self._update_export_difference(key)

    def toggle_tag(self, name):
        with self.mutex:
            self._editable()
            if not self.multilabel or name not in self.classification_names:
                raise ValueError("Nieznana cecha fotografii.")
            if self.current_index not in self.positions or not self.check_exclusions()["ok"]:
                raise ValueError("Fotografia jest wykluczona lub wcześniejsze zbiory wymagają sprawdzenia.")
            key = str(self.current_index)
            before = list(self.draft["tags"].get(key, []))
            chosen = set(before) ^ {name}
            after = [n for n in self.classification_names if n in chosen]
            entry = dict(action="tag", index=self.current_index, before=before, after=after)
            self.draft["history"].append(entry)
            self._set_tags(key, after)
            self.draft["events"].append({**entry, "timestamp": now()})
            self._changed()

    def set_selection_target(self, value):
        with self.mutex:
            self._editable()
            validate_target(value)
            if not self.multilabel:
                raise ValueError("Edytowalny cel jest dostępny w trybie wielu cech.")
            if self.draft.get("selection_target") != value:
                self.draft["selection_target"] = value
                self.draft["events"].append(dict(action="selection_target", value=value, timestamp=now()))
                self._changed()

    def clear_label(self, index=None):
        self.assign("", index=index)

    def reject(self):
        self.clear_label()  # compatibility alias; no rejected decisions in v2

    def undo(self):
        with self.mutex:
            self._editable()
            if self.draft["history"]:
                entry = self.draft["history"].pop()
                if self.multilabel and entry.get("action") == "tag":
                    self._set_tags(str(entry["index"]), entry["before"])
                else:
                    self._set_label(str(entry["index"]), entry["before"])
                self.draft["cursor"] = entry["index"]
                self.draft["events"].append({**entry, "action": "undo_tag" if entry.get("action") == "tag" else "undo_selection" if self.multilabel else "undo_label", "timestamp": now()})
                self._changed()

    def add_bucket(self, name):
        with self.mutex:
            self._editable()
            if self.multilabel:
                name = validate_tag_name(name)
                if len(self.classification_names) >= 10 or name.casefold() in {n.casefold() for n in self.classification_names}:
                    raise ValueError("Można zdefiniować najwyżej 10 różnych cech.")
                self.classification_names.append(name)
                self._changed()
                return
            validate_bucket_name(name)
            if name.casefold() in {n.casefold() for n in self.buckets}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self._path(name)
            self.buckets.append(name)
            self._changed()

    def rename_bucket(self, old, new):
        with self.mutex:
            self._editable()
            if self.multilabel:
                new = validate_tag_name(new)
                if new.casefold() in {n.casefold() for n in self.classification_names if n != old}:
                    raise ValueError("Cecha o tej nazwie już istnieje.")
                self.classification_names[self.classification_names.index(old)] = new
                for key, values in list(self.draft["tags"].items()):
                    self._set_tags(key, [new if n == old else n for n in values])
                self.draft["history"] = [dict(entry, **{field: [new if n == old else n for n in entry[field]]
                    for field in ("before", "after")}) if entry.get("action") == "tag" else entry
                    for entry in self.draft["history"]]
                self.draft["events"].append(dict(action="rename_tag", before=old, after=new, timestamp=now()))
                self._changed()
                return
            validate_bucket_name(new)
            if new.casefold() in {n.casefold() for n in self.buckets if n != old}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self._path(new)
            self.buckets[self.buckets.index(old)] = new
            for key, label in list(self.draft["labels"].items()):
                if label == old:
                    self._set_label(key, new)
            self.draft["history"] = [dict(entry, **{field: new if entry[field] == old else entry[field]
                for field in ("before", "after")}) for entry in self.draft["history"]]
            self.draft["events"].append({"action": "rename_bucket", "before": old, "after": new, "timestamp": now()})
            self._changed()

    def delete_bucket(self, name):
        with self.mutex:
            self._editable()
            if self.multilabel:
                if any(name in tags for tags in self.draft["tags"].values()):
                    raise ValueError("Ta cecha jest przypisana do fotografii. Najpierw usuń jej zaznaczenia.")
                self.classification_names.remove(name)
                self.draft["history"] = [e for e in self.draft["history"] if e.get("action") != "tag" or name not in e["before"] + e["after"]]
                self._changed()
                return
            if self._bucket_counts[name]:
                raise ValueError("Można usunąć tylko pusty koszyk")
            self.buckets.remove(name)
            # Undo must never resurrect a removed bucket.
            self.draft["history"] = [e for e in self.draft["history"] if name not in (e["before"], e["after"])]
            self._changed()

    def preview_source(self, index):
        row = self.state['records'][index]
        return self._source_bytes(row), row['candidate_sha256']

    def set_station(self,binding):
        """Explicit opening from Desktop only; never called from label/navigation handlers."""
        from .desktop_bridge import verify_binding
        verify_binding(binding)
        if self.draft.get('station_geometry')==binding:return
        with self.mutex:
            self._editable()
            self.draft['station_geometry']=copy.deepcopy(binding)
            if self.draft['exports']:self.draft['copy_status']='interrupted'
            self.draft['events'].append(dict(action='attach_desktop_station',timestamp=now(),station=copy.deepcopy(binding)))
            self._changed()
        self.flush();self._write_manifests()

    def _begin_journal(self, payload):
        atomic_write(self.output / COPY_JOURNAL, json_bytes({"session_id": self.state["session_id"], **payload}))
        self.pending_copy = True

    def _finish_journal(self):
        journal = self.output / COPY_JOURNAL
        if not journal.exists():
            return
        pending = json.loads(journal.read_text(encoding="utf-8"))
        if pending["session_id"] != self.state["session_id"] or int(pending["key"]) not in self._base_pool:
            raise ValueError("Dziennik kopiowania należy do innej sesji lub obrazu")
        key, old = pending["key"], pending.get("old")
        old_path = self._owned_path(old) if old else None
        if pending["action"] == "copy":
            self._require_exclusions(full=False)
            owned = pending["owned"]
            if owned["sha256"] != self.state["records"][int(key)]["candidate_sha256"]:
                raise ValueError("Nieprawidłowy SHA w dzienniku kopiowania")
            target = self._owned_path(owned)
            temporary = self._owned_path({**owned, "relative": pending["temporary"]})
            if key not in self.draft["labels"]:
                # Explicit copy CTA after clearing a newly excluded label:
                # discard only our verified staged/owned copies, never publish it.
                for path in {p for p in (target, temporary, old_path) if p is not None}:
                    if path.exists():
                        path.unlink()
                with self.mutex:
                    self.draft["exports"].pop(key, None)
                    self._update_export_difference(key)
                    self.draft["events"].append({"action": "discard_excluded_copy", "index": int(key), "timestamp": now()})
                    self._changed()
                self.flush()
                journal.unlink()
                self.pending_copy = False
                return
            self._require_exclusions([self.state["records"][int(key)]], full=False)
            self._source_bytes(self.state["records"][int(key)])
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
        from .desktop_bridge import verify_binding
        station_before=copy.deepcopy(self.draft.get('station_geometry'))
        verify_binding(station_before,for_export=True)
        with self.mutex:
            self._editable()
            records = [self.state["records"][int(k)] for k in self.draft["labels"]]
            self._require_exclusions(records)
            export_source_stamps = self._exclusion_stamps
            issue = self.copy_exclusion_issue()
            if issue:
                raise ValueError(issue)
            hashes = [r["candidate_sha256"] for r in records]
            if len(hashes) != len(set(hashes)):
                raise ValueError("Powtórzony SHA w oznaczonych fotografiach.")
            if self.multilabel or self.state.get("local_training_scope") is not None:
                # Saved bucket labels are the sole human classification. Legacy
                # optional notes remain evidence, never an extra copy condition.
                self._validate_draft()
            require_copy_independence(self.state,
                [self.state["records"][int(key)] for key in self.draft["labels"].keys() | self.draft["exports"].keys()])
            # The authoritative gate above checks strict inventory OR the
            # explicit byte-pinned local scope. The native copy loop is shared.
            if self.state.get("local_training_scope") is None and not self.state["inventory_complete"]:
                raise ValueError(MISSING_INVENTORY)
            self.exporting = True
            desired = dict(self.draft["labels"])
            self.draft["copy_status"] = "in_progress"
            self._changed()
        try:
            self.flush()
            def photo_stamp(key):
                st=Path(self.state['records'][int(key)]['source_path']).stat()
                return st.st_mode,st.st_dev,st.st_ino,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns
            source_stamps={key:photo_stamp(key) for key in desired}
            for owned in list(self.draft["exports"].values()):
                self._owned_path(owned)
            transforms = {}
            for n, key in enumerate(desired, 1):
                if cancelled and cancelled():
                    raise InterruptedError("Kopiowanie anulowane; szkic jest zachowany")
                data = self._source_bytes(self.state["records"][int(key)])
                from PIL import Image
                with Image.open(io.BytesIO(data)) as image:
                    transforms[key] = dict(presentation_profile.image_transform(image),
                        source_sha256=self.state["records"][int(key)]["candidate_sha256"])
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
                    with self.mutex:
                        updated=dict(old,presentation_transform=transforms[key])
                        if self.multilabel:updated['tags']=list(self.draft['tags'].get(key,[]))
                        self.draft['exports'][key]=updated
                        self._update_export_difference(key)
                        self._changed()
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
                    owned = {"relative": relative, "sha256": row["candidate_sha256"], "identity": identity, "bucket": label,
                             "presentation_transform": transforms[key]}
                    if self.multilabel:
                        owned["tags"] = list(self.draft["tags"].get(key, []))
                    self._begin_journal({"action": "copy", "key": key, "owned": owned, "temporary": temporary_relative, "old": old})
                    self._finish_journal()
                    copied += 1
                    removed += bool(old)
                elif old:
                    self._begin_journal({"action": "remove", "key": key, "old": old})
                    self._finish_journal()
                    removed += 1
                if progress:
                    progress(n, len(keys), "Zapisywanie fotografii" if self.multilabel else "Kopiowanie do koszyków")
            # Commit gate covers the whole copy interval, not one folder audit
            # per photograph. Until both gates pass, copy_status stays incomplete.
            require_copy_independence(self.state, records)
            for key in desired:
                self._source_bytes(self.state["records"][int(key)])
                if not self._owned_path(self.draft["exports"][key]).is_file():
                    raise ValueError("Brak skopiowanej fotografii. Zbiór nie został zatwierdzony.")
            self._require_exclusions(records)
            if self._exclusion_stamps != export_source_stamps:
                self._exclusion_check = dict(ok=False, status="NOT_VERIFIED", message="Źródła zmieniły się podczas zapisu zbioru. Sprawdź je ponownie.")
                raise ValueError(self._exclusion_check["message"])
            verify_binding(station_before,for_export=True)
            if self.draft.get('station_geometry')!=station_before:raise ValueError('Stanowisko zmieniło się podczas eksportu; wybór jest zachowany.')
            if any(photo_stamp(key)!=stamp for key,stamp in source_stamps.items()):
                raise ValueError("Fotografia źródłowa zmieniła się podczas zapisu. Zbiór nie został zatwierdzony; wybór jest zachowany.")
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
                 "source_read_policy": self.state.get("source_read_policy"), "pruned_directories": self.state.get("pruned_directories", []),
                 "copy_status": self.draft.get("copy_status", "never"), "pending_copy": self.pending_copy}
        if self.draft.get('station_geometry'):audit['station_geometry']=copy.deepcopy(self.draft['station_geometry'])
        if self.draft.get("model_supplement"):
            audit["model_supplement"] = copy.deepcopy(self.draft["model_supplement"])
        audit["presentation_profile"] = presentation_profile.descriptor()
        audit["manual_small_plate_tag_basis"] = "QUALITATIVE_OPERATOR_SCENE_TAG_NOT_A_MEASUREMENT"
        if self.multilabel:
            audit.update(selection_mode="multilabel", tag_scope="photograph", tag_catalog=list(self.classification_names),
                         selection_target={"images": self.draft.get("selection_target"), "basis": "unique_scene_sha256"},
                         selected_image_sha256=sorted(self.state["records"][int(k)]["candidate_sha256"] for k in self.draft["labels"]),
                         tags_by_sha256={self.state["records"][int(k)]["candidate_sha256"]: list(self.draft["tags"].get(k, []))
                                         for k in self.draft["labels"].keys() | self.draft["tags"].keys()})
        if self.state.get("local_training_scope") is not None:
            audit.update(local_training_scope=self.state["local_training_scope"],
                         local_training_status=self.state["local_training_status"],
                         local_reviews=self.draft.get("local_reviews", {}))
        if self.exclusion_sources:
            audit.update(exclusion_sources=copy.deepcopy(self.exclusion_sources),
                         source_labels=dict(self.source_labels),
                         exclusion_status=self.check_exclusions(),
                         exclusions_checked_at=self.draft.get("exclusions_checked_at"),
                         selected_image_sha256=sorted(r["candidate_sha256"] for r in records if r["decision"] == "labeled"),
                         training_independence_claim="Existing model/contract checks only; external lists do not certify training independence.")
            target = next((n for n in self.buckets if n.casefold() == "f6_nowe"), None) if not self.multilabel else None
            if target:
                audit["selection_target"] = {"bucket": target, "images": 60}
        atomic_write(self.output / "sorting_manifest.json", json_bytes(audit))
        stream = io.StringIO(newline="")
        fields = (*AUDIT_FIELDS, "presentation_transform", "source_read_proof", "guard_reason", "source_guard_evidence")
        if self.multilabel:
            fields += ("selected", "tags", "selection_mode", "tag_scope")
        if self.exclusion_sources or self.draft.get("model_supplement"):
            fields += ("image_id", "exclusion_reasons", "exclusion_sources", "retained_excluded_label")
        if self.state.get("local_training_scope") is not None:
            fields += ("local_scope_sha256", "local_reviewed", "local_review_note", "scene_classification_basis",
                       "visual_similarity_status", "local_training_claim", "external_pretraining_limit")
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value for key, value in record.items()})
        atomic_write(self.output / "sorting_manifest.csv", stream.getvalue().encode("utf-8-sig"))
