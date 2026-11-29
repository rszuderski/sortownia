"""Polish Tk UI. Workers never touch Tk; results arrive through a queue."""
from __future__ import annotations

from collections import OrderedDict
import logging
import copy
import io
import queue
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from PIL import Image, ImageTk, ImageOps

from .core import validate_bucket_name
from .session import SortingSession, DEFAULT_TAGS, validate_tag_name
from .preview import PreviewCache
from .packages import MISSING_INVENTORY, SPLITS, inventory_complete, read_package
from . import exclusions
from .scan_summary import explanation
from . import project as projects, presentation_profile, ui_style


class SorterApp:
    def __init__(self, root, *, project_home=None):
        self.root = root
        self.project_store = projects.ProjectStore(project_home)
        self.project = None
        self.project_binding = None
        self._prepared_hint = False
        self.project_problem = ""
        self._project_applying = True
        self._project_job = None
        self._output_probe_job = None
        self._output_probe_token = 0
        self.contract_source = None
        self.presentation_profile = presentation_profile.descriptor()
        self.station_geometry = None
        self.station_gt_sizes = {}
        self.project_status_var = tk.StringVar(value="Otwieram ostatni projekt…")
        self.session = None
        self.packages = []
        self.exclusion_sources = []
        self.source_labels = {}
        self.comparison_ui = None
        self._source_problem = ""
        self._exclusion_poll_at = 0
        self._exclusion_last_ok = None
        self.experiment_contract = None
        self.local_training_scope = None
        self.buckets = list(DEFAULT_TAGS)
        self._catalogs = {"multilabel": list(DEFAULT_TAGS), "buckets": ["DAY", "NIGHT"]}
        self.busy = False
        self.closing = False
        self.messages = queue.Queue()
        from .live_preview import LiveClient
        self.live=LiveClient(self.messages.put)
        self.live_connected=False;self.live_key=None;self.live_metadata=None;self.full_panel=None
        self.features_visible=True;self._image_fraction=.5;self._feature_width=250
        self._panes_initialized=False;self._pane_job=None;self._pane_sizes=None
        self.preview_zoom=None
        self.cancelled = threading.Event()
        self.preview_image = None
        self.preview_display_image = None
        self.preview_views = None
        self.preview_pan = None
        self.preview_pixel_box = None
        self._preview_drag = None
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
        self.preview_mode_var = tk.StringVar(value="Plansza TV")
        self.preview_pixel_var = tk.BooleanVar(value=False)
        self.view_choice_var=tk.StringVar(value='TV')
        self.source_size_var=tk.StringVar(value='—')
        self.source_name_var=tk.StringVar()
        self.usb_status_var=tk.StringVar(value='USB niepołączone · wybór offline')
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
        self.status_display_var = tk.StringVar()
        self.alert_var=tk.StringVar()
        self.warning_display_var = tk.StringVar()
        self.stats_var = tk.StringVar()
        self.image_var = tk.StringVar(value="Brak aktywnej sesji")
        self.position_var = tk.StringVar(value="0 / 0")
        self.draft_status_var = tk.StringVar(value="Brak szkicu")
        self.copy_summary_var = tk.StringVar(value="Etykietuj obrazy, następnie wykonaj kopiowanie.")
        self.split_vars = {name: tk.BooleanVar(value=True) for name in SPLITS}
        ui_style.configure(root)
        outer = ttk.Frame(root, padding=(8,5), style="Sorter.Shell.TFrame")
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)
        heading=self.heading=ttk.Frame(outer,style="Sorter.Shell.TFrame");heading.grid(row=0,column=0,sticky="ew",pady=(0,3));heading.columnconfigure(1,weight=1)
        ttk.Label(heading,text="Sortownia",style="Sorter.Title.TLabel").grid(row=0,column=0,sticky='w',padx=(0,12))
        self.project_info_label=ui_style.CompactLabel(heading,self.project_status_var,style='Sorter.Shell.TLabel',
            details=lambda:self.project_status_var.get()+'\n'+self.draft_status_var.get())
        self.project_info_label.grid(row=0,column=1,sticky='ew',padx=(0,8))
        self.project_button=ttk.Menubutton(heading,text="Projekt",style='Sorter.Tool.TMenubutton')
        self.project_button.grid(row=0,column=2,sticky='e')
        menu=tk.Menu(self.project_button,tearoff=False)
        menu.add_command(label="Nowy projekt",command=self.new_project)
        menu.add_command(label="Otwórz projekt…",command=self.open_project)
        menu.add_command(label="Zapisz jako…",command=self.save_project_as)
        self.project_button.configure(menu=menu)
        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=1, column=0, sticky="nsew")
        self.setup = ttk.Frame(self.notebook, padding=12)
        self.sorting = ttk.Frame(self.notebook, padding=(3,3))
        self.export_tab = ttk.Frame(self.notebook, padding=18)
        self.notebook.add(self.setup, text="1. Przygotowanie zbioru")
        self.notebook.add(self.sorting, text="2. Wybór i opis fotografii")
        self.notebook.add(self.export_tab, text="3. Zapis gotowego zbioru")
        self._build_setup()
        self._build_sorting()
        self._build_export()
        status_row=self.status_row=ttk.Frame(outer,style="Sorter.Shell.TFrame")
        status_row.grid(row=2,column=0,sticky="ew",pady=(2,0));status_row.columnconfigure(0,weight=2);status_row.columnconfigure(1,weight=1)
        self.status_label=ui_style.CompactLabel(status_row,self.alert_var,details=self.status_var.get,style='Sorter.Shell.TLabel')
        self.status_label.grid(row=0,column=0,sticky='ew',padx=(0,10))
        self.warning_label=ui_style.CompactLabel(status_row,self.warning_display_var,details=self.warning_var.get,style='Sorter.Shell.TLabel',foreground='#944400')
        self.warning_label.grid(row=0,column=1,sticky='ew')
        self.status_var.trace_add("write",self._status_tone)
        self.warning_var.trace_add("write",self._warning_brief)
        self._status_tone();self._warning_brief()
        outer.bind("<Configure>", lambda event: self._wrap_status(event.width))
        self.progress = ttk.Progressbar(outer, mode="determinate")
        self.progress.grid(row=3, column=0, sticky="ew", pady=(2, 0))
        self.notebook.bind('<<NotebookTabChanged>>',self._compact_status,add='+')
        self.draft_status_var.trace_add('write',self._compact_status)
        root.bind_class("SorterKeys", "<KeyPress>", self.handle_key)
        self._refresh_buckets()
        self._install_keys(root)
        self.target_var.trace_add("write", self._target_edited)
        self._refresh()
        self._poll_id = root.after(25, self._poll)
        for var in (self.source_var,self.output_var,self.mode_var,self.target_var,*self.split_vars.values()):
            var.trace_add("write",self._project_changed)
        self.output_var.trace_add("write",self._output_changed)
        # Startup reads project/session metadata only. Keeping initialization
        # complete here also preserves programmatic _use_session callers.
        restored=None
        try:
            restored=self.project_store.restore(self.log.exception)
            setup,problem=restored.configuration()
            self.project_store.remember(restored)
            self._apply_project((restored,setup,problem))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            if restored and self.project is not restored:restored.close()
            self._project_applying=False
            self.project_status_var.set("Nie otwarto projektu — Projekt → Otwórz / Nowy")
            self.status_var.set("Błąd otwarcia projektu: "+str(exc))
        ui_style.fit_window(root,1240,830)

    def button(self, parent, text, command, **kwargs):
        button = ttk.Button(parent, text=text, command=command, **kwargs)
        self.controls.append(button)
        return button

    def _install_keys(self, widget):
        widget.bindtags(("SorterKeys", *[tag for tag in widget.bindtags() if tag != "SorterKeys"]))
        for child in widget.winfo_children():
            self._install_keys(child)

    def _build_setup(self):
        self.setup.configure(style="Sorter.Shell.TFrame")
        self.setup.columnconfigure(0,weight=2,uniform="setup")
        self.setup.columnconfigure(1,weight=3,uniform="setup")
        self.setup.rowconfigure(0,weight=1)
        self.setup_left=ttk.LabelFrame(self.setup,text="Fotografie i ustawienia",padding=14)
        self.setup_left.grid(row=0,column=0,sticky="nsew",padx=(0,12))
        paths = ttk.Frame(self.setup_left); paths.pack(fill="x"); paths.columnconfigure(0, weight=1)
        for row, (label, variable, action) in enumerate((("Fotografie do wyboru", self.source_var, self.choose_source),
                                                       ("Folder gotowego zbioru", self.output_var, self.choose_output))):
            ttk.Label(paths, text=label).grid(row=row*2,column=0,columnspan=2,sticky="w",pady=(4,6))
            entry=ttk.Entry(paths,textvariable=variable,width=1)
            entry.grid(row=row*2+1,column=0,sticky="ew",pady=(0,14));self.controls.append(entry)
            self.button(paths,"Wybierz…",action).grid(row=row*2+1,column=1,padx=(8,0),pady=(0,14))
        mode=ttk.LabelFrame(self.setup_left,text="Sposób wyboru",padding=10);mode.pack(fill="x",pady=(6,16))
        for value,label in (("multilabel","Wybór zdjęć i wiele cech"),("buckets","Dotychczasowe koszyki")):
            button=ttk.Radiobutton(mode,text=label,value=value,variable=self.mode_var,command=self._change_mode)
            button.pack(anchor="w",pady=3);self.controls.append(button)
        self.resume_button=self.button(self.setup_left,"Wznów zapisany wybór",self.resume);self.resume_button.pack(anchor="w")
        self.setup_right=prior=ttk.LabelFrame(self.setup,text="Wcześniejsze zbiory",padding=14)
        prior.grid(row=0,column=1,sticky="nsew");prior.columnconfigure(0,weight=1);prior.rowconfigure(1,weight=1,minsize=180)
        toolbar=ttk.Frame(prior);toolbar.grid(row=0,column=0,sticky="ew",pady=(0,10))
        self.add_source_button=ttk.Menubutton(toolbar,text="Dodaj zbiór")
        self.add_source_button.grid(row=0,column=0,padx=(0,6))
        menu=tk.Menu(self.add_source_button,tearoff=False)
        menu.add_command(label="Wykaz SHA…",command=self.choose_exclusions)
        menu.add_command(label="Folder fotografii…",command=self.choose_exclusion_folder)
        self.add_source_button.configure(menu=menu);self.controls.append(self.add_source_button)
        self.button(toolbar,"Usuń",self.remove_exclusion).grid(row=0,column=2,padx=(0,6))
        table=ttk.Frame(prior);table.grid(row=1,column=0,sticky="nsew")
        table.columnconfigure(0,weight=1);table.rowconfigure(0,weight=1)
        self.previous_sets=ttk.Treeview(table,columns=("name","count","kind"),show="headings",height=8,selectmode="browse")
        from tkinter import font
        face=font.Font(root=self.root,font=ttk.Style(self.root).lookup("Treeview.Heading","font"))
        self.previous_sets.heading("name",text="Nazwa zbioru");self.previous_sets.column("name",width=300,minwidth=150)
        self.previous_sets.heading("count",text="Zdjęcia");self.previous_sets.column("count",width=max(face.measure("Zdjęcia"),face.measure("999999"))+24,stretch=False,anchor="e")
        self.previous_sets.heading("kind",text="Źródło");self.previous_sets.column("kind",width=face.measure("Wykaz SHA")+24,stretch=False)
        self.previous_sets.grid(row=0,column=0,sticky="nsew")
        vertical=ttk.Scrollbar(table,orient="vertical",command=self.previous_sets.yview);vertical.grid(row=0,column=1,sticky="ns")
        horizontal=ttk.Scrollbar(table,orient="horizontal",command=self.previous_sets.xview);horizontal.grid(row=1,column=0,sticky="ew")
        self.previous_sets.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        self.previous_sets.bind("<<TreeviewSelect>>",self._source_selected)
        self.previous_sets.bind("<Double-1>",self.rename_source)
        self.source_path_var=tk.StringVar(value="Zaznacz zbiór, aby zobaczyć ścieżkę.")
        detail=ttk.Frame(prior);detail.grid(row=2,column=0,sticky="ew",pady=(10,8));detail.columnconfigure(0,weight=1)
        ttk.Entry(detail,textvariable=self.source_path_var,state="readonly",width=1).grid(row=0,column=0,sticky="ew")
        self.copy_source_path_button=ttk.Button(detail,text="Kopiuj",command=self.copy_source_path);self.copy_source_path_button.grid(row=0,column=1,padx=(8,0))
        self.exclusion_info=tk.StringVar()
        self.exclusion_summary_var=tk.StringVar()
        exclusion_label=ttk.Label(prior,textvariable=self.exclusion_summary_var,width=1)
        exclusion_label.grid(row=3,column=0,sticky="ew")
        exclusion_label.bind("<Configure>",lambda e:exclusion_label.configure(wraplength=max(80,e.width-4)))
        self.frozen_inputs=[control for control in self.controls if control is not self.resume_button]
        self.rename_source_button=self.button(toolbar,"Zmień nazwę…",self.rename_source);self.rename_source_button.grid(row=0,column=1,padx=(0,6))
        self.compare_sources_button=self.button(toolbar,"Porównaj…",self.compare_sources);self.compare_sources_button.grid(row=0,column=3)
        footer=ttk.Frame(self.setup,style="Sorter.Shell.TFrame");footer.grid(row=1,column=0,columnspan=2,sticky="ew",pady=(14,0))
        self.scan_button=self.button(footer,"Przygotuj fotografie",self.prepare,style="Copy.TButton");self.scan_button.pack(side="right")
        self.button(footer,"Zaawansowane…",self.show_advanced).pack(side="left")
        self.cancel_button=ttk.Button(footer,text="Przerwij",command=self.cancelled.set,state="disabled");self.cancel_button.pack(side="left")
        self._build_advanced()

    def _build_sorting(self):
        self.sorting.columnconfigure(0,weight=1);self.sorting.rowconfigure(1,weight=1)
        self.sort_toolbar=navigation=ttk.Frame(self.sorting)
        navigation.grid(row=0,column=0,sticky='ew',pady=(0,3))
        counts=ttk.Label(navigation,textvariable=self.stats_var,font=('Segoe UI',10,'bold'))
        counts.pack(side='left',padx=(2,8));ui_style.Tooltip(counts,'Dostępne i wybrane fotografie. Pełne rozliczenie: Dlaczego wykluczono?')
        self.previous_button=ui_style.icon_button(navigation,'←',lambda:self.navigate(-1),'Poprzednia fotografia (strzałka w lewo)',width=3)
        self.previous_button.pack(side='left')
        ttk.Label(navigation,textvariable=self.position_var,width=10,anchor='center',style='Sorter.Small.TLabel').pack(side='left')
        self.next_button=ui_style.icon_button(navigation,'→',lambda:self.navigate(1),'Następna fotografia (strzałka w prawo)',width=3)
        self.next_button.pack(side='left')
        self.position_scale=ttk.Scale(navigation,from_=0,to=1,command=self._scrub)
        self.position_scale.pack(side='left',fill='x',expand=True,padx=6)
        actions=ttk.Frame(navigation);actions.pack(side='right')
        self.clear_button=self.button(actions,'R',self.clear_label,style='Sorter.Tool.TButton',width=3)
        self.clear_button.pack(side='left');ui_style.Tooltip(self.clear_button,'Usuń etykietę (R)')
        self.undo_button=self.button(actions,'↶',self.undo,style='Sorter.Tool.TButton',width=3)
        self.undo_button.pack(side='left');ui_style.Tooltip(self.undo_button,'Cofnij ostatnią operację (Ctrl+Z)')
        self.excluded_button=self.button(actions,'Wykluczenia',self.show_excluded,style='Sorter.Tool.TButton')
        self.excluded_button.pack(side='left',padx=3);ui_style.Tooltip(self.excluded_button,'Dlaczego wykluczono? — pełne rozliczenie skanu i lista fotografii')
        self.features_button=ui_style.icon_button(actions,'◂ Cechy',self._toggle_features,'Zwiń / pokaż cechy. Spacja i klawisze 1–9, 0 działają także po zwinięciu.')
        self.features_button.pack(side='left',padx=3)
        self.next_stage_button=self.button(actions,'Zapis zbioru →',lambda:self.notebook.select(self.export_tab),style='Sorter.Copy.TButton')
        self.next_stage_button.pack(side='left',padx=(3,0))

        self.workspace=ttk.Panedwindow(self.sorting,orient='horizontal',style='Sorter.Horizontal.TPanedwindow')
        self.workspace.grid(row=1,column=0,sticky='nsew')
        self.photo_area=ttk.Panedwindow(self.workspace,orient='horizontal',style='Sorter.Horizontal.TPanedwindow')
        self.workspace.add(self.photo_area,weight=1)
        self.source_panel=ttk.Frame(self.photo_area)
        source_tools=self.source_tools=ttk.Frame(self.source_panel);source_tools.pack(fill='x')
        self.view_names={'Oryg.':'Oryginał','TV':'Plansza TV','Kamera':'CameraX','MT':'Wejście MT'}
        self.preview_mode_combo=ttk.Combobox(source_tools,values=list(self.view_names),textvariable=self.view_choice_var,
            state='readonly',width=7,style='Sorter.Tool.TCombobox')
        self.preview_mode_combo.pack(side='left',padx=(0,3))
        self.preview_mode_combo.bind('<<ComboboxSelected>>',self._choose_preview_view)
        self.preview_mode_var.trace_add('write',self._sync_view_choice)
        ui_style.Tooltip(self.preview_mode_combo,lambda:self.image_var.get()+'\nKamera i MT po lewej: symulacja geometryczna, nie rzeczywista klatka.')
        ui_style.icon_button(source_tools,'↔',lambda:self._zoom_left(None),'Dopasuj cały obraz',width=3).pack(side='left')
        self.preview_pixel_button=ttk.Checkbutton(source_tools,text='1:1',variable=self.preview_pixel_var,
            command=self._preview_view_changed,style='Sorter.Tool.TCheckbutton')
        self.preview_pixel_button.pack(side='left');ui_style.Tooltip(self.preview_pixel_button,'Jeden piksel obrazu na jeden fizyczny piksel ekranu')
        for text,factor,tip in [('−',.8,'Pomniejsz obraz (Ctrl + rolka)'),('+',1.25,'Powiększ obraz (Ctrl + rolka)')]:
            ui_style.icon_button(source_tools,text,lambda f=factor:self._step_left(f),tip,width=3).pack(side='left')
        ui_style.icon_button(source_tools,'⛶',lambda:self._full_panel('left'),'Pełny obszar obrazu; Esc przywraca oba podglądy',width=3).pack(side='right')
        self.source_size_label=ttk.Label(source_tools,textvariable=self.source_size_var,style='Sorter.Small.TLabel')
        self.source_size_label.pack(side='right',padx=4);ui_style.Tooltip(self.source_size_label,self.image_var.get)
        self.canvas=tk.Canvas(self.source_panel,background=ui_style.PREVIEW,highlightthickness=0,width=300,height=300)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',self._resize_preview)
        for event in ('<MouseWheel>','<Button-4>','<Button-5>'):self.canvas.bind(event,self.handle_wheel)
        self.canvas.bind('<Control-MouseWheel>',lambda e:(self._step_left(1.25 if e.delta>0 else .8),'break')[1])
        self.canvas.bind('<Button-1>',self._preview_drag_start);self.canvas.bind('<B1-Motion>',self._preview_drag_move)
        self.photo_area.add(self.source_panel,weight=1)
        self.camera_pane=ui_style.ImagePane(self.photo_area,'CameraX',navigate=self.handle_wheel,full=lambda:self._full_panel('right'))
        self.photo_area.add(self.camera_pane.frame,weight=1)
        self.camera_pane.set(message='Telefon niepołączony. Podgląd rzeczywisty jest dostępny przez ALPR Desktop.')

        side=self.selection_side=ttk.Frame(self.workspace,padding=(5,1),width=230)
        self.workspace.add(side,weight=0)
        self.selection_button=ttk.Checkbutton(side,text='Do zbioru (Spacja)',variable=self.selected_var,command=self.toggle_selection,
            style='Sorter.Tool.TCheckbutton');self.selection_button.pack(anchor='w',pady=(0,3))
        self.tags_hint=ttk.Label(side);self.tag_counts_hint=ttk.Label(side)
        self.button(side,'Nazwy…',self.show_advanced,style='Sorter.Tool.TButton').pack(side='bottom',anchor='w',pady=(3,0))
        feature_area=ttk.Frame(side);feature_area.pack(fill='both',expand=True)
        self.feature_canvas=tk.Canvas(feature_area,width=220,height=180,highlightthickness=0)
        feature_scroll=ttk.Scrollbar(feature_area,orient='vertical',command=self.feature_canvas.yview)
        feature_scroll.pack(side='right',fill='y');self.feature_canvas.pack(side='left',fill='both',expand=True)
        self.feature_canvas.configure(yscrollcommand=feature_scroll.set)
        self.bucket_bar=ttk.Frame(self.feature_canvas)
        self.feature_window=self.feature_canvas.create_window(0,0,anchor='nw',window=self.bucket_bar)
        self.bucket_bar.bind('<Configure>',lambda _e:self.feature_canvas.configure(scrollregion=self.feature_canvas.bbox('all')))
        self.feature_canvas.bind('<Configure>',self._feature_resized)

        self.usb_state={};self.usb_bar=self.camera_pane.tools
        self.phone_button=tk.Button(self.camera_pane.tools,text='USB ×',command=self._phone_click,
            font=('Segoe UI',9,'bold'),relief='flat',borderwidth=1,highlightthickness=0,padx=5,pady=0,
            bg='#eef1ef',activebackground='#dde8e1',fg=ui_style.MUTED,cursor='hand2',takefocus=True)
        self.phone_button.pack(side='left',padx=3)
        self.phone_button.bind('<Button-3>',lambda _e:self.live.action('advanced'))
        ui_style.Tooltip(self.phone_button,lambda:self.usb_state.get('message',self.usb_status_var.get()))
        self.camera_pane.caption.trace_add('write',self._compact_usb_status)
        self.root.bind('<Escape>',lambda _e:self._full_panel(None) if self.full_panel else None,add='+')
        self.workspace.bind('<Configure>',self._workspace_resized)
        for pane in (self.workspace,self.photo_area):pane.bind('<ButtonRelease-1>',lambda _e:self.root.after_idle(self._remember_sashes),add='+')
        self._toolbar_sizes=(self.source_size_var.get(),self.camera_pane.size_var.get())
        for variable in (self.source_size_var,self.camera_pane.size_var):variable.trace_add('write',self._toolbar_size_changed)

    def _log_error(self, message):
        logger = self.session.log if self.session else self.log
        logger.exception(message)

    def _wrap_status(self,width):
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
                if message[0] == "project_probe":
                    token,path,prepared,setup,binding,problem=message[1:]
                    if token==self._output_probe_token and path==self.output_var.get() and not self.session and not self.busy and not self.closing:
                        self._prepared_hint=prepared
                        if binding and self.project:
                            self.project.update(setup,binding)
                            self._apply_project((self.project,setup,''))
                        else:
                            if problem:self.status_var.set(problem)
                            self._project_changed();self._update_controls()
                    continue
                if message[0] == "preview":
                    if message[1] == self.preview_epoch and self.session and message[2] == self.session.current_index:
                        self._show_current()
                    continue
                if message[0] in ('usb_state','usb_frame'):
                    self._live_message(message);continue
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
                    if self.project and not self.session and not self.project_binding and not self.closing:
                        self._output_changed()
        except queue.Empty:
            pass
        if self.project:
            state=self.project.writer.status
            label={"saved":"zapisano","saving":"zapisuję…","error":"błąd zapisu — Projekt → Zapisz jako"}[state]
            self.project_status_var.set(f"Projekt: {self.project.path.name.removesuffix(projects.SUFFIX)} · {label}")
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
        if self.busy:self.progress.grid()
        else:self.progress.grid_remove()
        for control in self.controls:control.configure(state="disabled" if self.busy else "normal")
        if self.session or self.project_binding:
            for control in self.frozen_inputs:control.configure(state="disabled")
        self.project_button.configure(state="disabled" if self.busy else "normal")
        self.scan_button.configure(text="Kontynuuj wybór →" if self.session or self.project_binding or self._prepared_hint else "Przygotuj fotografie")
        self.supplement_button.configure(state="normal" if self.session and not self.busy else "disabled")
        self.rename_source_button.configure(state="normal" if self.previous_sets.selection() and not self.busy else "disabled")
        self.copy_source_path_button.configure(state="normal" if self.previous_sets.selection() else "disabled")
        self.compare_sources_button.configure(state="normal" if self.exclusion_sources and not self.busy else "disabled")
        self.recheck_button.configure(state="normal" if self.session and self.session.exclusion_sources and not self.busy else "disabled")
        active=self.session and self.session.current and not self.busy
        ready=bool(active and self.session.current_index in self.session.positions and self.session.check_exclusions()['ok'] and self.preview_image is not None and self.displayed_index==self.session.current_index)
        self.selection_button.configure(state="normal" if ready and self.is_multilabel() else "disabled")
        self.preview_mode_combo.configure(state="readonly" if self.session and not self.busy else "disabled")
        self.preview_pixel_button.configure(state="normal" if self.preview_image is not None and not self.busy else "disabled")
        self.clear_button.configure(state="normal" if active and self.session.current['bucket_name'] else "disabled")
        self.undo_button.configure(state="normal" if self.session and self.session.draft['history'] and not self.busy else "disabled")
        self.previous_button.configure(state="normal" if active and self.session.position>0 else "disabled")
        self.next_button.configure(state="normal" if active and self.session.position<len(self.session.pool)-1 else "disabled")
        self.position_scale.configure(state="normal" if active and len(self.session.pool)>1 else "disabled")
        self.next_stage_button.configure(state="normal" if self.session and not self.busy else "disabled")
        self.target_entry.configure(state="normal" if self.is_multilabel() and not self.busy else "disabled")
        reason=self._copy_block_reason()
        self.export_reason_label.configure(foreground="#b3261e" if reason and self.session and not self.busy else ui_style.MUTED if reason else "#187546")
        self.export_reason_var.set(reason or "Można zapisać zbiór. Przed kopiowaniem program ponownie sprawdzi źródła i zabezpieczenia.")
        self.copy_button.configure(state="disabled" if reason else "normal")
        self.excluded_button.configure(state="normal" if self.session and not self.busy else "disabled")
        self.save_button.configure(state="normal" if self.session and not self.busy else "disabled")
        for button in self.bucket_buttons:button.configure(state="normal" if ready else "disabled")
        ui=self.comparison_ui
        if ui and ui['window'].winfo_exists():
            for control in (ui['target_box'],ui['f4_box']):control.configure(state='disabled' if self.busy else 'readonly')
            ui['recheck'].configure(state='disabled' if self.busy else 'normal')
            ui['training_check'].configure(state='normal' if not self.busy and (self.packages or self.local_training_scope) else 'disabled')
            ui['export'].configure(state='normal' if not self.busy and ui['snapshot'] and ui['compared'] and ui['compared']['reference_source_ids'] and not ui['stale'] else 'disabled')
        self._compact_status()

    def _require_setup(self):
        if self.session or self.project_binding:
            self.status_var.set("Ta konfiguracja należy do przygotowanego materiału. Kontynuuj wybór albo wybierz Projekt → Nowy projekt.")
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
            self.exclusion_sources=[s for s in self.exclusion_sources if exclusions.source_id(s)!=selected[0]]
            self.source_labels.pop(selected[0],None);self._refresh()

    def show_excluded(self):
        if not self.session or self.busy:
            return
        session = self.session
        window = tk.Toplevel(self.root)
        window.title("Wykluczone fotografie — powody")
        window.geometry("1000x430")
        ui_style.fit_window(window,1000,430,minimum=(700,300),parent=self.root)
        counts=session.counts()
        summary=tk.StringVar(value=f"Łącznie: {counts['total']} · Dostępne: {counts['eligible']} · Wykluczone: {counts['total']-counts['eligible']}\n"+
            explanation(counts.get('scan_reasons',{})))
        window.scan_summary_var=summary
        summary_label=ttk.Label(window,textvariable=summary,padding=(8,6),wraplength=950)
        summary_label.pack(fill='x');summary_label.bind('<Configure>',lambda e:summary_label.configure(wraplength=max(100,e.width-16)))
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
                from .packages import sha256_file
                pin=sha256_file(path)
                self.experiment_contract = read_contract(path)
                if sha256_file(path)!=pin:raise ValueError("Kontrakt zmienił się podczas odczytu.")
                self.contract_source=dict(path=path,sha256=pin)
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
                self.contract_source = None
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
            # A one-shot metadata probe changes the primary action to Continue.
            # No image/folder scan and no additional confirmation dialog.

    def scan(self):
        if self.session and self.session.exclusion_sources and not self.busy:
            def checked(_result):
                self._source_problem = ""
                self.exclusion_sources = list(self.session.exclusion_sources)
                self.source_labels = dict(self.session.source_labels)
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
        names = dict(self.source_labels)
        mode = self.mode_var.get()
        tags = list(self.buckets) if mode == "multilabel" else None
        self.status_var.set("Skanuję obrazy i sprawdzam SHA źródeł…")
        def prepare_or_resume():
            # Even before the debounced hint arrives, never rescan an old output.
            if (Path(output)/"sorting_session.json").is_file():
                return SortingSession.resume(output)
            self._verify_project_setup()
            return SortingSession.scan(source, output, self.packages, splits, self.buckets,
                  experiment_contract=self.experiment_contract,
                   local_training_scope=self.local_training_scope,
                  exclusion_sources=self.exclusion_sources, source_labels=names, selection_mode=mode,
                  tags=tags, selection_target=target,
                  progress=lambda done, total: self.messages.put(("progress", done, total)), cancelled=self.cancelled.is_set)
        self._run(prepare_or_resume,self._use_session,scan=True)

    def resume(self):
        if self.busy:return
        if self.session:
            self.notebook.select(self.sorting);return
        if not self.output_var.get().strip():
            self.status_var.set("Wybierz output zapisanej sesji.")
            return
        self.status_var.set("Wznawiam zapisany wybór i sprawdzam źródła. Nie wykonuję nowego skanu kandydatów…")
        path = self.output_var.get();binding=copy.deepcopy(self.project_binding)
        def resume_bound():
            if binding:projects.session_metadata(path,binding)
            session=SortingSession.resume(path)
            if binding and session.state["session_id"]!=binding["session_id"]:
                session.close();raise ValueError("Sesja zmieniła tożsamość podczas wznowienia.")
            return session
        self._run(resume_bound,self._use_session)

    def _use_session(self, session):
        self.project_binding=projects.session_binding(session)
        self._prepared_hint=True
        self.project_problem=""
        self._source_problem = ""
        self._stop_preview()
        self.session = session
        self.packages = session.state["packages"]
        self.exclusion_sources = list(session.exclusion_sources)
        self.source_labels = dict(session.source_labels)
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
        from . import desktop_bridge
        station_problem=''
        try:
            session.set_station(self.station_geometry)
            self.station_gt_sizes=desktop_bridge.gt_sizes(self.station_geometry)
        except (OSError,ValueError,TypeError) as exc:
            station_problem=str(exc);self.station_gt_sizes={}
        self.preview_views=desktop_bridge.preview_views(self.station_geometry)
        self.preview_mode_var.set(next(label for label,key in desktop_bridge.VIEW_LABELS.items() if key==self.preview_views.default_mode))
        self.preview_pixel_var.set(False);self.preview_pan=None
        self.preview_cache = PreviewCache(session.preview_source, lambda index: self.messages.put(("preview", epoch, index)),
                                          log_error=lambda message: session.log.exception(message) if session.log.handlers else None,renderer=self.preview_views)
        self.position_scale.configure(to=max(1, len(session.pool) - 1))
        self.status_var.set("Spacja: wybór zdjęcia. 1–9 / 0: cechy. Strzałki i rolka: nawigacja. Ctrl+Z: cofnij." if session.multilabel else "1–9 / 0: koszyk. R: usuń etykietę. Ctrl+Z: cofnij.")
        if station_problem:self.status_var.set('Stanowisko: '+station_problem+' Podgląd podstawowego F3 pozostaje dostępny.')
        self.advanced.withdraw()
        self.notebook.select(self.sorting)
        self._project_changed()

    def reset_session(self):
        if self.busy:
            return
        if self.session:
            self._run(self.session.close, lambda _r: self._clear_session())

    def _clear_session(self):
        self._save_project_configuration()
        self._stop_preview()
        self.session = None
        self.draft_status_var.set("Brak szkicu")
        self.status_var.set("Wybór zapisany. Możesz go kontynuować; nowe ustawienia rozpocznij przez Projekt → Nowy projekt.")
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
                self._project_changed()
            except ValueError as exc:
                self.status_var.set(str(exc))

    def _sync_buckets(self):
        self.buckets = list(self.session.classification_names)
        self._project_changed()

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
        signature = (self.is_multilabel(), tuple(self.buckets))
        if getattr(self, "_bucket_signature", None) == signature:
            return
        self._bucket_signature = signature
        self._label_texts = {}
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
            label=f"{prefix}{name} ({tag_counts.get(name,0)})"
            if self._label_texts.get(index) != label:
                button.configure(text=label)
                if self.bucket_list.size()>index:self.bucket_list.delete(index)
                self.bucket_list.insert(index,label)
                self._label_texts[index] = label
            if self.is_multilabel():
                chosen = name in (current or {}).get('tags',[])
                if self.bucket_vars[index].get() != chosen:self.bucket_vars[index].set(chosen)
        self.selected_var.set(bool((current or {}).get('selected')))
        wanted = {str(i) for i in range(len(self.buckets))}
        for iid in set(self.tag_summary.get_children()) - wanted:self.tag_summary.delete(iid)
        for i,name in enumerate(self.buckets):
            iid=str(i);values=(name,tag_counts.get(name,0))
            if self.tag_summary.exists(iid):
                if tuple(map(str,self.tag_summary.item(iid,'values'))) != tuple(map(str,values)):
                    self.tag_summary.item(iid,values=values)
            else:self.tag_summary.insert('', 'end',iid=iid,values=values)
        if counts:
            selected=counts.get('selected_unique',counts['labeled']);goal=counts.get('selection_target')
            suffix=f" / {goal}" if self.is_multilabel() and goal is not None else '/60' if not self.is_multilabel() and self.session.exclusion_sources and any(n.casefold()=='f6_nowe' for n in self.buckets) else ''
            self.stats_var.set(f"Dostępne: {counts['eligible']}   ·   Wybrane: {selected}{suffix}")
            self.copy_button.configure(text=f"Zapisz gotowy zbiór ({selected})")
            location=str(self.session.output / 'fotografie') if self.is_multilabel() else str(self.session.output)
            self.export_summary_var.set(f"Wybrano {selected} unikalnych fotografii. "+("Każda będzie zapisana raz, niezależnie od liczby cech.\n" if self.is_multilabel() else "Fotografie trafią do swoich koszyków.\n")+f"Folder: {location}\nOpis wyboru: sorting_manifest.json i sorting_manifest.csv")
            self.copy_summary_var.set(f"Zmiany do zapisania: {counts['copy_changes']}. Zapisane fotografie: {counts['copied']}.")
            if counts['stale_copies']:self.copy_summary_var.set(self.copy_summary_var.get()+" Opis lub wybór wcześniejszych kopii wymaga aktualizacji.")
            if self.session.pending_copy or self.session.draft.get('copy_status')=='interrupted':self.copy_summary_var.set("Zapis przerwany — naciśnij ponownie Zapisz gotowy zbiór.")
        else:
            self.stats_var.set("Przygotuj fotografie w etapie 1.");self.copy_summary_var.set("Wybór i opis są zapisywane automatycznie.")
            self.export_summary_var.set("Nie ma jeszcze aktywnego wyboru.");self.copy_button.configure(text="Zapisz gotowy zbiór")
        self._fit_tag_texts();self._draw_badge();self._update_controls()

    def _refresh(self):
        if self.session:
            # The draft may already be durable even if a derived manifest failed.
            self.packages = self.session.state["packages"]
            self.experiment_contract = self.session.state.get("experiment_contract")
            self.exclusion_sources = list(self.session.exclusion_sources)
            self.source_labels = dict(self.session.source_labels)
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
        self._refresh_source_table()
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
        self._readiness_status(status)
        self._refresh_buckets()
        self._show_current()
        self._project_changed()

    def _show_current(self,*,request=True):
        if self.display_job is not None:
            self.root.after_cancel(self.display_job)
            self.display_job = None
        row = self.session.current if self.session else None
        index = self.session.current_index if row else None
        live_key=(self.preview_epoch,index,row['candidate_sha256']) if row else None
        if self.live.select(live_key):
            self.live_key=live_key;self.live_metadata=None
            self.camera_pane.set(message='Oczekiwanie na klatkę tej fotografii…' if self.live_connected else 'Telefon niepołączony — możesz wybierać fotografie offline.')
        from .desktop_bridge import VIEW_LABELS
        mode=VIEW_LABELS[self.preview_mode_var.get()]
        key=(self.preview_epoch,index,mode)
        if self.preview_key!=key:self.preview_pan=None
        self.setting_position = True
        self.position_scale.set(self.session.position if row else 0)
        self.setting_position = False
        self.position_var.set(f"{self.session.position + 1} / {len(self.session.pool)}" if row else "0 / 0")
        if row and index not in self.session.positions:
            self.position_var.set("Wykluczony")
        if row:
            cached = self.preview_cache.get(index,mode,native=True)
            raw=self.preview_cache.source_bytes(index)
            if raw is not None and index in self.session.positions:
                self.live.attach_source(live_key,raw,row['candidate_sha256'],self.station_geometry)
            fitted = self.preview_cache.get(index,mode)
            self.preview_image, self.preview_error = cached if cached is not None else (None, "Wczytuję podgląd…")
            self.preview_display_image=fitted[0] if fitted is not None else None
            resolution=f'{self.preview_image.width} × {self.preview_image.height} px' if self.preview_image else 'N/A' if cached else 'wczytuję…'
            self.source_size_var.set((f'{self.preview_image.width}×{self.preview_image.height}' if self.preview_image else '—')+
                (' · sym.' if mode in ('camera','mt') else ''))
            self.source_name_var.set(Path(row['source_relative_path']).name)
            caption=f"{row['source_relative_path']}   •   {self.preview_mode_var.get()} · {resolution}"
            if mode in ('camera','mt'):caption+='   •   Symulacja geometryczna'
            if mode=='camera':caption+=' · tło poza TV nieodtworzone'
            if mode=='tv' and self.preview_views and self.preview_views.tv_note:caption+=' · '+self.preview_views.tv_note
            if self.preview_pixel_var.get():caption+='   •   1:1 — przeciągnij obraz'
            self.image_var.set(caption)
            sizes=self.station_gt_sizes.get(row['candidate_sha256'],[])
            if sizes:
                from .desktop_bridge import size_caption
                self.image_var.set(self.image_var.get()+'\n'+size_caption(sizes))
            position = self.session.position
            neighbors = [self.session.pool[p] for p in (position, position + 1, position - 1, position + 2, position - 2)
                         if 0 <= p < len(self.session.pool)]
            if index not in neighbors:
                neighbors.insert(0, index)
            if request:self.preview_cache.request(neighbors)
        else:
            self.image_var.set("Brak obrazów dopuszczonych po skanie." if self.session else "Brak aktywnego szkicu")
            self.preview_image, self.preview_error = None, "Brak obrazu"
            self.preview_display_image=None
            self.source_size_var.set('—');self.source_name_var.set('')
        self.displayed_index = index if self.preview_image is not None else None
        self.preview_key = key
        self._render_preview()
        self._refresh_labels()

    def _preview_view_changed(self,_event=None):
        self.preview_zoom=1 if self.preview_pixel_var.get() else None
        self.preview_pan=None
        # All modes come from the same decoded photograph; no disk work here.
        self._show_current(request=False)

    def _preview_drag_start(self,event):
        self.canvas.focus_set()
        if self.preview_zoom is not None and self.preview_image is not None:
            self._preview_drag=(event.x,event.y,*(self.preview_pan or (0,0)))

    def _preview_drag_move(self,event):
        if self.preview_zoom is None or not self._preview_drag or self.preview_image is None:return
        x,y,px,py=self._preview_drag
        self.preview_pan=(max(0,px+(x-event.x)/self.preview_zoom),max(0,py+(y-event.y)/self.preview_zoom))
        self._resize_preview()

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
        zoom=1 if self.preview_pixel_var.get() else self.preview_zoom
        pixel=zoom is not None
        self.canvas.configure(cursor='fleur' if pixel else '')
        self.preview_pixel_box=None
        if self.preview_image:
            if pixel:
                iw,ih=self.preview_image.size;vw,vh=min(iw,max(1,int(width/zoom))),min(ih,max(1,int(height/zoom)))
                px,py=self.preview_pan if self.preview_pan is not None else ((iw-vw)//2,(ih-vh)//2)
                px,py=max(0,min(int(px),iw-vw)),max(0,min(int(py),ih-vh))
                self.preview_pan=(px,py);self.preview_pixel_box=(px,py,px+vw,py+vh)
            key = (self.preview_key, width, height, zoom, self.preview_pixel_box)
            self.preview_photo = self.photo_cache.get(key)
            if self.preview_photo is None:
                if pixel:
                    image=self.preview_image.crop(self.preview_pixel_box)
                    if zoom!=1:image=image.resize((max(1,round(image.width*zoom)),max(1,round(image.height*zoom))),Image.Resampling.LANCZOS)
                else:
                    image = (self.preview_display_image or self.preview_image).copy()
                    image.thumbnail((width, height), Image.Resampling.LANCZOS)
                self.preview_photo = ImageTk.PhotoImage(image)
                self.photo_cache[key] = self.preview_photo
                while len(self.photo_cache) > 8:
                    self.photo_cache.popitem(last=False)
            else:
                self.photo_cache.move_to_end(key)
            self.canvas.create_image(width // 2, height // 2, image=self.preview_photo, anchor="center")
            if zoom==1 and not ui_style.physical_pixel_mapping(self.canvas)['verified']:
                self.canvas.create_text(8,height-8,anchor='sw',text='1:1: mapowanie fizyczne niepotwierdzone',fill=ui_style.TEXT)
        else:
            self.canvas.create_text(width // 2, height // 2, text=self.preview_error or "Podgląd obrazu", width=max(100, width - 80), fill=ui_style.MUTED, font=("Segoe UI", 11))
        self._draw_badge()

    def _zoom_left(self,value):
        self.preview_zoom=value;self.preview_pixel_var.set(value==1);self.preview_pan=None;self._resize_preview()

    def _step_left(self,factor):
        fit=min(self.canvas.winfo_width()/self.preview_image.width,self.canvas.winfo_height()/self.preview_image.height) if self.preview_image else 1
        self._zoom_left(max(.05,min(8,(self.preview_zoom or fit)*factor)))

    def _full_panel(self,which):
        if not self.full_panel:self._remember_sashes()
        self.full_panel=None if which==self.full_panel else which
        self._apply_panes()
        (self.camera_pane.canvas if self.full_panel=='right' else self.canvas).focus_set()

    def _toggle_features(self):
        if not self.full_panel:self._remember_sashes()
        if self.full_panel:self.full_panel=None;self.features_visible=True
        else:self.features_visible=not self.features_visible
        self._apply_panes();self.canvas.focus_set()

    def _apply_panes(self):
        visible=list(self.photo_area.panes())
        if self.full_panel=='right':
            if str(self.source_panel) in visible:self.photo_area.forget(self.source_panel)
            if str(self.camera_pane.frame) not in self.photo_area.panes():self.photo_area.add(self.camera_pane.frame,weight=1)
        elif self.full_panel=='left':
            if str(self.camera_pane.frame) in visible:self.photo_area.forget(self.camera_pane.frame)
            if str(self.source_panel) not in self.photo_area.panes():self.photo_area.insert(0,self.source_panel,weight=1)
        else:
            if str(self.source_panel) not in visible:self.photo_area.insert(0,self.source_panel,weight=1)
            if str(self.camera_pane.frame) not in self.photo_area.panes():self.photo_area.add(self.camera_pane.frame,weight=1)
        shown=self.features_visible and not self.full_panel
        if shown and str(self.selection_side) not in self.workspace.panes():self.workspace.add(self.selection_side,weight=0)
        elif not shown and str(self.selection_side) in self.workspace.panes():self.workspace.forget(self.selection_side)
        self.features_button.configure(text='◂ Cechy' if shown else '▸ Cechy')
        self._schedule_panes()

    def _workspace_resized(self,event):
        if event.widget is not self.workspace or event.width<=1:return
        if not self._panes_initialized:
            self._feature_width=round(200*float(self.root.tk.call('tk','scaling'))*72/96)
            height=max(self.source_tools.winfo_reqheight(),self.camera_pane.tools.winfo_reqheight())
            for toolbar in (self.source_tools,self.camera_pane.tools):toolbar.configure(height=height);toolbar.pack_propagate(False)
            self._panes_initialized=True
        if self._pane_sizes!=event.width:self._pane_sizes=event.width;self._schedule_panes()

    def _schedule_panes(self):
        if self._pane_job is not None:self.root.after_cancel(self._pane_job)
        self._pane_job=self.root.after_idle(self._restore_sashes)

    def _toolbar_size_changed(self,*_):
        sizes=(self.source_size_var.get(),self.camera_pane.size_var.get())
        if sizes!=self._toolbar_sizes:
            self._toolbar_sizes=sizes;self._schedule_panes()

    def _restore_sashes(self):
        self._pane_job=None
        if self._closed:return
        # A pane reinserted after full view still has its previous allocation
        # until Tk settles the geometry. Set sashes after that allocation.
        self.workspace.update_idletasks()
        if len(self.workspace.panes())==2:
            width=self.workspace.winfo_width();side=max(150,min(self._feature_width,width*.42))
            self.workspace.sashpos(0,max(1,round(width-side)))
        if len(self.photo_area.panes())==2:
            self.photo_area.update_idletasks();width=self.photo_area.winfo_width()-7
            left=min(ui_style.toolbar_width(self.source_tools)+4,width*.55)
            right=min(ui_style.toolbar_width(self.camera_pane.tools)+4,width*.45)
            self.photo_area.sashpos(0,round(max(left,min(width-right,width*self._image_fraction))))

    def _remember_sashes(self):
        if not self._panes_initialized or self.full_panel:return
        if len(self.workspace.panes())==2:self._feature_width=self.workspace.winfo_width()-self.workspace.sashpos(0)
        if len(self.photo_area.panes())==2:
            self._image_fraction=self.photo_area.sashpos(0)/max(1,self.photo_area.winfo_width()-7)
        self._schedule_panes()

    def _feature_resized(self,event):
        self.feature_canvas.itemconfigure(self.feature_window,width=event.width);self._fit_tag_texts()

    def _fit_tag_texts(self):
        if not hasattr(self,'bucket_buttons') or self.feature_canvas.winfo_width()<20:return
        from tkinter import font
        if not hasattr(self,'_tag_font'):self._tag_font=font.Font(root=self.root,font=ttk.Style(self.root).lookup('TCheckbutton','font') or ui_style.FONT)
        width=max(20,self.feature_canvas.winfo_width()-36)
        for i,button in enumerate(self.bucket_buttons):
            full=getattr(self,'_label_texts',{}).get(i,'')
            name,separator,count=full.rpartition(' (');tail=' ('+count if separator else ''
            text=ui_style.elide(name if separator else full,max(1,width-self._tag_font.measure(tail)),self._tag_font)+tail
            if button.cget('text')!=text:button.configure(text=text)
            if not hasattr(button,'tooltip'):button.tooltip=ui_style.Tooltip(button,lambda index=i:self._label_texts.get(index,''))

    def _sync_view_choice(self,*_):
        value=next((short for short,full in self.view_names.items() if full==self.preview_mode_var.get()),'Oryg.')
        if self.view_choice_var.get()!=value:self.view_choice_var.set(value)

    def _choose_preview_view(self,_event=None):
        self.preview_mode_var.set(self.view_names[self.view_choice_var.get()]);self._preview_view_changed();self.canvas.focus_set()

    def _compact_usb_status(self,*_):
        full=self.camera_pane.caption.get()
        if self.live_metadata:
            self.usb_status_var.set(f"USB · zgodna klatka · {self.live_metadata['source_to_qualified_ms']/1000:.2f} s")
        elif not self.live_connected:self.usb_status_var.set('USB niepołączone · wybór offline' if full.startswith(('Telefon niepołączony','Brak aktywnej')) else full)
        elif full.startswith('Połączono:'):self.usb_status_var.set('USB połączone · wybierz fotografię')
        else:self.usb_status_var.set(full)
        problem=any(word in full.casefold() for word in ('błąd','niezgod','utracono','nie uda','brak zgodnej','niepotwierdz'))
        if not self.live_metadata and self.usb_state.get('phase')=='READY':
            self.phone_button.configure(text='USB ◌',fg='#b36a00')

    def _phone_click(self):
        if not self.live_connected:self.live.open_connection();return
        menu=tk.Menu(self.root,tearoff=False)
        enabled='disabled' if self.usb_state.get('controlled') else 'normal'
        menu.add_command(label='Ponów podgląd',command=lambda:self.live.action('retry'),state=enabled)
        menu.add_command(label='Rozłącz',command=lambda:self.live.action('disconnect'),state=enabled)
        menu.add_separator();menu.add_command(label='Ustawienia zaawansowane konektora…',command=lambda:self.live.action('advanced'))
        try:menu.tk_popup(self.phone_button.winfo_rootx(),self.phone_button.winfo_rooty()+self.phone_button.winfo_height())
        finally:menu.grab_release()

    def _refresh_live(self):
        if self.live_key is None:return
        self.live.select(self.live_key,force=True);self.live_metadata=None
        self.camera_pane.set(message='Oczekiwanie na nową klatkę tej fotografii…');self._show_current(request=False)

    def _live_message(self,message):
        if message[0]=='usb_state':
            _,state,generation=message
            connected=bool(state.get('connected'));was=self.live_connected;self.live_connected=connected
            self.usb_state=state
            self.phone_button.configure(text=state.get('icon_text','USB ◌' if connected else 'USB ×'),fg=state.get('icon_color',ui_style.MUTED))
            if connected and not was:
                self.preview_mode_var.set('Oryginał');self._show_current(request=False)
            if generation==self.live.generation and (not connected or state.get('phase')!='READY'):
                self.live_metadata=None;self.camera_pane.set(message=state['message'])
        else:
            _,meta,image,generation=message
            if generation!=self.live.generation or not self.session or meta['source_sha256']!=self.session.current['candidate_sha256']:return
            self.live_metadata=meta
            self.camera_pane.set(image,f"Rzeczywista klatka · {image.width} × {image.height} px · zgodna fotografia\nPNG/RGB: SHA zgodne · {meta['source_to_qualified_ms']/1000:.2f} s do potwierdzenia QR")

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
        self.live.select(None);self.live_key=None;self.live_metadata=None
        self.camera_pane.set(message='Brak aktywnej fotografii.')
        self.preview_epoch += 1
        if self.preview_cache:
            self.preview_cache.stop()
        self.preview_cache = None
        self.preview_key = self.preview_image = self.preview_photo = self.displayed_index = None
        self.preview_display_image=self.preview_views=None
        self.preview_pan=self.preview_pixel_box=self._preview_drag=None
        self.photo_cache.clear()

    def close(self):
        if self.busy:
            self.closing=True;self.cancelled.set()
            self.status_var.set("Kończę bieżącą operację i zapisuję projekt…");return
        self._cancel_output_probe()
        self._save_project_configuration()
        if self.project or self.session:
            self.closing=True;self.status_var.set("Zapisuję projekt i szkic przed zamknięciem…")
            def finish():
                if self.project:self.project.flush()
                if self.session:self.session.close()
                if self.project:self.project.close()
            self._run(finish,lambda _r:self._destroy())
        else:self._destroy()

    def _destroy(self):
        self._closed = True
        self.live.close()
        self._stop_preview()
        self.session = None
        self.root.after_cancel(self._poll_id)
        for job in (self.display_job, self.resize_job, self._project_job, self._output_probe_job,self._pane_job):
            if job is not None:
                self.root.after_cancel(job)
        self.handler.close()
        self.log.removeHandler(self.handler)
        self.root.destroy()

    def _build_advanced(self):
        self.advanced=tk.Toplevel(self.root);self.advanced.withdraw();self.advanced.title("Ustawienia zaawansowane — Sortownia")
        self.advanced.geometry("1080x800");self.advanced.protocol("WM_DELETE_WINDOW",self.advanced.withdraw)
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
        details=ttk.LabelFrame(frame,text="Szczegóły kontroli i komunikatów",padding=6);details.pack(fill="x",pady=6)
        self.advanced_details=tk.Text(details,height=5,wrap="word",font=("Segoe UI",9),state="disabled",relief="flat")
        scroll=ttk.Scrollbar(details,orient="vertical",command=self.advanced_details.yview);scroll.pack(side="right",fill="y")
        self.advanced_details.configure(yscrollcommand=scroll.set);self.advanced_details.pack(fill="x")
        for variable in (self.technical_status_var,self.warning_var,self.exclusion_info,self.status_var):
            variable.trace_add("write",self._refresh_advanced_details)
        self._refresh_advanced_details()
        self.catalog_frame=ttk.LabelFrame(frame,text="Nazwy cech — klawisze 1–9 i 0",padding=8);self.catalog_frame.pack(fill="both",expand=True,pady=8)
        self.bucket_list=tk.Listbox(self.catalog_frame,height=5,exportselection=False,font=("Segoe UI",11));self.bucket_list.pack(side="left",fill="both",expand=True)
        commands=ttk.Frame(self.catalog_frame);commands.pack(side="right",padx=10)
        for label,command in (("Dodaj",self.add_bucket),("Zmień nazwę",self.rename_bucket),("Usuń nieużywaną",self.delete_bucket)):
            self.button(commands,label,command).pack(fill="x",pady=3)
        footer=ttk.Frame(frame);footer.pack(side="bottom",before=toolbar,fill="x")
        self.save_button=self.button(footer,"Zapisz szkic teraz",self.save_draft);self.save_button.pack(side="left")
        self.button(footer,"Zamknij wybór (zachowaj projekt)",self.reset_session).pack(side="left",padx=8)
        ttk.Button(footer,text="Zamknij ustawienia",command=self.advanced.withdraw).pack(side="right")
        ttk.Button(footer,text="Konektor USB…",command=lambda:self.live.action('advanced')).pack(side="left")

    def _build_export(self):
        ttk.Label(self.export_tab,text="Gotowy wybór fotografii",style="Sorter.Section.TLabel").pack(anchor="w")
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
        copy_status=ttk.Label(self.export_tab,textvariable=self.copy_summary_var)
        footer=ttk.Frame(self.export_tab);footer.pack(side="bottom",before=self.tag_summary,fill="x",pady=6)
        copy_status.pack(side="bottom",before=self.tag_summary,anchor="w",pady=6)
        self.export_reason_label.pack(side="bottom",before=self.tag_summary,anchor="w",pady=6)
        self.button(footer,"← Wróć do wyboru",lambda:self.notebook.select(self.sorting)).pack(side="left")
        self.button(footer,"Ustawienia zaawansowane…",self.show_advanced).pack(side="left",padx=8)
        self.copy_button=self.button(footer,"Zapisz gotowy zbiór",self.copy_labeled,style="Copy.TButton");self.copy_button.pack(side="right")

    def is_multilabel(self):
        return self.session.multilabel if self.session else self.mode_var.get()=="multilabel"

    def prepare(self):
        if self.busy:return
        if self.project is None:
            self.status_var.set("Otwórz projekt lub wybierz Projekt → Nowy projekt; konfiguracja nie ma jeszcze bezpiecznego zapisu.");return
        self._save_project_configuration()
        if self.session:self.notebook.select(self.sorting)
        elif self.project_binding or self._prepared_hint:self.resume()
        else:self.scan()

    def show_advanced(self):
        ui_style.fit_window(self.advanced,1080,800,minimum=(800,600),parent=self.root)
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
        self._project_changed()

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

    def _source_selected(self,_event=None):
        selection=self.previous_sets.selection()
        source=next((s for s in self.exclusion_sources if selection and exclusions.source_id(s)==selection[0]),None)
        self.source_path_var.set(source['path'] if source else 'Zaznacz zbiór, aby zobaczyć jego pełną ścieżkę.')
        self.rename_source_button.configure(state='normal' if source and not self.busy else 'disabled')
        self.copy_source_path_button.configure(state='normal' if source else 'disabled')

    def copy_source_path(self):
        if self.previous_sets.selection():
            self.root.clipboard_clear();self.root.clipboard_append(self.source_path_var.get())
            self.status_var.set('Skopiowano pełną ścieżkę zbioru.')

    def rename_source(self,_event=None):
        if self.busy or not self.previous_sets.selection():return
        identity=self.previous_sets.selection()[0]
        name=exclusions.source_names(self.exclusion_sources,self.source_labels)[identity]
        value=simpledialog.askstring('Nazwa zbioru','Czytelna nazwa:',initialvalue=self.source_labels.get(identity,name),parent=self.root)
        if value is None:return
        try:
            labels=exclusions.validate_source_labels({**self.source_labels,identity:value},self.exclusion_sources)
            if self.session:self.session.set_source_label(identity,value)
            self.source_labels=labels;self._refresh_source_table()
            self.status_var.set('Nazwa zapisana. Piny źródeł, wybór zdjęć i wykluczenia pozostały bez zmian.')
            self._project_changed()
        except ValueError as exc:self.status_var.set('Błąd: '+str(exc))

    def _refresh_source_table(self):
        selected=self.previous_sets.selection()
        self.previous_sets.delete(*self.previous_sets.get_children())
        names=exclusions.source_names(self.exclusion_sources,self.source_labels)
        for source in self.exclusion_sources:
            identity=exclusions.source_id(source)
            self.previous_sets.insert('', 'end',iid=identity,values=(names[identity],source['image_count'],'folder' if source.get('kind')=='photo_folder' else 'wykaz SHA'))
        if selected and self.previous_sets.exists(selected[0]):self.previous_sets.selection_set(selected)
        counts=exclusions.overlap_summary(self.exclusion_sources)
        self.exclusion_info.set(f"Zbiory: {counts['sources']}   ·   Suma liczebności: {counts['sum_counts']}   ·   Różne fotografie w unii: {counts['union']}\n"
            f"Nadmiar wpisów (suma − unia): {counts['excess_entries']}   ·   Różne SHA obecne w co najmniej dwóch zbiorach: {counts['shared_unique_sha']}")
        self.exclusion_summary_var.set(f"Zbiory: {counts['sources']} · Unikalne zdjęcia: {counts['union']}")
        self._source_selected()

    def _status_tone(self,*_args):
        full=self.status_var.get();text=full.casefold()
        color='#b3261e' if text.startswith('błąd') or 'zablokowan' in text else '#9a5900' if any(w in text for w in ('nieaktualny','brak ','wymaga')) else '#187546' if text.startswith(('gotowe','zapisano','wczytano','dodano','sprawdzono','skopiowano','nazwa zapisana')) else ui_style.MUTED
        self.status_label.configure(foreground=color)
        brief=full
        for prefix,summary in (
            ('Projekt otwarty. Materiał przygotowany','Materiał przygotowany — kontynuuj wybór.'),
            ('Projekt otwarty. Ustawienia','Ustaw foldery i przygotuj fotografie.'),
            ('Wskaż fotografie i folder gotowego zbioru.','Ustaw foldery i przygotuj fotografie.'),
            ('Wznawiam zapisany wybór','Wznawiam wybór i sprawdzam źródła…'),
            ('Wybór zapisuje się automatycznie.','Wybór zapisuje się automatycznie.'),
            ('Opis zapisuje się automatycznie.','Opis zapisuje się automatycznie.'),
            ('Wybór zapisany. Możesz go kontynuować','Wybór zapisany — można go wznowić.'),
        ):
            if full.startswith(prefix):brief=summary;break
        self.status_display_var.set(brief)
        self._status_color=color;self._compact_status()

    def _warning_brief(self,*_args):
        text=self.warning_var.get();brief=text
        if text.startswith('Wczytano konfigurację przygotowanego'):
            brief='Źródła: kontrola przy wznowieniu'
        elif text.startswith('MT/MZ: jeszcze nie sprawdzono danych treningowych'):
            brief='MT/MZ: wybierz profil lub kontrakt'
        elif text.startswith('Kontrola MT/MZ niekompletna'):
            brief='MT/MZ: niepełna kontrola — zapis zablokowany'
        elif text.startswith(('MT/MZ (B):','MT/MZ:')) and any(part in text for part in ('zweryfikowanych SHA znanych lokalnych fotografii.','SHA znanych źródeł w sprawdzonym kontrakcie.')):
            brief='MT/MZ: sprawdzono znane SHA' if 'Kandydaci sprawdzeni' in text else 'MT/MZ: kandydaci niesprawdzeni'
        self.warning_display_var.set(brief)
        self._compact_status()

    def _compact_status(self,*_):
        if not hasattr(self,'progress') or self._closed:return
        selected=self.notebook.select()==str(self.sorting)
        draft=self.draft_status_var.get();issue=draft if draft.startswith('Błąd') else ''
        if self.project and self.project.writer.status=='error':issue='Błąd zapisu projektu — Projekt → Zapisz jako.'
        text=(self.status_var.get()+' '+self.warning_display_var.get()).casefold()
        critical=bool(issue) or (self.session is not None and self._exclusion_last_ok is False) or any(
            word in text for word in ('błąd','zablok','nie udało','nieaktualn','uszkodz','niespójn','konflikt'))
        self.alert_var.set(issue or self.status_display_var.get())
        self.status_label.configure(foreground='#b3261e' if issue else getattr(self,'_status_color',ui_style.MUTED))
        layout=(not selected or self.busy or critical,self.busy)
        if layout==getattr(self,'_status_layout',None):return
        self._status_layout=layout
        if layout[0]:self.status_row.grid()
        else:self.status_row.grid_remove()
        if self.busy:self.progress.grid()
        else:self.progress.grid_remove()

    def _refresh_advanced_details(self,*_args):
        if self._closed:return
        text='\n\n'.join(v.get() for v in (self.technical_status_var,self.warning_var,self.exclusion_info,self.status_var) if v.get())
        if text==getattr(self,'_advanced_details_text',None):return
        self._advanced_details_text=text
        self.advanced_details.configure(state='normal');self.advanced_details.delete('1.0','end')
        self.advanced_details.insert('1.0',text);self.advanced_details.configure(state='disabled')

    def _readiness_status(self,status):
        if self._source_problem:
            message,color=self._source_problem,'#b3261e'
        elif self.project_binding and not self.session:
            message,color='Wczytano konfigurację przygotowanego materiału. Kontynuacja wyboru sprawdzi źródła; zapis projektu nie wykonuje tej kontroli.',ui_style.MUTED
        elif not self.packages and self.local_training_scope is None:
            message,color='MT/MZ: jeszcze nie sprawdzono danych treningowych. Szkic jest dostępny; do zapisu wybierz profil lub kontrakt.',ui_style.MUTED
        elif not status['ok']:
            message,color='Kontrola MT/MZ niekompletna. Zapis jest zablokowany; sprawdź profil lub kontrakt w Ustawieniach zaawansowanych.','#b3261e' if self.local_training_scope else '#9a5900'
        elif self.local_training_scope is not None:
            count=self.local_training_scope['counts']['union']
            checked=self.session and self.session.state.get('local_training_status',{}).get('exact_overlap')=='CHECKED'
            message=f"MT/MZ (B): {count} zweryfikowanych SHA znanych lokalnych fotografii. "+('Kandydaci sprawdzeni w tym zakresie. ' if checked else 'Kandydaci: jeszcze nie sprawdzono. ')+'Zewnętrzny pretraining poza zakresem.'
            color='#187546' if checked else ui_style.MUTED
        else:
            count=len({r['sha256'] for p in self.packages for m in p['models'] if m['role'] in ('plate','character') for r in m['source_scene_hashes']})
            message=f"MT/MZ: {count} SHA znanych źródeł w sprawdzonym kontrakcie. "+('Kandydaci sprawdzeni w tym zakresie. ' if self.session else 'Kandydaci: jeszcze nie sprawdzono. ')+'Nieznany pretraining i podobne ujęcia poza zakresem.'
            color='#187546' if self.session else ui_style.MUTED
        self.warning_var.set(message);self.warning_label.configure(foreground=color)

    def compare_sources(self):
        if self.busy or not self.exclusion_sources:return
        if self.comparison_ui and self.comparison_ui['window'].winfo_exists():
            self.comparison_ui['window'].lift();return
        window=tk.Toplevel(self.root);window.title('Porównanie zbiorów — identyczne fotografie według SHA');window.geometry('1260x870');window.minsize(980,720)
        ui_style.fit_window(window,1260,870,minimum=(900,600),parent=self.root)
        window.transient(self.root);window.grab_set()
        frame=ttk.Frame(window,padding=12);frame.pack(fill='both',expand=True);frame.columnconfigure(0,weight=1);frame.rowconfigure(4,weight=1)
        names=exclusions.source_names(self.exclusion_sources,self.source_labels)
        identities=list(names)
        selected=self.previous_sets.selection();initial=selected[0] if selected else identities[0]
        target=tk.StringVar(value=names[initial]);training=tk.BooleanVar(value=False);f4=tk.StringVar(value='Nie wskazano — F4 nieustalone')
        bar=ttk.Frame(frame);bar.grid(row=0,column=0,sticky='ew');ttk.Label(bar,text='Zbiór porównywany:').pack(side='left')
        target_box=ttk.Combobox(bar,textvariable=target,values=list(names.values()),state='readonly',width=46);target_box.pack(side='left',padx=8)
        training_check=ttk.Checkbutton(bar,text='Uwzględnij zweryfikowane źródła MT/MZ',variable=training,command=self._load_comparison);training_check.pack(side='left')
        if not self.packages and self.local_training_scope is None:training_check.configure(state='disabled')
        recheck=ttk.Button(bar,text='Sprawdź ponownie',command=self._load_comparison);recheck.pack(side='right')
        options=ttk.Frame(frame);options.grid(row=1,column=0,sticky='ew',pady=6)
        ttk.Label(options,text='Wykaz F4 w odniesieniu (opcjonalnie):').pack(side='left')
        f4_box=ttk.Combobox(options,textvariable=f4,values=['Nie wskazano — F4 nieustalone',*names.values()],state='readonly',width=45);f4_box.pack(side='left',padx=8)
        status=tk.StringVar(value='Zapisane liczby; weryfikacja źródeł w toku…');status_label=ttk.Label(frame,textvariable=status,foreground=ui_style.MUTED,wraplength=1200);status_label.grid(row=2,column=0,sticky='ew',pady=4)
        matrix_frame=ttk.Frame(frame);matrix_frame.grid(row=3,column=0,sticky='nsew',pady=6)
        matrix=ttk.Treeview(matrix_frame,show='tree headings',height=6,selectmode='browse');matrix.pack(fill='both',expand=True)
        horizontal=ttk.Scrollbar(matrix_frame,orient='horizontal',command=matrix.xview);horizontal.pack(fill='x');matrix.configure(xscrollcommand=horizontal.set)
        lower=ttk.Frame(frame);lower.grid(row=4,column=0,sticky='nsew');lower.columnconfigure(0,weight=3);lower.columnconfigure(1,weight=2);lower.rowconfigure(2,weight=1)
        summary=tk.StringVar();ttk.Label(lower,textvariable=summary,wraplength=1160,font=('Segoe UI',10,'bold')).grid(row=0,column=0,columnspan=2,sticky='w',pady=5)
        lists=ttk.Frame(lower);lists.grid(row=1,column=0,columnspan=2,sticky='w')
        shared=ttk.Button(lists,text='Wspólne z odniesieniem',command=lambda:self._comparison_list('collision_sha256'));shared.pack(side='left')
        unique=ttk.Button(lists,text='Niewystępujące w odniesieniu',command=lambda:self._comparison_list('not_in_union_sha256'));unique.pack(side='left',padx=8)
        cases_frame=ttk.Frame(lower);cases_frame.grid(row=2,column=0,sticky='nsew',pady=6,padx=(0,8))
        cases=ttk.Treeview(cases_frame,columns=('sha','members'),show='headings',height=8,selectmode='browse')
        cases.heading('sha',text='SHA fotografii');cases.column('sha',width=450,minwidth=250)
        cases.heading('members',text='Liczba wskazanych źródeł');cases.column('members',width=160,minwidth=100)
        scrollbar=ttk.Scrollbar(cases_frame,orient='vertical',command=cases.yview);scrollbar.pack(side='right',fill='y');cases.configure(yscrollcommand=scrollbar.set);cases.pack(fill='both',expand=True)
        detail=ttk.Frame(lower);detail.grid(row=2,column=1,sticky='nsew',pady=6)
        file_frame=ttk.Frame(detail);file_frame.pack(fill='x')
        file_text=tk.Text(file_frame,height=7,wrap='word',font=('Segoe UI',9),state='disabled')
        file_scroll=ttk.Scrollbar(file_frame,orient='vertical',command=file_text.yview);file_scroll.pack(side='right',fill='y')
        file_text.configure(yscrollcommand=file_scroll.set);file_text.pack(fill='x',expand=True)
        preview=tk.Canvas(detail,height=180,background=ui_style.PREVIEW,highlightthickness=0);preview.pack(fill='both',expand=True,pady=5)
        footer=ttk.Frame(frame);footer.grid(row=5,column=0,sticky='ew',pady=6)
        limits=tk.StringVar(value='F4 nieustalone; brak identycznych SHA nie oznacza pełnej niezależności.');ttk.Label(footer,textvariable=limits,foreground='#9a5900',wraplength=820).pack(side='left')
        export=ttk.Button(footer,text='Eksportuj audyt i wykazy SHA…',command=self._export_comparison,state='disabled');export.pack(side='right')
        self.comparison_ui=dict(window=window,names=names,ids=identities,target=target,target_box=target_box,training=training,training_check=training_check,recheck=recheck,stale=False,f4=f4,f4_box=f4_box,
            status=status,status_label=status_label,matrix=matrix,cases=cases,summary=summary,limits=limits,shared=shared,unique=unique,export=export,
            file_text=file_text,preview=preview,photo=None,snapshot=None,detail_token=0,shown_ids=None,compared=None)
        target_box.bind('<<ComboboxSelected>>',self._comparison_selected);f4_box.bind('<<ComboboxSelected>>',self._comparison_selected)
        matrix.bind('<ButtonRelease-1>',self._comparison_cell);cases.bind('<<TreeviewSelect>>',self._comparison_photo)
        def close():
            if self.comparison_ui and self.comparison_ui['window'] is window:
                if self.comparison_ui['snapshot']:self.comparison_ui['snapshot'].close()
                self.comparison_ui=None
            window.destroy()
        window.protocol('WM_DELETE_WINDOW',close)
        self._render_comparison_matrix([dict(id=exclusions.source_id(s),name=names[exclusions.source_id(s)],hashes=s['hashes']) for s in self.exclusion_sources])
        self._load_comparison();self._comparison_watch()

    def _render_comparison_matrix(self,views):
        ui=self.comparison_ui;tree=ui['matrix'];tree.delete(*tree.get_children())
        ids=[v['id'] for v in views];ui['matrix_ids']=ids
        columns=[f'c{i}' for i in range(len(ids))];tree.configure(columns=columns)
        tree.heading('#0',text='Zbiór / wspólne fotografie');tree.column('#0',width=270,minwidth=180)
        for key,view in zip(columns,views):tree.heading(key,text=view['name']);tree.column(key,width=205,minwidth=90,anchor='center')
        for view in views:
            tree.insert('', 'end',iid=view['id'],text=view['name'],values=[len(set(view['hashes'])&set(other['hashes'])) for other in views])

    def _load_comparison(self):
        ui=self.comparison_ui
        if ui is None or self.busy:return
        if ui['snapshot']:ui['snapshot'].close()
        ui['snapshot']=None;ui['compared']=None;ui['stale']=False;ui['export'].configure(state='disabled');ui['status'].set('Sprawdzam niezmienność źródeł…');ui['status_label'].configure(foreground=ui_style.MUTED)
        sources=copy.deepcopy(self.exclusion_sources);names=dict(self.source_labels)
        context=None
        if ui['training'].get():context=dict(packages=copy.deepcopy(self.packages),splits=[s for s,v in self.split_vars.items() if v.get()],local_training_scope=copy.deepcopy(self.local_training_scope),experiment_contract=copy.deepcopy(self.experiment_contract))
        def work():
            try:return exclusions.DatasetComparison(sources,names,context),None
            except (ValueError,OSError) as exc:return None,str(exc)
        def done(result):
            audit,error=result
            if self.comparison_ui is not ui:
                if audit:audit.close()
                return
            if error:
                ui['status'].set('Błąd / brak aktualnej weryfikacji: '+error);ui['status_label'].configure(foreground='#b3261e')
                self._source_problem='Porównanie wymaga uwagi: '+error;return
            self._source_problem='';ui['snapshot']=audit
            self._render_comparison_matrix(audit.views);self._comparison_selected()
        self._run(work,done)

    def _comparison_selected(self,_event=None):
        ui=self.comparison_ui
        if ui is None or ui['snapshot'] is None:return
        audit=ui['snapshot']
        ui['compared']=None
        target=next(k for k,v in ui['names'].items() if v==ui['target'].get())
        f4=next((k for k,v in ui['names'].items() if v==ui['f4'].get()),None)
        try:compared=audit.comparison(target,f4)
        except ValueError as exc:
            ui['status'].set(str(exc));ui['status_label'].configure(foreground='#b3261e');ui['export'].configure(state='disabled');return
        ui['compared']=compared
        ui['status'].set('Źródła zweryfikowane po SHA. Macierz korzysta z wczytanych wykazów; przekątna to liczebność zbioru.')
        ui['status_label'].configure(foreground='#187546')
        ui['summary'].set(f"{compared['compared_source_name']}: {compared['compared_count']} fotografii. Wspólne z unią odniesienia: {compared['collision_count']}. Niewystępujące w niej: {compared['not_in_union_count']}. Zbiór nie jest porównywany z samym sobą.")
        ui['shared'].configure(text=f"Wspólne ({compared['collision_count']})");ui['unique'].configure(text=f"Poza odniesieniem ({compared['not_in_union_count']})")
        ui['limits'].set(('F4: wskazany przez użytkownika wykaz w odniesieniu. ' if f4 else 'F4: brak potwierdzonego wykazu — nie oceniono. ')+('MT/MZ: uwzględniono zweryfikowane źródła. ' if audit.training else 'MT/MZ: nie uwzględniono. ')+'Pretraining i podobne ujęcia poza zakresem.')
        ui['export'].configure(state='normal' if compared['reference_source_ids'] else 'disabled')
        if not compared['reference_source_ids']:ui['status'].set('Dodaj zbiór odniesienia lub uwzględnij zweryfikowane źródła MT/MZ.')
        self._comparison_list('collision_sha256')

    def _comparison_list(self,kind):
        ui=self.comparison_ui
        if ui and ui['snapshot'] and ui['compared']:
            try:ui['snapshot'].require_current()
            except ValueError:self._comparison_watch(schedule=False);return
            self._show_comparison_hashes(ui['compared'][kind],list(ui['snapshot'].sets))

    def _show_comparison_hashes(self,hashes,identities):
        ui=self.comparison_ui;ui['detail_token']+=1;ui['shown_ids']=identities
        ui['cases'].delete(*ui['cases'].get_children());ui['preview'].delete('all');ui['photo']=None
        ui['file_text'].configure(state='normal');ui['file_text'].delete('1.0','end');ui['file_text'].insert('end','Wybierz SHA. Pliki zostaną sprawdzone przed pokazaniem obrazu.');ui['file_text'].configure(state='disabled')
        for digest in hashes:ui['cases'].insert('', 'end',iid=digest,values=(digest,sum(digest in ui['snapshot'].sets[k] for k in identities)))

    def _comparison_cell(self,event):
        ui=self.comparison_ui
        if not ui or not ui['snapshot']:return
        row=ui['matrix'].identify_row(event.y);column=ui['matrix'].identify_column(event.x)
        if not row or not column:return
        other=row if column=='#0' else ui['matrix_ids'][int(column[1:])-1]
        try:hashes=ui['snapshot'].intersection(row,other)
        except ValueError:self._comparison_watch(schedule=False);return
        self._show_comparison_hashes(hashes,list(dict.fromkeys([row,other])))
        ui['status'].set(f"Wspólne: {ui['snapshot'].by_id[row]['name']} ↔ {ui['snapshot'].by_id[other]['name']}: {len(hashes)} SHA.")

    def _comparison_photo(self,_event=None):
        ui=self.comparison_ui
        if not ui or not ui['snapshot'] or not ui['cases'].selection():return
        if self.busy:
            ui['detail_token']+=1;self.root.after(80,self._comparison_photo);return
        digest=ui['cases'].selection()[0];audit=ui['snapshot'];ids=list(ui['shown_ids']);ui['detail_token']+=1;token=ui['detail_token']
        ui['preview'].delete('all');ui['photo']=None
        def work():
            try:
                rows=audit.locations(digest,ids);valid=next((r for r in rows if r['status']=='VERIFIED'),None);photo=None
                if valid:
                    data=audit.preview_bytes(valid['path'],digest)
                    with Image.open(io.BytesIO(data)) as im:photo=ImageOps.exif_transpose(im).convert('RGB');photo.thumbnail((550,300))
                return rows,photo,None
            except (ValueError,OSError) as exc:return [],None,str(exc)
        def done(result):
            if self.comparison_ui is not ui or token!=ui['detail_token']:return
            rows,photo,error=result
            ui['file_text'].configure(state='normal');ui['file_text'].delete('1.0','end')
            ui['file_text'].insert('end',error or '\n\n'.join(f"{r['source_name']}: {r['path'] or 'brak ścieżki'}\n{r['message']}" for r in rows));ui['file_text'].configure(state='disabled')
            if photo:
                photo.thumbnail((max(1,ui['preview'].winfo_width()),max(1,ui['preview'].winfo_height())))
                ui['photo']=ImageTk.PhotoImage(photo);ui['preview'].create_image(ui['preview'].winfo_width()//2,ui['preview'].winfo_height()//2,image=ui['photo'])
            self._comparison_watch(schedule=False)
        self._run(work,done)

    def _comparison_watch(self,*,schedule=True):
        ui=self.comparison_ui
        if not ui or not ui['window'].winfo_exists():return
        if ui['snapshot'] and not self.busy:
            status=ui['snapshot'].current_status()
            if not status['ok']:
                ui['stale']=True
                ui['status'].set(status['message']);ui['status_label'].configure(foreground='#b3261e');ui['export'].configure(state='disabled')
                ui['preview'].delete('all');ui['photo']=None;self._source_problem=status['message']
                self.warning_var.set(status['message']);self.warning_label.configure(foreground='#b3261e')
        if schedule:self.root.after(1200,self._comparison_watch)

    def _export_comparison(self):
        ui=self.comparison_ui
        if not ui or not ui['snapshot'] or self.busy:return
        try:ui['snapshot'].require_current()
        except ValueError:self._comparison_watch(schedule=False);return
        root=filedialog.askdirectory(parent=ui['window'],title='Folder dla nowego audytu i wykazów SHA')
        if not root:return
        audit=ui['snapshot'];compared=ui['compared']
        def work():
            try:return audit.export(root,compared['compared_source_id'],compared['f4']['source_id']),None
            except (OSError,ValueError) as exc:return None,str(exc)
        def done(result):
            if self.comparison_ui is not ui:return
            value,error=result
            if error:ui['status'].set('Zapis zablokowany: '+error);ui['status_label'].configure(foreground='#b3261e');ui['export'].configure(state='disabled')
            else:ui['status'].set('Zapisano nowy audyt i wykazy: '+value['directory']);ui['status_label'].configure(foreground='#187546');ui['last_export']=value
        self._run(work,done)


    def _project_configuration(self):
        catalogs={k:list(v) for k,v in self._catalogs.items()}
        catalogs[self.mode_var.get()]=list(self.buckets)
        return dict(source_dir=self.source_var.get(),output_dir=self.output_var.get(),packages=list(self.packages),
            experiment_contract=self.experiment_contract,contract_source=self.contract_source,
            local_training_scope=self.local_training_scope,exclusion_sources=list(self.exclusion_sources),source_labels=dict(self.source_labels),
            split_filter=[name for name,var in self.split_vars.items() if var.get()],selection_mode=self.mode_var.get(),
            catalogs=catalogs,target_text=self.target_var.get(),presentation_profile=self.presentation_profile,station_geometry=self.station_geometry)

    def _project_changed(self,*_args):
        if self._project_applying or not self.project or self.project.closed:return
        if self._project_job is None:self._project_job=self.root.after_idle(self._save_project_configuration)

    def _save_project_configuration(self):
        if self._project_job is not None:
            self.root.after_cancel(self._project_job);self._project_job=None
        if self._project_applying or not self.project or self.project.closed or self.project_problem:return
        self.project.update(self._project_configuration(),self.project_binding)

    def _apply_project(self,result):
        project,setup,problem=result
        self._project_applying=True
        try:
            if self._output_probe_job is not None:
                self.root.after_cancel(self._output_probe_job);self._output_probe_job=None
            self._stop_preview();self.session=None
            if self.comparison_ui:
                if self.comparison_ui['snapshot']:self.comparison_ui['snapshot'].close()
                self.comparison_ui['window'].destroy();self.comparison_ui=None
            self.project=project;self.project_binding=project.binding;self.project_problem=problem
            self._prepared_hint=bool(project.binding)
            self._output_probe_token+=1
            self.packages=setup['packages'];self.exclusion_sources=setup['exclusion_sources'];self.source_labels=setup['source_labels']
            self.experiment_contract=setup['experiment_contract'];self.local_training_scope=setup['local_training_scope'];self.contract_source=setup.get('contract_source')
            self.presentation_profile=setup['presentation_profile'];self._catalogs=setup['catalogs']
            self.station_geometry=setup.get('station_geometry')
            self.mode_var.set(setup['selection_mode']);self.buckets=list(self._catalogs[self.mode_var.get()])
            self.source_var.set(setup['source_dir']);self.output_var.set(setup['output_dir'])
            self._updating_target=True;self.target_var.set(setup['target_text']);self._updating_target=False
            self.target_error=''
            for name,var in self.split_vars.items():var.set(name in setup['split_filter'])
            self._source_problem='';self._exclusion_last_ok=None
            self.advanced.withdraw();self.notebook.select(self.setup)
            self.root.title('Sortownia — '+project.path.name.removesuffix(projects.SUFFIX))
            self._refresh()
            self.status_var.set(problem or ('Projekt otwarty. Materiał przygotowany — kontynuuj wybór; źródła zostaną sprawdzone przy wznowieniu.' if project.binding else 'Projekt otwarty. Ustawienia zapisują się automatycznie; fotografie nie zostały odczytane.'))
        finally:self._project_applying=False
        if not project.binding:self._output_changed()

    def _switch_project(self,operation):
        if self.busy:return
        self._cancel_output_probe()
        self._save_project_configuration()
        old=self.project;session=self.session
        def work():
            new=operation()
            try:
                setup,problem=new.configuration()
                if old:old.flush()
                if session:session.flush()
                self.project_store.remember(new)
                if session:session.close()
                if old:old.close(flush=False)
                return new,setup,problem
            except BaseException:
                new.close();raise
        self._run(work,self._apply_project)

    def new_project(self):
        self._switch_project(lambda:self.project_store.new(self.log.exception))

    def open_project(self):
        if self.busy:return
        path=filedialog.askopenfilename(parent=self.root,title="Otwórz projekt Sortowni",filetypes=[("Projekt Sortowni","*"+projects.SUFFIX)])
        if path and self.project and Path(path).absolute()==self.project.path:
            self.status_var.set("Ten projekt jest już otwarty.");return
        if path:self._switch_project(lambda:projects.Project.open(path,self.log.exception))

    def save_project_as(self):
        if self.busy or not self.project:return
        path=filedialog.asksaveasfilename(parent=self.root,title="Zapisz projekt jako",defaultextension=projects.SUFFIX,
            initialfile=self.project.path.name,filetypes=[("Projekt Sortowni","*"+projects.SUFFIX)])
        if not path:return
        self._cancel_output_probe()
        self._save_project_configuration();old=self.project
        def save():
            new=old.save_as(path,self.log.exception)
            try:self.project_store.remember(new)
            except BaseException:
                if new is not old:new.close()
                raise
            if new is not old:old.close(flush=False)
            return new
        def done(new):
            self.project=new;self.root.title('Sortownia — '+new.path.name.removesuffix(projects.SUFFIX))
            self.status_var.set('Zapisano projekt: '+str(new.path)+'. Sesja wyboru pozostała w tym samym folderze.')
        self._run(save,done)

    def _cancel_output_probe(self):
        self._output_probe_token+=1
        if self._output_probe_job is not None:
            self.root.after_cancel(self._output_probe_job);self._output_probe_job=None

    def _output_changed(self,*_args):
        if self._project_applying or self.session:return
        self.project_binding=None;self._prepared_hint=False;self.project_problem='';self._output_probe_token+=1
        if self._output_probe_job is not None:self.root.after_cancel(self._output_probe_job)
        token=self._output_probe_token;path=self.output_var.get()
        def start():
            self._output_probe_job=None
            def work():
                binding=None;setup=None;problem='';prepared=False
                if path.strip() and (Path(path)/'sorting_session.json').is_file():
                    prepared=True
                    # Only the two session metadata files; never a folder audit.
                    try:setup,binding=projects.session_metadata(path)
                    except (ValueError,OSError,KeyError,TypeError) as exc:
                        problem='Znaleziono sesję, ale nie można odczytać jej konfiguracji: '+str(exc)+'. Nie wykonano nowego skanu.'
                self.messages.put(('project_probe',token,path,prepared,setup,binding,problem))
            threading.Thread(target=work,daemon=True,name='sorter-project-metadata').start()
        self._output_probe_job=self.root.after(200,start)

    def _verify_project_setup(self):
        # Explicit preparation only. Autosave never calls these readers.
        if self.project:self.project.flush()
        if [read_package(p['path']) for p in self.packages]!=self.packages:
            raise ValueError('Pakiet modelu zmienił się od zapisu projektu. Wczytaj go ponownie w ustawieniach zaawansowanych.')
        if self.contract_source:
            from .packages import sha256_file
            if sha256_file(self.contract_source['path'])!=self.contract_source['sha256']:
                raise ValueError('Kontrakt zmienił się od zapisu projektu. Wczytaj właściwy kontrakt ponownie.')


def main(argv=None):
    import argparse
    parser=argparse.ArgumentParser(description='Sortownia — istniejący projekt i opcjonalny profil stanowiska Desktopu')
    parser.add_argument('--project');parser.add_argument('--station')
    args=parser.parse_args(argv)
    if args.station and not args.project:parser.error('--station wymaga --project')
    if args.project:
        from .desktop_bridge import configure_launch
        configure_launch(args.project,args.station)
    ui_style.enable_windows_dpi_awareness()
    root = tk.Tk()
    root.withdraw()  # First visible frame is already fitted to the work area.
    SorterApp(root)
    root.deiconify()
    root.mainloop()
