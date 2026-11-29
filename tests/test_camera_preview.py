"""Small synthetic geometry/cache/Tk checks; never a physical station approval."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import time
from types import SimpleNamespace as NS

import pytest
from PIL import Image,ImageDraw
from alpr_eval_sorter import presentation_profile as p,desktop_bridge as bridge
from alpr_eval_sorter.preview import PreviewCache


def mt_record(roi=(190,120,850,560)):
    l,t,r,b=roi;w,h=r-l,b-t;f=p.f32;scale=min(f(512/w),f(512/h))
    px,py=f(f(512-f(w*scale))*.5),f(f(512-f(h*scale))*.5)
    return dict(status='WRITTEN',roi_camera_xy=list(roi),input_width=512,input_height=512,
        input_scale=scale,input_pad_x=px,input_pad_y=py,
        input_geometry=dict(schema='alpr.mt_preprocess_geometry.v1',method='ANDROID_CANVAS_RECTF_LETTERBOX',
            arithmetic='JAVA_FLOAT32',padding_rgb=114,source_width=w,source_height=h,source_rect_px=[0,0,w,h],
            tensor_width=512,tensor_height=512,destination_rect_px=[px,py,f(px+f(w*scale)),f(py+f(h*scale))],
            interpolation='ANDROID_PAINT_FILTER_BITMAP'))


def profile(tmp_path,project_id='a'*32):
    board=Image.new('RGB',(1920,1080),'black');ImageDraw.Draw(board).rectangle((20,20,100,100),fill='red')
    path=tmp_path/'board.png';board.save(path)
    camera=dict(coordinate_space='camera_bitmap_after_camerax_crop_rotation_before_tv_bbox',source_image_width=1200,source_image_height=800)
    measured=dict(H_TV_to_camera=[[.5,0,40],[0,.5,70],[0,0,1]],frame_size=[1200,800],camera=camera,
        direction='TV_BOARD_PIXELS_TO_ACTUAL_CAMERA_BITMAP',archive_sha256='b'*64,session_id='SYNTHETIC',
        source_stamp=dict(source_sequence=1),source_image=dict(sha256='c'*64),input_region=[190,120,850,560])
    sample=dict(status='PASS',**deepcopy(measured),actual_mt_inputs=[mt_record()])
    return dict(schema='alpr.station_geometry.v1',status='VERIFIED',station_id='SYNTHETIC_TEST_ONLY',project_id=project_id,revision=1,
        presentation_profile=p.descriptor(),preview=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
        actual_measurement=measured,selected_capture='synthetic',captures=[dict(capture_id='synthetic',status='PASS',
            archive_sha256='b'*64,session_id='SYNTHETIC',representative=sample)])


def seal(doc,path):
    doc=deepcopy(doc);doc.pop('sha256',None)
    doc['sha256']=hashlib.sha256(json.dumps(doc,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    path.write_text(json.dumps(doc),encoding='utf-8')
    return bridge.reference(path)


def wait_for(predicate,root=None):
    limit=time.monotonic()+8
    while not predicate():
        if root is not None:root.update()
        if time.monotonic()>limit:raise AssertionError('Preview did not complete')
        time.sleep(.005)


def test_exif_full_board_homography_and_fractional_mt_geometry(tmp_path):
    doc=profile(tmp_path);views=bridge.preview_views(seal(doc,tmp_path/'station.json'))
    source=Image.new('RGB',(100,60),'white');source.getexif()[274]=6
    before=source.tobytes();result=views(source)
    assert {key:image.size for key,(image,error) in result.items()}==dict(original=(60,100),tv=(1920,1080),camera=(1200,800),mt=(512,512))
    assert source.tobytes()==before and source.getexif()[274]==6
    assert result['camera'][0].getpixel((65,95))==(255,0,0)  # Whole board, not merely the photo field.
    mt=result['mt'][0];record=mt_record()
    assert mt.getpixel((10,0))==mt.getpixel((10,511))==(114,114,114)
    assert p.mt_input_transform(record)[1][2]==record['input_geometry']['destination_rect_px'][1]-p.mt_input_transform(record)[1][1]*120
    # Recorded H is in integer-centred OpenCV pixels: no hidden half-pixel shift.
    ramp=Image.new('RGB',(1920,1080));draw=ImageDraw.Draw(ramp)
    for x in range(1920):draw.line((x,0,x,1079),fill=(x%256,0,0))
    camera=p.camera_preview(ramp,[[.5,0,0],[0,.5,0],[0,0,1]],(960,540))
    for x in (12,60,100,420):assert camera.getpixel((x,80))==ramp.getpixel((x*2,160))
    # A real projective term and skew cannot be replaced by simple resizing.
    board=Image.new('RGB',(1920,1080));ImageDraw.Draw(board).rectangle((795,295,805,305),fill='white')
    h=[[.4,.03,40],[-.02,.55,70],[.00015,.0002,1]];x,y=p.project_points([[800,300]],h)[0]
    projected=p.camera_preview(board,h,(1200,800));cx,cy=round(x),round(y)
    assert max(projected.getpixel((cx+dx,cy+dy))[0] for dx in (-1,0,1) for dy in (-1,0,1))>200
    desktop=Path(__file__).resolve().parents[2]/'start4/auto_annotation_tool/ranking/presentation_profile.py'
    if desktop.exists():assert desktop.read_bytes()==Path(p.__file__).read_bytes()


def test_missing_or_foreign_preprocessing_stays_na_and_requires_no_gt(tmp_path):
    doc=profile(tmp_path);source=Image.new('RGB',(80,60),'red')
    for change in ('missing','foreign','bad_rect','stale'):
        bad=deepcopy(doc)
        record=bad['captures'][0]['representative']['actual_mt_inputs'][0]
        if change=='missing':record.pop('input_geometry')
        elif change=='foreign':bad['captures'][0]['representative']['source_stamp']={'source_sequence':2}
        elif change=='bad_rect':record['input_geometry']['destination_rect_px'][2]=511
        else:bad['status']='STALE'
        views=bridge.PreviewViews(lambda im:p.preview(im),bad)(source)
        assert views['original'][0] is not None and views['tv'][0] is not None
        assert views['mt'][0] is None and views['mt'][1].startswith('N/A')
        assert (views['camera'][0] is None)==(change=='stale')


def test_four_cached_views_one_decode_and_native_pixels(tmp_path):
    doc=profile(tmp_path);renderer=bridge.preview_views(seal(doc,tmp_path/'station.json'))
    stream=io.BytesIO();Image.new('RGB',(2048,1366),'red').save(stream,format='PNG');data=stream.getvalue()
    loaded=[];ready=[]
    def loader(index):loaded.append(index);return data,hashlib.sha256(data).hexdigest()
    cache=PreviewCache(loader,ready.append,renderer=renderer,max_bytes=40*1024*1024)
    try:
        cache.request([0,1,2]);wait_for(lambda:2 in ready)
        assert cache.get(0,'original',native=True)[0].size==(2048,1366)
        assert cache.get(0,'original')[0].size!=(2048,1366)
        before=list(loaded)
        for _ in range(100):
            for mode in bridge.VIEW_LABELS.values():assert cache.get(0,mode,native=True)[0] is not None
        assert loaded==before and len(loaded)==3
        assert cache.bytes<=cache.max_bytes or len(cache.cache)==1
    finally:cache.stop()


def test_native_views_pixel_pan_and_label_identity(tmp_path,candidates):
    import tkinter as tk
    from conftest import experiment_contract
    from alpr_eval_sorter.session import SortingSession
    from alpr_eval_sorter.ui import SorterApp
    source,package=candidates
    # A nonuniform private fixture distinguishes actual 1:1 pixels from a fit.
    Image.linear_gradient('L').resize((1024,768)).convert('RGB').save(source/'1_nowy.png')
    session=SortingSession.scan(source,tmp_path/'selection',[package],selection_mode='multilabel',experiment_contract=experiment_contract(package))
    root=tk.Tk();root.withdraw();app=SorterApp(root)
    try:
        app.station_geometry=seal(profile(tmp_path,app.project.data['project_id']),tmp_path/'station.json')
        app._use_session(session);app._refresh();root.deiconify()
        wait_for(lambda:app.preview_image is not None,root)
        assert app.preview_mode_var.get()=='CameraX' and app.preview_image.size==(1200,800)
        assert 'Symulacja geometryczna' in app.image_var.get()
        labels=deepcopy(session.draft['labels']);revision=session.draft['revision']
        timings=[]
        for label in bridge.VIEW_LABELS:
            started=time.perf_counter();app.preview_mode_var.set(label);app._preview_view_changed()
            timings.append((time.perf_counter()-started)*1000)
            assert app.displayed_index==session.current_index and app.preview_image is not None
        assert session.draft['labels']==labels and session.draft['revision']==revision
        app.preview_mode_var.set('Oryginał');app.preview_pixel_var.set(True);app._preview_view_changed()
        x,y,r,b=app.preview_pixel_box
        assert app.preview_photo.width()==r-x and app.preview_photo.height()==b-y
        pixel=tuple(map(int,root.tk.call(str(app.preview_photo),'get',15,20)))
        assert pixel==app.preview_image.getpixel((x+15,y+20))
        app._preview_drag_start(NS(x=100,y=100));app._preview_drag_move(NS(x=80,y=70));app._render_preview()
        assert app.preview_pixel_box[0]>=x and app.preview_pixel_box[1]>=y
        app.handle_key(NS(keysym='space',state=0,widget=app.canvas))
        assert session.current['selected'] and session.counts()['selected_unique']==1
        app.undo();assert session.counts()['selected_unique']==0
        (tmp_path/'view_timings_ms.json').write_text(json.dumps(timings))
    finally:
        app.close()
        wait_for(lambda:app._closed,root)
