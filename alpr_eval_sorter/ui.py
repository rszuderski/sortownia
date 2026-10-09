"""Polish Tk UI. Workers never touch Tk; results arrive through a queue."""
from __future__ import annotations

from collections import OrderedDict
import logging
import queue
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk

from .core import validate_bucket_name
from .session import SortingSession
from .preview import PreviewCache
from .packages import MISSING_INVENTORY, SPLITS, inventory_complete, read_package


class SorterApp:
    def __init__(self, root):
        self.root = root
        self.session = None
        self.packages = []
        self.experiment_contract = None
        self.buckets = ["DAY", "NIGHT"]
        self.busy = False
        self.closing = False
        self.messages = queue.Queue()
        self.cancelled = threading.Event()
        self.preview_image = None
        self.preview_key = None
        self.preview_photo = None
        self.preview_cache = None
        self.preview_epoch = 0
        self.preview_error = ""
        self.displayed_index = None
        self.photo_cache = OrderedDict()
        self.display_job = None
        self.resize_job = None
        self.wheel_remainder = 0
        self.setting_position = False
        self._closed = False
        self.bucket_buttons = []
        self.controls = []
        self.log = logging.getLogger("eval_sorter.ui")
        self.log.setLevel(logging.INFO)
        self.log.propagate = False
        self.startup_log = Path(tempfile.gettempdir()) / "alpr_eval_sorter_startup.log"
        self.handler = logging.FileHandler(self.startup_log, encoding="utf-8")
        self.handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        self.log.addHandler(self.handler)
        root.title("Sortownia zbioru ewaluacyjnego")
        root.geometry("1180x830")
        root.minsize(900, 650)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = self._callback_error
        self.source_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Dodaj modele, wybierz katalogi i rozpocznij skanowanie.")
        self.warning_var = tk.StringVar(value=MISSING_INVENTORY)
        self.stats_var = tk.StringVar()
        self.image_var = tk.StringVar(value="Brak aktywnej sesji")
        self.position_var = tk.StringVar(value="0 / 0")
        self.draft_status_var = tk.StringVar(value="Brak szkicu")
        self.copy_summary_var = tk.StringVar(value="Etykietuj obrazy, następnie wykonaj kopiowanie.")
        self.split_vars = {name: tk.BooleanVar(value=True) for name in SPLITS}
        ttk.Style(root).configure("Bucket.TButton", font=("Segoe UI", 12, "bold"), padding=(14, 12))
        ttk.Style(root).configure("Copy.TButton", font=("Segoe UI", 12, "bold"), padding=(16, 10))
        outer = ttk.Frame(root, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)
        ttk.Label(outer, text="Sortownia zbioru ewaluacyjnego", font=("Segoe UI", 18, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(outer, text="Przeglądaj • etykietuj • kopiuj na końcu").grid(row=1, column=0, sticky="w", pady=(0, 8))
        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=2, column=0, sticky="nsew")
        self.setup = ttk.Frame(self.notebook, padding=12)
        self.sorting = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.setup, text="Przygotowanie")
        self.notebook.add(self.sorting, text="Sortowanie")
        self._build_setup()
        self._build_sorting()
        self.warning_label = ttk.Label(outer, textvariable=self.warning_var, foreground="#944400", wraplength=1080)
        self.warning_label.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        self.status_label = ttk.Label(outer, textvariable=self.status_var, wraplength=1080)
        self.status_label.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        outer.bind("<Configure>", lambda event: self._wrap_status(event.width))
        self.progress = ttk.Progressbar(outer, mode="determinate")
        self.progress.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        root.bind_class("SorterKeys", "<KeyPress>", self.handle_key)
        self._refresh_buckets()
        self._install_keys(root)
        self._poll_id = root.after(25, self._poll)

    def button(self, parent, text, command, **kwargs):
        button = ttk.Button(parent, text=text, command=command, **kwargs)
        self.controls.append(button)
        return button

    def _install_keys(self, widget):
        widget.bindtags(("SorterKeys", *[tag for tag in widget.bindtags() if tag != "SorterKeys"]))
        for child in widget.winfo_children():
            self._install_keys(child)

    def _build_setup(self):
        toolbar = ttk.Frame(self.setup)
        toolbar.pack(fill="x")
        self.button(toolbar, "Dodaj modele .alprmodel", self.choose_packages).pack(side="left")
        self.button(toolbar, "Usuń zaznaczony pakiet", self.remove_package).pack(side="left", padx=8)
        self.button(toolbar, "Kontrakt eksperymentu…", self.choose_experiment_contract).pack(side="left")
        columns = ("name", "package", "model", "role", "dataset", "sha", "status")
        self.package_table = ttk.Treeview(self.setup, columns=columns, show="headings", height=4, selectmode="browse")
        labels = ("Pakiet / nazwa", "Package ID", "Model ID", "Rola", "Dataset ID", "SHA scen", "Inventory")
        for key, label, width in zip(columns, labels, (180, 130, 130, 80, 170, 80, 140)):
            self.package_table.heading(key, text=label)
            self.package_table.column(key, width=width, minwidth=60)
        self.package_table.pack(fill="x", pady=(8, 0))
        scrollbar = ttk.Scrollbar(self.setup, orient="horizontal", command=self.package_table.xview)
        scrollbar.pack(fill="x")
        self.package_table.configure(xscrollcommand=scrollbar.set)
        paths = ttk.Frame(self.setup)
        paths.pack(fill="x", pady=10)
        paths.columnconfigure(1, weight=1)
        for index, (label, variable, action) in enumerate((
                ("Obrazy kandydackie", self.source_var, self.choose_source),
                ("Katalog wyjściowy", self.output_var, self.choose_output))):
            ttk.Label(paths, text=label).grid(row=index, column=0, sticky="w", padx=(0, 10), pady=4)
            entry = ttk.Entry(paths, textvariable=variable)
            entry.grid(row=index, column=1, sticky="ew", pady=4)
            self.controls.append(entry)
            self.button(paths, "Wybierz…", action).grid(row=index, column=2, padx=(8, 0))
        filters = ttk.Frame(self.setup)
        filters.pack(fill="x")
        ttk.Label(filters, text="Splity dyskwalifikujące:").pack(side="left", padx=(0, 12))
        for name, variable in self.split_vars.items():
            check = ttk.Checkbutton(filters, text=name, variable=variable)
            check.pack(side="left", padx=10)
            self.controls.append(check)
        self.frozen_inputs = list(self.controls)
        buckets = ttk.LabelFrame(self.setup, text="Koszyki / etykiety (klawisze 1–9, 0)", padding=8)
        buckets.pack(fill="both", expand=True, pady=12)
        self.bucket_list = tk.Listbox(buckets, height=3, exportselection=False, font=("Segoe UI", 11))
        self.bucket_list.pack(side="left", fill="both", expand=True)
        commands = ttk.Frame(buckets)
        commands.pack(side="right", fill="y", padx=(10, 0))
        for label, command in (("Dodaj koszyk", self.add_bucket), ("Zmień nazwę", self.rename_bucket),
                               ("Usuń pusty koszyk", self.delete_bucket)):
            self.button(commands, label, command).pack(fill="x", pady=3)
        ttk.Label(self.setup, text="Etykiety są zapisywane w szkicu. Pliki trafiają do koszyków dopiero po wykonaniu kopiowania.",
                  wraplength=950).pack(anchor="w")
        footer = ttk.Frame(self.setup)
        footer.pack(fill="x", pady=(12, 0))
        self.scan_button = self.button(footer, "Skanuj", self.scan)
        self.scan_button.pack(side="left")
        self.button(footer, "Wznów sesję z outputu", self.resume).pack(side="left", padx=8)
        self.button(footer, "Zakończ sesję / nowe ustawienia", self.reset_session).pack(side="left")
        self.cancel_button = ttk.Button(footer, text="Anuluj operację", command=self.cancelled.set, state="disabled")
        self.cancel_button.pack(side="right")

    def _build_sorting(self):
        ttk.Label(self.sorting, textvariable=self.stats_var, font=("Segoe UI", 10, "bold"), wraplength=1050).pack(anchor="w")
        navigation = ttk.Frame(self.sorting)
        navigation.pack(fill="x", pady=(8, 4))
        self.previous_button = ttk.Button(navigation, text="← Poprzedni", command=lambda: self.navigate(-1))
        self.previous_button.pack(side="left")
        ttk.Label(navigation, textvariable=self.position_var, width=13, anchor="center").pack(side="left", padx=5)
        self.next_button = ttk.Button(navigation, text="Następny →", command=lambda: self.navigate(1))
        self.next_button.pack(side="left")
        self.position_scale = ttk.Scale(navigation, from_=0, to=1, command=self._scrub)
        self.position_scale.pack(side="left", fill="x", expand=True, padx=12)
        ttk.Label(navigation, text="← → ↑ ↓ / rolka").pack(side="right")
        ttk.Label(self.sorting, textvariable=self.image_var, wraplength=1050).pack(anchor="w", pady=(5, 8))
        self.canvas = tk.Canvas(self.sorting, background="#20252b", highlightthickness=0, height=120)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._resize_preview)
        self.canvas.bind("<MouseWheel>", self.handle_wheel)
        self.canvas.bind("<Button-4>", self.handle_wheel)
        self.canvas.bind("<Button-5>", self.handle_wheel)
        self.canvas.bind("<Button-1>", lambda _e: self.canvas.focus_set())
        self.bucket_canvas = tk.Canvas(self.sorting, height=67, highlightthickness=0)
        self.bucket_canvas.pack(fill="x", pady=(8, 0))
        self.bucket_bar = ttk.Frame(self.bucket_canvas)
        self.bucket_canvas.create_window(0, 0, anchor="nw", window=self.bucket_bar)
        self.bucket_bar.bind("<Configure>", lambda _e: self.bucket_canvas.configure(scrollregion=self.bucket_canvas.bbox("all")))
        bar = ttk.Scrollbar(self.sorting, orient="horizontal", command=self.bucket_canvas.xview)
        bar.pack(fill="x")
        self.bucket_canvas.configure(xscrollcommand=bar.set)
        actions = ttk.Frame(self.sorting)
        actions.pack(fill="x", pady=(8, 0))
        self.clear_button = self.button(actions, "Usuń etykietę (R)", self.clear_label)
        self.clear_button.pack(side="left")
        self.undo_button = self.button(actions, "Cofnij etykietę (Ctrl+Z)", self.undo)
        self.undo_button.pack(side="left", padx=8)
        self.copy_button = self.button(actions, "Wykonaj kopiowanie", self.copy_labeled, style="Copy.TButton")
        self.copy_button.pack(side="right")
        footer = ttk.Frame(self.sorting)
        footer.pack(fill="x", pady=(6, 0))
        ttk.Label(footer, textvariable=self.draft_status_var).pack(side="left")
        self.save_button = self.button(footer, "Zapisz szkic", self.save_draft)
        self.save_button.pack(side="left", padx=8)
        ttk.Label(footer, textvariable=self.copy_summary_var).pack(side="right")

    def _log_error(self, message):
        logger = self.session.log if self.session else self.log
        logger.exception(message)

    def _wrap_status(self, width):
        for label in (self.warning_label, self.status_label):
            label.configure(wraplength=max(100, width - 30))

    def _callback_error(self, _kind, value, traceback):
        logger = self.session.log if self.session else self.log
        logger.error("Błąd GUI", exc_info=(_kind, value, traceback))
        self.status_var.set(f"Błąd: {value}. Szczegóły w logu.")

    def _run(self, operation, done, *, scan=False):
        if self.busy:
            return
        self.busy = True
        self.cancelled.clear()
        self.progress["value"] = 0
        self.progress.configure(mode="indeterminate")
        self.progress.start(15)
        self.cancel_button.configure(state="normal" if scan else "disabled")
        self._update_controls()
        def work():
            try:
                self.messages.put(("done", done, operation()))
            except Exception as exc:
                self._log_error("Operacja nie powiodła się")
                self.messages.put(("error", str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                message = self.messages.get_nowait()
                if message[0] == "preview":
                    if message[1] == self.preview_epoch and self.session and message[2] == self.session.current_index:
                        self._show_current()
                    continue
                if message[0] in {"progress", "copy_progress"}:
                    self.progress.stop()
                    self.progress.configure(mode="determinate", maximum=max(1, message[2]), value=message[1])
                    phase = message[3] if message[0] == "copy_progress" else "Skanowanie"
                    self.status_var.set(f"{phase}: {message[1]} / {message[2]}")
                else:
                    self.busy = False
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    self.cancel_button.configure(state="disabled")
                    if message[0] == "done":
                        message[1](message[2])
                        if self._closed:
                            return
                    else:
                        self.closing = False
                        self.status_var.set(f"Błąd: {message[1]}. Szczegóły w logu.")
                    self._refresh()
        except queue.Empty:
            pass
        if self.session:
            status = self.session.save_status
            self.draft_status_var.set({"saved": "Szkic zapisany", "saving": "Zapisuję szkic…", "error": "Błąd zapisu szkicu — ponów zapis"}[status])
        if self.closing and not self.busy:
            self.close()
            if self._closed:
                return
        self._poll_id = self.root.after(25, self._poll)

    def _update_controls(self):
        for control in self.controls:
            control.configure(state="disabled" if self.busy else "normal")
        if self.session:
            # Inputs are frozen for this scan; use a new session to change them.
            for control in self.frozen_inputs:
                control.configure(state="disabled")
            self.scan_button.configure(state="disabled")
        active = self.session and self.session.current and not self.busy
        self.clear_button.configure(state="normal" if active and self.session.current["bucket_name"] else "disabled")
        self.undo_button.configure(state="normal" if self.session and self.session.draft["history"] and not self.busy else "disabled")
        self.previous_button.configure(state="normal" if active and self.session.position > 0 else "disabled")
        self.next_button.configure(state="normal" if active and self.session.position < len(self.session.pool) - 1 else "disabled")
        self.position_scale.configure(state="normal" if active and len(self.session.pool) > 1 else "disabled")
        can_copy = self.session and self.session.state.get("independence", {}).get("ok", False) and not self.busy and (
            self.session.draft["labels"] or self.session.draft["exports"] or self.session.pending_copy or self.session.draft.get("copy_status") == "interrupted")
        self.copy_button.configure(state="normal" if can_copy else "disabled")
        self.save_button.configure(state="normal" if self.session and not self.busy else "disabled")
        for button in self.bucket_buttons:
            button.configure(state="normal" if active and self.preview_image is not None and self.displayed_index == self.session.current_index else "disabled")

    def _require_setup(self):
        if self.session:
            self.status_var.set("Najpierw zakończ aktywną sesję, aby zmienić modele lub katalogi.")
            return False
        return not self.busy

    def choose_packages(self):
        if not self._require_setup():
            return
        paths = filedialog.askopenfilenames(parent=self.root, title="Dodaj modele lub pakiety ALPR", filetypes=[("Modele ALPR", "*.alprmodel")])
        if paths:
            def loaded(packages):
                existing = {p["sha256"] for p in self.packages}
                for package in packages:
                    if package["sha256"] not in existing:
                        self.packages.append(package)
                        existing.add(package["sha256"])
                self.status_var.set("Pakiety odczytane. Sprawdź status inventory.")
            self._run(lambda: [read_package(path) for path in paths], loaded)

    def choose_experiment_contract(self):
        if not self._require_setup():
            return
        from .experiment import read_contract
        path = filedialog.askopenfilename(parent=self.root, title="Pełny kontrakt niezależności eksperymentu",
                                          filetypes=[("Kontrakt JSON", "*.json")])
        if path:
            try:
                self.experiment_contract = read_contract(path)
                self.status_var.set("Kontrakt: " + self.experiment_contract["experiment_id"])
                self._refresh()
            except (ValueError, OSError) as exc:
                self.status_var.set(str(exc))

    def remove_package(self):
        if self._require_setup() and self.package_table.selection():
            index = int(self.package_table.selection()[0].split(":")[0])
            self.packages.pop(index)
            self._refresh()

    def choose_source(self):
        if self._require_setup():
            path = filedialog.askdirectory(parent=self.root, title="Obrazy kandydackie")
            if path:
                self.source_var.set(path)

    def choose_output(self):
        if not self._require_setup():
            return
        path = filedialog.askdirectory(parent=self.root, title="Katalog wyjściowy")
        if path:
            self.output_var.set(path)
            if (Path(path) / "sorting_session.json").exists():
                if messagebox.askyesno("Wznów", "W tym katalogu jest zapisana sesja. Wznowić ją?", parent=self.root):
                    self.resume()

    def scan(self):
        if not self._require_setup():
            return
        if not self.source_var.get().strip() or not self.output_var.get().strip() or not self.packages:
            self.status_var.set("Wskaż modele, katalog obrazów i katalog wyjściowy.")
            return
        source, output = self.source_var.get(), self.output_var.get()
        splits = [s for s, v in self.split_vars.items() if v.get()]
        self.status_var.set("Skanuję obrazy i sprawdzam SHA źródeł…")
        self._run(lambda: SortingSession.scan(source, output, self.packages, splits, self.buckets,
                  experiment_contract=self.experiment_contract,
                  progress=lambda done, total: self.messages.put(("progress", done, total)), cancelled=self.cancelled.is_set),
                  self._use_session, scan=True)

    def resume(self):
        if not self._require_setup():
            return
        if not self.output_var.get().strip():
            self.status_var.set("Wybierz output zapisanej sesji.")
            return
        path = self.output_var.get()
        self._run(lambda: SortingSession.resume(path), self._use_session)

    def _use_session(self, session):
        self._stop_preview()
        self.session = session
        self.packages = session.state["packages"]
        self.experiment_contract = session.state.get("experiment_contract")
        self.buckets = list(session.buckets)
        self.source_var.set(session.state["source_dir"])
        self.output_var.set(session.state["output_dir"])
        for name, variable in self.split_vars.items():
            variable.set(name in session.state["split_filter"])
        epoch = self.preview_epoch
        self.preview_cache = PreviewCache(session.preview_source, lambda index: self.messages.put(("preview", epoch, index)),
                                          log_error=lambda message: session.log.exception(message) if session.log.handlers else None)
        self.position_scale.configure(to=max(1, len(session.pool) - 1))
        self.status_var.set("Przeglądaj strzałkami lub rolką. 1–9 / 0 nadaje etykietę, R ją usuwa. Kopiowanie uruchom na końcu.")
        self.notebook.select(self.sorting)

    def reset_session(self):
        if self.busy:
            return
        if self.session:
            self._run(self.session.close, lambda _r: self._clear_session())

    def _clear_session(self):
        self._stop_preview()
        self.session = None
        self.draft_status_var.set("Brak szkicu")
        self.status_var.set("Szkic zapisany. Możesz wskazać nowy output lub wznowić poprzedni.")

    def _selected_bucket(self):
        selected = self.bucket_list.curselection()
        return self.buckets[selected[0]] if selected else None

    def _bucket_change(self, operation, local):
        if self.session:
            self._run(operation, lambda _result: self._sync_buckets())
        else:
            try:
                local()
                self._refresh_buckets()
            except ValueError as exc:
                self.status_var.set(str(exc))

    def _sync_buckets(self):
        self.buckets = list(self.session.buckets)

    def add_bucket(self):
        name = simpledialog.askstring("Nowy koszyk", "Nazwa katalogu:", parent=self.root)
        if name is None:
            return
        def local():
            validate_bucket_name(name)
            if name.casefold() in {n.casefold() for n in self.buckets}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self.buckets.append(name)
        self._bucket_change(lambda: self.session.add_bucket(name), local)

    def rename_bucket(self):
        old = self._selected_bucket()
        if old is None:
            self.status_var.set("Zaznacz koszyk na liście.")
            return
        new = simpledialog.askstring("Zmień nazwę", "Nowa nazwa:", initialvalue=old, parent=self.root)
        if new is None:
            return
        def local():
            validate_bucket_name(new)
            if new.casefold() in {n.casefold() for n in self.buckets if n != old}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self.buckets[self.buckets.index(old)] = new
        self._bucket_change(lambda: self.session.rename_bucket(old, new), local)

    def delete_bucket(self):
        name = self._selected_bucket()
        if name is not None:
            self._bucket_change(lambda: self.session.delete_bucket(name), lambda: self.buckets.remove(name))

    def assign(self, name):
        if self.session and not self.busy:
            if self.displayed_index != self.session.current_index or self.preview_image is None:
                self.status_var.set("Poczekaj na podgląd wybranego obrazu, aby nadać mu etykietę.")
                return
            self.session.assign(name)
            self.status_var.set(f"Etykieta: {name}. Obraz pozostaje w tej samej pozycji.")
            self._refresh_labels()

    def clear_label(self):
        if self.session and not self.busy:
            self.session.clear_label()
            self.status_var.set("Usunięto etykietę. Nieoznaczony obraz zostanie pominięty przy kopiowaniu.")
            self._refresh_labels()

    def undo(self):
        if self.session and not self.busy:
            self.session.undo()
            self.status_var.set("Cofnięto ostatnią zmianę etykiety.")
            self._refresh_labels()
            self._show_current()

    def copy_labeled(self):
        if self.session and not self.busy:
            def copied(result):
                self.status_var.set(f"Gotowe: skopiowano {result['copied']}, wcześniej zgodne {result['unchanged']}, "
                                    f"bez etykiety pominięto {result['skipped']}.")
            self._run(lambda: self.session.copy_labeled(
                progress=lambda done, total, phase: self.messages.put(("copy_progress", done, total, phase)),
                cancelled=self.cancelled.is_set), copied, scan=True)

    def save_draft(self):
        if self.session and not self.busy:
            self._run(self.session.flush, lambda _r: self.status_var.set("Szkic zapisany."))

    def navigate(self, delta):
        if self.session and not self.busy:
            self.session.navigate(delta)
            self.status_var.set("Przeglądanie szkicu — etykiety zapisują się automatycznie.")
            self._schedule_current()

    def _scrub(self, value):
        if not self.setting_position and self.session and not self.busy:
            self.session.go_to(round(float(value)))
            self._schedule_current()

    def _schedule_current(self):
        if self.display_job is None:
            self.display_job = self.root.after_idle(self._show_current)

    def handle_wheel(self, event):
        if self.busy or self.notebook.select() != str(self.sorting):
            return
        button = getattr(event, "num", None)
        if button in (4, 5):
            self.navigate(-1 if button == 4 else 1)
        else:
            self.wheel_remainder += getattr(event, "delta", 0)
            steps = int(self.wheel_remainder / 120)
            if steps:
                self.wheel_remainder -= steps * 120
                self.navigate(-steps)
        return "break"

    def handle_key(self, event):
        if self.busy or self.notebook.select() != str(self.sorting):
            return
        if event.widget.winfo_class() in {"Entry", "TEntry", "Text", "TCombobox"}:
            return
        key = event.keysym.lower()
        if key.startswith("kp_"):
            key = key[3:]
        if event.state & 4 and key == "z":
            self.undo()
            return "break"
        if not event.state & (4 | 8):
            if key == "r":
                self.clear_label()
                return "break"
            if key in {"left", "up", "right", "down"}:
                self.navigate(-1 if key in {"left", "up"} else 1)
                return "break"
            if key in {"home", "end"} and self.session:
                self.session.go_to(0 if key == "home" else len(self.session.pool) - 1)
                self._schedule_current()
                return "break"
            digits = "1234567890"
            if len(key) == 1 and key in digits and digits.index(key) < len(self.buckets):
                self.assign(self.buckets[digits.index(key)])
                return "break"

    def _refresh_buckets(self):
        self.bucket_list.delete(0, "end")
        for child in self.bucket_bar.winfo_children():
            child.destroy()
        self.bucket_buttons = []
        counts = self.session.counts()["buckets"] if self.session else {}
        for index, name in enumerate(self.buckets):
            label = f"{'1234567890'[index]}. " if index < 10 else ""
            label += f"{name} ({counts.get(name, 0)})"
            self.bucket_list.insert("end", label)
            button = ttk.Button(self.bucket_bar, text=label, style="Bucket.TButton", command=lambda n=name: self.assign(n))
            button.pack(side="left", padx=(0, 8), pady=3)
            self._install_keys(button)
            self.bucket_buttons.append(button)
        self._update_controls()

    def _refresh_labels(self):
        counts = self.session.counts() if self.session else None
        for index, (name, button) in enumerate(zip(self.buckets, self.bucket_buttons)):
            prefix = f"{'1234567890'[index]}. " if index < 10 else ""
            label = f"{prefix}{name} ({counts['buckets'].get(name, 0) if counts else 0})"
            button.configure(text=label)
            self.bucket_list.delete(index)
            self.bucket_list.insert(index, label)
        if counts:
            self.stats_var.set(f"Pula: {counts['eligible']}   |   Z etykietą: {counts['labeled']}   |   Bez etykiety: {counts['unlabeled']}   |   "
                               f"Overlap: {counts['excluded_model_overlap']}   |   Duplikaty: {counts['duplicate_candidate']}   |   Nieczytelne: {counts['unreadable']}")
            self.copy_button.configure(text=f"Wykonaj kopiowanie ({counts['labeled']})")
            self.copy_summary_var.set(f"Do aktualizacji: {counts['copy_changes']} · wcześniejsze kopie do usunięcia: {counts['stale_copies']}"
                                      if counts["copy_changes"] or self.session.pending_copy else "Kopie zgodne ze szkicem" if self.session.draft["last_export"] else "Kopiowanie jeszcze niewykonane")
            if self.session.pending_copy or self.session.draft.get("copy_status") == "interrupted":
                self.copy_summary_var.set("Kopiowanie przerwane — ponów „Wykonaj kopiowanie”.")
        else:
            self.stats_var.set("")
            self.copy_summary_var.set("Etykietuj obrazy, następnie wykonaj kopiowanie.")
            self.copy_button.configure(text="Wykonaj kopiowanie")
        self._draw_badge()
        self._update_controls()

    def _refresh(self):
        self.package_table.delete(*self.package_table.get_children())
        for pi, package in enumerate(self.packages):
            for mi, model in enumerate(package["models"]):
                self.package_table.insert("", "end", iid=f"{pi}:{mi}", values=(package["name"], package["package_id"],
                    model["model_id"], model["role"], model["dataset_id"], model["source_scene_hash_count"],
                    {"complete": "Kompletne", "partial": "Niepełne", "unavailable": "Brak inventory"}[model["status"]]))
        from .experiment import independence_status
        status = independence_status(self.packages, [s for s, v in self.split_vars.items() if v.get()],
                                     self.experiment_contract)
        self.warning_var.set(status["message"] + ("" if status["ok"] else " Szkic dostępny; kopiowanie zablokowane."))
        self._refresh_buckets()
        self._refresh_labels()
        self._show_current()

    def _show_current(self):
        if self.display_job is not None:
            self.root.after_cancel(self.display_job)
            self.display_job = None
        row = self.session.current if self.session else None
        index = self.session.current_index if row else None
        self.setting_position = True
        self.position_scale.set(self.session.position if row else 0)
        self.setting_position = False
        self.position_var.set(f"{self.session.position + 1} / {len(self.session.pool)}" if row else "0 / 0")
        if row:
            self.image_var.set(f"{row['source_relative_path']}   •   {row['width']} × {row['height']} px   •   SHA {row['candidate_sha256'][:16]}")
            cached = self.preview_cache.get(index)
            self.preview_image, self.preview_error = cached if cached is not None else (None, "Wczytuję podgląd…")
            position = self.session.position
            neighbors = [self.session.pool[p] for p in (position, position + 1, position - 1, position + 2, position - 2)
                         if 0 <= p < len(self.session.pool)]
            self.preview_cache.request(neighbors)
        else:
            self.image_var.set("Brak obrazów dopuszczonych po skanie." if self.session else "Brak aktywnego szkicu")
            self.preview_image, self.preview_error = None, "Brak obrazu"
        self.displayed_index = index if self.preview_image is not None else None
        self.preview_key = (self.preview_epoch, index)
        self._render_preview()
        self._update_controls()

    def _resize_preview(self, _event=None):
        if self.resize_job is not None:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(35, self._render_preview)

    def _render_preview(self):
        if self.resize_job is not None:
            self.root.after_cancel(self.resize_job)
        self.resize_job = None
        self.canvas.delete("all")
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        if self.preview_image:
            key = (self.preview_key, width, height)
            self.preview_photo = self.photo_cache.get(key)
            if self.preview_photo is None:
                image = self.preview_image.copy()
                image.thumbnail((width, height), Image.Resampling.LANCZOS)
                self.preview_photo = ImageTk.PhotoImage(image)
                self.photo_cache[key] = self.preview_photo
                while len(self.photo_cache) > 8:
                    self.photo_cache.popitem(last=False)
            else:
                self.photo_cache.move_to_end(key)
            self.canvas.create_image(width // 2, height // 2, image=self.preview_photo, anchor="center")
        else:
            self.canvas.create_text(width // 2, height // 2, text=self.preview_error or "Podgląd obrazu", width=max(100, width - 80), fill="#d4d9df", font=("Segoe UI", 14))
        self._draw_badge()

    def _draw_badge(self):
        self.canvas.delete("badge")
        if not self.session or not self.session.current:
            return
        label = self.session.current["bucket_name"]
        color = "#46515e"
        if label:
            palette = ("#126b98", "#6552a0", "#187556", "#8e4e1f", "#8c3968")
            color = palette[self.buckets.index(label) % len(palette)] if label in self.buckets else palette[0]
        text = label if len(label) <= 32 else label[:29] + "…"
        item = self.canvas.create_text(23, 22, text=text or "Bez etykiety", anchor="nw", fill="white",
                                       font=("Segoe UI", 11, "bold"), tags="badge")
        box = self.canvas.bbox(item)
        rectangle = self.canvas.create_rectangle(box[0] - 9, box[1] - 6, box[2] + 9, box[3] + 6,
                                                 fill=color, outline="", tags="badge")
        self.canvas.tag_lower(rectangle, item)

    def _stop_preview(self):
        self.preview_epoch += 1
        if self.preview_cache:
            self.preview_cache.stop()
        self.preview_cache = None
        self.preview_key = self.preview_image = self.preview_photo = self.displayed_index = None
        self.photo_cache.clear()

    def close(self):
        if self.busy:
            self.closing = True
            self.cancelled.set()
            self.status_var.set("Kończę bieżącą operację i zapisuję sesję…")
            return
        if self.session:
            self.closing = True
            self.status_var.set("Zapisuję szkic przed zamknięciem…")
            self._run(self.session.close, lambda _r: self._destroy())
        else:
            self._destroy()

    def _destroy(self):
        self._closed = True
        self._stop_preview()
        self.session = None
        self.root.after_cancel(self._poll_id)
        for job in (self.display_job, self.resize_job):
            if job is not None:
                self.root.after_cancel(job)
        self.handler.close()
        self.log.removeHandler(self.handler)
        self.root.destroy()


def main():
    root = tk.Tk()
    SorterApp(root)
    root.mainloop()
