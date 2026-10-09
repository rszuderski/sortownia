import time
import tkinter as tk
from types import SimpleNamespace

from alpr_eval_sorter.session import SortingSession
from alpr_eval_sorter.ui import SorterApp
from conftest import experiment_contract


def drain(app):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        if app._closed:
            return
        app.root.update()
        ready = not app.session or not app.session.pool or app.displayed_index == app.session.current_index
        if not app.busy and app.messages.empty() and app.display_job is None and app.resize_job is None and ready:
            return
        time.sleep(0.02)
    raise AssertionError("GUI worker did not finish")


def test_real_tk_window_hotkeys_counts_and_resume(tmp_path, candidates):
    root = tk.Tk()
    app = SorterApp(root)
    try:
        root.update()
        session = SortingSession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=["DAY", "NIGHT"],
                                       experiment_contract=experiment_contract(candidates[1]))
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
        assert app.copy_button.winfo_rooty() + app.copy_button.winfo_height() < app.progress.winfo_rooty()
        app.handle_key(SimpleNamespace(keysym="1", state=0, widget=app.canvas))
        drain(app)
        assert session.counts()["buckets"]["DAY"] == 1
        assert session.position == 0
        assert not (session.output / "DAY").exists()
        badge = next(item for item in app.canvas.find_withtag("badge") if app.canvas.type(item) == "text")
        assert app.canvas.itemcget(badge, "text") == "DAY"
        assert "DAY (1)" in app.bucket_buttons[0].cget("text")
        app.handle_key(SimpleNamespace(keysym="Down", state=0, widget=app.canvas))
        drain(app)
        assert session.position == 1
        app.handle_wheel(SimpleNamespace(delta=120, num=None))
        drain(app)
        assert session.position == 0 and session.current["bucket_name"] == "DAY"
        app.handle_key(SimpleNamespace(keysym="z", state=4, widget=app.canvas))
        drain(app)
        assert session.counts()["buckets"]["DAY"] == 0
        assert "DAY (0)" in app.bucket_buttons[0].cget("text")
        app.handle_key(SimpleNamespace(keysym="2", state=0, widget=app.canvas))
        app.handle_key(SimpleNamespace(keysym="r", state=0, widget=app.canvas))
        drain(app)
        assert session.current["bucket_name"] == ""
        assert session.position == 0
        app.assign("DAY")
        app.next_button.invoke()
        drain(app)
        app.reset_session()
        drain(app)
        app.resume()
        drain(app)
        assert app.session.position == 1
        assert app.session.counts()["buckets"]["DAY"] == 1
        app.copy_button.invoke()
        drain(app)
        assert app.session.counts()["copied"] == 1
        assert len(list((app.session.output / "DAY").glob("*.png"))) == 1
        assert app.session.counts()["unlabeled"] == 1
    finally:
        drain(app)
        app.close()
        drain(app)


def test_typing_hotkeys_does_not_assign(tmp_path, candidates):
    root = tk.Tk()
    app = SorterApp(root)
    try:
        app._use_session(SortingSession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=["DAY"]))
        entry = tk.Entry(root)
        app.handle_key(SimpleNamespace(keysym="1", state=0, widget=entry))
        assert app.session.counts()["labeled"] == 0
    finally:
        app.close()
        drain(app)


def test_zero_key_is_tenth_bucket_and_mouse_labeling(tmp_path, candidates):
    root = tk.Tk()
    app = SorterApp(root)
    try:
        names = [f"Koszyk{i}" for i in range(1, 11)]
        app._use_session(SortingSession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=names))
        app._refresh()
        drain(app)
        app.handle_key(SimpleNamespace(keysym="0", state=0, widget=app.canvas))
        assert app.session.current["bucket_name"] == "Koszyk10"
        assert app.bucket_buttons[9].cget("text") == "0. Koszyk10 (1)"
        app.bucket_buttons[0].invoke()
        assert app.session.current["bucket_name"] == "Koszyk1"
        app.clear_button.invoke()
        assert app.session.current["bucket_name"] == ""
        assert not app.busy
    finally:
        app.close()
        drain(app)


def test_pending_preview_does_not_block_navigation_or_label_wrong_image(tmp_path, candidates):
    import threading
    from alpr_eval_sorter.preview import PreviewCache

    root = tk.Tk()
    app = SorterApp(root)
    entered, release = threading.Event(), threading.Event()
    try:
        session = SortingSession.scan(candidates[0], tmp_path / "output", [candidates[1]], buckets=["DAY"])
        app._use_session(session)
        app.preview_cache.stop()
        def slow_source(index):
            if index == 2:
                entered.set()
                release.wait(4)
            return session.preview_source(index)
        epoch = app.preview_epoch
        app.preview_cache = PreviewCache(slow_source, lambda index: app.messages.put(("preview", epoch, index)))
        app._refresh()
        drain(app)
        assert entered.wait(2)
        app.navigate(1)
        app.assign("DAY")  # old picture still visible until the next Tk frame
        assert session.counts()["labeled"] == 0
        root.update()
        assert not app.busy and app.preview_image is None
        app.navigate(-1)
        drain(app)
        assert session.position == 0 and app.preview_image is not None
        app.assign("DAY")
        assert session.current["bucket_name"] == "DAY"
        assert app.position_scale.bindtags()[0] == "SorterKeys"
    finally:
        release.set()
        app.close()
        drain(app)
