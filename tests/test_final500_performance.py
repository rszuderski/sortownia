"""Bounded cause/regression tests; only private fixtures, no production scan."""
import copy
import json
import os
import threading
from pathlib import Path
from unittest.mock import Mock
import pytest
from conftest import experiment_contract
from test_local_training import native_f5a
from alpr_eval_sorter import exclusions
from alpr_eval_sorter.session import SortingSession, DEFAULT_TAGS
from alpr_eval_sorter.packages import sha256_file


def prepare(tmp_path,candidates):
    src,pkg=candidates
    listing=tmp_path/'past.txt';listing.write_text('f'*64+'\n')
    source=exclusions.read_list(listing)
    session=SortingSession.scan(src,tmp_path/'draft',[pkg],experiment_contract=experiment_contract(pkg),
        exclusion_sources=[source],selection_mode='multilabel')
    return session,listing


def test_no_disk_on_keys_counts_autosave_or_idle_and_resume(tmp_path,candidates,monkeypatch):
    s,listing=prepare(tmp_path,candidates)
    try:
        with monkeypatch.context() as m:
            forbidden=Mock(side_effect=AssertionError('Disk/index rebuild on the hot path'))
            for name in ('stamp','verify','index'):m.setattr(exclusions,name,forbidden)
            for i in range(20):
                s.go_to(i%len(s.pool));s.toggle_tag(DEFAULT_TAGS[0]);s.toggle_selection()
                assert s.check_exclusions()['status']=='VERIFIED_SNAPSHOT'
                s.counts();s._snapshot()
            s.flush();assert forbidden.call_count==0
            assert not any(t.name=='sorter-source-monitor' for t in threading.enumerate())
        s.toggle_selection();s.toggle_tag(DEFAULT_TAGS[1]);s.flush()
        saved=copy.deepcopy(s.draft);s.close()
        s=SortingSession.resume(tmp_path/'draft')
        for key in ('labels','tags','cursor','history','revision'):assert s.draft[key]==saved[key]
        # No periodic source observation is claimed or performed.
        listing.write_text('e'*64+'\n')
        assert s.check_exclusions()['ok']
        with pytest.raises(ValueError):s.copy_labeled()
        assert not s.check_exclusions()['ok']
        assert s.draft['labels']==saved['labels'] and s.draft['tags']==saved['tags']
    finally:s.close()


def test_two_export_gates_independent_of_photo_count_and_abort_keeps_work(tmp_path,candidates,monkeypatch):
    s,listing=prepare(tmp_path,candidates)
    try:
        for i in range(len(s.pool)):
            s.go_to(i);s.toggle_selection();s.toggle_tag(DEFAULT_TAGS[0]);s.toggle_tag(DEFAULT_TAGS[1])
        chosen=copy.deepcopy(s.draft['labels']);tags=copy.deepcopy(s.draft['tags'])
        verify=Mock(wraps=exclusions.verify);monkeypatch.setattr(exclusions,'verify',verify)
        def changed(done,total,phase):
            if phase.startswith('Zapisywanie') and done==1:listing.write_text('e'*64+'\n')
        with pytest.raises(ValueError):s.copy_labeled(progress=changed)
        assert verify.call_count==2
        assert s.draft['copy_status']=='interrupted' and s.draft['labels']==chosen and s.draft['tags']==tags
        audit=json.loads((s.output/'sorting_manifest.json').read_bytes())
        assert audit['copy_status']!='completed' and not audit['exclusion_status']['ok']
        # Restore only this synthetic source, explicitly verify, safely retry.
        listing.write_text('f'*64+'\n');s.recheck_exclusions();verify.reset_mock()
        s.copy_labeled();assert verify.call_count==2
        assert s.draft['copy_status']=='completed'
        photos=list((s.output/'fotografie').glob('*.png'))
        assert len(photos)==len(chosen)==len({sha256_file(p) for p in photos})
        for v in s.draft['exports'].values():
            assert v['presentation_transform']['source_sha256']==v['sha256']
            assert v['presentation_transform']['presentation_profile']['canvas_size']==[1920,1080]
    finally:s.close()


def test_source_photo_change_during_copy_blocks_approval(tmp_path,candidates):
    s,_=prepare(tmp_path,candidates)
    try:
        s.toggle_selection();s.toggle_tag(DEFAULT_TAGS[2]);path=Path(s.current['source_path'])
        saved=copy.deepcopy(s.draft['labels'])
        def changed(done,total,phase):
            if phase.startswith('Zapisywanie'):path.write_bytes(b'changed private fixture')
        with pytest.raises(ValueError):s.copy_labeled(progress=changed)
        assert s.draft['copy_status']=='interrupted' and s.draft['labels']==saved
        assert s.draft['tags'] and not s.draft['last_export']
    finally:s.close()


def test_B_hardlinks_readonly_keep_training_and_duplicate_filters(tmp_path,native_f5a):
    src,packages,scope,_=native_f5a
    original=src/'1_new.png';os.link(original,src/'linked.png')
    s=SortingSession.scan(src,tmp_path/'linked_draft',packages,local_training_scope=scope,selection_mode='multilabel')
    try:
        linked=[r for r in s.state['records'] if r.get('source_read_proof',{}).get('link_count')==2]
        assert len(linked)==2 and {r['decision'] for r in linked}=={'unlabeled','duplicate_candidate'}
        counts=s.counts();assert counts['scan_reasons'].get('hardlink',0)==0
        assert sum(counts['scan_reasons'].values())==counts['total']
        assert counts['scan_reasons'].get('available',0)==counts['eligible']
    finally:s.close()


def test_writer_snapshot_is_stable_across_rename_undo_and_export(tmp_path,candidates):
    s,_=prepare(tmp_path,candidates)
    try:
        s.toggle_selection();s.toggle_tag(DEFAULT_TAGS[0]);s.copy_labeled()
        snapshot=s._snapshot();before=copy.deepcopy(snapshot)
        s.rename_bucket(DEFAULT_TAGS[0],'zmieniona nazwa')
        s.undo();s.toggle_tag('zmieniona nazwa');s.copy_labeled()
        assert snapshot==before
        assert s.current['selected'] and s.current['tags']==['zmieniona nazwa']
        # Also cover the old bucket mode's rename/undo entries.
        s.close()
        src,pkg=candidates
        s=SortingSession.scan(src,tmp_path/'old_buckets',[pkg],buckets=['A'],experiment_contract=experiment_contract(pkg))
        s.assign('A');snapshot=s._snapshot();before=copy.deepcopy(snapshot)
        s.rename_bucket('A','B');s.undo()
        assert snapshot==before and not s.current['bucket_name']
    finally:s.close()
