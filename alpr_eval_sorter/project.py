"""Configuration before a scan; prepared projects reference the native session.

Project save/load never enumerate image folders or verify external inventories.
Those checks remain at explicit preparation, native resume and export gates.
"""
import copy
import hashlib
import json
import os
import threading
import uuid
from pathlib import Path

from .core import OutputLock, atomic_write, json_bytes, now
from .draft import DraftWriter
from .session import DEFAULT_TAGS
from .packages import SPLITS
from . import presentation_profile

SCHEMA = 'alpr.sorter_project.v1'
SUFFIX = '.sortownia.json'


def default_home():
    return Path(os.environ.get('ALPR_SORTER_PROJECT_HOME') or
        str(Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'ALPR_Sortownia'))


def default_setup():
    return dict(source_dir='',output_dir='',packages=[],experiment_contract=None,contract_source=None,
        local_training_scope=None,exclusion_sources=[],source_labels={},split_filter=list(SPLITS),
        selection_mode='multilabel',catalogs=dict(multilabel=list(DEFAULT_TAGS),buckets=['DAY','NIGHT']),
        target_text='500',presentation_profile=presentation_profile.descriptor(),station_geometry=None)


def _read(path, limit=256*1024*1024):
    path=Path(path)
    with path.open('rb') as stream:
        raw=stream.read(limit+1)
    if len(raw)>limit:raise ValueError('Plik metadanych przekracza dopuszczalny rozmiar.')
    return json.loads(raw.decode('utf-8-sig')),hashlib.sha256(raw).hexdigest()


def _validate_setup(setup):
    if not isinstance(setup,dict):raise ValueError('Brak konfiguracji projektu.')
    full=default_setup();full.update(setup)
    if full['selection_mode'] not in ('buckets','multilabel'):raise ValueError('Nieznany tryb wyboru w projekcie.')
    for key in ('source_dir','output_dir','target_text'):
        if not isinstance(full[key],str):raise ValueError('Nieprawidłowe pole projektu: '+key)
    if not isinstance(full['catalogs'],dict) or set(full['catalogs'])!={'multilabel','buckets'}:
        raise ValueError('Brak zapisanych nazw cech lub koszyków.')
    from .session import validate_tag_name
    from .core import validate_bucket_name
    for mode,values in full['catalogs'].items():
        if not isinstance(values,list) or any(not isinstance(v,str) for v in values):raise ValueError('Nieprawidłowa lista nazw.')
        validator=validate_tag_name if mode=='multilabel' else validate_bucket_name
        if len({validator(v).casefold() for v in values})!=len(values) or (mode=='multilabel' and len(values)>10):
            raise ValueError('Powtórzone nazwy lub więcej niż 10 cech.')
    if not isinstance(full['split_filter'],list) or not set(full['split_filter'])<=set(SPLITS):raise ValueError('Nieprawidłowe splity projektu.')
    if not all(isinstance(full[k],list) for k in ('packages','exclusion_sources')) or not isinstance(full['source_labels'],dict):
        raise ValueError('Nieprawidłowy zapis modeli lub wykluczeń.')
    from .exclusions import index
    index(full['exclusion_sources'])  # pure cached metadata validation, no filesystem
    for source in full['exclusion_sources']:
        if not isinstance(source.get('path'),str) or not isinstance(source.get('format'),str):raise ValueError('Nieprawidłowe źródło wykluczeń w projekcie.')
    for package in full['packages']:
        if not isinstance(package,dict) or not isinstance(package.get('path'),str) or not isinstance(package.get('models'),list):
            raise ValueError('Nieprawidłowy zapis pakietu w projekcie.')
        if not isinstance(package.get('sha256'),str) or len(package['sha256'])!=64:raise ValueError('Brak pinu pakietu w projekcie.')
        for model in package['models']:
            if not isinstance(model,dict) or any(k not in model for k in ('model_id','role','name','dataset_id','source_scene_hashes','source_scene_hash_count','status','status_message')):
                raise ValueError('Niekompletny opis modelu w projekcie. Wczytaj właściwy projekt.')
    if full['local_training_scope'] is not None and not isinstance(full['local_training_scope'],dict):raise ValueError('Nieprawidłowy profil B.')
    if full['experiment_contract'] is not None and not isinstance(full['experiment_contract'],dict):raise ValueError('Nieprawidłowy kontrakt.')
    if full['presentation_profile']!=presentation_profile.descriptor():
        raise ValueError('Projekt wymaga innego profilu prezentacji. Nie zastąpiono jego geometrii.')
    from .desktop_bridge import validate_binding
    validate_binding(full.get('station_geometry'))  # cached metadata only
    return full


def session_metadata(output, expected=None):
    """Read two metadata files, never images or external exclusion/model paths."""
    output=Path(output).absolute()
    state,sha=_read(output/'sorting_session.json')
    if not isinstance(state,dict) or state.get('schema') not in ('alpr.eval_sorting_session.v1','alpr.eval_sorting_session.v2'):
        raise ValueError('Nieobsługiwana sesja wyboru.')
    if os.path.normcase(os.path.abspath(state['output_dir']))!=os.path.normcase(str(output)):
        raise ValueError('Folder sesji został przeniesiony; przywróć jego zapisaną lokalizację.')
    if expected and (state.get('session_id')!=expected['session_id'] or sha!=expected['session_sha256']):
        raise ValueError('Projekt wskazuje inną wersję sesji. Nie podłączono jej automatycznie.')
    draft={}
    if state.get('version')==2:
        draft,_=_read(output/'sorting_draft.json')
        if draft.get('session_id')!=state['session_id'] or draft.get('session_sha256')!=sha:
            raise ValueError('Szkic nie odpowiada sesji. Zachowano powiązanie projektu.')
    supplement=draft.get('model_supplement') or {}
    mode=state.get('selection_mode','buckets');setup=default_setup()
    setup.update(source_dir=state['source_dir'],output_dir=str(output),
        packages=supplement.get('packages',state['packages']),
        experiment_contract=supplement.get('experiment_contract',state.get('experiment_contract')),
        contract_source=supplement.get('contract_source'),local_training_scope=state.get('local_training_scope'),
        exclusion_sources=draft.get('exclusion_sources',state.get('exclusion_sources',[])),
        source_labels=draft.get('source_labels',state.get('source_labels',{})),split_filter=state['split_filter'],selection_mode=mode,
        target_text=str(draft.get('selection_target',state.get('selection_target')) or ''),station_geometry=draft.get('station_geometry'))
    setup['catalogs'][mode]=list(draft.get('tag_catalog',state.get('tag_catalog',[])) if mode=='multilabel' else draft.get('buckets',state['buckets']))
    binding=dict(output_dir=str(output),source_dir=state['source_dir'],session_id=state['session_id'],session_sha256=sha)
    return _validate_setup(setup),binding


def session_binding(session):
    return dict(output_dir=str(session.output),source_dir=session.state['source_dir'],
        session_id=session.state['session_id'],session_sha256=session.draft['session_sha256'])


class Project:
    def __init__(self,path,data,log_error,*,new=False):
        self.path=Path(path).absolute()
        if not self.path.name.lower().endswith(SUFFIX):raise ValueError('Zapisz projekt jako plik *'+SUFFIX+'. Nie nadpisano danych sesji.')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        lock_path=self.path.with_name('.'+self.path.name+'.lock')
        for p in (self.path,lock_path):
            if p.is_symlink() or (p.exists() and p.stat().st_nlink>1):raise ValueError('Plik projektu nie może być dowiązaniem.')
        try:self.lock=OutputLock(self.path.parent,filename=lock_path.name)
        except ValueError as exc:
            raise ValueError('Ten projekt jest już otwarty w innym oknie Sortowni. Zamknij tamto okno albo otwórz inny projekt.') from exc
        self.mutex=threading.RLock();self.closed=False;self.writer=None
        try:
            self.data=copy.deepcopy(data);self.expected_sha=None
            if self.path.exists():
                existing,sha=_read(self.path,64*1024*1024)
                if not isinstance(existing,dict) or existing.get('schema')!=SCHEMA:raise ValueError('Wskazany plik nie jest projektem Sortowni.')
                if not new and existing!=data:raise ValueError('Projekt zmienił się podczas otwierania.')
                self.expected_sha=sha
            elif not new:raise ValueError('Plik projektu nie istnieje.')
            if new:self._write(self.data)
            self.writer=DraftWriter(self.snapshot,self._write,log_error,self.data['revision'])
        except BaseException:
            self.lock.close();raise

    @classmethod
    def create(cls,path,log_error,*,setup=None,binding=None):
        setup=_validate_setup(setup or default_setup())
        data=dict(schema=SCHEMA,project_id=uuid.uuid4().hex,revision=0,created_at=now(),updated_at=now(),setup=setup,session=binding)
        if binding:data['setup']=cls.linked_setup(setup)
        return cls(path,data,log_error,new=True)

    @staticmethod
    def linked_setup(setup):
        # No duplicate scan, inventory, classifications or history once linked.
        return {k:copy.deepcopy(setup.get(k)) for k in ('catalogs','presentation_profile','contract_source','station_geometry')}

    @classmethod
    def open(cls,path,log_error):
        data,_=_read(path,64*1024*1024)
        if not isinstance(data,dict) or data.get('schema')!=SCHEMA or not isinstance(data.get('project_id'),str) or type(data.get('revision')) is not int:
            raise ValueError('Nieprawidłowy projekt Sortowni.')
        _validate_setup(data.get('setup'))
        binding=data.get('session')
        if binding and (not isinstance(binding,dict) or not all(isinstance(binding.get(k),str) and binding[k] for k in ('output_dir','session_id','session_sha256'))):
            raise ValueError('Nieprawidłowe powiązanie sesji w projekcie.')
        return cls(path,data,log_error)

    @property
    def binding(self):return self.data.get('session')

    def configuration(self):
        if not self.binding:return copy.deepcopy(_validate_setup(self.data['setup'])),''
        try:
            setup,_=session_metadata(self.binding['output_dir'],self.binding)
            active=setup['selection_mode'];catalogs=copy.deepcopy(self.data['setup'].get('catalogs',setup['catalogs']))
            catalogs[active]=setup['catalogs'][active];setup['catalogs']=catalogs
            setup['presentation_profile']=self.data['setup']['presentation_profile']
            setup['station_geometry']=self.data['setup'].get('station_geometry',setup.get('station_geometry'))
            if not setup['contract_source']:setup['contract_source']=self.data['setup'].get('contract_source')
            return setup,''
        except (OSError,ValueError,KeyError,TypeError) as exc:
            setup=default_setup();setup.update(self.data['setup'])
            setup.update(source_dir=self.binding.get('source_dir',''),output_dir=self.binding['output_dir'])
            return setup,'Nie można odczytać powiązanej sesji: '+str(exc)+' Przywróć dostęp do tego samego folderu; nie wykonuj nowego skanu.'

    def update(self,setup,binding):
        with self.mutex:
            value=self.linked_setup(setup) if binding else copy.deepcopy(setup)
            if value==self.data['setup'] and binding==self.binding:return
            self.data=dict(self.data,setup=value,session=copy.deepcopy(binding),revision=self.data['revision']+1,updated_at=now())
            self.writer.request(self.data['revision'])

    def snapshot(self):
        with self.mutex:return dict(self.data)  # published nested blocks are replaced, never edited

    def _write(self,data):
        if self.expected_sha is not None:
            if not self.path.is_file() or hashlib.sha256(self.path.read_bytes()).hexdigest()!=self.expected_sha:
                raise ValueError('Plik projektu zmieniono poza aplikacją. Zapisz swoją konfigurację przez „Zapisz jako”.')
        raw=json_bytes(data);atomic_write(self.path,raw);self.expected_sha=hashlib.sha256(raw).hexdigest()

    def flush(self):self.writer.flush(self.data['revision'])

    def close(self, *, flush=True):
        if not self.closed:
            if flush:self.flush()
            self.writer.stop();self.lock.close();self.closed=True

    def save_as(self,path,log_error):
        if os.path.normcase(os.path.abspath(path))==os.path.normcase(str(self.path)):
            self.flush();return self
        return self.create(path,log_error,setup=self.data['setup'],binding=self.binding)


class ProjectStore:
    def __init__(self,home=None):
        self.home=Path(home or default_home()).absolute()

    def remember(self,project):
        self.home.mkdir(parents=True,exist_ok=True)
        atomic_write(self.home/'last_project.json',json_bytes(dict(schema='alpr.sorter_recent_project.v1',path=str(project.path))))

    def new(self,log_error):
        return Project.create(self.home/'projects'/('Projekt_'+uuid.uuid4().hex[:8]+SUFFIX),log_error)

    def restore(self,log_error):
        pointer=self.home/'last_project.json'
        if pointer.exists():
            recent,_=_read(pointer,64*1024)
            if recent.get('schema')!='alpr.sorter_recent_project.v1':raise ValueError('Nieprawidłowy zapis ostatniego projektu.')
            return Project.open(recent['path'],log_error)
        return self.new(log_error)
