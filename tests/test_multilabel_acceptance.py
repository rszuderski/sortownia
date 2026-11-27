"""Four bounded checks; the fifth acceptance check is the live Windows GUI.

All files, scopes and packages below are disposable test fixtures, not FINAL500.
"""
import csv
import json
import shutil
import time
from pathlib import Path

import pytest

from conftest import experiment_contract, image, model_package
from test_local_training import native_f5a
from alpr_eval_sorter import exclusions
from alpr_eval_sorter.core import SortingSession as LegacySession
from alpr_eval_sorter.packages import read_package, sha256_file
from alpr_eval_sorter.session import DEFAULT_TAGS, SortingSession


def begin(tmp_path, candidates, **kw):
    return SortingSession.scan(candidates[0], tmp_path / 'output', [candidates[1]],
        experiment_contract=experiment_contract(candidates[1]), selection_mode='multilabel', **kw)


def test_01_multiple_scene_tags_selection_and_undo(tmp_path, candidates):
    session=begin(tmp_path,candidates)
    try:
        session.toggle_tag(DEFAULT_TAGS[0]);session.toggle_tag(DEFAULT_TAGS[2])
        assert session.current['tags']==[DEFAULT_TAGS[0],DEFAULT_TAGS[2]]
        assert not session.current['selected'] and session.counts()['selected_unique']==0
        session.toggle_selection()
        assert session.counts()['selected_unique']==1 and session.counts()['tags'][DEFAULT_TAGS[2]]==1
        session.toggle_tag(DEFAULT_TAGS[0]);session.undo()
        assert session.current['tags']==[DEFAULT_TAGS[0],DEFAULT_TAGS[2]]
        session.toggle_selection()
        assert not session.current['selected'] and len(session.current['tags'])==2
        session.undo();assert session.current['selected']
        session.add_bucket('cecha dziesiąta');session.toggle_tag('cecha dziesiąta')
        session.rename_bucket('cecha dziesiąta','własna cecha');session.undo()
        assert 'własna cecha' not in session.current['tags']
        session.navigate(1);session.toggle_selection()
        assert session.current['selected'] and session.current['tags']==[]
        assert session.counts()['selected_unique']==2
        assert not list(session.output.rglob('*.png'))
    finally:session.close()


def test_02_autosave_resume_and_undo_history(tmp_path,candidates):
    session=begin(tmp_path,candidates,selection_target=2)
    session.toggle_tag(DEFAULT_TAGS[1]);session.toggle_selection();session.navigate(1)
    session.toggle_tag(DEFAULT_TAGS[8]);session.toggle_selection()
    deadline=time.monotonic()+4
    while session.save_status!='saved' and time.monotonic()<deadline:time.sleep(.02)
    assert session.save_status=='saved'
    saved=json.loads((session.output/'sorting_draft.json').read_text('utf-8'))
    assert len(saved['labels'])==2 and len(saved['tags'])==2
    session.close()
    session=SortingSession.resume(tmp_path/'output')
    try:
        assert session.multilabel and session.position==1 and session.current['tags']==[DEFAULT_TAGS[8]]
        assert session.draft['selection_target']==2
        session.undo();assert not session.current['selected'] and session.current['tags']==[DEFAULT_TAGS[8]]
        session.undo();assert session.current['tags']==[]
        assert session.counts()['selected_unique']==1
    finally:session.close()


def test_03_one_copy_per_sha_json_csv_and_independent_target(tmp_path,candidates):
    previous=image(tmp_path/'previous'/'old.png','yellow')
    session=begin(tmp_path,candidates,tags=['F6_NOWE','rozmycie'],selection_target=2,
                  exclusion_sources=[exclusions.read_folder(previous.parent)])
    try:
        session.toggle_selection();session.toggle_tag('F6_NOWE');session.toggle_tag('rozmycie')
        with pytest.raises(ValueError,match='cel wynosi 2'):session.copy_labeled()
        session.navigate(1);session.toggle_selection()
        result=session.copy_labeled();assert result['copied']==2
        photos=list((session.output/'fotografie').glob('*.png'))
        assert len(photos)==len({sha256_file(p) for p in photos})==2
        assert not (session.output/'F6_NOWE').exists()
        identities={p.name:p.stat().st_ino for p in photos}
        session.navigate(-1);session.toggle_tag('rozmycie')
        again=session.copy_labeled();assert again['copied']==0 and again['unchanged']==2
        assert {p.name:p.stat().st_ino for p in photos}==identities
        manifest=json.loads((session.output/'sorting_manifest.json').read_text('utf-8'))
        assert manifest['selection_mode']=='multilabel' and manifest['tag_scope']=='photograph'
        assert manifest['selection_target']['images']==2
        assert sorted(manifest['tags_by_sha256'].values())==[[],['F6_NOWE']]
        with (session.output/'sorting_manifest.csv').open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
        selected=[r for r in rows if r['selected']=='True']
        assert len(selected)==2 and sorted(json.loads(r['tags']) for r in selected)==[[],['F6_NOWE']]
        # Optional target is independent of names; no inherited F6=60 condition.
        session.set_selection_target(None);session.copy_labeled()
        # The established byte check still refuses a modified original.
        original=Path(session.current['source_path']);original.write_bytes(b'changed fixture')
        with pytest.raises(ValueError):session.copy_labeled()
    finally:session.close()


def test_04_exclusions_all_splits_local_B_and_legacy_sessions(tmp_path,native_f5a):
    # Real local-scope verifier on a tiny pinned fixture; no human confirmation.
    source,packages,scope,paths=native_f5a
    session=SortingSession.scan(source,tmp_path/'local_B',packages,local_training_scope=scope,
                               selection_mode='multilabel')
    try:
        assert session.state['local_training_status']['exact_overlap']=='CHECKED'
        session.toggle_selection();assert session.copy_labeled()['copied']==1
        session.state['split_filter']=['train']
        with pytest.raises(ValueError):session.copy_labeled()
    finally:session.close()
    # Strict contract, three splits, duplicate, SHA list and folder exclusions.
    src=tmp_path/'strict_candidates';known={}
    for i,split in enumerate(('train','val','test')):
        p=image(src/f'{i}_{split}.png',('red','blue','green')[i]);known[sha256_file(p)]=[split]
    old=image(src/'3_old.png','yellow');allowed=image(src/'4_allowed.png','purple')
    (src/'5_duplicate.png').write_bytes(allowed.read_bytes())
    pkg=read_package(model_package(tmp_path/'strict_model.alprmodel',known))
    prev=tmp_path/'earlier';prev.mkdir();shutil.copy2(old,prev/'old.png')
    listing=tmp_path/'previous.txt';listing.write_text(sha256_file(old),encoding='utf-8')
    sources=[exclusions.read_list(listing),exclusions.read_folder(prev)]
    s=SortingSession.scan(src,tmp_path/'strict', [pkg],experiment_contract=experiment_contract(pkg),
                          selection_mode='multilabel',exclusion_sources=sources)
    try:
        assert s.counts()['excluded_model_overlap']==3 and s.counts()['duplicate_candidate']==1
        assert len(s.pool)==1 and s.counts()['exclusion_unique_sha']==1
        s.toggle_selection();s.toggle_tag(DEFAULT_TAGS[0]);assert s.copy_labeled()['copied']==1
        (prev/'new.png').write_bytes(allowed.read_bytes())
        assert not s.check_exclusions()['ok']
        with pytest.raises(ValueError):s.copy_labeled()
        s.recheck_exclusions()
        assert len(s.pool)==0 and s.current['selected'] and s.current['tags']==[DEFAULT_TAGS[0]]
        with pytest.raises(ValueError):s.copy_labeled()
    finally:s.close()
    legacy=LegacySession.scan(src,tmp_path/'legacy_v1',[pkg],buckets=['DAY'],experiment_contract=experiment_contract(pkg))
    legacy.assign('DAY');legacy.close()
    s=SortingSession.resume(tmp_path/'legacy_v1')
    try:
        assert not s.multilabel and s.counts()['buckets']['DAY']==1 and s.counts()['copied']==1
    finally:s.close()
    s=SortingSession.resume(tmp_path/'legacy_v1')
    try:
        assert not s.multilabel and s.classification_names==['DAY']
        s.go_to(0);s.clear_label();s.undo();assert s.current['bucket_name']=='DAY'
    finally:s.close()
