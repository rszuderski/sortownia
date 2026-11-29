import copy
import hashlib
import json
import logging
import os
from pathlib import Path
from unittest.mock import Mock
import pytest
from conftest import image,experiment_contract
from alpr_eval_sorter import project,exclusions,requalification
from alpr_eval_sorter.session import SortingSession

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Windows hard-link qualification')


def parent_project(tmp_path,candidates):
    src,pkg=candidates;sources=[]
    for i in range(5):
        path=tmp_path/f'previous_{i}.txt';path.write_text(f'{i+101:064x}\n')
        sources.append(exclusions.read_list(path))
    labels={exclusions.source_id(s):f'Zbiór {i+1}' for i,s in enumerate(sources)}
    s=SortingSession.scan(src,tmp_path/'old',[pkg],experiment_contract=experiment_contract(pkg),selection_mode='multilabel',
        exclusion_sources=sources,source_labels=labels,selection_target=500)
    s.toggle_selection();s.toggle_tag(s.classification_names[0]);s.toggle_tag(s.classification_names[2]);s.flush()
    chosen=s.current['candidate_sha256'];s.close()
    setup,binding=project.session_metadata(tmp_path/'old');path=tmp_path/('parent'+project.SUFFIX)
    p=project.Project.create(path,logging.exception,setup=setup,binding=binding);project.ProjectStore().remember(p);p.close()
    return path,chosen


def test_one_scan_migrates_by_sha_to_new_duplicate_representative(tmp_path,candidates,monkeypatch):
    path,chosen=parent_project(tmp_path,candidates)
    src,_=candidates;os.link(src/'1_nowy.png',src/'00_recovered.png')
    parent_files=[path,*[p for p in (tmp_path/'old').iterdir() if p.is_file()]]
    before={p:p.read_bytes() for p in parent_files}
    scan=Mock(wraps=SortingSession.scan);monkeypatch.setattr(SortingSession,'scan',scan)
    result=requalification.create_scan_version(path,tmp_path/'new',tmp_path/('new'+project.SUFFIX))
    assert result['status']=='PASS' and result['candidate_scan_calls']==scan.call_count==1
    migration=result['migration'];assert migration['selected_before']==migration['selected_after']==1
    assert migration['tagged_before']==migration['tagged_after']==1 and not migration['unresolved']
    assert all(p.read_bytes()==raw for p,raw in before.items())
    s=SortingSession.resume(tmp_path/'new')
    try:
        key=next(iter(s.draft['labels']));row=s.record(int(key))
        assert row['candidate_sha256']==chosen and Path(row['source_path']).name=='00_recovered.png'
        assert len(row['tags'])==2 and s.draft['selection_target']==500
        assert len(s.exclusion_sources)==5 and len(s.source_labels)==5 and not s.draft['exports']
        assert s.counts()['total']==6 and s.counts()['duplicate_candidate']==2
        s.undo();assert len(s.current['tags'])==1
        assert not list(s.output.rglob('*.png'))
    finally:s.close()
    latest=json.loads((project.ProjectStore().home/'last_project.json').read_bytes())
    assert latest['path']==str(tmp_path/('new'+project.SUFFIX))


def test_unqualified_inherited_choice_is_preserved_but_not_activated(tmp_path,candidates):
    path,_chosen=parent_project(tmp_path,candidates);src,_=candidates
    protected=tmp_path/'final_test';protected.mkdir()
    os.link(src/'1_nowy.png',protected/'protected.png')
    # The other ordinary duplicate remains available, so use the same guarded
    # identity for both copies to exercise a real absence of eligible SHA.
    duplicate=src/'3_duplikat.png';duplicate.write_bytes(b'private broken duplicate')
    before=(tmp_path/'old/sorting_draft.json').read_bytes()
    recent=project.ProjectStore().home/'last_project.json';old_recent=recent.read_bytes()
    result=requalification.create_scan_version(path,tmp_path/'new',tmp_path/('new'+project.SUFFIX))
    assert result['status']=='PARTIAL_NOT_ACTIVATED'
    assert result['migration']['unresolved'][0]['mandatory']
    assert result['migration']['selected_after']==0 and recent.read_bytes()==old_recent
    assert not (tmp_path/('new'+project.SUFFIX)).exists()
    assert (tmp_path/'old/sorting_draft.json').read_bytes()==before
    assert json.loads((tmp_path/'new/parent_snapshot_01/draft.json').read_bytes())['labels']
