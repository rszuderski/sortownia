"""Five short cases. All writable data and GUI preferences are private fixtures."""
import copy
import hashlib
import json
import logging
import time
from pathlib import Path
from unittest.mock import Mock
import tkinter as tk
import pytest
from conftest import image, experiment_contract
from test_local_training import native_f5a
from alpr_eval_sorter import exclusions, project, presentation_profile
from alpr_eval_sorter.session import SortingSession
from alpr_eval_sorter.core import SortingSession as LegacySession
from alpr_eval_sorter.ui import SorterApp, filedialog, simpledialog


def wait(app,predicate=lambda:True,timeout=10):
    end=time.monotonic()+timeout
    while not app._closed:
        app.root.update()
        if (not app.busy and app.messages.empty() and app._project_job is None
            and (not app.project or app.project.writer.status=='saved') and predicate()):return
        if time.monotonic()>end:raise AssertionError(app.status_var.get())
        time.sleep(.01)


def close(app):
    if app._closed:return
    wait(app);app.close()
    while not app._closed:app.root.update();time.sleep(.01)


def session(tmp_path,candidates):
    src,pkg=candidates
    return SortingSession.scan(src,tmp_path/'selection',[pkg],experiment_contract=experiment_contract(pkg),selection_mode='multilabel')


def test_prescan_autosave_all_fields_and_restart_without_media_reads(tmp_path,native_f5a,monkeypatch):
    src,packages,scope,_=native_f5a
    old=image(tmp_path/'past'/'old.png','yellow')
    listed=tmp_path/'used.txt';listed.write_text('a'*64+'\n')
    sources=[exclusions.read_folder(old.parent),exclusions.read_list(listed)]
    app=SorterApp(tk.Tk());errors=[];app.root.report_callback_exception=lambda *e:errors.append(e)
    try:
        app.packages=copy.deepcopy(packages);app.local_training_scope=copy.deepcopy(scope)
        app.exclusion_sources=copy.deepcopy(sources)
        app.source_var.set(str(src));app.output_var.set(str(tmp_path/'future_output'))
        app.target_var.set('374');app.split_vars['test'].set(False)
        app._refresh();wait(app)
        forbidden=Mock(side_effect=AssertionError('External image/folder read during project save/restore'))
        with monkeypatch.context() as m:
            for name in ('read_folder','read_list','stamp','verify'):m.setattr(exclusions,name,forbidden)
            from PIL import Image
            m.setattr(Image,'open',forbidden)
            app.previous_sets.selection_set(exclusions.source_id(sources[0]))
            m.setattr(simpledialog,'askstring',lambda *a,**kw:'Zbiór nazwany przez operatora')
            app.rename_source()
            m.setattr(simpledialog,'askstring',lambda *a,**kw:'Własna dziesiąta cecha')
            app.add_bucket();app.target_var.set('375');wait(app)
            expected=copy.deepcopy(app._project_configuration());path=app.project.path
            assert app.session is None and not (tmp_path/'future_output').exists()
            close(app);app=SorterApp(tk.Tk());wait(app)
            assert app.project.path==path and app._project_configuration()==expected
            assert app.presentation_profile==presentation_profile.descriptor()
            assert len(app.exclusion_sources)==2 and len(app.buckets)==10 and app.target_var.get()=='375'
            assert forbidden.call_count==0 and not errors
        # Contract instead of B is also persisted, including its source pin.
        app.local_training_scope=None;app.experiment_contract=experiment_contract(packages[0])
        app.contract_source={'path':str(tmp_path/'contract.json'),'sha256':'d'*64}
        app._project_changed();wait(app);saved=copy.deepcopy(app._project_configuration())
        close(app);app=SorterApp(tk.Tk());assert app._project_configuration()==saved
        # Reuse the restored B configuration through the real Prepare action.
        app.experiment_contract=None;app.contract_source=None;app.local_training_scope=copy.deepcopy(scope)
        for var in app.split_vars.values():var.set(True)
        app._refresh();app.prepare();wait(app,lambda:app.session is not None)
        assert app.session.state['local_training_scope']==scope
        assert app.project.binding['session_id']==app.session.state['session_id']
    finally:close(app)


def test_new_open_save_as_and_continue_reference_same_session(tmp_path,candidates,monkeypatch):
    app=SorterApp(tk.Tk())
    try:
        s=session(tmp_path,candidates);s.toggle_selection();s.toggle_tag(s.classification_names[0]);s.navigate(1);s.flush()
        app._use_session(s);app._refresh();wait(app)
        session_sha=hashlib.sha256((s.output/'sorting_session.json').read_bytes()).hexdigest()
        saved_labels=copy.deepcopy(s.draft['labels']);saved_tags=copy.deepcopy(s.draft['tags']);cursor=s.current_index
        original=app.project.path
        target=tmp_path/('Mój projekt'+project.SUFFIX)
        monkeypatch.setattr(filedialog,'asksaveasfilename',lambda **kw:str(target))
        app.save_project_as();wait(app)
        data=json.loads(target.read_bytes())
        assert data['session']['output_dir']==str(s.output) and data['session']['session_sha256']==session_sha
        assert set(data['setup'])=={'catalogs','presentation_profile','contract_source'}
        assert original.exists() and s.draft['labels']==saved_labels
        app.new_project();wait(app)
        assert app.session is None and not app.source_var.get() and app.project.path!=target
        monkeypatch.setattr(filedialog,'askopenfilename',lambda **kw:str(target))
        app.open_project();wait(app)
        assert app.session is None and 'Kontynuuj' in app.scan_button.cget('text')
        forbidden=Mock(side_effect=AssertionError('Existing material must never be rescanned'))
        monkeypatch.setattr(SortingSession,'scan',forbidden)
        app.scan_button.invoke();wait(app,lambda:app.session is not None)
        assert app.session.draft['labels']==saved_labels and app.session.draft['tags']==saved_tags
        assert app.session.current_index==cursor and forbidden.call_count==0
        assert hashlib.sha256((app.session.output/'sorting_session.json').read_bytes()).hexdigest()==session_sha
    finally:close(app)


def test_changed_bound_session_keeps_project_and_never_rescans(tmp_path,candidates,monkeypatch):
    s=session(tmp_path,candidates);s.toggle_selection();s.flush();setup,binding=project.session_metadata(s.output);s.close()
    store=project.ProjectStore();p=project.Project.create(tmp_path/('bound'+project.SUFFIX),logging.exception,setup=setup,binding=binding);store.remember(p);p.close()
    path=Path(binding['output_dir'])/'sorting_session.json';raw=path.read_bytes();path.write_bytes(raw+b' ')
    before=(tmp_path/('bound'+project.SUFFIX)).read_bytes()
    app=SorterApp(tk.Tk())
    try:
        assert app.project_problem and app.project.binding==binding
        monkeypatch.setattr(SortingSession,'scan',Mock(side_effect=AssertionError('No new scan')))
        app.scan_button.invoke();wait(app)
        assert app.session is None and 'inną wersję' in app.status_var.get()
        assert (tmp_path/('bound'+project.SUFFIX)).read_bytes()==before
        path.write_bytes(raw);app.scan_button.invoke();wait(app,lambda:app.session is not None)
        assert app.session.counts()['selected_unique']==1
    finally:close(app)


def test_project_lock_foreign_edit_and_save_as_recovery(tmp_path):
    p=project.Project.create(tmp_path/('one'+project.SUFFIX),logging.exception)
    other=None
    try:
        with pytest.raises(ValueError):project.Project.open(p.path,logging.exception)
        external=p.path.read_bytes()+b' ';p.path.write_bytes(external)
        setup=project.default_setup();setup['target_text']='321';p.update(setup,None)
        with pytest.raises(OSError):p.flush()
        assert p.path.read_bytes()==external
        other=p.save_as(tmp_path/('recovered'+project.SUFFIX),logging.exception)
        assert other.configuration()[0]['target_text']=='321'
        protected=tmp_path/'sorting_draft.json';protected.write_bytes(b'PROTECTED')
        with pytest.raises(ValueError):other.save_as(protected,logging.exception)
        assert protected.read_bytes()==b'PROTECTED'
    finally:
        p.close(flush=False)
        if other:other.close()


def test_legacy_session_upgrade_links_existing_data_without_loss(tmp_path,candidates):
    src,pkg=candidates
    old=LegacySession.scan(src,tmp_path/'legacy',[pkg],buckets=['DAY'],experiment_contract=experiment_contract(pkg))
    old.assign('DAY');old.close()
    scan=tmp_path/'legacy/sorting_session.json';before=scan.read_bytes()
    setup,binding=project.session_metadata(scan.parent)
    p=project.Project.create(tmp_path/('legacy'+project.SUFFIX),logging.exception,setup=setup,binding=binding)
    project.ProjectStore().remember(p);p.close()
    app=SorterApp(tk.Tk())
    try:
        assert app.mode_var.get()=='buckets' and app.session is None
        app.prepare();wait(app,lambda:app.session is not None)
        assert app.session.counts()['labeled']==1 and app.session.counts()['copied']==1
        assert (scan.parent/'sorting_session.v1.backup.json').read_bytes()==before
        assert app.project.binding['session_sha256']==hashlib.sha256(scan.read_bytes()).hexdigest()
        assert len(list((scan.parent/'DAY').glob('*.png')))==1
    finally:close(app)
