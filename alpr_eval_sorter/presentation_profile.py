"""Shared photo geometry v1; mirrored byte-for-byte in Sortownia and Desktop.

Coordinates are continuous image edges. Raster extents are integer pixels.
F3's existing 16 px inner margin and rounding are intentionally preserved.
No markers, identities, timing, GT or original image bytes are modified here.
"""
import hashlib
import json
import math
import struct
from PIL import Image, ImageOps

PROFILE_ID = 'alpr.presentation.f3_photo.v1'
DEFAULT_BOARD = dict(width=1920, height=1080, photo_rect=[300,100,1620,980], image_inset_px=16)


def descriptor(board=None):
    board = DEFAULT_BOARD if board is None else board
    values = dict(schema='alpr.presentation.photo_geometry.v1', profile_id=PROFILE_ID,
        canvas_size=[board['width'],board['height']], photo_rect=list(board['photo_rect']),
        image_inset_px=board.get('image_inset_px',0), background_rgb=[0,0,0],
        orientation='PIL_EXIF_TRANSPOSE_1_TO_8', fit='CONTAIN_NO_CROP',
        rounding='PYTHON_ROUND_TIES_TO_EVEN', centering='INTEGER_FLOOR_HALF_REMAINDER',
        resampling='PIL_LANCZOS', coordinates='CONTINUOUS_IMAGE_EDGES',
        note='Integer raster rounding is reflected separately in scale_x and scale_y.')
    values['sha256']=hashlib.sha256(json.dumps(values,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return values


def photo_placement(size, board=None):
    board = DEFAULT_BOARD if board is None else board
    l,t,r,b=board['photo_rect'];w,h=size
    inset=board.get('image_inset_px',0);l+=inset;t+=inset;r-=inset;b-=inset
    if min(w,h,r-l,b-t)<=0:raise ValueError('PHOTO_GEOMETRY_INVALID')
    if w/h>(r-l)/(b-t):out_w,out_h=r-l,round(h/w*(r-l))
    else:out_w,out_h=round(w/h*(b-t)),b-t
    if min(out_w,out_h)<=0:raise ValueError('PHOTO_RASTER_EMPTY')
    x=l+(r-l-out_w)//2;y=t+(b-t-out_h)//2
    return dict(rect=[x,y,x+out_w,y+out_h],source_size=[w,h],scale_x=out_w/w,scale_y=out_h/h,
        letterbox=[x-board['photo_rect'][0],y-board['photo_rect'][1],board['photo_rect'][2]-x-out_w,board['photo_rect'][3]-y-out_h],
        oriented_photo_to_tv=[[out_w/w,0,x],[0,out_h/h,y],[0,0,1]])


def exif_matrix(raw_size, orientation):
    w,h=raw_size
    matrices={1:[[1,0,0],[0,1,0],[0,0,1]],2:[[-1,0,w],[0,1,0],[0,0,1]],
        3:[[-1,0,w],[0,-1,h],[0,0,1]],4:[[1,0,0],[0,-1,h],[0,0,1]],
        5:[[0,1,0],[1,0,0],[0,0,1]],6:[[0,-1,h],[1,0,0],[0,0,1]],
        7:[[0,-1,h],[-1,0,w],[0,0,1]],8:[[0,1,0],[-1,0,w],[0,0,1]]}
    if orientation not in matrices:raise ValueError('EXIF_ORIENTATION_UNSUPPORTED')
    return matrices[orientation]


def multiply(a,b):
    return [[sum(a[i][k]*b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def transformation(raw_size, orientation=1, board=None):
    raw_to_oriented=exif_matrix(raw_size,orientation)
    size=tuple(reversed(raw_size)) if orientation in (5,6,7,8) else raw_size
    fit=photo_placement(size,board)
    return dict(**fit,raw_size=list(raw_size),exif_orientation=orientation,
        original_photo_to_oriented=raw_to_oriented,
        original_photo_to_tv=multiply(fit['oriented_photo_to_tv'],raw_to_oriented),
        presentation_profile=descriptor(board))


def image_transform(image, board=None):
    return transformation(image.size,int(image.getexif().get(274,1)),board)


def paste_photo(canvas,image,board=None):
    fit=image_transform(image,board)
    oriented=ImageOps.exif_transpose(image).convert('RGB')
    if list(oriented.size)!=fit['source_size']:raise ValueError('EXIF_SIZE_MISMATCH')
    l,t,r,b=fit['rect']
    canvas.paste(oriented.resize((r-l,b-t),Image.Resampling.LANCZOS),(l,t))
    return fit


def preview(image,board=None,*,background=None):
    board=DEFAULT_BOARD if board is None else board
    if background is not None and background.size!=(board['width'],board['height']):raise ValueError('PREVIEW_BACKGROUND_RASTER_CONFLICT')
    canvas=background.copy().convert('RGB') if background is not None else Image.new('RGB',(board['width'],board['height']),'black')
    canvas.info['alpr_presentation']=paste_photo(canvas,image,board)
    return canvas


def matrix3(value):
    try:
        if len(value)!=3 or any(len(row)!=3 for row in value):raise ValueError()
        result=[[float(v) for v in row] for row in value]
        if not all(math.isfinite(v) for row in result for v in row):raise ValueError()
        return result
    except (TypeError,ValueError,OverflowError):raise ValueError('Nieprawidłowa macierz geometrii 3×3.') from None


def inverse(matrix):
    (a,b,c),(d,e,f),(g,h,i)=matrix3(matrix)
    adj=[[e*i-f*h,c*h-b*i,b*f-c*e],[f*g-d*i,a*i-c*g,c*d-a*f],[d*h-e*g,b*g-a*h,a*e-b*d]]
    determinant=a*adj[0][0]+b*adj[1][0]+c*adj[2][0]
    if abs(determinant)<1e-12:raise ValueError('Osobliwa macierz geometrii.')
    return [[v/determinant for v in row] for row in adj]


def project_points(points,matrix):
    h=matrix3(matrix);result=[]
    for x,y in points:
        z=h[2][0]*x+h[2][1]*y+h[2][2]
        if not math.isfinite(z) or z<=0:raise ValueError('Punkt poza dodatnią przestrzenią projekcji.')
        result.append([(h[0][0]*x+h[0][1]*y+h[0][2])/z,(h[1][0]*x+h[1][1]*y+h[1][2])/z])
    return result


def camera_parameters(profile):
    """Consume the sealed Desktop measurement; never estimate another H."""
    if profile.get('status')!='VERIFIED':raise ValueError('Stanowisko nie ma statusu VERIFIED.')
    if profile.get('presentation_profile')!=descriptor():raise ValueError('Niezgodny profil F3.')
    measured=profile.get('actual_measurement') or {};camera=measured.get('camera') or {}
    if measured.get('direction')!='TV_BOARD_PIXELS_TO_ACTUAL_CAMERA_BITMAP':raise ValueError('Niepotwierdzony kierunek homografii.')
    if camera.get('coordinate_space')!='camera_bitmap_after_camerax_crop_rotation_before_tv_bbox':raise ValueError('Niepotwierdzona przestrzeń CameraX.')
    size=measured.get('frame_size')
    if (not isinstance(size,list) or len(size)!=2 or any(type(v) is not int or v<=0 for v in size)
            or size!=[camera.get('source_image_width'),camera.get('source_image_height')]):
        raise ValueError('Niezgodna rozdzielczość CameraX.')
    h=matrix3(measured.get('H_TV_to_camera'));inverse(h)
    project_points([[0,0],[1920,0],[1920,1080],[0,1080]],h)
    return h,tuple(size)


def f32(value):
    return struct.unpack('f',struct.pack('f',value))[0]


def mt_input_transform(record):
    """Actual Android Canvas RectF geometry (Java float32), also used by Z4."""
    g=record.get('input_geometry')
    if not isinstance(g,dict) or g.get('schema')!='alpr.mt_preprocess_geometry.v1':raise ValueError('MT_PREPROCESS_DEST_RECT_NOT_RECORDED')
    if g.get('method')!='ANDROID_CANVAS_RECTF_LETTERBOX' or g.get('arithmetic')!='JAVA_FLOAT32' or g.get('padding_rgb')!=114:
        raise ValueError('MT_PREPROCESS_CONTRACT_UNSUPPORTED')
    try:l,t,r,b=map(float,record['roi_camera_xy'])
    except (KeyError,TypeError,ValueError):raise ValueError('MT_PREPROCESS_ROI_CONFLICT') from None
    sw,sh=r-l,b-t
    if sw<=0 or sh<=0 or [g.get('source_width'),g.get('source_height')]!=[sw,sh] or g.get('source_rect_px')!=[0,0,sw,sh]:
        raise ValueError('MT_PREPROCESS_ROI_CONFLICT')
    tw,th=g.get('tensor_width'),g.get('tensor_height')
    if [tw,th]!=[record.get('input_width'),record.get('input_height')] or any(type(v) is not int or v<=0 for v in (tw,th)):
        raise ValueError('MT_PREPROCESS_TENSOR_CONFLICT')
    try:
        scale,px,py=[f32(record[k]) for k in ('input_scale','input_pad_x','input_pad_y')]
        actual=[f32(v) for v in g['destination_rect_px']]
    except (KeyError,TypeError,ValueError,OverflowError):raise ValueError('MT_PREPROCESS_RECT_CONFLICT') from None
    expected_scale=min(f32(tw/sw),f32(th/sh))
    expected_pad=[f32(f32(f32(tw)-f32(f32(sw)*expected_scale))*.5),f32(f32(f32(th)-f32(f32(sh)*expected_scale))*.5)]
    if scale!=expected_scale or [px,py]!=expected_pad:raise ValueError('MT_PREPROCESS_SCALE_PAD_CONFLICT')
    expected=[px,py,f32(px+f32(f32(sw)*scale)),f32(py+f32(f32(sh)*scale))]
    if len(actual)!=4 or not all(math.isfinite(v) for v in actual) or actual!=expected:raise ValueError('MT_PREPROCESS_RECT_CONFLICT')
    if actual[0]>=actual[2] or actual[1]>=actual[3]:raise ValueError('MT_PREPROCESS_RECT_EMPTY')
    # Subtraction is float32 in the native evidence validator as well.
    sx,sy=f32(actual[2]-actual[0])/sw,f32(actual[3]-actual[1])/sh
    return [[sx,0,float(actual[0])-sx*l],[0,sy,float(actual[1])-sy*t],[0,0,1]]


def recorded_mt_input(profile):
    """MT evidence must belong to the representative calibration frame."""
    camera_parameters(profile)
    measured=profile['actual_measurement']
    selected=[c for c in profile.get('captures',[]) if c.get('capture_id')==profile.get('selected_capture')]
    if len(selected)!=1:raise ValueError('Brak jednoznacznej klatki kalibracyjnej MT.')
    capture=selected[0];sample=capture.get('representative') or {}
    if (capture.get('status')!='PASS' or sample.get('status')!='PASS'
            or capture.get('archive_sha256')!=measured.get('archive_sha256')
            or capture.get('session_id')!=measured.get('session_id')
            or sample.get('source_stamp')!=measured.get('source_stamp')
            or sample.get('source_image')!=measured.get('source_image')
            or sample.get('H_TV_to_camera')!=measured.get('H_TV_to_camera')):
        raise ValueError('Niezgodne pochodzenie geometrii MT.')
    records=sample.get('actual_mt_inputs') or []
    if not records:raise ValueError('Brak zapisanego preprocessingu MT.')
    contract=None
    for record in records:
        if record.get('status')!='WRITTEN' or record.get('roi_camera_xy')!=measured.get('input_region'):
            raise ValueError('Niezgodny ROI wejścia MT.')
        mt_input_transform(record)
        current=(record['roi_camera_xy'],record['input_geometry'])
        if contract is not None and current!=contract:raise ValueError('Niejednoznaczny preprocessing MT.')
        contract=current
    return records[0]


def camera_preview(board,h,size):
    """Project the complete F3 raster. Black outside TV means no scene data."""
    if board.size!=(1920,1080):raise ValueError('Niezgodny raster planszy F3.')
    # Native F3 fits OpenCV ArUco pixel centres (rect right/bottom minus one).
    # Pillow's inverse sampler evaluates pixel edges/centres at n+0.5 instead.
    # This is a raster-coordinate conversion, not a different calibration H.
    inv=multiply([[1,0,.5],[0,1,.5],[0,0,1]],multiply(inverse(h),[[1,0,-.5],[0,1,-.5],[0,0,1]]))
    if abs(inv[2][2])<1e-12:raise ValueError('Nieobsługiwana projekcja z h33=0.')
    coefficients=[v/inv[2][2] for row in inv for v in row][:8]
    image=board.transform(size,Image.Transform.PERSPECTIVE,coefficients,resample=Image.Resampling.BILINEAR,fillcolor=(0,0,0))
    image.info['alpr_simulation']=dict(kind='GEOMETRIC_ONLY',H_TV_to_camera=h,outside_tv='NO_SCENE_DATA',
        sampling='CALIBRATION_PIXEL_CENTRES_TO_PIL_EDGE_COORDINATES')
    return image


def mt_preview(camera,record):
    """Crop the real integer ROI, then draw into the recorded fractional RectF.

    RGB geometry preview before tensor channel packing/normalization, not a
    claim of byte-identical Skia/JPEG pixels or a simulated optical system.
    """
    transform=mt_input_transform(record);roi=record['roi_camera_xy']
    if any(type(v) is not int for v in roi) or not (0<=roi[0]<roi[2]<=camera.width and 0<=roi[1]<roi[3]<=camera.height):
        raise ValueError('ROI MT wychodzi poza klatkę CameraX.')
    g=record['input_geometry']
    if g.get('interpolation')!='ANDROID_PAINT_FILTER_BITMAP':raise ValueError('Niepotwierdzona interpolacja MT.')
    cropped=camera.crop(tuple(roi))
    l,t,r,b=g['destination_rect_px'];sx=transform[0][0];sy=transform[1][1]
    image=cropped.transform((g['tensor_width'],g['tensor_height']),Image.Transform.AFFINE,
        (1/sx,0,-l/sx,0,1/sy,-t/sy),resample=Image.Resampling.BILINEAR,fillcolor=(114,114,114))
    image.info['alpr_simulation']=dict(kind='GEOMETRIC_ONLY',camera_to_mt=transform,roi=list(roi),input_geometry=g)
    return image
