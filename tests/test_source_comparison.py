"""Four bounded cases; live Windows UI acceptance is case five."""
import copy
import csv
import json
from pathlib import Path
import shutil

import pytest
from conftest import image, model_package, experiment_contract
from test_local_training import native_f5a
from alpr_eval_sorter import exclusions
from alpr_eval_sorter.core import SortingSession as LegacySession
from alpr_eval_sorter.packages import read_package, sha256_file, SPLITS
from alpr_eval_sorter.session import SortingSession, DEFAULT_TAGS


def three_sets(tmp_path):
    values=[{1,2,3},{2,3,4},{3,5}];sources=[]
    for i,values in enumerate(values):
        path=tmp_path/f'set{i}.txt';path.write_text('\n'.join(f'{n:064x}' for n in sorted(values)),encoding='utf-8')
        sources.append(exclusions.read_list(path))
    return sources


def test_01_names_pins_resume_and_old_sessions(tmp_path):
    a=image(tmp_path/'first/images/old.png','red');b=image(tmp_path/'second/images/old.png','blue')
    sources=[exclusions.read_folder(a.parent),exclusions.read_folder(b.parent)];original=copy.deepcopy(sources)
    names=exclusions.source_names(sources)
    assert set(names.values())=={'first / images','second / images'}
    duplicate=exclusions.source_names(sources,{exclusions.source_id(s):'Ten sam opis' for s in sources})
    assert len(set(duplicate.values()))==2
    src=tmp_path/'candidates';image(src/'new.png','green')
    package=read_package(model_package(tmp_path/'model.alprmodel',{'a'*64:['train']}))
    session=SortingSession.scan(src,tmp_path/'selection',[package],exclusion_sources=sources,
                               selection_mode='multilabel',experiment_contract=experiment_contract(package))
    sid=exclusions.source_id(sources[0]);session.toggle_selection();session.toggle_tag(DEFAULT_TAGS[0])
    session.set_source_label(sid,'Materiał porównywany');session.flush();session.close()
    assert sources==original
    session=SortingSession.resume(tmp_path/'selection')
    try:
        assert session.source_labels[sid]=='Materiał porównywany'
        assert session.exclusion_sources==original and exclusions.verify(session.exclusion_sources)
        assert session.current['selected'] and session.current['tags']==[DEFAULT_TAGS[0]]
        session.set_source_label(sid,'Nowa czytelna nazwa')
        assert session.copy_exclusion_issue()=='' and session.copy_labeled()['copied']==1
    finally:session.close()
    old=LegacySession.scan(src,tmp_path/'legacy',[package],buckets=['DAY']);old.close()
    old=SortingSession.resume(tmp_path/'legacy')
    try:assert old.source_labels=={} and not old.multilabel
    finally:old.close()


def test_02_pair_matrix_triple_overlap_and_two_repeat_counts(tmp_path):
    sources=three_sets(tmp_path)
    assert exclusions.overlap_summary(sources)=={'sources':3,'sum_counts':8,'union':5,'excess_entries':3,'shared_unique_sha':2}
    audit=exclusions.DatasetComparison(sources)
    assert audit.matrix()==[[3,2,1],[2,3,1],[1,1,2]]
    assert audit.intersection(exclusions.source_id(sources[0]),exclusions.source_id(sources[2]))==[f'{3:064x}']


def test_03_reference_union_exports_no_guessed_paths_and_f4_unknown(tmp_path):
    sources=three_sets(tmp_path);labels={exclusions.source_id(s):n for s,n in zip(sources,['EVAL','FINAL','Pozostałe'])}
    audit=exclusions.DatasetComparison(sources,labels);target=exclusions.source_id(sources[1])
    compared=audit.comparison(target)
    assert target not in compared['reference_source_ids']
    assert (compared['collision_count'],compared['not_in_union_count'])==(2,1)
    assert compared['not_in_union_sha256']==[f'{4:064x}']
    assert compared['f4']=={'status':'NOT_VERIFIED','source_id':None,'collision_count':None}
    assert all(r['path'] is None and r['message']=='brak ścieżki' for r in audit.locations(f'{2:064x}'))
    result=audit.export(tmp_path/'reports',target);root=Path(result['directory'])
    assert exclusions.read_list(root/'sha_bez_kolizji.txt')['hashes']==[f'{4:064x}']
    assert len(exclusions.read_list(root/'sha_kolizje.txt')['hashes'])==2
    report=json.loads((root/'audyt_zbiorow.json').read_text('utf-8'))
    assert report['source_pins']==sources and len(report['records'])==3
    with (root/'audyt_zbiorow.csv').open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
    assert len(rows)==3 and rows[-1]['collision_status']=='NOT_IN_REFERENCE_UNION'
    assert json.loads(rows[-1]['verified_photo_paths'])==[]
    assert Path(audit.export(tmp_path/'reports',target)['directory'])!=root
    with pytest.raises(ValueError):audit.comparison(target,target)
    assert audit.comparison(target,exclusions.source_id(sources[0]))['f4']['collision_count']==2
    csvlist=tmp_path/'hashes.csv';csvlist.write_text('SHA-256\n'+'a'*64+'\n',encoding='utf-8')
    csv_audit=exclusions.DatasetComparison([exclusions.read_list(csvlist),sources[0]])
    assert csv_audit.locations('a'*64)[0]['status']=='NO_PATH'


def test_04_stale_source_preserves_decisions_copy_and_training_B(tmp_path,native_f5a):
    src,packages,scope,_paths=native_f5a
    earlier=image(tmp_path/'past/images/old.png','orange');original=exclusions.read_folder(earlier.parent)
    s=SortingSession.scan(src,tmp_path/'working',packages,local_training_scope=scope,
                          exclusion_sources=[original],selection_mode='multilabel')
    try:
        s.toggle_selection();s.toggle_tag(DEFAULT_TAGS[0]);s.toggle_tag(DEFAULT_TAGS[1])
        chosen=Path(s.current['source_path']);chosen_sha=s.current['candidate_sha256']
        assert s.copy_labeled()['copied']==1 and s.copy_labeled()['unchanged']==1
        assert len(list((s.output/'fotografie').glob('*')))==1
        target=tmp_path/'reuse/images';target.mkdir(parents=True)
        shutil.copy2(chosen,target/'chosen.png')
        known=next(Path(r['source_path']) for r in s.state['records'] if r['decision']=='excluded_model_overlap')
        shutil.copy2(known,target/'training.png')
        sources=[original,exclusions.read_folder(target)]
        audit=exclusions.DatasetComparison(sources,training_context=dict(packages=packages,splits=list(SPLITS),local_training_scope=scope))
        compared=audit.comparison(exclusions.source_id(sources[1]))
        assert (compared['collision_count'],compared['not_in_union_count'])==(1,1)
        assert compared['training']['known_sha_count']==3
        path=str(target/'chosen.png');assert audit.preview_bytes(path,chosen_sha)==chosen.read_bytes()
        assert audit.locations(chosen_sha)[0]['status']=='VERIFIED'
        shutil.copy2(chosen,earlier.parent/'newly_excluded.png')
        assert audit.current_status()['ok'] and s.check_exclusions()['ok']  # pinned snapshot
        with pytest.raises(ValueError):audit.require_current(full=True)
        with pytest.raises(ValueError):audit.preview_bytes(path,chosen_sha)
        with pytest.raises(ValueError):audit.export(tmp_path/'forbidden',exclusions.source_id(sources[1]))
        with pytest.raises(ValueError):s.copy_labeled()
        assert s.current['selected'] and len(s.current['tags'])==2
        s.recheck_exclusions()
        assert s.current['selected'] and len(s.current['tags'])==2
        with pytest.raises(ValueError):s.copy_labeled()
        assert len(list((s.output/'fotografie').glob('*')))==1
    finally:s.close()
