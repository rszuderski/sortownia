"""Transient client of the existing Desktop owner; no ADB or project writes."""
import base64
import hashlib
import http.client
import io
import json
import os
import struct
import threading
import time
from PIL import Image


class LiveClient:
    def __init__(self,publish,endpoint=None):
        self.publish=publish;self.condition=threading.Condition();self.stopped=False
        self.generation=0;self.key=None;self.source=None;self.clear_sent=-1;self.source_sent=-1;self.frame_seen=None
        self.open_requested=False;self.was_connected=False;self.actions=[];self.retry_epoch=-1
        value=endpoint or os.environ.get('ALPR_DESKTOP_USB_PREVIEW','')
        self.endpoint=json.loads(base64.b64decode(value)) if value else None
        if self.endpoint:
            if (type(self.endpoint.get('port')) is not int or not 0<self.endpoint['port']<65536
                    or len(self.endpoint.get('token',''))!=64 or len(self.endpoint.get('client',''))!=32):raise ValueError('Nieprawidłowe połączenie z Desktopem.')
            self.thread=threading.Thread(target=self._run,daemon=True,name='sorter-live-preview');self.thread.start()

    def call(self,path,generation=-1,raw=None):
        e=self.endpoint;c=http.client.HTTPConnection('127.0.0.1',e['port'],timeout=8)
        try:
            c.request('POST' if raw is not None else 'GET',path,raw,headers={'Authorization':'Bearer '+e['token'],
                'X-Client':e['client'],'X-Generation':str(generation),'Connection':'close'})
            r=c.getresponse();size=int(r.getheader('Content-Length','-1'))
            if not 0<=size<=17*1024*1024:raise ValueError('Nieprawidłowa odpowiedź Desktopu.')
            data=r.read(size+1)
            if len(data)!=size:raise ValueError('Przerwany transfer klatki.')
            kind=r.getheader('Content-Type','')
            if kind=='application/json':
                result=json.loads(data)
                if r.status!=200:raise ValueError(result.get('error','Niepowodzenie podglądu.'))
                return result
            if r.status!=200 or kind!='application/vnd.alpr.usb-frame' or len(data)<4:raise ValueError('Niezgodny protokół Desktopu.')
            n=struct.unpack('>I',data[:4])[0]
            if not 0<n<=1024*1024 or len(data)<=4+n:raise ValueError('Nieprawidłowy opis klatki.')
            meta=json.loads(data[4:4+n]);png=data[4+n:]
            if not meta.get('scene_verified') or meta.get('client_generation')!=generation:raise ValueError('Nieaktualna klatka.')
            if hashlib.sha256(png).hexdigest()!=meta['png_sha256']:raise ValueError('Niezgodna integralność PNG.')
            if meta['width']*meta['height']>4*1024*1024:raise ValueError('Zbyt duża klatka.')
            with Image.open(io.BytesIO(png)) as original:
                if original.size!=(meta['width'],meta['height']) or original.format!='PNG':raise ValueError('Niezgodne wymiary PNG.')
                image=original.convert('RGB')
            if hashlib.sha256(image.tobytes()).hexdigest()!=meta['rgb_sha256']:raise ValueError('Niezgodne piksele RGB.')
            return meta,image
        finally:c.close()

    def select(self,key,*,force=False):
        with self.condition:
            if key==self.key and not force:return False
            self.key=key;self.generation+=1;self.source=None;self.frame_seen=None;self.condition.notify_all()
            return True

    def attach_source(self,key,raw,source_sha,station):
        with self.condition:
            if key==self.key and self.source is None:
                self.source=(raw,source_sha,station);self.condition.notify_all()

    def open_connection(self):
        if not self.endpoint:
            self.publish(('usb_state',dict(connected=False,message='Otwórz Sortownię z menu Narzędzia w ALPR Desktop.'),self.generation));return
        with self.condition:self.open_requested=True;self.condition.notify_all()

    def action(self,name):
        if not self.endpoint:return self.open_connection()
        if name not in ('connect','disconnect','retry','advanced'):return
        with self.condition:self.actions.append(name);self.condition.notify_all()

    def _run(self):
        last_state=None
        while not self.stopped:
            with self.condition:
                generation=self.generation;source=self.source;open_requested=self.open_requested;self.open_requested=False
                actions=self.actions;self.actions=[]
            try:
                if open_requested:self.call('/connect',raw=b'')
                for action in actions:self.call('/'+action,raw=b'')
                if generation!=self.clear_sent:
                    self.call('/clear',generation,b'');self.clear_sent=generation;self.source_sent=-1
                state=self.call('/status');connected=state['connected']
                if connected and (not self.was_connected or state.get('retry_epoch',0)!=self.retry_epoch):self.source_sent=-1;self.frame_seen=None
                self.retry_epoch=state.get('retry_epoch',0)
                self.was_connected=connected
                if state!=last_state:
                    self.publish(('usb_state',state,generation));last_state=state
                if connected and not state.get('blocked') and source and self.source_sent!=generation:
                    raw,sha,station=source
                    if not station:raise ValueError('Brak zweryfikowanego profilu stanowiska w projekcie.')
                    meta=json.dumps(dict(source_sha256=sha,station=station)).encode('utf-8')
                    answer=self.call('/source',generation,struct.pack('>I',len(meta))+meta+raw)
                    if answer['ok']:self.source_sent=generation
                if connected and state.get('frame_ready') and state.get('generation')==generation and self.frame_seen!=state.get('request_id'):
                    result=self.call('/frame',generation)
                    if isinstance(result,tuple):
                        meta,image=result
                        with self.condition:current=generation==self.generation and not self.stopped
                        if current and source and meta['source_sha256']==source[1]:
                            self.frame_seen=meta['request_id'];self.publish(('usb_frame',meta,image,generation))
            except Exception as exc:
                state=dict(connected=False,message='Podgląd USB: '+str(exc))
                if state!=last_state:self.publish(('usb_state',state,generation));last_state=state
            with self.condition:self.condition.wait(timeout=.3)
        try:self.call('/clear',self.generation+1,b'')
        except Exception:pass

    def close(self):
        with self.condition:self.stopped=True;self.source=None;self.condition.notify_all()
