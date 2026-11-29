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


def enable_windows_dpi_awareness():
    """Match Desktop startup: system DPI, before creating this process's Tk."""
    if sys.platform != "win32":return
    import ctypes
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
    style.configure("Sorter.Title.TLabel", background=BG, font=("Segoe UI", 18, "bold"))
    style.configure("Sorter.Shell.TLabel", background=BG, foreground=MUTED)
    style.configure("Sorter.Section.TLabel", font=("Segoe UI", 11, "bold"))
    style.configure("TLabelframe", background=CARD, bordercolor=BORDER, borderwidth=1, relief="solid")
    style.configure("TLabelframe.Label", background=CARD, foreground=TEXT, font=("Segoe UI", 10, "bold"))

    style.configure("TButton", background=BUTTON, foreground=TEXT, font=FONT,
                    borderwidth=1, padding=(10, 6), bordercolor=BORDER,
                    lightcolor=BUTTON, darkcolor=BUTTON, focuscolor=TEXT)
    style.map("TButton", background=[("pressed", PRESSED), ("active", HOVER), ("!disabled", BUTTON)],
              foreground=[("disabled", DISABLED), ("!disabled", TEXT)],
              bordercolor=[("focus", TEXT), ("!focus", BORDER)],
              lightcolor=[("!disabled", BUTTON)], darkcolor=[("!disabled", BUTTON)])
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
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 8, 0, 0))
    style.configure("TNotebook.Tab", background=BG, foreground=MUTED, font=FONT,
                    padding=(14, 9), borderwidth=0, bordercolor=BORDER)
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
