"""Optional Desktop station link. No scan, GT editing or periodic disk checks."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import logging

from PIL import Image
from . import presentation_profile


def validate_binding(value):
    if value is None:return None
    if (not isinstance(value,dict) or value.get('schema')!='alpr.station_binding.v1'
            or not isinstance(value.get('path'),str) or not Path(value['path']).is_absolute()
            or not isinstance(value.get('sha256'),str) or len(value['sha256'])!=64
            or value.get('presentation_sha256')!=presentation_profile.descriptor()['sha256']):
        raise ValueError('Nieprawidłowe powiązanie stanowiska Desktopu.')
    return deepcopy(value)


def read_station(path):
    raw=Path(path).read_bytes()
    if len(raw)>16*1024*1024:raise ValueError('Profil stanowiska jest zbyt duży.')
    doc=json.loads(raw);value=deepcopy(doc);expected=value.pop('sha256',None)
    actual=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    if expected!=actual or doc.get('schema')!='alpr.station_geometry.v1':raise ValueError('Niezgodny profil stanowiska.')
    if doc.get('presentation_profile')!=presentation_profile.descriptor():raise ValueError('Profil stanowiska zmienia geometrię prezentacji F3.')
    return doc


def reference(path):
    doc=read_station(path)
    return dict(schema='alpr.station_binding.v1',path=str(Path(path).absolute()),sha256=doc['sha256'],
        station_id=doc['station_id'],revision=doc['revision'],status=doc['status'],
        presentation_sha256=doc['presentation_profile']['sha256'])


def verify_binding(value,*,for_export=False):
    if value is None:return None
    validate_binding(value);current=reference(value['path'])
    if current!=value:raise ValueError('Stanowisko zmieniło się od otwarcia projektu. Wróć do Desktopu i otwórz Sortownię z aktualnym profilem; wybór jest zachowany.')
    if for_export and current['status']=='STALE':raise ValueError('Profil stanowiska jest nieaktualny. Zweryfikuj ustawienie w Desktopie; wybór jest zachowany.')
    return read_station(value['path'])


def renderer(value):
    if value is None:return presentation_profile.preview
    # Explicit project/session opening only. Navigation uses the captured bitmap.
    doc=verify_binding(value);preview=doc.get('preview')
    if not preview:raise ValueError('Brak podglądu F3 przygotowanego przez Desktop.')
    raw=Path(preview['path']).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=preview['sha256']:raise ValueError('Podgląd F3 ma niezgodny SHA.')
    import io
    with Image.open(io.BytesIO(raw)) as image:
        if image.size!=(1920,1080):raise ValueError('Podgląd F3 ma nieprawidłowy raster.')
        background=image.convert('RGB')
    return lambda image:presentation_profile.preview(image,background=background)


def gt_sizes(value):
    """Optional native GT size table, read once at resume; no GT is modified."""
    if not value:return {}
    path=Path(value['path']).parent/'gt_size_preview.json'
    if not path.is_file():return {}
    data=json.loads(path.read_bytes());plain=deepcopy(data);expected=plain.pop('sha256',None)
    actual=hashlib.sha256(json.dumps(plain,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    if expected!=actual or data.get('schema')!='alpr.station_gt_size_preview.v1' or data.get('station_sha256')!=value['sha256']:
        return {}
    if hashlib.sha256(Path(data['reference_path']).read_bytes()).hexdigest()!=data['reference_sha256']:return {}
    return data['sizes_by_image_sha256']


def size_caption(rows):
    if not rows:return 'Wymiary tablic: N/A — brak dokładnej geometrii GT z Z2.'
    parts=[]
    for row in rows:
        stages=[]
        for key,label in (('original','oryginał'),('tv','TV'),('camera_forecast','kamera — prognoza')):
            v=row.get(key,{})
            stages.append(f"{label}: {v['width_px']:.1f} × {v['height_px']:.1f} px" if v.get('status') in ('MEASURED','PREDICTED') else label+': N/A')
        parts.append(' · '.join(stages))
    return '\n'.join(parts)


def configure_launch(project_path,station_path=None,*,store_home=None):
    from .project import Project,ProjectStore
    project=Project.open(project_path,logging.exception)
    try:
        setup,problem=project.configuration()
        if problem:raise ValueError(problem)
        if station_path:
            doc=read_station(station_path)
            if doc['project_id']!=project.data['project_id']:raise ValueError('Stanowisko należy do innego projektu Sortowni.')
            setup['station_geometry']=reference(station_path)
            project.update(setup,project.binding);project.flush()
        ProjectStore(store_home).remember(project)
    finally:project.close()
