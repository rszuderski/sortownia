"""Active-session supplementation; all changes and image copies are private."""
import copy
import hashlib
import json
from pathlib import Path
import tkinter as tk

import pytest

from alpr_eval_sorter import exclusions
from alpr_eval_sorter.session import SortingSession
from alpr_eval_sorter.packages import read_package, sha256_file
from conftest import image, model_package
from test_experiment_independence import contract_for


def fixture(tmp_path, *, count=184, selected=70):
    source=tmp_path/'source'
    photos=[image(source/f'{i:03}.png',(i%256,i//256,i*13%256)) for i in range(count)]
    listing=tmp_path/'f5a.txt';listing.write_text(sha256_file(photos[-1])+'\n'+'f'*64,encoding='utf8')
    s=SortingSession.scan(source,tmp_path/'out',[],buckets=['F6_NOWE'],exclusion_sources=[exclusions.read_list(listing)])
    for i in range(selected):s.assign('F6_NOWE',index=i)
    s.flush()
    return s,photos,listing


def models(tmp_path, hashes=('a'*64,'b'*64)):
    packages=[read_package(model_package(tmp_path/(role+'.alprmodel'),{digest:['train','val','test']},role=role))
              for role,digest in zip(('plate','character'),hashes)]
    contract=contract_for(packages,'alpr_pipeline');path=tmp_path/'contract.json'
    path.write_text(json.dumps(contract),encoding='utf8')
    return packages,path


def test_resume_70_labels_backup_recheck_184_and_copy_only_after_manual_60(tmp_path):
    s,photos,listing=fixture(tmp_path);s.close();s=SortingSession.resume(tmp_path/'out')
    old=copy.deepcopy(s.draft);base=(s.output/'sorting_session.json').read_bytes();previous=listing.read_bytes()
    packages,contract=models(tmp_path,(sha256_file(photos[0]),'b'*64));progress=[]
    try:
        result=s.supplement_models([p['path'] for p in packages],contract,progress=lambda n,total:progress.append((n,total)))
        assert progress==[(i,184) for i in range(1,185)]
        assert result['checked']==184 and result['independence']['ok'] and result['excluded_labels']==[0]
        assert s.draft['labels']==old['labels'] and s.draft['history']==old['history']
        assert s.draft['label_times']==old['label_times'] and s.exclusion_sources==old['exclusion_sources']
        assert s.draft['events'][:-1]==old['events'] and s.state['session_id']==old['session_id']
        backup=Path(result['backup_path'])
        assert (backup/'sorting_session.json').read_bytes()==base
        saved=json.loads((backup/'sorting_draft.json').read_text(encoding='utf8'))
        assert saved['labels']==old['labels'] and saved['history']==old['history']
        assert (s.output/'sorting_session.json').read_bytes()==base and listing.read_bytes()==previous
        assert s.record(0)['retained_excluded_label'] and s.record(0)['bucket_name']=='F6_NOWE'
        assert 'Inventory' in ' '.join(s.exclusion_reasons(0)) and 0 not in s.pool
        assert s.counts()['labeled']==70 and s.counts()['selected_allowed']==69
        assert not (s.output/'F6_NOWE').exists()
        with pytest.raises(ValueError):s.copy_labeled()
        s.close();s=SortingSession.resume(tmp_path/'out')
        assert s.draft['labels']==old['labels'] and s.draft['history']==old['history']
        assert s.state['independence']['ok'] and s.counts()['retained_excluded_labels']==1
        s.inspect_excluded(0);assert s.current['candidate_sha256']==sha256_file(photos[0])
        s.clear_label(index=0);s.undo();assert s.draft['labels']==old['labels']
        with pytest.raises(ValueError):s.copy_labeled()
        s.clear_label(index=0)
        with pytest.raises(ValueError,match='60'):s.copy_labeled()
        for i in range(61,70):s.clear_label(index=i)
        assert len(s.draft['labels'])==60
        copied=s.copy_labeled();assert copied['copied']==60
        output=list((s.output/'F6_NOWE').glob('*.png'))
        assert len(output)==60 and sha256_file(photos[0]) not in {sha256_file(p) for p in output}
        manifest=json.loads((s.output/'sorting_manifest.json').read_text(encoding='utf8'))
        assert manifest['model_supplement']['packages']==packages and manifest['counts']['total']==184
        assert len(manifest['selected_image_sha256'])==60 and manifest['exclusion_sources']==old['exclusion_sources']
    finally:s.close()


def test_incomplete_then_missing_parent_added_and_roles_sha_revalidated(tmp_path):
    s,photos,listing=fixture(tmp_path,count=65,selected=60)
    pkgs,contract=models(tmp_path)
    parent=read_package(model_package(tmp_path/'parent.alprmodel',{'c'*64:['train']},role='vehicle'))
    value=contract_for(pkgs+[parent],'alpr_pipeline');value['required_models'][0]['parent_model_ids']=['vehicle']
    contract.write_text(json.dumps(value),encoding='utf8');history=copy.deepcopy(s.draft['history'])
    try:
        s.supplement_models([p['path'] for p in pkgs],contract)
        assert not s.state['independence']['ok'] and 'vehicle' in s.state['independence']['message']
        with pytest.raises(ValueError):s.copy_labeled()
        assert not (s.output/'F6_NOWE').exists()
        s.close();s=SortingSession.resume(tmp_path/'out')
        s.supplement_models([parent['path']])
        assert s.state['independence']['ok'] and s.draft['history']==history
        assert len(s.state['packages'])==3 and len(list(s.output.glob('session_backup_*')))==2
        assert s.copy_labeled()['copied']==60
    finally:s.close()


@pytest.mark.parametrize('mode',['missing','partial','wrong_role','wrong_inventory'])
def test_invalid_inventory_or_contract_blocks_copy_without_losing_labels(tmp_path,mode):
    s,photos,listing=fixture(tmp_path,count=4,selected=2);pkgs,contract=models(tmp_path)
    if mode in ('missing','partial'):
        path=model_package(tmp_path/'plate.alprmodel',{'a'*64:['train']},role='plate',inventory=mode!='missing',unresolved=int(mode=='partial'))
    else:
        value=json.loads(contract.read_text())
        value['required_models'][0]['role' if mode=='wrong_role' else 'inventory_sha256']='vehicle' if mode=='wrong_role' else 'e'*64
        # Keep schema valid; an incomplete loaded role is a contract failure.
        if mode=='wrong_role':value['scope']='single_stage';value['required_models']=value['required_models'][:1]
        contract.write_text(json.dumps(value))
    before=copy.deepcopy(s.draft['labels'])
    try:
        s.supplement_models([p['path'] for p in pkgs],contract)
        assert not s.state['independence']['ok'] and s.draft['labels']==before
        with pytest.raises(ValueError):s.copy_labeled()
        assert not (s.output/'F6_NOWE').exists()
    finally:s.close()


@pytest.mark.parametrize('fault',['draft_write','backup_write','cancel','invalid_contract','package_change','list_change'])
def test_transaction_failure_preserves_old_draft_and_writer(tmp_path,monkeypatch,fault):
    from alpr_eval_sorter import session as module
    s,photos,listing=fixture(tmp_path,count=4,selected=2);pkgs,contract=models(tmp_path)
    before=copy.deepcopy(s.draft);raw=(s.output/'sorting_draft.json').read_bytes()
    atomic=module.atomic_write;original_open=Path.open
    if fault=='draft_write':
        def write(path,payload):
            if path.name=='sorting_draft.json' and 'model_supplement' in json.loads(payload):raise PermissionError('private failure')
            return atomic(path,payload)
        monkeypatch.setattr(module,'atomic_write',write)
    if fault=='backup_write':
        def open_file(path,*args,**kwargs):
            if path.parent.name.startswith('session_backup_'):raise PermissionError('private backup failure')
            return original_open(path,*args,**kwargs)
        monkeypatch.setattr(Path,'open',open_file)
    if fault=='invalid_contract':contract.write_text('{}')
    def progress(n,total):
        if n==1 and fault=='package_change':Path(pkgs[0]['path']).write_bytes(b'changed')
        if n==1 and fault=='list_change':listing.write_text('d'*64)
    try:
        with pytest.raises((ValueError,OSError,InterruptedError)):
            s.supplement_models([p['path'] for p in pkgs],contract,progress=progress,cancelled=lambda:fault=='cancel')
        assert s.draft==before and (s.output/'sorting_draft.json').read_bytes()==raw
        assert s.writer.thread.is_alive() and not s.updating_models
        assert not s.state['packages'] and not (s.output/'F6_NOWE').exists()
    finally:monkeypatch.undo();s.close()


def test_changed_candidate_and_contract_after_check_keep_copy_blocked(tmp_path):
    s,photos,listing=fixture(tmp_path,count=65,selected=60);pkgs,contract=models(tmp_path)
    old=s.state['records'][1]['candidate_sha256'];photos[1].write_bytes(b'changed')
    try:
        s.supplement_models([p['path'] for p in pkgs],contract)
        assert s.record(1)['decision']=='unreadable' and s.record(1)['candidate_sha256']==old
        assert s.record(1)['retained_excluded_label'] and len(s.draft['labels'])==60
        with pytest.raises(ValueError):s.copy_labeled()
        s.clear_label(index=1);s.assign('F6_NOWE',index=60)
        contract.write_text(contract.read_text()+' ')
        assert 'zmienił' in s.copy_exclusion_issue()
        with pytest.raises(ValueError):s.copy_labeled()
        s.supplement_models(contract_path=contract)
        assert s.copy_labeled()['copied']==60
    finally:s.close()


def test_failed_manifest_after_atomic_commit_resumes_committed_qualification(tmp_path,monkeypatch):
    s,photos,listing=fixture(tmp_path,count=4,selected=2);pkgs,contract=models(tmp_path,(sha256_file(photos[0]),'b'*64))
    old=copy.deepcopy(s.draft)
    monkeypatch.setattr(s,'_write_manifests',lambda:(_ for _ in ()).throw(PermissionError('private manifest failure')))
    with pytest.raises(OSError,match='zapisano w szkicu'):
        s.supplement_models([p['path'] for p in pkgs],contract)
    assert s.draft['labels']==old['labels'] and s.draft['history']==old['history']
    s.close();s=SortingSession.resume(tmp_path/'out')
    try:
        assert s.state['packages']==pkgs and s.record(0)['retained_excluded_label']
        assert s.draft['labels']==old['labels'] and s.state['independence']['ok']
        with pytest.raises(ValueError):s.copy_labeled()
        assert not (s.output/'F6_NOWE').exists()
    finally:s.close()


def test_resume_private_copy_of_actual_184_70_draft(tmp_path):
    root=Path(r'C:\Users\48572\Desktop\ALPR_EKSPERYMENTY\E-FINAL-ALPR-01\01_materialy')
    if not (root/'sorting_draft.json').exists():pytest.skip('Local F6 draft unavailable')
    raw={name:(root/name).read_bytes() for name in ('sorting_session.json','sorting_draft.json')}
    state=json.loads(raw['sorting_session.json']);draft=json.loads(raw['sorting_draft.json'])
    assert len(state['records'])==184 and len(draft['labels'])==70 and not draft['exports']
    # Only private metadata is relocated; production photos are never copied.
    state['output_dir']=str(tmp_path.resolve());body=json.dumps(state).encode('utf8')
    draft['session_sha256']=hashlib.sha256(body).hexdigest()
    (tmp_path/'sorting_session.json').write_bytes(body);(tmp_path/'sorting_draft.json').write_text(json.dumps(draft),encoding='utf8')
    s=SortingSession.resume(tmp_path)
    try:
        assert s.draft['labels']==draft['labels'] and s.draft['history']==draft['history']
        assert len(s.state['records'])==184 and not s.state['independence']['ok']
    finally:s.close()
    assert all((root/name).read_bytes()==value for name,value in raw.items())


def test_native_active_button_supplements_without_reset_and_shows_replacement(tmp_path,monkeypatch):
    from alpr_eval_sorter.ui import SorterApp,filedialog
    from test_ui import drain
    s,photos,listing=fixture(tmp_path,count=65,selected=60);pkgs,contract=models(tmp_path,(sha256_file(photos[0]),'b'*64))
    monkeypatch.setattr(filedialog,'askopenfilenames',lambda **kw:tuple(p['path'] for p in pkgs))
    monkeypatch.setattr(filedialog,'askopenfilename',lambda **kw:str(contract))
    root=tk.Tk();app=SorterApp(root);errors=[];root.report_callback_exception=lambda *args:errors.append(args)
    try:
        app._use_session(s);app._refresh();drain(app)
        app.notebook.select(app.setup);root.geometry('1000x750');drain(app)
        assert str(app.supplement_button['state'])=='normal'
        app.supplement_button.invoke();drain(app)
        assert app.session is s and s.current_index==0 and app.displayed_index==0
        assert app.preview_image is not None and s.record(0)['bucket_name']=='F6_NOWE'
        assert s.counts()['labeled']==60 and s.counts()['selected_allowed']==59
        assert str(app.copy_button['state'])=='disabled' and not errors
        assert len(list(s.output.glob('session_backup_*')))==1 and not (s.output/'F6_NOWE').exists()
        assert 'Zachowane etykiety wykluczonych: 1' in app.copy_summary_var.get()
    finally:
        app.close();drain(app)
