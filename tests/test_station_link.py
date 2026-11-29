from pathlib import Path
from copy import deepcopy
import hashlib,json
import pytest
from conftest import experiment_contract
from alpr_eval_sorter import desktop_bridge as bridge,presentation_profile as pp,project
from alpr_eval_sorter.session import SortingSession


def station(path,project_id='a'*32,revision=1):
    value=dict(schema='alpr.station_geometry.v1',station_id='synthetic-station',project_id=project_id,
        revision=revision,status='NOT_VERIFIED',presentation_profile=pp.descriptor())
    value['sha256']=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    path.write_text(json.dumps(value),encoding='utf-8');return bridge.reference(path)


def test_project_link_before_scan_and_old_project_compatibility(tmp_path,monkeypatch):
    path=tmp_path/'p.sortownia.json';p=project.Project.create(path,lambda *_:None)
    identity=p.data['project_id'];p.close();profile=tmp_path/'station_geometry.json';expected=station(profile,identity)
    monkeypatch.setattr(SortingSession,'scan',lambda *_a,**_kw:pytest.fail('Do not scan for project link'))
    bridge.configure_launch(path,profile,store_home=tmp_path/'home')
    opened=project.ProjectStore(tmp_path/'home').restore(lambda *_:None)
    try:
        setup,error=opened.configuration();assert not error and setup['station_geometry']==expected
        assert opened.binding is None
    finally:opened.close()


def test_station_change_during_export_blocks_approval_but_retains_selection(tmp_path,candidates):
    source,package=candidates
    s=SortingSession.scan(source,tmp_path/'output',[package],experiment_contract=experiment_contract(package),selection_mode='multilabel')
    try:
        s.toggle_selection();s.toggle_tag(s.classification_names[0]);s.flush()
        profile=tmp_path/'station_geometry.json';s.set_station(station(profile));labels=deepcopy(s.draft['labels']);tags=deepcopy(s.draft['tags'])
        changed=[False]
        def progress(_n,_total,_phase):
            if not changed[0]:station(profile,revision=2);changed[0]=True
        with pytest.raises(ValueError,match='Stanowisko'):s.copy_labeled(progress=progress)
        assert s.draft['labels']==labels and s.draft['tags']==tags and s.draft['copy_status']=='interrupted'
        assert not s.draft['last_export']
    finally:s.close()
