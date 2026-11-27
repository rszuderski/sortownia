"""Polish Tk UI. Workers never touch Tk; results arrive through a queue."""
from __future__ import annotations

from collections import OrderedDict
import logging
import queue
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk

from .core import validate_bucket_name
from .session import SortingSession, DEFAULT_TAGS, validate_tag_name
from .preview import PreviewCache
from .packages import MISSING_INVENTORY, SPLITS, inventory_complete, read_package
from . import exclusions


class SorterApp:
    def __init__(self, root):
        self.root = root
        self.session = None
        self.packages = []
        self.exclusion_sources = []
        self._exclusion_poll_at = 0
        self._exclusion_last_ok = None
        self.experiment_contract = None
        self.local_training_scope = None
        self.buckets = list(DEFAULT_TAGS)
        self._catalogs = {"multilabel": list(DEFAULT_TAGS), "buckets": ["DAY", "NIGHT"]}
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
        root.geometry("1240x830")
        root.minsize(900, 650)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = self._callback_error
        self.mode_var = tk.StringVar(value="multilabel")
        self.target_var = tk.StringVar(value="500")
        self.selected_var = tk.BooleanVar()
        self.technical_status_var = tk.StringVar()
        self.export_reason_var = tk.StringVar()
        self.export_summary_var = tk.StringVar()
        self.target_error = ""
        self._updating_target = False
        self.source_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Wskaż fotografie i folder gotowego zbioru. Wcześniejsze zbiory można dodać poniżej.")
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
        ttk.Label(outer, text="Wybierz zdjęcia, opisz ich cechy i zapisz gotowy zbiór").grid(row=1, column=0, sticky="w", pady=(0, 8))
        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=2, column=0, sticky="nsew")
        self.setup = ttk.Frame(self.notebook, padding=12)
        self.sorting = ttk.Frame(self.notebook, padding=10)
        self.export_tab = ttk.Frame(self.notebook, padding=18)
        self.notebook.add(self.setup, text="1. Przygotowanie zbioru")
        self.notebook.add(self.sorting, text="2. Wybór i opis fotografii")
        self.notebook.add(self.export_tab, text="3. Zapis gotowego zbioru")
        self._build_setup()
        self._build_sorting()
        self._build_export()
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
        self.target_var.trace_add("write", self._target_edited)
        self._refresh()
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
        ttk.Label(self.setup, text="Skąd pobrać fotografie i gdzie zapisać wybór?", font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(0,12))
        paths = ttk.Frame(self.setup); paths.pack(fill="x"); paths.columnconfigure(1, weight=1)
        for row, (label, variable, action) in enumerate((("Fotografie do wyboru", self.source_var, self.choose_source),
                                                       ("Folder gotowego zbioru", self.output_var, self.choose_output))):
            ttk.Label(paths, text=label).grid(row=row,column=0,sticky="w",padx=(0,12),pady=6)
            entry=ttk.Entry(paths,textvariable=variable);entry.grid(row=row,column=1,sticky="ew",pady=6);self.controls.append(entry)
            self.button(paths,"Wybierz folder…",action).grid(row=row,column=2,padx=(8,0))
        mode=ttk.LabelFrame(self.setup,text="Sposób wyboru",padding=10);mode.pack(fill="x",pady=12)
        for value,label in (("multilabel","Wybór zdjęć i wiele cech"),("buckets","Dotychczasowe koszyki")):
            button=ttk.Radiobutton(mode,text=label,value=value,variable=self.mode_var,command=self._change_mode)
            button.pack(side="left",padx=(0,25));self.controls.append(button)
        prior=ttk.LabelFrame(self.setup,text="Wcześniejsze zbiory — pomiń użyte już fotografie",padding=10)
        prior.pack(fill="both",expand=True,pady=(0,10))
        toolbar=ttk.Frame(prior);toolbar.pack(fill="x")
        self.button(toolbar,"Dodaj wykaz SHA…",self.choose_exclusions).pack(side="left")
        self.button(toolbar,"Dodaj folder fotografii…",self.choose_exclusion_folder).pack(side="left",padx=8)
        self.button(toolbar,"Usuń z listy",self.remove_exclusion).pack(side="left")
        self.previous_sets=ttk.Treeview(prior,columns=("name","count"),show="headings",height=4,selectmode="browse")
        self.previous_sets.heading("name",text="Wcześniejszy zbiór");self.previous_sets.column("name",width=650,minwidth=250)
        self.previous_sets.heading("count",text="Unikalne fotografie");self.previous_sets.column("count",width=150,stretch=False)
        self.previous_sets.pack(fill="both",expand=True,pady=8)
        self.exclusion_info=tk.StringVar();ttk.Label(prior,textvariable=self.exclusion_info).pack(anchor="w")
        self.frozen_inputs=list(self.controls)
        footer=ttk.Frame(self.setup);footer.pack(fill="x",pady=(8,0))
        self.scan_button=self.button(footer,"Przygotuj fotografie",self.prepare,style="Copy.TButton");self.scan_button.pack(side="right")
        self.button(footer,"Wznów zapisany wybór",self.resume).pack(side="left")
        self.button(footer,"Ustawienia zaawansowane…",self.show_advanced).pack(side="left",padx=8)
        self.cancel_button=ttk.Button(footer,text="Przerwij",command=self.cancelled.set,state="disabled");self.cancel_button.pack(side="left")
        self._build_advanced()

    def _build_sorting(self):
        ttk.Label(self.sorting,textvariable=self.stats_var,font=("Segoe UI",11,"bold"),wraplength=1100).pack(anchor="w")
        navigation=ttk.Frame(self.sorting);navigation.pack(fill="x",pady=8)
        self.previous_button=ttk.Button(navigation,text="← Poprzednie",command=lambda:self.navigate(-1));self.previous_button.pack(side="left")
        ttk.Label(navigation,textvariable=self.position_var,width=12,anchor="center").pack(side="left")
        self.next_button=ttk.Button(navigation,text="Następne →",command=lambda:self.navigate(1));self.next_button.pack(side="left")
        self.position_scale=ttk.Scale(navigation,from_=0,to=1,command=self._scrub);self.position_scale.pack(side="left",fill="x",expand=True,padx=12)
        ttk.Label(navigation,text="Strzałki i rolka: nawigacja").pack(side="right")
        ttk.Label(self.sorting,textvariable=self.image_var).pack(anchor="w",pady=(0,6))
        body=ttk.Frame(self.sorting);body.pack(fill="both",expand=True)
        self.canvas=tk.Canvas(body,background="#20252b",highlightthickness=0,height=300);self.canvas.pack(side="left",fill="both",expand=True)
        self.canvas.bind("<Configure>",self._resize_preview)
        for event in ("<MouseWheel>","<Button-4>","<Button-5>"):self.canvas.bind(event,self.handle_wheel)
        self.canvas.bind("<Button-1>",lambda _e:self.canvas.focus_set())
        side=ttk.Frame(body,padding=(14,0,0,0),width=330);side.pack(side="right",fill="y")
        self.selection_button=ttk.Checkbutton(side,text="Włącz do zbioru (Spacja)",variable=self.selected_var,command=self.toggle_selection)
        self.selection_button.pack(anchor="w",pady=(0,12))
        self.tags_hint=ttk.Label(side,text="Cechy fotografii — można wybrać kilka",font=("Segoe UI",10,"bold"));self.tags_hint.pack(anchor="w")
        self.button(side,"Edytuj nazwy…",self.show_advanced).pack(side="bottom",anchor="w",pady=4)
        self.tag_counts_hint=ttk.Label(side,text="Liczebności dotyczą wybranych zdjęć.",foreground="#526274");self.tag_counts_hint.pack(side="bottom",anchor="w",pady=4)
        feature_area=ttk.Frame(side);feature_area.pack(fill="both",expand=True,pady=4)
        self.feature_canvas=tk.Canvas(feature_area,width=305,height=180,highlightthickness=0)
        feature_scroll=ttk.Scrollbar(feature_area,orient="vertical",command=self.feature_canvas.yview)
        feature_scroll.pack(side="right",fill="y");self.feature_canvas.pack(side="left",fill="both",expand=True)
        self.feature_canvas.configure(yscrollcommand=feature_scroll.set)
        self.bucket_bar=ttk.Frame(self.feature_canvas)
        feature_window=self.feature_canvas.create_window(0,0,anchor="nw",window=self.bucket_bar)
        self.bucket_bar.bind("<Configure>",lambda _e:self.feature_canvas.configure(scrollregion=self.feature_canvas.bbox("all")))
        self.feature_canvas.bind("<Configure>",lambda e:self.feature_canvas.itemconfigure(feature_window,width=e.width))
        actions=ttk.Frame(self.sorting);actions.pack(side="bottom",fill="x",pady=(10,0))
        self.clear_button=self.button(actions,"Usuń etykietę (R)",self.clear_label);self.clear_button.pack(side="left")
        self.undo_button=self.button(actions,"Cofnij (Ctrl+Z)",self.undo);self.undo_button.pack(side="left",padx=(0,8))
        self.excluded_button=self.button(actions,"Dlaczego wykluczono?",self.show_excluded);self.excluded_button.pack(side="left")
        self.next_stage_button=self.button(actions,"Dalej: zapisz zbiór →",lambda:self.notebook.select(self.export_tab),style="Copy.TButton");self.next_stage_button.pack(side="right")
        ttk.Label(self.sorting,textvariable=self.draft_status_var).pack(side="bottom",anchor="w",pady=(5,0))
        # Reserve the footer first; the photo and feature scroller take what remains.
        body.pack_forget();body.pack(fill="both",expand=True)

    def _log_error(self, message):
        logger = self.session.log if self.session else self.log
        logger.exception(message)

    def _wrap_status(self,width):
        for label in (self.warning_label,self.status_label):label.configure(wraplength=max(100,width-30))
        for label in (self.export_summary_label,self.export_reason_label):label.configure(wraplength=max(100,width-85))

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
            if not self.busy and time.monotonic() >= self._exclusion_poll_at:
                self._exclusion_poll_at = time.monotonic() + 1
                checked = self.session.check_exclusions()
                if checked["ok"] != self._exclusion_last_ok:
                    self._exclusion_last_ok = checked["ok"]
                    if not checked["ok"]:
                        self.status_var.set(checked["message"])
                    self._update_controls()
        if self.closing and not self.busy:
            self.close()
            if self._closed:
                return
        self._poll_id = self.root.after(25, self._poll)

    def _update_controls(self):
        for control in self.controls:control.configure(state="disabled" if self.busy else "normal")
        if self.session:
            for control in self.frozen_inputs:control.configure(state="disabled")
        self.scan_button.configure(text="Przejdź do wyboru →" if self.session else "Przygotuj fotografie")
        self.supplement_button.configure(state="normal" if self.session and not self.busy else "disabled")
        self.recheck_button.configure(state="normal" if self.session and self.session.exclusion_sources and not self.busy else "disabled")
        active=self.session and self.session.current and not self.busy
        ready=bool(active and self.session.current_index in self.session.positions and self.session.check_exclusions()['ok'] and self.preview_image is not None and self.displayed_index==self.session.current_index)
        self.selection_button.configure(state="normal" if ready and self.is_multilabel() else "disabled")
        self.clear_button.configure(state="normal" if active and self.session.current['bucket_name'] else "disabled")
        self.undo_button.configure(state="normal" if self.session and self.session.draft['history'] and not self.busy else "disabled")
        self.previous_button.configure(state="normal" if active and self.session.position>0 else "disabled")
        self.next_button.configure(state="normal" if active and self.session.position<len(self.session.pool)-1 else "disabled")
        self.position_scale.configure(state="normal" if active and len(self.session.pool)>1 else "disabled")
        self.next_stage_button.configure(state="normal" if self.session and not self.busy else "disabled")
        self.target_entry.configure(state="normal" if self.is_multilabel() and not self.busy else "disabled")
        reason=self._copy_block_reason()
        self.export_reason_var.set(reason or "Można zapisać zbiór. Przed kopiowaniem program ponownie sprawdzi źródła i zabezpieczenia.")
        self.copy_button.configure(state="disabled" if reason else "normal")
        self.excluded_button.configure(state="normal" if self.session and not self.busy else "disabled")
        self.save_button.configure(state="normal" if self.session and not self.busy else "disabled")
        for button in self.bucket_buttons:button.configure(state="normal" if ready else "disabled")

    def _require_setup(self):
        if self.session:
            self.status_var.set("Najpierw zakończ aktywną sesję, aby zmienić modele lub katalogi.")
            return False
        return not self.busy

    def supplement_models(self):
        if not self.session or self.busy:
            return
        paths = filedialog.askopenfilenames(parent=self.root, title="Brakujące modele (Anuluj: tylko kontrakt)",
                                           filetypes=[("Modele ALPR", "*.alprmodel")])
        contract = filedialog.askopenfilename(parent=self.root, title="Kontrakt eksperymentu (Anuluj: zachowaj obecny)",
                                             filetypes=[("Kontrakt JSON", "*.json")])
        if not paths and not contract:
            return
        session = self.session
        def done(result):
            self._use_session(session)
            self._refresh()
            self.status_var.set(f"Sprawdzono {result['checked']} kandydatur; zachowano {len(session.draft['labels'])} etykiet. "
                + result["independence"]["message"] + " Kopia stanu: " + result["backup_path"])
            if result["excluded_labels"]:
                session.inspect_excluded(result["excluded_labels"][0])
                self._show_current()
                self.show_excluded()
        self._run(lambda: session.supplement_models(paths, contract or None,
            progress=lambda n,total:self.messages.put(("copy_progress",n,total,"Ponowna kontrola kandydatów")),
            cancelled=self.cancelled.is_set), done, scan=True)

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

    def choose_exclusions(self):
        if not self._require_setup():
            return
        paths = filedialog.askopenfilenames(parent=self.root, title="Dodaj wykazy SHA fotografii",
            filetypes=[("Wykazy zdjęć", "*.json *.csv *.txt"), ("JSON", "*.json"), ("CSV", "*.csv"), ("TXT", "*.txt")])
        if paths:
            def loaded(sources):
                existing = {s["path"]: i for i, s in enumerate(self.exclusion_sources)}
                for source in sources:
                    if source["path"] in existing:
                        self.exclusion_sources[existing[source["path"]]] = source
                    else:
                        self.exclusion_sources.append(source)
                        existing[source["path"]] = len(self.exclusion_sources) - 1
                self.status_var.set(f"Wczytano wykazy: {len(exclusions.index(self.exclusion_sources))} unikalnych SHA fotografii. Liczba trafień będzie znana po skanie.")
            self._run(lambda: [exclusions.read_list(path) for path in paths], loaded)

    def remove_exclusion(self):
        if not self._require_setup():return
        selected=self.previous_sets.selection()
        if selected:
            self.exclusion_sources.pop(int(selected[0]));self._refresh()

    def show_excluded(self):
        if not self.session or self.busy:
            return
        session = self.session
        window = tk.Toplevel(self.root)
        window.title("Wykluczone fotografie — powody")
        window.geometry("1000x430")
        tree = ttk.Treeview(window, columns=("file", "reason", "label"), show="headings", selectmode="browse")
        for name, title, width in (("file", "Fotografia", 240), ("reason", "Powód wykluczenia", 600), ("label", "Zachowana etykieta", 130)):
            tree.heading(name, text=title)
            tree.column(name, width=width, minwidth=80)
        bar = ttk.Scrollbar(window, command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True, padx=8, pady=8)
        def refresh():
            tree.delete(*tree.get_children())
            for i in range(len(session.state["records"])):
                reasons = session.exclusion_reasons(i)
                if reasons:
                    row = session.record(i)
                    tree.insert("", "end", iid=str(i), values=(row["source_relative_path"], " | ".join(reasons), row["bucket_name"]))
        def clear():
            if self.session is session and tree.selection():
                index = int(tree.selection()[0])
                if not session.record(index)["bucket_name"]:
                    return
                session.clear_label(index=index)
                refresh()
                self._refresh_labels()
        ttk.Button(window, text="Usuń etykietę zaznaczonego obrazu", command=clear).pack(side="left", padx=8, pady=6)
        ttk.Button(window, text="Zamknij", command=window.destroy).pack(side="right", padx=8, pady=6)
        def select(_event=None):
            if self.session is session and not self.busy and tree.selection():
                index = int(tree.selection()[0])
                if index in session._base_pool:
                    session.inspect_excluded(index)
                    self._show_current()
        tree.bind("<<TreeviewSelect>>", select)
        refresh()

    def choose_experiment_contract(self):
        if not self._require_setup():
            return
        from .experiment import read_contract
        path = filedialog.askopenfilename(parent=self.root, title="Pełny kontrakt niezależności eksperymentu",
                                          filetypes=[("Kontrakt JSON", "*.json")])
        if path:
            try:
                self.experiment_contract = read_contract(path)
                self.local_training_scope = None
                self.status_var.set("Kontrakt: " + self.experiment_contract["experiment_id"])
                self._refresh()
            except (ValueError, OSError) as exc:
                self.status_var.set(str(exc))

    def choose_f5a_scope(self):
        if not self._require_setup():
            return
        from .local_training import PROFILE, load_f5a_scope
        day = next((p["path"] for p in self.packages if p["sha256"] == PROFILE["refs"]["day"][1]), None)
        if day is None:
            day = filedialog.askopenfilename(parent=self.root, title="F5A — paczka DAY z biblioteki Desktop",
                                            filetypes=[("Modele ALPR", "*.alprmodel")])
        if day:
            def loaded(result):
                self.packages, self.local_training_scope = result
                self.experiment_contract = None
                self.status_var.set("Zakres lokalny F5A (B) zweryfikowany. Kandydaci: NOT_CHECKED.")
            self._run(lambda: load_f5a_scope(day), loaded)

    def remove_package(self):
        if self._require_setup() and self.package_table.selection():
            iid = self.package_table.selection()[0]
            if iid.startswith("exclusion:"):
                return
            index = int(iid.split(":")[0])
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
        if self.session and self.session.exclusion_sources and not self.busy:
            def checked(_result):
                self.exclusion_sources = list(self.session.exclusion_sources)
                self.position_scale.configure(to=max(1, len(self.session.pool) - 1))
                self.status_var.set(self.session.copy_exclusion_issue() or "Wykazy sprawdzone ponownie. Klasyfikacja i historia zachowane.")
            self._run(self.session.recheck_exclusions, checked)
            return
        if not self._require_setup():
            return
        if not self.source_var.get().strip() or not self.output_var.get().strip():
            self.status_var.set("Wskaż folder fotografii oraz osobny folder gotowego zbioru.")
            return
        try:
            target = self._target_value() if self.is_multilabel() else None
        except ValueError as exc:
            self.status_var.set(str(exc)); return
        source, output = self.source_var.get(), self.output_var.get()
        splits = [s for s, v in self.split_vars.items() if v.get()]
        mode = self.mode_var.get()
        tags = list(self.buckets) if mode == "multilabel" else None
        self.status_var.set("Skanuję obrazy i sprawdzam SHA źródeł…")
        self._run(lambda: SortingSession.scan(source, output, self.packages, splits, self.buckets,
                  experiment_contract=self.experiment_contract,
                   local_training_scope=self.local_training_scope,
                  exclusion_sources=self.exclusion_sources, selection_mode=mode,
                  tags=tags, selection_target=target,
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
        self.exclusion_sources = list(session.exclusion_sources)
        self._exclusion_last_ok = None
        self.experiment_contract = session.state.get("experiment_contract")
        self.local_training_scope = session.state.get("local_training_scope")
        self.buckets = list(session.classification_names)
        self.mode_var.set("multilabel" if session.multilabel else "buckets")
        self._updating_target = True
        self.target_var.set(str(session.draft.get("selection_target") or ""))
        self.target_error = ""
        self._updating_target = False
        self.source_var.set(session.state["source_dir"])
        self.output_var.set(session.state["output_dir"])
        for name, variable in self.split_vars.items():
            variable.set(name in session.state["split_filter"])
        epoch = self.preview_epoch
        self.preview_cache = PreviewCache(session.preview_source, lambda index: self.messages.put(("preview", epoch, index)),
                                          log_error=lambda message: session.log.exception(message) if session.log.handlers else None)
        self.position_scale.configure(to=max(1, len(session.pool) - 1))
        self.status_var.set("Spacja: wybór zdjęcia. 1–9 / 0: cechy. Strzałki i rolka: nawigacja. Ctrl+Z: cofnij." if session.multilabel else "1–9 / 0: koszyk. R: usuń etykietę. Ctrl+Z: cofnij.")
        self.advanced.withdraw()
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
        self.status_var.set("Wybór zapisany. Możesz wskazać nowy folder lub wznowić poprzedni wybór.")
        self.notebook.select(self.setup)

    def _selected_bucket(self):
        selected = self.bucket_list.curselection()
        return self.buckets[selected[0]] if selected else None

    def _bucket_change(self, operation, local):
        if self.session:
            self._run(operation, lambda _result: self._sync_buckets())
        else:
            try:
                local()
                self._catalogs[self.mode_var.get()] = list(self.buckets)
                self._refresh_buckets()
            except ValueError as exc:
                self.status_var.set(str(exc))

    def _sync_buckets(self):
        self.buckets = list(self.session.classification_names)

    def add_bucket(self):
        name = simpledialog.askstring("Nowa cecha" if self.is_multilabel() else "Nowy koszyk", "Nazwa:", parent=self.root)
        if name is None:
            return
        name = name.strip()
        def local():
            (validate_tag_name if self.is_multilabel() else validate_bucket_name)(name)
            if self.is_multilabel() and len(self.buckets) >= 10:
                raise ValueError("Można zdefiniować najwyżej 10 cech.")
            if name.casefold() in {n.casefold() for n in self.buckets}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self.buckets.append(name)
            self._catalogs[self.mode_var.get()] = list(self.buckets)
        self._bucket_change(lambda: self.session.add_bucket(name), local)

    def rename_bucket(self):
        old = self._selected_bucket()
        if old is None:
            self.status_var.set("Zaznacz nazwę na liście.")
            return
        new = simpledialog.askstring("Zmień nazwę", "Nowa nazwa:", initialvalue=old, parent=self.root)
        if new is None:
            return
        new = new.strip()
        def local():
            (validate_tag_name if self.is_multilabel() else validate_bucket_name)(new)
            if new.casefold() in {n.casefold() for n in self.buckets if n != old}:
                raise ValueError("Koszyk o tej nazwie już istnieje")
            self.buckets[self.buckets.index(old)] = new
            self._catalogs[self.mode_var.get()] = list(self.buckets)
        self._bucket_change(lambda: self.session.rename_bucket(old, new), local)

    def delete_bucket(self):
        name = self._selected_bucket()
        if name is not None:
            self._bucket_change(lambda: self.session.delete_bucket(name), lambda: self.buckets.remove(name))

    def assign(self,name):
        if self.session and not self.busy:
            if self.displayed_index!=self.session.current_index or self.preview_image is None:
                self.status_var.set("Poczekaj na podgląd fotografii, aby zmienić jej opis.");self._refresh_labels();return
            try:
                if self.session.multilabel:self.session.toggle_tag(name)
                else:self.session.assign(name)
                self.status_var.set("Opis zapisuje się automatycznie. Fotografia pozostaje w tej samej pozycji.")
            except ValueError as exc:self.status_var.set(str(exc))
            self._refresh_labels()

    def clear_label(self):
        if self.session and not self.busy:
            self.session.clear_label()
            self.status_var.set("Usunięto etykietę. Nieoznaczony obraz zostanie pominięty przy kopiowaniu.")
            self._refresh_labels()

    def undo(self):
        if self.session and not self.busy:
            self.session.undo()
            self.status_var.set("Cofnięto ostatnią zmianę wyboru lub opisu.")
            self._refresh_labels()
            self._show_current()

    def copy_labeled(self):
        if self.session and not self.busy:
            reason = self._copy_block_reason()
            if reason:
                self.status_var.set(reason); return
            def copied(result):
                self.status_var.set(f"Gotowe: skopiowano {result['copied']}, wcześniej zgodne {result['unchanged']}, "
                                    f"niewybrane pominięto {result['skipped']}.")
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
        if event.widget.winfo_toplevel() != self.root:
            return
        if event.widget.winfo_class() in {"Entry", "TEntry", "Text", "TCombobox", "TSpinbox"}:
            return
        key = event.keysym.lower()
        if key.startswith("kp_"):
            key = key[3:]
        if event.state & 4 and key == "z":
            self.undo()
            return "break"
        if not event.state & (4 | 8):
            if key == "space" and self.is_multilabel():
                self.toggle_selection()
                return "break"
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
        self.bucket_list.delete(0,"end")
        for child in self.bucket_bar.winfo_children():child.destroy()
        self.bucket_buttons=[];self.bucket_vars=[]
        for index,name in enumerate(self.buckets):
            if self.is_multilabel():
                var=tk.BooleanVar();self.bucket_vars.append(var)
                button=ttk.Checkbutton(self.bucket_bar,variable=var,command=lambda n=name:self.assign(n))
            else:button=ttk.Button(self.bucket_bar,command=lambda n=name:self.assign(n))
            button.pack(fill="x",anchor="w",pady=2);self._install_keys(button);self.bucket_buttons.append(button)
        self.catalog_frame.configure(text="Nazwy cech — klawisze 1–9 i 0" if self.is_multilabel() else "Koszyki — klawisze 1–9 i 0")
        self.tags_hint.configure(text="Cechy sceny — można wybrać kilka" if self.is_multilabel() else "Wybierz jeden koszyk")
        self.tag_counts_hint.configure(text="Liczebności dotyczą wybranych zdjęć." if self.is_multilabel() else "Klawisz wybiera koszyk fotografii.")
        if self.is_multilabel():self.clear_button.pack_forget()
        elif not self.clear_button.winfo_manager():self.clear_button.pack(side="left",before=self.undo_button,padx=(0,8))
        self._refresh_labels()

    def _refresh_labels(self):
        counts=self.session.counts() if self.session else {}
        current=self.session.current if self.session else None
        tag_counts=counts.get('tags' if self.is_multilabel() else 'buckets',{})
        for index,(name,button) in enumerate(zip(self.buckets,self.bucket_buttons)):
            prefix=f"{'1234567890'[index]}. " if index<10 else ""
            label=f"{prefix}{name} ({tag_counts.get(name,0)})";button.configure(text=label)
            if self.is_multilabel():self.bucket_vars[index].set(name in (current or {}).get('tags',[]))
            if self.bucket_list.size()>index:self.bucket_list.delete(index)
            self.bucket_list.insert(index,label)
        self.selected_var.set(bool((current or {}).get('selected')))
        self.tag_summary.delete(*self.tag_summary.get_children())
        for name in self.buckets:self.tag_summary.insert('', 'end',values=(name,tag_counts.get(name,0)))
        if counts:
            selected=counts.get('selected_unique',counts['labeled']);goal=counts.get('selection_target')
            suffix=f" / {goal}" if self.is_multilabel() and goal is not None else '/60' if not self.is_multilabel() and self.session.exclusion_sources and any(n.casefold()=='f6_nowe' for n in self.buckets) else ''
            self.stats_var.set(f"Wybrane unikalne zdjęcia: {selected}{suffix}   |   Dostępne: {counts['eligible']}   |   Wykluczone: {counts['total']-counts['eligible']}")
            self.copy_button.configure(text=f"Zapisz gotowy zbiór ({selected})")
            location=str(self.session.output / 'fotografie') if self.is_multilabel() else str(self.session.output)
            self.export_summary_var.set(f"Wybrano {selected} unikalnych fotografii. "+("Każda będzie zapisana raz, niezależnie od liczby cech.\n" if self.is_multilabel() else "Fotografie trafią do swoich koszyków.\n")+f"Folder: {location}\nOpis wyboru: sorting_manifest.json i sorting_manifest.csv")
            self.copy_summary_var.set(f"Zmiany do zapisania: {counts['copy_changes']}. Zapisane fotografie: {counts['copied']}.")
            if counts['stale_copies']:self.copy_summary_var.set(self.copy_summary_var.get()+" Opis lub wybór wcześniejszych kopii wymaga aktualizacji.")
            if self.session.pending_copy or self.session.draft.get('copy_status')=='interrupted':self.copy_summary_var.set("Zapis przerwany — naciśnij ponownie Zapisz gotowy zbiór.")
        else:
            self.stats_var.set("Przygotuj fotografie w etapie 1.");self.copy_summary_var.set("Wybór i opis są zapisywane automatycznie.")
            self.export_summary_var.set("Nie ma jeszcze aktywnego wyboru.");self.copy_button.configure(text="Zapisz gotowy zbiór")
        self._draw_badge();self._update_controls()

    def _refresh(self):
        if self.session:
            # The draft may already be durable even if a derived manifest failed.
            self.packages = self.session.state["packages"]
            self.experiment_contract = self.session.state.get("experiment_contract")
            self.exclusion_sources = list(self.session.exclusion_sources)
        if self.root.winfo_width() > 1:
            self._wrap_status(self.root.winfo_width())
        self.package_table.delete(*self.package_table.get_children())
        for pi, package in enumerate(self.packages):
            for mi, model in enumerate(package["models"]):
                scene_count = model["source_scene_hash_count"]
                inventory_label = {"complete": "Kompletne", "partial": "Niepełne", "unavailable": "Brak inventory"}[model["status"]]
                if self.local_training_scope is not None:
                    if model["role"] == "vehicle" and model["model_id"] == self.local_training_scope["external_mp"]["model_id"]:
                        scene_count, inventory_label = "—", "Zewnętrzny (B)"
                    elif model["model_id"] not in {m["model_id"] for m in self.local_training_scope["local_models"]}:
                        scene_count, inventory_label = "—", "Poza konfiguracją"
                    elif model["status"] == "unavailable":
                        scene_count, inventory_label = "—", "Dowód lokalny; brak sidecara"
                self.package_table.insert("", "end", iid=f"{pi}:{mi}", values=(package["name"], package["package_id"],
                    model["model_id"], model["role"], model["dataset_id"], scene_count, inventory_label))
        for i, source in enumerate(self.exclusion_sources):
            self.package_table.insert("", "end", iid=f"exclusion:{i}", values=("[Wykaz] " + Path(source["path"]).name,
                source["format"], "—", "zdjęcia", source["path"], source["image_count"], "Zewnętrzne wykluczenia"))
        self.previous_sets.delete(*self.previous_sets.get_children())
        for i, source in enumerate(self.exclusion_sources):
            self.previous_sets.insert("", "end", iid=str(i), values=(Path(source["path"]).name, source["image_count"]))
        self.exclusion_info.set(f"Wcześniejsze zbiory: {len(self.exclusion_sources)} · unikalne fotografie: {len(exclusions.index(self.exclusion_sources))}"
                                if self.exclusion_sources else "Nie dodano wcześniejszych zbiorów.")
        from .experiment import independence_status
        status = independence_status(self.packages, [s for s, v in self.split_vars.items() if v.get()],
                                     self.experiment_contract)
        if self.local_training_scope is not None:
            from .local_training import scope_status
            status = scope_status(self.packages, [s for s, v in self.split_vars.items() if v.get()], self.local_training_scope)
            exact = self.session.state.get("local_training_status", {}).get("exact_overlap", "NOT_CHECKED") if self.session else "NOT_CHECKED"
            classification = ("Koszyk operatora; podobieństwo wizualne: nieustalone." if self.exclusion_sources
                              else "Etykieta: pora i liczba tablic; podobieństwo wizualne: nieustalone.")
            self.technical_status_var.set(status["message"] + f" Exact: {exact}. " + classification
                                 + ("" if status["ok"] else " Kopiowanie zablokowane."))
        else:
            self.technical_status_var.set(status["message"] + ("" if status["ok"] else " Szkic dostępny; kopiowanie zablokowane."))
        self.warning_var.set("Kontrola danych treningowych: gotowa w zadanym zakresie. Szczegóły w ustawieniach." if status["ok"] else "Do zapisu potrzebny jest profil lokalny MT/MZ (B) lub modele z kontraktem. Otwórz Ustawienia zaawansowane.")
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
        if row and index not in self.session.positions:
            self.position_var.set("Wykluczony")
        if row:
            self.image_var.set(f"{row['source_relative_path']}   •   {row['width']} × {row['height']} px")
            cached = self.preview_cache.get(index)
            self.preview_image, self.preview_error = cached if cached is not None else (None, "Wczytuję podgląd…")
            position = self.session.position
            neighbors = [self.session.pool[p] for p in (position, position + 1, position - 1, position + 2, position - 2)
                         if 0 <= p < len(self.session.pool)]
            if index not in neighbors:
                neighbors.insert(0, index)
            self.preview_cache.request(neighbors)
        else:
            self.image_var.set("Brak obrazów dopuszczonych po skanie." if self.session else "Brak aktywnego szkicu")
            self.preview_image, self.preview_error = None, "Brak obrazu"
        self.displayed_index = index if self.preview_image is not None else None
        self.preview_key = (self.preview_epoch, index)
        self._render_preview()
        self._refresh_labels()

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
        self.canvas.delete('badge')
        if not self.session or not self.session.current:return
        row=self.session.current
        if self.session.multilabel:
            text="Wybrane do zbioru" if row['selected'] else "Poza wyborem"
            color="#187556" if row['selected'] else '#46515e'
        else:
            text=row['bucket_name'] or 'Bez etykiety';color='#126b98' if row['bucket_name'] else '#46515e'
        item=self.canvas.create_text(23,22,text=text,anchor='nw',fill='white',font=('Segoe UI',11,'bold'),tags='badge')
        box=self.canvas.bbox(item);rect=self.canvas.create_rectangle(box[0]-9,box[1]-6,box[2]+9,box[3]+6,fill=color,outline='',tags='badge');self.canvas.tag_lower(rect,item)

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

    def _build_advanced(self):
        self.advanced=tk.Toplevel(self.root);self.advanced.withdraw();self.advanced.title("Ustawienia zaawansowane — Sortownia")
        self.advanced.geometry("1080x650");self.advanced.protocol("WM_DELETE_WINDOW",self.advanced.withdraw)
        frame=ttk.Frame(self.advanced,padding=12);frame.pack(fill="both",expand=True)
        toolbar=ttk.Frame(frame);toolbar.pack(fill="x")
        start=len(self.controls)
        for label,command in (("Dodaj modele…",self.choose_packages),("Usuń pakiet",self.remove_package),
                              ("Kontrakt eksperymentu…",self.choose_experiment_contract),("Profil lokalny MT/MZ (B)…",self.choose_f5a_scope)):
            self.button(toolbar,label,command).pack(side="left",padx=(0,8))
        filters=ttk.Frame(frame);filters.pack(fill="x",pady=8)
        ttk.Label(filters,text="Kontrola danych treningowych:").pack(side="left")
        for name,var in self.split_vars.items():
            control=ttk.Checkbutton(filters,text=name,variable=var,command=self._refresh);control.pack(side="left",padx=10);self.controls.append(control)
        self.frozen_inputs.extend(self.controls[start:])
        columns=("name","package","model","role","dataset","sha","status")
        self.package_table=ttk.Treeview(frame,columns=columns,show="headings",height=5,selectmode="browse")
        for key,label,width in zip(columns,("Pakiet / wykaz","Package ID","Model ID","Rola","Dataset / ścieżka","SHA scen","Inventory"),(180,140,140,80,230,80,170)):
            self.package_table.heading(key,text=label);self.package_table.column(key,width=width,minwidth=65,stretch=False)
        self.package_table.pack(fill="x")
        bar=ttk.Scrollbar(frame,orient="horizontal",command=self.package_table.xview);bar.pack(fill="x");self.package_table.configure(xscrollcommand=bar.set)
        tools=ttk.Frame(frame);tools.pack(fill="x",pady=8)
        self.supplement_button=self.button(tools,"Uzupełnij modele i kontrakt…",self.supplement_models);self.supplement_button.pack(side="left")
        self.recheck_button=self.button(tools,"Sprawdź wcześniejsze zbiory ponownie",self.scan);self.recheck_button.pack(side="left",padx=8)
        ttk.Label(frame,textvariable=self.technical_status_var,wraplength=1010).pack(anchor="w",pady=6)
        self.catalog_frame=ttk.LabelFrame(frame,text="Nazwy cech — klawisze 1–9 i 0",padding=8);self.catalog_frame.pack(fill="both",expand=True,pady=8)
        self.bucket_list=tk.Listbox(self.catalog_frame,height=5,exportselection=False,font=("Segoe UI",11));self.bucket_list.pack(side="left",fill="both",expand=True)
        commands=ttk.Frame(self.catalog_frame);commands.pack(side="right",padx=10)
        for label,command in (("Dodaj",self.add_bucket),("Zmień nazwę",self.rename_bucket),("Usuń nieużywaną",self.delete_bucket)):
            self.button(commands,label,command).pack(fill="x",pady=3)
        footer=ttk.Frame(frame);footer.pack(fill="x")
        self.save_button=self.button(footer,"Zapisz szkic teraz",self.save_draft);self.save_button.pack(side="left")
        self.button(footer,"Zakończ sesję / nowe ustawienia",self.reset_session).pack(side="left",padx=8)
        ttk.Button(footer,text="Zamknij ustawienia",command=self.advanced.withdraw).pack(side="right")

    def _build_export(self):
        ttk.Label(self.export_tab,text="Gotowy wybór fotografii",font=("Segoe UI",16,"bold")).pack(anchor="w")
        self.export_summary_label=ttk.Label(self.export_tab,textvariable=self.export_summary_var,font=("Segoe UI",11),wraplength=1080)
        self.export_summary_label.pack(anchor="w",pady=12)
        goal=ttk.Frame(self.export_tab);goal.pack(fill="x",pady=4)
        ttk.Label(goal,text="Cel liczbowy (opcjonalny):").pack(side="left")
        self.target_entry=ttk.Entry(goal,textvariable=self.target_var,width=9);self.target_entry.pack(side="left",padx=10);self.controls.append(self.target_entry)
        ttk.Label(goal,text="zdjęć. Puste pole oznacza brak wymaganej liczby.").pack(side="left")
        self.tag_summary=ttk.Treeview(self.export_tab,columns=("tag","count"),show="headings",height=10)
        self.tag_summary.heading("tag",text="Cecha wybranych fotografii");self.tag_summary.column("tag",width=600)
        self.tag_summary.heading("count",text="Liczba zdjęć");self.tag_summary.column("count",width=140,stretch=False)
        self.tag_summary.pack(fill="both",expand=True,pady=12)
        self.export_reason_label=ttk.Label(self.export_tab,textvariable=self.export_reason_var,wraplength=1050,foreground="#854300")
        self.export_reason_label.pack(anchor="w",pady=6)
        ttk.Label(self.export_tab,textvariable=self.copy_summary_var).pack(anchor="w",pady=6)
        footer=ttk.Frame(self.export_tab);footer.pack(fill="x",pady=6)
        self.button(footer,"← Wróć do wyboru",lambda:self.notebook.select(self.sorting)).pack(side="left")
        self.button(footer,"Ustawienia zaawansowane…",self.show_advanced).pack(side="left",padx=8)
        self.copy_button=self.button(footer,"Zapisz gotowy zbiór",self.copy_labeled,style="Copy.TButton");self.copy_button.pack(side="right")

    def is_multilabel(self):
        return self.session.multilabel if self.session else self.mode_var.get()=="multilabel"

    def prepare(self):
        if self.session:
            self.notebook.select(self.sorting)
        else:
            self.scan()

    def show_advanced(self):
        self.advanced.deiconify();self.advanced.lift()

    def _change_mode(self):
        if self.session:return
        self.buckets=list(self._catalogs[self.mode_var.get()])
        self._refresh()

    def _target_edited(self,*_args):
        if self._updating_target:return
        self.target_error=""
        try:
            value=self._target_value()
            if self.session and self.session.multilabel and not self.busy:self.session.set_selection_target(value)
        except ValueError as exc:self.target_error=str(exc)
        self._refresh_labels()

    def _target_value(self):
        text=self.target_var.get().strip()
        if not text:return None
        if not text.isdecimal() or int(text)<1:raise ValueError("Wpisz dodatnią liczbę zdjęć lub zostaw cel pusty.")
        return int(text)

    def choose_exclusion_folder(self):
        if not self._require_setup():return
        path=filedialog.askdirectory(parent=self.root,title="Folder oryginalnych fotografii wcześniejszego zbioru")
        if path:
            def loaded(source):
                self.exclusion_sources=[s for s in self.exclusion_sources if s["path"]!=source["path"]]+[source]
                self.status_var.set(f"Dodano wcześniejszy zbiór: {source['image_count']} unikalnych fotografii.")
            self._run(lambda:exclusions.read_folder(path),loaded)

    def _copy_block_reason(self):
        if not self.session:return "Najpierw przygotuj fotografie w etapie 1."
        if self.busy:return "Trwa operacja. Poczekaj na jej zakończenie."
        if self.is_multilabel() and self.target_error:return self.target_error
        s=self.session
        if not s.draft['labels'] and not s.draft['exports'] and not s.pending_copy:return "Nie wybrano żadnej fotografii. W etapie 2 użyj Spacji." if s.multilabel else "Nie wybrano fotografii do koszyków. Wróć do etapu 2."
        if set(s.state['split_filter'])!=set(SPLITS):return "Zapis wymaga sprawdzenia wszystkich części danych treningowych: train, val i test. Ustaw pełny zakres w nowej sesji."
        assessment=s.state.get('local_training_status',{}) if s.state.get('local_training_scope') is not None else s.state.get('independence',{})
        if not assessment.get('ok'):
            return "Brak potwierdzenia niezależności od danych treningowych. W Ustawieniach zaawansowanych wczytaj profil lokalny MT/MZ (B) albo komplet modeli i kontrakt. Szczegóły kontroli są w tym samym oknie."
        if s.state.get('local_training_scope') is not None and assessment.get('exact_overlap')!='CHECKED':return "Nie ukończono kontroli zgodności fotografii z danymi treningowymi. Przygotuj zbiór ponownie."
        return s.copy_exclusion_issue()

    def toggle_selection(self):
        if not self.session or self.busy or not self.session.multilabel:return
        if self.preview_image is None or self.displayed_index!=self.session.current_index:
            self.status_var.set("Poczekaj na fotografię, zanim zmienisz jej wybór.");self._refresh_labels();return
        try:
            self.session.toggle_selection()
            self.status_var.set("Wybór zapisuje się automatycznie. Cechy fotografii pozostają niezależne od wyboru.")
        except ValueError as exc:self.status_var.set(str(exc))
        self._refresh_labels()


def main():
    root = tk.Tk()
    SorterApp(root)
    root.mainloop()
