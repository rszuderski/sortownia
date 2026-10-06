import time
import tkinter as tk
from types import SimpleNamespace

from alpr_eval_sorter.core import SortingSession
from alpr_eval_sorter.ui import SorterApp


def drain(app):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        app.root.update()
        if not app.busy and app.messages.empty():
            return
        time.sleep(0.02)
    raise AssertionError("GUI worker did not finish")


def test_real_tk_window_hotkeys_counts_and_resume(tmp_path, candidates):
    root = tk.Tk()
    app = SorterApp(root)
    try:
        root.update()
        session = SortingSession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=["DAY", "NIGHT"])
        app._use_session(session)
        app._refresh()
        drain(app)
        assert root.winfo_exists()
        assert app.preview_image.size == (320, 180)
        assert app.canvas.winfo_height() > 300
        root.geometry("900x650")
        root.update()
        assert app.progress.winfo_rooty() + app.progress.winfo_height() <= root.winfo_rooty() + root.winfo_height()
        assert app.warning_label.winfo_ismapped()
        app.handle_key(SimpleNamespace(keysym="1", state=0, widget=app.canvas))
        drain(app)
        assert session.counts()["buckets"]["DAY"] == 1
        assert "DAY (1)" in app.bucket_buttons[0].cget("text")
        app.handle_key(SimpleNamespace(keysym="z", state=4, widget=app.canvas))
        drain(app)
        assert session.counts()["buckets"]["DAY"] == 0
        assert "DAY (0)" in app.bucket_buttons[0].cget("text")
        app.handle_key(SimpleNamespace(keysym="r", state=0, widget=app.canvas))
        drain(app)
        assert session.counts()["rejected"] == 1
        app.reset_session()
        app.resume()
        drain(app)
        assert app.session.counts()["rejected"] == 1
    finally:
        drain(app)
        app.close()


def test_typing_hotkeys_does_not_assign(tmp_path, candidates):
    root = tk.Tk()
    app = SorterApp(root)
    try:
        app._use_session(SortingSession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=["DAY"]))
        entry = tk.Entry(root)
        app.handle_key(SimpleNamespace(keysym="1", state=0, widget=entry))
        assert app.session.counts()["bucket"] == 0
    finally:
        app.close()
