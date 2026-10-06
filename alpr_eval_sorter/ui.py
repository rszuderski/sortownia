"""Polish Tk UI. Workers never touch Tk; results arrive through a queue."""
from __future__ import annotations

import io
import logging
import queue
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageOps, ImageTk

from .core import SortingSession, validate_bucket_name
from .packages import MISSING_INVENTORY, SPLITS, inventory_complete, read_package


class SorterApp:
    def __init__(self, root):
        self.root = root
        self.session = None
        self.packages = []
        self.buckets = ["DAY", "NIGHT"]
        self.busy = False
        self.closing = False
        self.messages = queue.Queue()
        self.cancelled = threading.Event()
        self.preview_image = None
        self.preview_key = None
        self.preview_photo = None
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
        self.split_vars = {name: tk.BooleanVar(value=True) for name in SPLITS}
        ttk.Style(root).configure("Bucket.TButton", font=("Segoe UI", 12, "bold"), padding=(14, 12))
        outer = ttk.Frame(root, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)
        ttk.Label(outer, text="Sortownia zbioru ewaluacyjnego", font=("Segoe UI", 18, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(outer, text="Porównanie SHA-256 scen • ręczne decyzje • kopiowanie do kubełków").grid(row=1, column=0, sticky="w", pady=(0, 8))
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
        root.bind("<KeyPress>", self.handle_key)
        self._refresh_buckets()
        self._poll_id = root.after(80, self._poll)

    def button(self, parent, text, command, **kwargs):
        button = ttk.Button(parent, text=text, command=command, **kwargs)
        self.controls.append(button)
        return button

    def _build_setup(self):
        toolbar = ttk.Frame(self.setup)
        toolbar.pack(fill="x")
        self.button(toolbar, "Dodaj modele .alprmodel", self.choose_packages).pack(side="left")
        self.button(toolbar, "Usuń zaznaczony pakiet", self.remove_package).pack(side="left", padx=8)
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
        buckets = ttk.LabelFrame(self.setup, text="Kubełki (klawisze 1–9 według kolejności)", padding=8)
        buckets.pack(fill="both", expand=True, pady=12)
        self.bucket_list = tk.Listbox(buckets, height=3, exportselection=False, font=("Segoe UI", 11))
        self.bucket_list.pack(side="left", fill="both", expand=True)
        commands = ttk.Frame(buckets)
        commands.pack(side="right", fill="y", padx=(10, 0))
        for label, command in (("Dodaj kubełek", self.add_bucket), ("Zmień nazwę", self.rename_bucket),
                               ("Usuń pusty kubełek", self.delete_bucket)):
            self.button(commands, label, command).pack(fill="x", pady=3)
        ttk.Label(self.setup, text="Nazwy można zmieniać przed zapełnieniem kubełka. Oryginały pozostają w katalogu źródłowym.",
                  wraplength=950).pack(anchor="w")
        footer = ttk.Frame(self.setup)
        footer.pack(fill="x", pady=(12, 0))
        self.scan_button = self.button(footer, "Skanuj", self.scan)
        self.scan_button.pack(side="left")
        self.button(footer, "Wznów sesję z outputu", self.resume).pack(side="left", padx=8)
        self.button(footer, "Zakończ sesję / nowe ustawienia", self.reset_session).pack(side="left")
        self.cancel_button = ttk.Button(footer, text="Anuluj skanowanie", command=self.cancelled.set, state="disabled")
        self.cancel_button.pack(side="right")

    def _build_sorting(self):
        ttk.Label(self.sorting, textvariable=self.stats_var, font=("Segoe UI", 10, "bold"), wraplength=1050).pack(anchor="w")
        ttk.Label(self.sorting, textvariable=self.image_var, wraplength=1050).pack(anchor="w", pady=(5, 8))
        self.canvas = tk.Canvas(self.sorting, background="#20252b", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._render_preview())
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
        self.reject_button = self.button(actions, "Odrzuć (R)", self.reject)
        self.reject_button.pack(side="left")
        self.undo_button = self.button(actions, "Cofnij ostatnią decyzję (Ctrl+Z)", self.undo)
        self.undo_button.pack(side="left", padx=8)
        ttk.Button(actions, text="Kubełki i ustawienia", command=lambda: self.notebook.select(self.setup)).pack(side="right")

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
                if message[0] == "progress":
                    self.progress.stop()
                    self.progress.configure(mode="determinate", maximum=max(1, message[2]), value=message[1])
                    self.status_var.set(f"Skanowanie: {message[1]} / {message[2]}")
                else:
                    self.busy = False
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    self.cancel_button.configure(state="disabled")
                    if message[0] == "done":
                        message[1](message[2])
                    else:
                        self.status_var.set(f"Błąd: {message[1]}. Szczegóły w logu.")
                    self._refresh()
                    if self.closing:
                        self.close()
                        return
        except queue.Empty:
            pass
        self._poll_id = self.root.after(80, self._poll)

    def _update_controls(self):
        for control in self.controls:
            control.configure(state="disabled" if self.busy else "normal")
        if self.session:
            # Inputs are frozen for this scan; use a new session to change them.
            for control in self.frozen_inputs:
                control.configure(state="disabled")
            self.scan_button.configure(state="disabled")
        self.reject_button.configure(state="normal" if self.session and self.session.current and not self.busy else "disabled")
        self.undo_button.configure(state="normal" if self.session and self.session.state["history"] and not self.busy else "disabled")
        for button in self.bucket_buttons:
            button.configure(state="normal" if self.session and self.session.current and self.session.state["inventory_complete"] and not self.busy else "disabled")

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
        self.session = session
        self.packages = session.state["packages"]
        self.buckets = list(session.state["buckets"])
        self.source_var.set(session.state["source_dir"])
        self.output_var.set(session.state["output_dir"])
        for name, variable in self.split_vars.items():
            variable.set(name in session.state["split_filter"])
        self.status_var.set("Sesja gotowa. Wybierz kubełek (1–9), odrzuć (R) lub cofnij (Ctrl+Z).")
        self.notebook.select(self.sorting)

    def reset_session(self):
        if self.busy:
            return
        if self.session:
            self.session.close()
            self.session = None
        self.preview_key = None
        self.preview_image = None
        self.status_var.set("Sesja zapisana. Możesz wskazać nowy output lub wznowić poprzedni.")
        self._refresh()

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
        self.buckets = list(self.session.state["buckets"])

    def add_bucket(self):
        name = simpledialog.askstring("Nowy kubełek", "Nazwa katalogu:", parent=self.root)
        if name is None:
            return
        def local():
            validate_bucket_name(name)
            if name.casefold() in {n.casefold() for n in self.buckets}:
                raise ValueError("Kubełek o tej nazwie już istnieje")
            self.buckets.append(name)
        self._bucket_change(lambda: self.session.add_bucket(name), local)

    def rename_bucket(self):
        old = self._selected_bucket()
        if old is None:
            self.status_var.set("Zaznacz kubełek na liście.")
            return
        new = simpledialog.askstring("Zmień nazwę", "Nowa nazwa:", initialvalue=old, parent=self.root)
        if new is None:
            return
        def local():
            validate_bucket_name(new)
            if new.casefold() in {n.casefold() for n in self.buckets if n != old}:
                raise ValueError("Kubełek o tej nazwie już istnieje")
            self.buckets[self.buckets.index(old)] = new
        self._bucket_change(lambda: self.session.rename_bucket(old, new), local)

    def delete_bucket(self):
        name = self._selected_bucket()
        if name is not None:
            self._bucket_change(lambda: self.session.delete_bucket(name), lambda: self.buckets.remove(name))

    def assign(self, name):
        if self.session and not self.busy:
            self._run(lambda: self.session.assign(name), lambda _r: self.status_var.set(f"Skopiowano do {name}."))

    def reject(self):
        if self.session and not self.busy:
            self._run(self.session.reject, lambda _r: self.status_var.set("Obraz odrzucony; nie utworzono kopii."))

    def undo(self):
        if self.session and not self.busy:
            self._run(self.session.undo, lambda _r: self.status_var.set("Cofnięto ostatnią decyzję."))

    def handle_key(self, event):
        if self.busy or self.notebook.select() != str(self.sorting):
            return
        if event.widget.winfo_class() in {"Entry", "TEntry", "Text", "TCombobox"}:
            return
        key = event.keysym.lower()
        if event.state & 4 and key == "z":
            self.undo()
            return "break"
        if not event.state & (4 | 8):
            if key == "r":
                self.reject()
                return "break"
            if key in "123456789" and len(key) == 1 and int(key) <= len(self.buckets):
                self.assign(self.buckets[int(key) - 1])
                return "break"

    def _refresh_buckets(self):
        self.bucket_list.delete(0, "end")
        for child in self.bucket_bar.winfo_children():
            child.destroy()
        self.bucket_buttons = []
        counts = self.session.counts()["buckets"] if self.session else {}
        for index, name in enumerate(self.buckets):
            label = f"{index + 1}. " if index < 9 else ""
            label += f"{name} ({counts.get(name, 0)})"
            self.bucket_list.insert("end", label)
            button = ttk.Button(self.bucket_bar, text=label, style="Bucket.TButton", command=lambda n=name: self.assign(n))
            button.pack(side="left", padx=(0, 8), pady=3)
            self.bucket_buttons.append(button)
        self._update_controls()

    def _refresh(self):
        self.package_table.delete(*self.package_table.get_children())
        for pi, package in enumerate(self.packages):
            for mi, model in enumerate(package["models"]):
                self.package_table.insert("", "end", iid=f"{pi}:{mi}", values=(package["name"], package["package_id"],
                    model["model_id"], model["role"], model["dataset_id"], model["source_scene_hash_count"],
                    {"complete": "Kompletne", "partial": "Niepełne", "unavailable": "Brak inventory"}[model["status"]]))
        complete = self.session.state["inventory_complete"] if self.session else inventory_complete(self.packages)
        self.warning_var.set("SHA źródeł dostępne. Porównanie dotyczy wybranych splitów i datasetów z pakietów." if complete
                             else MISSING_INVENTORY + ". Przydzielanie do kubełków jest zablokowane.")
        self._refresh_buckets()
        if self.session:
            counts = self.session.counts()
            self.stats_var.set(f"Wszystkie: {counts['total']}   |   Wykluczone przez modele: {counts['excluded_model_overlap']}   |   "
                               f"Duplikaty: {counts['duplicate_candidate']}   |   Nieczytelne: {counts['unreadable']}   |   "
                               f"Pozostało: {counts['pending']}   |   Odrzucone: {counts['rejected']}")
            row = self.session.current
            if row:
                total = counts["pending"] + counts["bucket"] + counts["rejected"]
                current = counts["bucket"] + counts["rejected"] + 1
                self.image_var.set(f"{current} / {total}   •   {row['source_relative_path']}   •   {row['width']} × {row['height']} px   •   SHA {row['candidate_sha256'][:16]}")
                key = (row["source_path"], row["candidate_sha256"])
                if key != self.preview_key:
                    self.preview_key = key
                    self.preview_image = None
                    self._render_preview()
                    def load_preview():
                        data = self.session._source_bytes(row)
                        with Image.open(io.BytesIO(data)) as image:
                            return ImageOps.exif_transpose(image).convert("RGB")
                    self._run(load_preview, self._set_preview)
            else:
                self.image_var.set("Sortowanie zakończone. Manifesty są zapisane w katalogu wyjściowym.")
                self.preview_key = None
                self.preview_image = None
                self._render_preview()
        else:
            self.stats_var.set("")
            self.image_var.set("Brak aktywnej sesji")
            self._render_preview()

    def _set_preview(self, image):
        self.preview_image = image
        self._render_preview()

    def _render_preview(self):
        self.canvas.delete("all")
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        if self.preview_image:
            image = self.preview_image.copy()
            image.thumbnail((width, height), Image.Resampling.LANCZOS)
            self.preview_photo = ImageTk.PhotoImage(image)
            self.canvas.create_image(width // 2, height // 2, image=self.preview_photo, anchor="center")
        else:
            self.canvas.create_text(width // 2, height // 2, text="Podgląd obrazu", fill="#d4d9df", font=("Segoe UI", 16))

    def close(self):
        if self.busy:
            self.closing = True
            self.cancelled.set()
            self.status_var.set("Kończę bieżącą operację i zapisuję sesję…")
            return
        if self.session:
            self.session.close()
            self.session = None
        self.root.after_cancel(self._poll_id)
        self.handler.close()
        self.log.removeHandler(self.handler)
        self.root.destroy()


def main():
    root = tk.Tk()
    SorterApp(root)
    root.mainloop()
