"""Appearance of the existing Sorter windows, matching Desktop's TV presenter.

Visual reference: auto_annotation_tool/gui/photo_presentation_layout.py.
Kept local so the standalone Sorter does not import the Desktop or its models.
Configure once per Sorter Tk interpreter; no project or photograph access.
"""
import sys
from tkinter import ttk

BG = "#f1f4f3"
CARD = "#ffffff"
TEXT = "#182b25"
MUTED = "#586b63"
ACCENT = "#22684f"
PREVIEW = "#e7ede9"
BORDER = "#c7d0cb"
BUTTON = "#eef1ef"
HOVER = "#e3e9e5"
PRESSED = "#d9e1dc"
SELECTION = "#dde8e1"
DISABLED = "#8b9790"
FONT = ("Segoe UI", 10)


class Tooltip:
    """Small, nonmodal description; no focus/grab and no project state."""
    def __init__(self,widget,text):
        self.widget=widget;self.text=text;self.job=None;self.window=None
        widget.bind('<Enter>',self.arm,add='+');widget.bind('<FocusIn>',self.arm,add='+')
        for event in ('<Leave>','<ButtonPress>','<FocusOut>','<Destroy>'):widget.bind(event,self.hide,add='+')
    def arm(self,_=None):
        self.hide();self.job=self.widget.after(550,self.show)
    def hide(self,_=None):
        import tkinter as tk
        try:
            if self.job:self.widget.after_cancel(self.job)
            if self.window:self.window.destroy()
        except tk.TclError:pass
        self.job=self.window=None
    def show(self):
        import tkinter as tk
        self.job=None
        if not self.widget.winfo_exists() or not self.widget.winfo_ismapped():return
        text=self.text() if callable(self.text) else self.text
        if not text:return
        self.window=tk.Toplevel(self.widget);self.window.withdraw();self.window.overrideredirect(True)
        ttk.Label(self.window,text=text,padding=(8,5),wraplength=570,relief='solid',borderwidth=1).pack()
        self.window.update_idletasks()
        left,top,right,bottom=window_area(self.widget)[0]
        x=min(self.widget.winfo_rootx(),right-self.window.winfo_reqwidth()-4)
        y=self.widget.winfo_rooty()+self.widget.winfo_height()+4
        if y+self.window.winfo_reqheight()>bottom:y=self.widget.winfo_rooty()-self.window.winfo_reqheight()-4
        self.window.geometry(f'{max(left,x):+d}{max(top,y):+d}');self.window.deiconify()


def icon_button(parent,text,command,tip,**kwargs):
    button=ttk.Button(parent,text=text,command=command,style='Sorter.Tool.TButton',**kwargs)
    button.tooltip=Tooltip(button,tip)
    return button


def toolbar_width(toolbar):
    total=0
    for child in toolbar.winfo_children():
        if child.winfo_manager()!='pack':continue
        pad=child.pack_info().get('padx',0)
        total+=child.winfo_reqwidth()+(sum(map(int,pad)) if isinstance(pad,tuple) else 2*int(pad))
    return total


def elide(text,width,font):
    """Keep one UI line. Full text remains available in the tooltip."""
    if font.measure(text)<=width:return text
    lo,hi=0,len(text)
    while lo<hi:
        mid=(lo+hi+1)//2
        if font.measure(text[:mid]+'…')<=width:lo=mid
        else:hi=mid-1
    return text[:lo]+'…' if width>font.measure('…') else ''


class CompactLabel(ttk.Label):
    def __init__(self,parent,variable,*,details=None,**kwargs):
        from tkinter import font
        super().__init__(parent,width=1,**kwargs)
        self.variable=variable;self.face=font.Font(root=self,font=ttk.Style(self).lookup(kwargs.get('style','TLabel'),'font'))
        self.last=None;self.bind('<Configure>',self.refresh)
        self.trace=variable.trace_add('write',self.refresh)
        self.tooltip=Tooltip(self,details or variable.get)
        self.bind('<Destroy>',self.dispose,add='+')
    def refresh(self,*_):
        value=' '.join(self.variable.get().splitlines());width=max(1,self.winfo_width()-4)
        key=(value,width)
        if key!=self.last:self.configure(text=elide(value,width,self.face));self.last=key
    def dispose(self,event):
        if event.widget is self:self.variable.trace_remove('write',self.trace)


def physical_pixel_mapping(canvas):
    """Read-only native window proof; no screenshot or screen automation."""
    if sys.platform!='win32':return {'verified':False,'reason':'WINDOWS_REQUIRED'}
    import ctypes as c
    from ctypes import wintypes as w
    user=c.WinDLL('user32',use_last_error=True)
    user.GetWindowDpiAwarenessContext.argtypes=[w.HWND];user.GetWindowDpiAwarenessContext.restype=c.c_void_p
    user.GetAwarenessFromDpiAwarenessContext.argtypes=[c.c_void_p];user.GetAwarenessFromDpiAwarenessContext.restype=c.c_int
    user.GetClientRect.argtypes=[w.HWND,c.POINTER(w.RECT)]
    hwnd=canvas.winfo_id();rect=w.RECT();user.GetClientRect(hwnd,c.byref(rect))
    awareness=user.GetAwarenessFromDpiAwarenessContext(user.GetWindowDpiAwarenessContext(hwnd))
    actual=[rect.right-rect.left,rect.bottom-rect.top];tk_size=[canvas.winfo_width(),canvas.winfo_height()]
    return dict(verified=awareness==2 and actual==tk_size,awareness=awareness,physical_client=actual,tk_canvas=tk_size)


class ImagePane:
    """Full-resolution in-memory photograph; only its viewport is rasterized."""
    def __init__(self,parent,title,*,navigate=None,full=None):
        import tkinter as tk
        self.frame=ttk.Frame(parent);self.image=None;self.photo=None;self.scale=None;self.pan=None;self.drag=None;self.job=None
        self.caption=tk.StringVar(value=title);self.title=title;self.pixel_box=None;self.size_var=tk.StringVar(value='—')
        tools=self.tools=ttk.Frame(self.frame);tools.pack(fill='x')
        heading=ttk.Label(tools,text=title,style='Sorter.Small.TLabel');heading.pack(side='left',padx=(3,5))
        Tooltip(heading,self.caption.get)
        for text,command,tip in [('↔',lambda:self.zoom(None),'Dopasuj całą klatkę'),('1:1',lambda:self.zoom(1),'Jeden piksel obrazu na jeden fizyczny piksel ekranu'),
                                 ('−',lambda:self.step(.8),'Pomniejsz klatkę (Ctrl + rolka)'),('+',lambda:self.step(1.25),'Powiększ klatkę (Ctrl + rolka)')]:
            icon_button(tools,text,command,tip,width=3).pack(side='left',padx=1)
        if full:icon_button(tools,'⛶',full,'Pełny obszar obrazu; Esc przywraca oba podglądy',width=3).pack(side='right')
        ttk.Label(tools,textvariable=self.size_var,style='Sorter.Small.TLabel').pack(side='right',padx=4)
        self.canvas=tk.Canvas(self.frame,background=PREVIEW,highlightthickness=0,width=300,height=300);self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',self.schedule)
        self.canvas.bind('<Button-1>',self.start_drag);self.canvas.bind('<B1-Motion>',self.move_drag)
        for event in ('<MouseWheel>','<Button-4>','<Button-5>'):
            self.canvas.bind(event,lambda e:self.wheel(e,navigate))
        self.frame.bind('<Destroy>',self.dispose,add='+')
    def set(self,image=None,message=''):
        self.image=image;self.pan=None;self.caption.set(message)
        self.size_var.set(f'{image.width}×{image.height}' if image is not None else '—');self.schedule()
    def zoom(self,value):self.scale=value;self.pan=None;self.schedule()
    def step(self,factor):
        scale=self.scale or (min(self.canvas.winfo_width()/self.image.width,self.canvas.winfo_height()/self.image.height) if self.image else 1)
        self.zoom(max(.05,min(8,scale*factor)))
    def wheel(self,event,navigate):
        if event.state&4:self.step(1.25 if getattr(event,'delta',0)>0 or getattr(event,'num',0)==4 else .8);return 'break'
        if navigate:return navigate(event)
    def start_drag(self,event):
        if self.image:self.drag=(event.x,event.y,*(self.pan or (0,0)))
    def move_drag(self,event):
        if self.image and self.drag and self.scale:
            x,y,px,py=self.drag;self.pan=(px+(x-event.x)/self.scale,py+(y-event.y)/self.scale);self.schedule()
    def schedule(self,_event=None):
        if self.job:self.frame.after_cancel(self.job)
        self.job=self.frame.after(20,self.render)
    def render(self):
        from PIL import Image,ImageTk
        self.job=None;self.canvas.delete('all');w,h=max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
        self.pixel_box=None
        if self.image is None:
            self.photo=None;self.canvas.create_text(w//2,h//2,text='Brak klatki',fill=MUTED);return
        iw,ih=self.image.size;scale=self.scale or min(1,w/iw,h/ih)
        vw,vh=min(iw,max(1,int(w/scale))),min(ih,max(1,int(h/scale)))
        px,py=self.pan or ((iw-vw)/2,(ih-vh)/2)
        px,py=max(0,min(int(px),iw-vw)),max(0,min(int(py),ih-vh));self.pan=(px,py)
        self.pixel_box=(px,py,px+vw,py+vh);raster=self.image.crop(self.pixel_box)
        if scale!=1:raster=raster.resize((max(1,round(vw*scale)),max(1,round(vh*scale))),Image.Resampling.LANCZOS)
        self.photo=ImageTk.PhotoImage(raster);self.canvas.create_image(w//2,h//2,image=self.photo)
        if scale==1 and not physical_pixel_mapping(self.canvas)['verified']:
            self.canvas.create_text(8,8,anchor='nw',text='1:1: mapowanie fizyczne niepotwierdzone',fill=TEXT,tags='dpi')
    def dispose(self,event):
        if event.widget is self.frame and self.job:
            self.frame.after_cancel(self.job);self.job=None


def enable_windows_dpi_awareness():
    """Physical image pixels even after moving this native window to another DPI."""
    if sys.platform != "win32":return
    import ctypes
    try:
        user=ctypes.WinDLL('user32',use_last_error=True)
        user.SetProcessDpiAwarenessContext.argtypes=[ctypes.c_void_p]
        user.SetProcessDpiAwarenessContext.restype=ctypes.c_int
        if user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):return
        if ctypes.get_last_error()==5:return  # A host set the policy; never override it.
    except (AttributeError,OSError):pass
    try:
        result = ctypes.windll.shcore.SetProcessDpiAwareness(1)
        if result == 0 or result & 0xffffffff == 0x80070005:return
    except (AttributeError, OSError):pass
    try:ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):pass


def window_area(window, parent=None):
    """Current monitor's work area and window decorations, in Tk's DPI domain."""
    if sys.platform == "win32":
        import ctypes as c
        from ctypes import wintypes as w
        class MonitorInfo(c.Structure):
            _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]
        user = c.WinDLL("user32", use_last_error=True)
        user.GetAncestor.argtypes = [w.HWND, w.UINT];user.GetAncestor.restype = w.HWND
        user.MonitorFromWindow.argtypes = [w.HWND, w.DWORD];user.MonitorFromWindow.restype = w.HANDLE
        user.GetMonitorInfoW.argtypes = [w.HANDLE, c.POINTER(MonitorInfo)]
        user.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
        user.GetClientRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
        hwnd = user.GetAncestor(window.winfo_id(), 2)
        anchor = user.GetAncestor((parent or window).winfo_id(), 2)
        info = MonitorInfo();info.size = c.sizeof(info)
        outer, client = w.RECT(), w.RECT()
        if (user.GetMonitorInfoW(user.MonitorFromWindow(anchor, 2), c.byref(info))
                and user.GetWindowRect(hwnd, c.byref(outer)) and user.GetClientRect(hwnd, c.byref(client))):
            return ((info.work.left, info.work.top, info.work.right, info.work.bottom),
                    (max(0, outer.right-outer.left-client.right), max(0, outer.bottom-outer.top-client.bottom)))
    return (0, 0, window.winfo_screenwidth(), window.winfo_screenheight()), (16, 40)


def fit_window(window, width, height, *, minimum=(900, 650), parent=None):
    """Bound and centre the existing window; never change the photo/TV raster."""
    window.update_idletasks()
    (left, top, right, bottom), (border_w, border_h) = window_area(window, parent)
    # Fixed pixel minima from a 96-DPI layout otherwise allow fonts/buttons to
    # be cropped at 125/150%. The monitor still caps both minima and the size.
    scale = max(1.0, float(window.tk.call("tk", "scaling"))*72/96)
    minimum = tuple(round(value*scale) for value in minimum)
    width = min(max(width, minimum[0]), max(1, right-left-border_w-24))
    height = min(max(height, minimum[1]), max(1, bottom-top-border_h-24))
    x = left + max(0, (right-left-width-border_w)//2)
    y = top + max(0, (bottom-top-height-border_h)//2)
    window.minsize(min(minimum[0], width), min(minimum[1], height))
    window.geometry(f"{width}x{height}{x:+d}{y:+d}")


def configure(root):
    style = ttk.Style(root)
    # Native Windows themes ignore custom button backgrounds. This interpreter
    # belongs only to the Sorter; the Desktop theme is never changed.
    style.theme_use("clam")
    root.configure(background=BG)
    style.configure(".", font=FONT, background=CARD, foreground=TEXT)
    style.configure("TFrame", background=CARD, borderwidth=0, relief="flat")
    style.configure("Sorter.Shell.TFrame", background=BG)
    style.configure("TLabel", background=CARD, foreground=TEXT, font=FONT)
    style.configure("Sorter.Title.TLabel", background=BG, font=("Segoe UI", 11, "bold"))
    style.configure("Sorter.Shell.TLabel", background=BG, foreground=MUTED)
    style.configure("Sorter.Section.TLabel", font=("Segoe UI", 11, "bold"))
    style.configure('Sorter.Small.TLabel',font=('Segoe UI',9),foreground=MUTED)
    style.configure('Sorter.Horizontal.TPanedwindow',background=BORDER)
    style.configure('Sash',sashthickness=7)
    style.configure("TLabelframe", background=CARD, bordercolor=BORDER, borderwidth=1, relief="solid")
    style.configure("TLabelframe.Label", background=CARD, foreground=TEXT, font=("Segoe UI", 10, "bold"))

    style.configure("TButton", background=BUTTON, foreground=TEXT, font=FONT,
                    borderwidth=1, padding=(10, 6), bordercolor=BORDER,
                    lightcolor=BUTTON, darkcolor=BUTTON, focuscolor=TEXT)
    style.map("TButton", background=[("pressed", PRESSED), ("active", HOVER), ("!disabled", BUTTON)],
              foreground=[("disabled", DISABLED), ("!disabled", TEXT)],
              bordercolor=[("focus", TEXT), ("!focus", BORDER)],
              lightcolor=[("!disabled", BUTTON)], darkcolor=[("!disabled", BUTTON)])
    style.configure('Sorter.Tool.TButton',font=('Segoe UI',9),padding=(4,2))
    style.configure('Sorter.Tool.TCheckbutton',font=('Segoe UI',9),padding=(3,2))
    style.configure('Sorter.Tool.TCombobox',font=('Segoe UI',9),padding=2)
    style.configure('Sorter.Tool.TMenubutton',font=('Segoe UI',9),padding=(6,2))
    style.configure("TMenubutton", background=BUTTON, foreground=TEXT, font=FONT,
                    padding=(10, 6), borderwidth=1, bordercolor=BORDER)
    style.map("TMenubutton", background=[("active", HOVER), ("!disabled", BUTTON)],
              foreground=[("disabled", DISABLED), ("!disabled", TEXT)])
    # The existing main action in each stage matches the presenter's green CTA.
    style.configure("Copy.TButton", background=ACCENT, foreground="white",
                    font=("Segoe UI", 11, "bold"), padding=(22, 12),
                    borderwidth=0, relief="flat", focuscolor="white")
    style.map("Copy.TButton", background=[("disabled", ACCENT), ("pressed", "#194e3c"),
                                          ("active", "#194e3c"), ("!disabled", ACCENT)],
              foreground=[("disabled", "#b7c8bf"), ("!disabled", "white")],
              bordercolor=[("!disabled", ACCENT)], lightcolor=[("!disabled", ACCENT)],
              darkcolor=[("!disabled", ACCENT)])
    style.configure('Sorter.Copy.TButton',font=('Segoe UI',9,'bold'),padding=(8,3))
    style.map('Sorter.Copy.TButton',background=[('pressed','#194e3c'),('active','#194e3c'),('!disabled',ACCENT)],
              foreground=[('!disabled','white')])
    for kind in ("TCheckbutton", "TRadiobutton"):
        style.configure(kind, background=CARD, foreground=TEXT, font=FONT, padding=(2, 4))
        style.map(kind, background=[("active", BUTTON), ("!active", CARD)],
                  foreground=[("disabled", DISABLED), ("!disabled", TEXT)],
                  indicatorbackground=[("disabled", BUTTON), ("!disabled", CARD)],
                  indicatorforeground=[("disabled", DISABLED), ("!disabled", ACCENT)])
    for kind in ("TEntry", "TCombobox"):
        style.configure(kind, font=FONT, padding=5, borderwidth=1,
                        fieldbackground=CARD, foreground=TEXT)
        style.map(kind, fieldbackground=[("readonly", CARD), ("!disabled", CARD)],
                  foreground=[("disabled", DISABLED), ("!disabled", TEXT)],
                  bordercolor=[("focus", TEXT), ("!focus", BORDER)],
                  selectbackground=[("!disabled", SELECTION)], selectforeground=[("!disabled", TEXT)])
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 2, 0, 0))
    style.configure("TNotebook.Tab", background=BG, foreground=MUTED, font=FONT,
                    padding=(10, 4), borderwidth=0, bordercolor=BORDER)
    style.map("TNotebook.Tab", background=[("selected", CARD), ("active", HOVER)],
              foreground=[("selected", ACCENT), ("!selected", MUTED)])
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                    font=FONT, rowheight=28, borderwidth=1, bordercolor=BORDER)
    style.map("Treeview", background=[("selected", SELECTION)], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background=BUTTON, foreground=TEXT,
                    font=("Segoe UI", 10, "bold"), padding=(8, 6), relief="flat")
    style.map("Treeview.Heading", background=[("active", HOVER)])
    for orient in ("Horizontal", "Vertical"):
        style.configure(orient + ".TScrollbar", background=BORDER, troughcolor=CARD,
                        bordercolor=CARD, lightcolor=BORDER, darkcolor=BORDER,
                        arrowcolor=MUTED, arrowsize=12, borderwidth=0)
        style.map(orient + ".TScrollbar", background=[("active", DISABLED)])
    style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PREVIEW,
                    borderwidth=0, lightcolor=ACCENT, darkcolor=ACCENT, thickness=5)
    style.configure("Horizontal.TScale", background=BUTTON, troughcolor=PREVIEW, bordercolor=BORDER)

    # Existing Tk dialogs and widgets (including future Toplevels) share the
    # same surfaces. Explicit photo/board rendering colours remain untouched.
    for kind in ("Toplevel", "Frame", "Label", "Canvas", "Text", "Listbox"):
        root.option_add("*" + kind + ".background", CARD)
    # Do not set *Font globally: a Tk option can override ttk's title style.
    for kind in ("Label", "Text", "Listbox", "Entry", "Button", "Menu"):
        root.option_add("*" + kind + ".font", FONT)
    for kind in ("Label", "Text", "Listbox", "Entry", "Button", "Menu"):
        root.option_add("*" + kind + ".foreground", TEXT)
    for kind in ("Text", "Listbox", "Entry"):
        root.option_add("*" + kind + ".selectBackground", SELECTION)
        root.option_add("*" + kind + ".selectForeground", TEXT)
        root.option_add("*" + kind + ".highlightBackground", BORDER)
        root.option_add("*" + kind + ".highlightColor", ACCENT)
    for kind in ("Button", "Menu"):
        root.option_add("*" + kind + ".background", BUTTON)
        root.option_add("*" + kind + ".activeBackground", HOVER)
        root.option_add("*" + kind + ".activeForeground", TEXT)
        root.option_add("*" + kind + ".font", FONT)
