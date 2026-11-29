"""Shared photo geometry v1; mirrored byte-for-byte in Sortownia and Desktop.

Coordinates are continuous image edges. Raster extents are integer pixels.
F3's existing 16 px inner margin and rounding are intentionally preserved.
No markers, identities, timing, GT or original image bytes are modified here.
"""
import hashlib
import json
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
