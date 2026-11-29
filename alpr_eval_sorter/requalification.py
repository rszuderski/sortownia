"""One native scan in a new directory; inherit decisions by verified image SHA.

The live parent project/session is never opened with a write lock or modified.
No pictures, model weights, exports or GT are copied by this operation.
"""
import copy
import hashlib
import json
import tempfile
from pathlib import Path

from .core import atomic_write,json_bytes,now
from .session import SortingSession
from .project import Project,ProjectStore,SUFFIX,session_binding


def digest(raw):return hashlib.sha256(raw).hexdigest()


def snapshot_project(path):
    path=Path(path).absolute()
    for _ in range(3):
        raw_project=path.read_bytes();doc=json.loads(raw_project)
        if not doc.get('session'):raise ValueError('Projekt nie ma przygotowanej sesji do ponownej kwalifikacji.')
        parent=Path(doc['session']['output_dir'])
        raw_state=(parent/'sorting_session.json').read_bytes();raw_draft=(parent/'sorting_draft.json').read_bytes()
        # The private project copy reuses the existing reader, without taking
        # the operator's live project lock or opening a SortingSession there.
        with tempfile.TemporaryDirectory(prefix='sorter-project-readonly-') as tmp:
            clone=Path(tmp)/('snapshot'+SUFFIX);clone.write_bytes(raw_project)
            view=Project.open(clone,lambda *_a:None)
            try:setup,problem=view.configuration()
            finally:view.close()
        if problem:raise ValueError(problem)
        if (path.read_bytes()!=raw_project or (parent/'sorting_session.json').read_bytes()!=raw_state
            or (parent/'sorting_draft.json').read_bytes()!=raw_draft):continue
        state=json.loads(raw_state);draft=json.loads(raw_draft)
        if state.get('version')!=2:raise ValueError('Wersjonowanie skanu wymaga istniejącego szkicu v2.')
        if draft['session_sha256']!=digest(raw_state) or draft['session_id']!=state['session_id']:
            raise ValueError('Szkic rodzica nie odpowiada skanowi.')
        return dict(project_path=str(path),output=str(parent),project=doc,state=state,draft=draft,setup=setup,
            raw=dict(project=raw_project,state=raw_state,draft=raw_draft),
            proof=dict(project_sha256=digest(raw_project),session_sha256=digest(raw_state),draft_sha256=digest(raw_draft),
                session_id=state['session_id'],draft_revision=draft['revision']))
    raise ValueError('Projekt lub szkic zmieniał się podczas odczytu. Dokończ bieżącą zmianę i ponów odczyt metadanych.')


def scan_configuration(setup):
    # Catalog names, target, cursor and operator decisions may legitimately
    # evolve while the native scan runs; they are read again before migration.
    return {k:setup[k] for k in ('source_dir','packages','experiment_contract','contract_source',
        'local_training_scope','exclusion_sources','split_filter','selection_mode','presentation_profile')}


def inherit_choices(session,parent):
    old=parent['draft'];old_rows=parent['state']['records'];mode=parent['setup']['selection_mode']
    eligible={session.state['records'][i]['candidate_sha256']:i for i in session.pool}
    all_by_sha={}
    for i,r in enumerate(session.state['records']):
        if r.get('candidate_sha256'):all_by_sha.setdefault(r['candidate_sha256'],[]).append(i)
    mapped={};unresolved=[]
    indices=set(old['labels'])|set(old.get('tags',{}))|{str(e['index']) for e in old['history']}
    if old.get('cursor') is not None:indices.add(str(old['cursor']))
    mandatory=set(old['labels'])|set(old.get('tags',{}))
    for key in sorted(indices,key=int):
        source=old_rows[int(key)];sha=source.get('candidate_sha256')
        target=eligible.get(sha)
        if target is None:
            unresolved.append(dict(old_index=int(key),sha256=sha,source_path=source['source_path'],
                selected=key in old['labels'],tags=old.get('tags',{}).get(key,[]),
                new_indices=all_by_sha.get(sha,[]),reason='NO_QUALIFIED_REPRESENTATIVE_WITH_VERIFIED_SHA',mandatory=key in mandatory))
        else:mapped[key]=str(target)
    # Recheck only photographs with current human decisions, not the full pool.
    # A shared SHA can select an earlier newly-readable duplicate representative.
    for target in {mapped[k] for k in mandatory if k in mapped}:
        session._source_bytes(session.state['records'][int(target)])
    if len(set(mapped[k] for k in mandatory if k in mapped))!=len([k for k in mandatory if k in mapped]):
        raise ValueError('Wiele decyzji rodzica dotyczy tego samego SHA; nie połączono ich automatycznie.')
    with session.mutex:
        session.draft['labels']={mapped[k]:v for k,v in old['labels'].items() if k in mapped}
        session.draft['buckets']=list(old['buckets'])
        if mode=='multilabel':
            session.draft['tags']={mapped[k]:list(v) for k,v in old.get('tags',{}).items() if k in mapped}
            session.draft['tag_catalog']=list(old['tag_catalog'])
            session.draft['selection_target']=old.get('selection_target')
        session.draft['history']=[dict(copy.deepcopy(e),index=int(mapped[str(e['index'])])) for e in old['history'] if str(e['index']) in mapped]
        session.draft['label_times']={mapped[k]:v for k,v in old.get('label_times',{}).items() if k in mapped}
        if 'local_reviews' in session.draft:
            session.draft['local_reviews']={mapped[k]:copy.deepcopy(v) for k,v in old.get('local_reviews',{}).items() if k in mapped}
        cursor=mapped.get(str(old.get('cursor')))
        session.draft['cursor']=int(cursor) if cursor is not None else session.pool[0] if session.pool else None
        session.draft['source_labels']=dict(parent['setup']['source_labels'])
        # The parent's existing exports stay owned by the parent's session.
        session.draft['exports']={};session.draft['last_export']=None;session.draft['copy_status']='never'
        migration=dict(schema='alpr.sorter_choice_inheritance.v1',parent_project=parent['project_path'],parent_output=parent['output'],
            parent_proof=parent['proof'],basis='VERIFIED_SHA256_NOT_FILENAME_OR_INDEX',
            selected_before=len(old['labels']),selected_after=len(session.draft['labels']),
            tagged_before=len(old.get('tags',{})),tagged_after=len(session.draft.get('tags',{})),
            history_before=len(old['history']),history_after=len(session.draft['history']),
            index_map=mapped,unresolved=unresolved,parent_exports_retained=len(old['exports']),
            cursor_transferred=cursor is not None,status='PASS' if not any(r['mandatory'] for r in unresolved) else 'PARTIAL_NOT_ACTIVATED')
        session.draft['migration']=migration
        session.draft['events']=[dict(action='inherit_choices_verified_sha',timestamp=now(),parent_proof=parent['proof'])]
        session._recount();session._validate_draft();session._changed()
    session.flush();session._write_manifests()
    return migration


def create_scan_version(project_path,output,new_project_path,*,store_home=None,progress=None):
    """Single candidate scan; operator metadata can be refreshed without rescanning."""
    output=Path(output).absolute();new_project_path=Path(new_project_path).absolute()
    if output.exists() or new_project_path.exists():raise ValueError('Nowa wersja musi mieć nowy folder i nowy plik projektu.')
    parent=snapshot_project(project_path);setup=parent['setup']
    store=ProjectStore(store_home);recent=store.home/'last_project.json'
    recent_before=recent.read_bytes() if recent.exists() else None
    output.mkdir(parents=True,exist_ok=False)
    plan=dict(schema='alpr.sorter_scan_version.v1',created_at=now(),parent_project=str(project_path),parent_proof=parent['proof'],
        output=str(output),project_path=str(new_project_path),status='PREPARING',candidate_scan_calls=0)
    atomic_write(output/'requalification.json',json_bytes(plan))
    new=None
    try:
        from .packages import read_package,sha256_file
        if [read_package(p['path']) for p in setup['packages']]!=setup['packages']:raise ValueError('Pakiety projektu zmieniły się przed skanem.')
        if setup['contract_source'] and sha256_file(setup['contract_source']['path'])!=setup['contract_source']['sha256']:
            raise ValueError('Kontrakt projektu zmienił się przed skanem.')
        plan.update(status='SCANNING',candidate_scan_calls=1);atomic_write(output/'requalification.json',json_bytes(plan))
        mode=setup['selection_mode'];target=int(setup['target_text']) if setup['target_text'].strip() else None
        new=SortingSession.scan(setup['source_dir'],output,setup['packages'],setup['split_filter'],setup['catalogs']['buckets'],
            experiment_contract=setup['experiment_contract'],local_training_scope=setup['local_training_scope'],
            exclusion_sources=setup['exclusion_sources'],source_labels=setup['source_labels'],selection_mode=mode,
            tags=setup['catalogs']['multilabel'],selection_target=target,
            progress=(lambda n,total:progress(n,total,'scan')) if progress else None)
        plan['scan_completed_at']=now();plan['records']=len(new.state['records'])
        for attempt in range(1,4):
            latest=snapshot_project(project_path)
            if scan_configuration(latest['setup'])!=scan_configuration(setup):
                raise ValueError('Konfiguracja źródeł rodzica zmieniła się podczas skanu. Skan zachowany; nie przełączono projektu.')
            folder=output/f'parent_snapshot_{attempt:02d}';folder.mkdir()
            for key,raw in latest['raw'].items():atomic_write(folder/(key+'.json'),raw)
            migration=inherit_choices(new,latest)
            atomic_write(folder/'source_proof.json',json_bytes(latest['proof']))
            if (Path(latest['output'])/'sorting_draft.json').read_bytes()==latest['raw']['draft'] and Path(project_path).read_bytes()==latest['raw']['project']:
                break
        else:raise ValueError('Decyzje rodzica nadal się zmieniają. Zachowano nowy skan; można dokończyć przeniesienie bez ponownego skanowania.')
        plan.update(parent_snapshot=str(folder),migration=migration,counts=new.counts(),status=migration['status'])
        atomic_write(output/'requalification.json',json_bytes(plan))
        if migration['status']!='PASS':return plan
        updated=copy.deepcopy(latest['setup']);updated['output_dir']=str(output)
        child=Project.create(new_project_path,new.log.exception,setup=updated,binding=session_binding(new))
        try:
            now_recent=recent.read_bytes() if recent.exists() else None
            if now_recent==recent_before:
                store.remember(child);plan['last_project_updated']=True
            else:plan['last_project_updated']=False
        finally:child.close()
        plan.update(status='PASS',completed_at=now());atomic_write(output/'requalification.json',json_bytes(plan))
        return plan
    except BaseException as exc:
        plan.update(status='INCOMPLETE_NOT_ACTIVATED',error=str(exc));atomic_write(output/'requalification.json',json_bytes(plan))
        raise
    finally:
        if new:new.close()
