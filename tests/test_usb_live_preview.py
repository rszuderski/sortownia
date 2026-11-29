"""Native Tk viewport and stale-result regression; synthetic fixtures only."""
import copy
import hashlib
import io
import json
import time
from types import SimpleNamespace as NS
from PIL import Image


def test_native_two_panes_physical_pixels_stale_frame_and_keyboard(tmp_path,candidates,monkeypatch):
    monkeypatch.delenv('ALPR_DESKTOP_USB_PREVIEW',raising=False)
    from alpr_eval_sorter import ui_style
    ui_style.enable_windows_dpi_awareness()
    import tkinter as tk
    from conftest import experiment_contract
    from alpr_eval_sorter.session import SortingSession
    from alpr_eval_sorter.ui import SorterApp
    from test_camera_preview import wait_for
    source,package=candidates
    session=SortingSession.scan(source,tmp_path/'test_selection',[package],selection_mode='multilabel',experiment_contract=experiment_contract(package))
    root=tk.Tk();root.withdraw();app=SorterApp(root)
    try:
        app._use_session(session);app._refresh();root.title('TEST ONLY — viewport USB');root.deiconify()
        wait_for(lambda:app.preview_image is not None,root)
        before=copy.deepcopy(session.draft['labels']);revision=session.draft['revision']
        image=Image.linear_gradient('L').resize((1080,1440)).convert('RGB')
        gen=app.live.generation;meta=dict(source_sha256=session.current['candidate_sha256'],source_to_qualified_ms=100)
        app._live_message(('usb_frame',meta,image,gen-1));assert app.camera_pane.image is None
        app._live_message(('usb_frame',meta,image,gen));assert app.camera_pane.image is image
        app.preview_mode_var.set('Oryginał');app.preview_pixel_var.set(True);app._preview_view_changed()
        app.camera_pane.zoom(1);root.update();app.camera_pane.render()
        left=ui_style.physical_pixel_mapping(app.canvas);right=ui_style.physical_pixel_mapping(app.camera_pane.canvas)
        assert left['verified'] and right['verified']
        x,y,r,b=app.camera_pane.pixel_box
        assert (app.camera_pane.photo.width(),app.camera_pane.photo.height())==(r-x,b-y)
        assert tuple(map(int,root.tk.call(str(app.camera_pane.photo),'get',7,9)))==image.getpixel((x+7,y+9))
        original=app.preview_pixel_box
        app.camera_pane.step(1.25);app.camera_pane.render();assert app.preview_pixel_box==original
        old_width=app.camera_pane.canvas.winfo_width();app._full_panel('right');root.update()
        assert app.camera_pane.canvas.winfo_width()>old_width*1.5
        app._full_panel(None);root.update();assert app.source_panel.winfo_ismapped() and app.selection_side.winfo_ismapped()
        assert session.draft['labels']==before and session.draft['revision']==revision
        started=time.perf_counter();app.handle_key(NS(keysym='space',state=0,widget=app.camera_pane.canvas));key_ms=(time.perf_counter()-started)*1000
        assert session.current['selected'];app.undo();assert session.draft['labels']==before
        app._live_message(('usb_state',dict(connected=False,message='Odłączono USB — wybór zachowany.'),gen))
        assert app.camera_pane.image is None and session.draft['labels']==before
        (tmp_path/'native_viewports.json').write_text(json.dumps(dict(left=left,right=right,key_ms=key_ms),indent=2))
    finally:
        app.close();wait_for(lambda:app._closed,root)
