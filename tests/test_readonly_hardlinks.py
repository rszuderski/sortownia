"""Small Windows fixtures; source aliases and final_test bytes are read-only."""
import copy
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import Mock
import pytest
from conftest import image,experiment_contract,model_package
from test_local_training import native_f5a
from alpr_eval_sorter import source_read,exclusions,core,project
from alpr_eval_sorter.packages import read_package,sha256_file
from alpr_eval_sorter.session import SortingSession

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Complete NTFS alias audit is Windows-specific')


def link(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True);os.link(src,dst);return dst


def test_B_hardlink_read_training_duplicate_previous_set_and_decoder(tmp_path,native_f5a):
    src,packages,scope,_=native_f5a
    valid=src/'1_new.png';known=src/'0_known.png'
    if not known.exists():known=next(p for p in src.glob('*.png') if p.name.startswith('0'))
    link(valid,tmp_path/'aliases/valid.png');link(known,tmp_path/'aliases/known.png')
    link(valid,src/'duplicate.png')
    used=image(src/'used.png','orange');link(used,tmp_path/'aliases/used.png')
    broken=src/'broken.jpg';broken.write_bytes(b'not an image');link(broken,tmp_path/'aliases/broken.jpg')
    listing=tmp_path/'previous.txt';listing.write_text(sha256_file(used)+'\n');sources=[exclusions.read_list(listing)]
    before={p:(sha256_file(p),p.stat().st_nlink) for p in (valid,known,used,broken)}
    s=SortingSession.scan(src,tmp_path/'out',packages,local_training_scope=scope,selection_mode='multilabel',exclusion_sources=sources)
    try:
        by={Path(r['source_path']).name:s.record(i) for i,r in enumerate(s.state['records'])}
        assert by['1_new.png']['decision']=='unlabeled'
        assert by[known.name]['decision']=='excluded_model_overlap'
        assert by['duplicate.png']['decision']=='duplicate_candidate'
        assert by['used.png']['decision']=='excluded_external_list'
        assert by['broken.jpg']['decision']=='unreadable' and by['broken.jpg']['candidate_sha256']
        assert by['1_new.png']['source_read_proof']['link_count']==3
        assert all((sha256_file(p),p.stat().st_nlink)==v for p,v in before.items())
    finally:s.close()


def test_final_test_alias_case_insensitive_rejected_before_bytes_and_at_export(tmp_path,candidates,monkeypatch):
    src,pkg=candidates
    protected=image(tmp_path/'FiNaL_TeSt'/'protected.png','yellow')
    alias=link(protected,src/'alias.png')
    before=protected.read_bytes()
    real_open=Path.open
    def guard_open(self,*args,**kwargs):
        if self in (protected,alias):raise AssertionError('Protected image bytes must not be read')
        return real_open(self,*args,**kwargs)
    with monkeypatch.context() as m:
        m.setattr(Path,'open',guard_open)
        with pytest.raises(source_read.SourceGuardError,match='final_test') as exc:source_read.read_candidate(alias,src)
        assert exc.value.reason=='protected_alias'
    s=SortingSession.scan(src,tmp_path/'out',[pkg],experiment_contract=experiment_contract(pkg),selection_mode='multilabel')
    try:
        blocked=next(r for r in s.state['records'] if r['source_path']==str(alias))
        assert blocked['guard_reason']=='protected_alias' and blocked['candidate_sha256']==''
        s.toggle_selection();chosen=Path(s.current['source_path']);link(chosen,tmp_path/'final_test'/'added_after_scan.png')
        with pytest.raises(ValueError,match='final_test'):s.copy_labeled()
        assert not list(s.output.rglob('*.png'))
        assert protected.read_bytes()==before and protected.stat().st_nlink==2
    finally:s.close()


def test_export_is_independent_no_link_calls_in_v1_v2_and_recovery(tmp_path,candidates,monkeypatch):
    src,pkg=candidates;good=src/'1_nowy.png';alias=link(good,tmp_path/'aliases/good.png')
    source_before=good.read_bytes();source_id=source_read.identity(good.stat())
    forbidden=Mock(side_effect=AssertionError('Export cannot create hard links'))
    monkeypatch.setattr(os,'link',forbidden)
    for typ,name in ((SortingSession,'v2'),(core.SortingSession,'v1')):
        s=typ.scan(src,tmp_path/name,[pkg],buckets=['DAY'],experiment_contract=experiment_contract(pkg))
        try:
            s.assign('DAY')
            if typ is SortingSession:s.copy_labeled()
            target=next((s.output/'DAY').glob('*.png'));st=target.stat()
            assert st.st_nlink==1 and source_read.identity(st)!=source_id and target.read_bytes()==source_before
            s.undo()
            if typ is SortingSession:s.copy_labeled()
            assert not target.exists() and alias.read_bytes()==source_before and good.stat().st_nlink==2
        finally:s.close()
    assert forbidden.call_count==0


def test_unknown_alias_set_source_change_and_foreign_output_link_are_blocked(tmp_path,candidates,monkeypatch):
    src,pkg=candidates;good=src/'1_nowy.png';alias=link(good,tmp_path/'aliases/good.png')
    actual=source_read.windows_link_names
    with monkeypatch.context() as m:
        m.setattr(source_read,'windows_link_names',lambda _p:[good])
        with pytest.raises(source_read.SourceGuardError) as exc:source_read.read_candidate(good,src)
        assert exc.value.reason=='alias_unverified'
    s=SortingSession.scan(src,tmp_path/'out',[pkg],buckets=['DAY'],experiment_contract=experiment_contract(pkg))
    try:
        s.assign('DAY');s.copy_labeled();target=next((s.output/'DAY').glob('*.png'))
        foreign=link(target,tmp_path/'foreign/output_alias.png');before=target.read_bytes()
        s.clear_label()
        with pytest.raises(ValueError):s.copy_labeled()
        assert foreign.read_bytes()==target.read_bytes()==before
        # A separate valid source identity changed after the scan must still fail.
        good.write_bytes(b'changed private source through a hard link')
        row=next(r for r in s.state['records'] if r['source_path']==str(good))
        with pytest.raises(ValueError,match='zmienił'):s._source_bytes(row)
    finally:s.close()


def test_metadata_links_and_reparse_routes_remain_protected(tmp_path,candidates):
    src,pkg=candidates
    original=tmp_path/'original.json';original.write_bytes(b'{"keep":1}')
    target=link(original,tmp_path/'sorting_draft.json')
    with pytest.raises(ValueError):core.atomic_write(target,b'{}')
    assert original.read_bytes()==b'{"keep":1}' and target.stat().st_nlink==2
    outside=image(tmp_path/'external'/'photo.png','purple')
    with pytest.raises(source_read.SourceGuardError) as exc:source_read.read_candidate(outside,src)
    assert exc.value.reason=='outside_root'
    # Windows directory junction creation needs no developer-mode symlink grant.
    import subprocess
    junction=src/'junction'
    subprocess.run(['cmd','/c','mklink','/J',str(junction),str(outside.parent)],check=True,capture_output=True)
    with pytest.raises(source_read.SourceGuardError) as exc:source_read.read_candidate(junction/'photo.png',src)
    assert exc.value.reason=='symlink'
    listed,pruned=source_read.candidates(src,core.EXTENSIONS)
    assert str(junction) in {p['path'] for p in pruned} and all('junction' not in p.parts for p in listed)
    protected=image(src/'final_test/visible_name.png','pink')
    listed,_=source_read.candidates(src,core.EXTENSIONS)
    assert protected in listed  # counted, but never decoded or qualified
    with pytest.raises(source_read.SourceGuardError) as exc:source_read.read_candidate(protected,src)
    assert exc.value.reason=='protected_path'


@pytest.mark.parametrize('mode',['v1','v2'])
def test_new_protected_alias_after_staging_cannot_be_published(tmp_path,candidates,monkeypatch,mode):
    src,pkg=candidates;typ=core.SortingSession if mode=='v1' else SortingSession
    s=typ.scan(src,tmp_path/'out',[pkg],buckets=['DAY'],experiment_contract=experiment_contract(pkg))
    chosen=Path(s.current['source_path']);before=chosen.read_bytes()
    try:
        if mode=='v1':
            write=core.atomic_write
            def after_journal(path,data):
                write(path,data)
                if Path(path).name=='.sorter-copy.json':link(chosen,tmp_path/'final_test/alias.png')
            monkeypatch.setattr(core,'atomic_write',after_journal)
            with pytest.raises(ValueError,match='final_test'):s.assign('DAY')
        else:
            s.assign('DAY');begin=s._begin_journal
            def after_stage(payload):
                begin(payload);link(chosen,tmp_path/'final_test/alias.png')
            monkeypatch.setattr(s,'_begin_journal',after_stage)
            with pytest.raises(ValueError,match='final_test'):s.copy_labeled()
        assert not list((s.output/'DAY').glob('*.png')) and chosen.read_bytes()==before
    finally:s.close()
