"""Focused native UI checks; private fixtures, never the FINAL500 material."""
import copy
import time
from types import SimpleNamespace as NS
import pytest
from PIL import Image


def pump(root,seconds=.12):
    until=time.monotonic()+seconds
    while time.monotonic()<until:root.update();time.sleep(.003)


def create_app(tmp_path,candidates,mode):
    from alpr_eval_sorter import ui_style
    ui_style.enable_windows_dpi_awareness()
    import tkinter as tk
    from conftest import experiment_contract
    from alpr_eval_sorter.session import SortingSession
    from alpr_eval_sorter.ui import SorterApp
    from test_camera_preview import wait_for
    source,package=candidates
    session=SortingSession.scan(source,tmp_path/'selection',[package],selection_mode=mode,
        experiment_contract=experiment_contract(package),**({'buckets':['DAY','NIGHT']} if mode=='buckets' else {}))
    root=tk.Tk();root.withdraw();app=SorterApp(root,project_home=tmp_path/'projects')
    app._use_session(session);app._refresh();root.deiconify();root.title('TEST UI — syntetyczne fotografie')
    wait_for(lambda:app.preview_image is not None,root);pump(root)
    wait_for(lambda:all(app.preview_cache.get(i,'original',native=True) is not None for i in session.pool),root)
    return root,app,session


def close(root,app):
    from test_camera_preview import wait_for
    app.close();wait_for(lambda:app._closed,root)


def test_photo_area_splitters_full_view_and_compact_information(tmp_path,candidates,monkeypatch):
    monkeypatch.delenv('ALPR_DESKTOP_USB_PREVIEW',raising=False)
    root,app,session=create_app(tmp_path,candidates,'multilabel')
    try:
        original=copy.deepcopy(session.draft);baseline_counts=session.counts()
        root.geometry('1240x830+20+40');pump(root)
        assert app.heading.winfo_height()<45
        assert app.canvas.winfo_height()>.7*root.winfo_height()
        assert app.canvas.winfo_height()==app.camera_pane.canvas.winfo_height()
        assert app.canvas.winfo_rooty()==app.camera_pane.canvas.winfo_rooty()
        assert 'Dostępne:' in app.stats_var.get() and 'Wybrane:' in app.stats_var.get()
        assert '\n' not in app.stats_var.get() and 'Wykluczone:' not in app.stats_var.get()
        assert not app.status_row.winfo_ismapped() and not app.progress.winfo_ismapped()
        photo_width=app.photo_area.winfo_width()
        app.photo_area.sashpos(0,round(photo_width*.6));app._remember_sashes();pump(root)
        chosen=app.photo_area.sashpos(0)
        app.workspace.sashpos(0,app.workspace.winfo_width()-190);app._remember_sashes();pump(root)
        app._full_panel('right');pump(root)
        assert not app.source_panel.winfo_ismapped() and not app.selection_side.winfo_ismapped()
        app._full_panel(None);pump(root)
        assert app.source_panel.winfo_ismapped() and app.selection_side.winfo_ismapped()
        assert len(app.photo_area.panes())==2 and len(app.workspace.panes())==2
        expanded=app.photo_area.winfo_width();app._toggle_features();pump(root)
        assert not app.selection_side.winfo_ismapped() and app.photo_area.winfo_width()>expanded
        app._toggle_features();pump(root)
        assert app.selection_side.winfo_ismapped()
        # Even an extreme drag leaves image controls reachable after release.
        app.photo_area.sashpos(0,10);app._remember_sashes();pump(root)
        for toolbar in (app.source_tools,app.camera_pane.tools):
            for child in toolbar.winfo_children():
                if child.winfo_manager()=='pack':
                    assert child.winfo_x()>=0 and child.winfo_x()+child.winfo_width()<=toolbar.winfo_width()
        assert session.draft==original and session.counts()==baseline_counts
        app.show_excluded();pump(root)
        import tkinter as tk
        from tkinter import ttk
        window=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel) and w.title()=='Wykluczone fotografie — powody')
        summary=next(w for w in window.winfo_children() if isinstance(w,ttk.Label))
        text=root.getvar(summary.cget('textvariable'))
        assert f"Łącznie: {baseline_counts['total']}" in text and 'Wykluczone:' in text and '\n' in text
        window.destroy()
        app.draft_status_var.set('Błąd zapisu szkicu — ponów zapis')
        root.update_idletasks()
        assert app.status_row.winfo_ismapped() and app.alert_var.get().startswith('Błąd zapisu')
    finally:close(root,app)


@pytest.mark.parametrize('mode',['multilabel','buckets'])
def test_hidden_features_keep_keys_and_layout_uses_no_source_checks(tmp_path,candidates,monkeypatch,mode):
    monkeypatch.delenv('ALPR_DESKTOP_USB_PREVIEW',raising=False)
    root,app,session=create_app(tmp_path,candidates,mode)
    try:
        from alpr_eval_sorter import exclusions
        def no_io(*_a,**_k):raise AssertionError('Layout triggered source I/O')
        monkeypatch.setattr(exclusions,'stamp',no_io);monkeypatch.setattr(exclusions,'verify',no_io)
        monkeypatch.setattr(session,'_source_bytes',no_io)
        before=copy.deepcopy(session.draft['labels']);counts=session.counts();current=session.current_index
        app._toggle_features();pump(root);assert not app.selection_side.winfo_ismapped()
        key=lambda name,state=0:app.handle_key(NS(keysym=name,state=state,widget=app.canvas))
        if mode=='multilabel':
            key('space');assert session.current['selected']
            key('1');assert session.classification_names[0] in session.current['tags']
            key('z',4);assert not session.current['tags']
            key('z',4);assert not session.current['selected']
        else:
            key('1');assert session.draft['labels']
            key('z',4)
        assert session.draft['labels']==before
        app._toggle_features();pump(root)
        app.view_choice_var.set('Oryg.');app._choose_preview_view()
        assert app.preview_mode_var.get()=='Oryginał'
        app._zoom_left(1);app._render_preview()
        x,y,r,b=app.preview_pixel_box
        assert (app.preview_photo.width(),app.preview_photo.height())==(r-x,b-y)
        assert session.current_index==current and session.counts()['eligible']==counts['eligible']
    finally:close(root,app)
