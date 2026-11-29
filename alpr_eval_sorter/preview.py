"""Bounded image cache. The latest selection preempts queued prefetch work."""
from collections import OrderedDict
import hashlib
import io
import threading

from PIL import Image
from .presentation_profile import preview


class CachedViews:
    def __init__(self,views,size,source_bytes=None):
        self.source_bytes=source_bytes
        self.native=views;self.fitted={};unique={}
        for mode,(image,error) in views.items():
            fitted=image
            if image is not None:
                unique[id(image)]=image
                if image.width>size[0] or image.height>size[1]:
                    fitted=image.copy();fitted.thumbnail(size,Image.Resampling.LANCZOS)
                    unique[id(fitted)]=fitted
            self.fitted[mode]=(fitted,error)
        self.bytes=sum(im.width*im.height*len(im.getbands()) for im in unique.values())+len(source_bytes or b'')


class PreviewCache:
    def __init__(self, loader, ready, *, max_bytes=64 * 1024 * 1024, max_items=24, size=(1600, 1000), log_error=None, renderer=preview):
        self.loader = loader
        self.ready = ready
        self.log_error = log_error
        self.renderer = renderer
        self.max_bytes, self.max_items, self.size = max_bytes, max_items, size
        self.cache = OrderedDict()
        self.bytes = 0
        self.condition = threading.Condition()
        self.pending = []
        self.priority_index = None
        self.priority_order = []
        self.stopped = False
        self.thread = threading.Thread(target=self._run, daemon=True, name="sorter-preview")
        self.thread.start()

    def get(self, index, mode=None, *, native=False):
        with self.condition:
            item = self.cache.get(index)
            if item is not None:
                self.cache.move_to_end(index)
            if item is None:return None
            value=item[0]
            if isinstance(value,CachedViews):
                return (value.native if native else value.fitted).get(mode or 'tv',(None,'N/A — brak widoku.'))
            return value

    def request(self, indices):
        with self.condition:
            self.pending = list(dict.fromkeys(indices))
            self.priority_index = self.pending[0] if self.pending else None
            self.priority_order = list(self.pending)
            self.condition.notify_all()

    def source_bytes(self,index):
        """Already SHA-verified bytes. Never reopen a candidate for USB preview."""
        with self.condition:
            item=self.cache.get(index)
            return item[0].source_bytes if item and isinstance(item[0],CachedViews) else None

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.stopped)
                if self.stopped:
                    return
                index = self.pending.pop(0)
                if index in self.cache:
                    continue
            try:
                data, expected_sha = self.loader(index)
                if hashlib.sha256(data).hexdigest() != expected_sha:
                    raise ValueError("Obraz zmienił się od skanowania — wykonaj nowy skan")
                with Image.open(io.BytesIO(data)) as original:
                    # Always compose at fixed research geometry before any
                    # window scaling. JPEG draft dimensions must not set the fit.
                    image = self.renderer(original)
                    if isinstance(image,dict):
                        item=CachedViews(image,self.size,data);cost=item.bytes
                    else:
                        image.thumbnail(self.size, Image.Resampling.LANCZOS)
                        item=(image,"");cost=image.width*image.height*3
            except Exception as exc:
                if self.log_error and not self.stopped:
                    self.log_error("Nie udało się wczytać podglądu")
                item, cost = (None, str(exc)), 0
            with self.condition:
                if self.stopped:
                    return
                self.cache[index] = (item, cost)
                self.bytes += cost
                while len(self.cache) > 1 and (self.bytes > self.max_bytes or len(self.cache) > self.max_items):
                    # Keep the photograph currently on screen, even when its
                    # native 1:1 raster alone exceeds the nominal byte budget.
                    if isinstance(item,CachedViews):
                        ranks={key:rank for rank,key in enumerate(self.priority_order)}
                        victim=max((key for key in self.cache if key!=self.priority_index),key=lambda key:ranks.get(key,len(ranks)+1))
                    else:victim=next(iter(self.cache))
                    _,removed_cost=self.cache.pop(victim)
                    self.bytes -= removed_cost
            self.ready(index)

    def stop(self):
        # In-flight decoding may finish, but it can no longer publish a result.
        with self.condition:
            self.stopped = True
            self.pending.clear()
            self.cache.clear()
            self.bytes = 0
            self.condition.notify_all()
