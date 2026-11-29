"""Read-only candidates with complete Windows hard-link name verification.

Only source images may have several hard links. Reparse paths, final_test
aliases and unverified alias populations are denied. No source is modified.
"""
import ctypes
import hashlib
import os
import stat
import sys
from pathlib import Path

POLICY = 'alpr.candidate_readonly_hardlinks.v1'


class SourceGuardError(ValueError):
    def __init__(self, reason, message, *, evidence=None):
        super().__init__(message)
        self.reason=reason
        self.evidence=evidence or {}


def identity(st):return [st.st_dev,st.st_ino]


def stamp(st):
    return [st.st_dev,st.st_ino,st.st_mode,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns]


def plain_route(path, *, protect_final=False, allow_missing=False):
    """Check lexical components too: resolve() alone hides symbolic aliases."""
    path=Path(path).absolute()
    if protect_final and any(p.casefold()=='final_test' for p in path.parts):
        raise SourceGuardError('protected_path','Chroniony katalog final_test — nie odczytano obrazu.')
    for part in (path,*path.parents):
        try:st=part.lstat()
        except FileNotFoundError:
            if allow_missing:continue
            raise
        if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400:
            raise SourceGuardError('symlink','Dowiązanie symboliczne lub punkt ponownej analizy w ścieżce: '+str(part))
    return path


def windows_link_names(path):
    """All volume-relative NTFS names, using the documented Win32 enumeration.

    FindFirstFileNameW / FindNextFileNameW / FindClose; no fsutil subprocesses
    and no recursive filesystem search. Failure never means an empty safe set.
    """
    if os.name!='nt':raise OSError('Pełna kontrola aliasów twardych dowiązań wymaga Windows.')
    from ctypes import wintypes as wt
    dll=ctypes.WinDLL('kernel32',use_last_error=True)
    first=dll.FindFirstFileNameW;first.argtypes=[wt.LPCWSTR,wt.DWORD,ctypes.POINTER(wt.DWORD),wt.LPWSTR];first.restype=wt.HANDLE
    nxt=dll.FindNextFileNameW;nxt.argtypes=[wt.HANDLE,ctypes.POINTER(wt.DWORD),wt.LPWSTR];nxt.restype=wt.BOOL
    close=dll.FindClose;close.argtypes=[wt.HANDLE];close.restype=wt.BOOL
    volume=dll.GetVolumePathNameW;volume.argtypes=[wt.LPCWSTR,wt.LPWSTR,wt.DWORD];volume.restype=wt.BOOL
    root=ctypes.create_unicode_buffer(32768)
    if not volume(str(path),root,len(root)):raise ctypes.WinError(ctypes.get_last_error())
    capacity=512;invalid=ctypes.c_void_p(-1).value
    while True:
        length=wt.DWORD(capacity);buffer=ctypes.create_unicode_buffer(capacity)
        handle=first(str(path),0,ctypes.byref(length),buffer)
        if handle!=invalid:break
        error=ctypes.get_last_error()
        if error!=234 or length.value>32768:raise ctypes.WinError(error)
        capacity=max(capacity*2,length.value)
    names=[]
    try:
        names.append(buffer.value)
        while True:
            length=wt.DWORD(capacity);buffer=ctypes.create_unicode_buffer(capacity)
            if nxt(handle,ctypes.byref(length),buffer):names.append(buffer.value);continue
            error=ctypes.get_last_error()
            if error==38:break  # ERROR_HANDLE_EOF, not a truncated enumeration
            if error==234 and length.value<=32768:
                capacity=max(capacity*2,length.value);continue
            raise ctypes.WinError(error)
    finally:close(handle)
    result=[]
    for name in names:
        if not name.startswith('\\') or '..' in Path(name).parts or ':' in name:
            raise ValueError('Nieprawidłowa nazwa aliasu z systemu plików.')
        result.append(Path(root.value)/name.lstrip('\\'))
    return result


def checked_aliases(path, st):
    if st.st_nlink==1:return [str(path)]
    if st.st_nlink<1:raise SourceGuardError('alias_unverified','Nieustalona liczba dowiązań źródła.')
    try:
        names=windows_link_names(path)
        evidence=dict(link_count=st.st_nlink,aliases=[str(p) for p in names],file_identity=identity(st))
        keys={os.path.normcase(str(p)) for p in names}
        if len(keys)!=len(names) or len(names)!=st.st_nlink:
            raise ValueError('Lista aliasów nie odpowiada liczbie dowiązań.')
        for alias in names:
            if any(part.casefold()=='final_test' for part in alias.parts):
                raise SourceGuardError('protected_alias','Twarde dowiązanie ma alias w chronionym final_test — nie odczytano obrazu.',evidence=evidence)
            plain_route(alias,protect_final=True)
            resolved=alias.resolve(strict=True)
            if any(part.casefold()=='final_test' for part in resolved.parts):
                raise SourceGuardError('protected_alias','Alias prowadzi do chronionego final_test — nie odczytano obrazu.',evidence=evidence)
            observed=alias.stat()
            if identity(observed)!=identity(st) or observed.st_nlink!=st.st_nlink:
                raise ValueError('Tożsamość pliku lub aliasy zmieniły się podczas kontroli.')
        return sorted((str(p) for p in names),key=str.casefold)
    except SourceGuardError:raise
    except (OSError,ValueError) as exc:
        raise SourceGuardError('alias_unverified','Nie udało się potwierdzić wszystkich aliasów: '+str(exc)) from exc


def read_candidate(path, root, *, expected_sha256=None):
    """Read one candidate from rb, with identity/alias checks on both sides."""
    path=plain_route(path,protect_final=True)
    root=plain_route(root,protect_final=True).resolve(strict=True)
    resolved=path.resolve(strict=True)
    if not resolved.is_relative_to(root) or resolved==root:
        raise SourceGuardError('outside_root','Źródło prowadzi poza skanowany katalog kandydatów.')
    before=path.stat()
    if not stat.S_ISREG(before.st_mode):raise SourceGuardError('other','Źródło nie jest zwykłym plikiem.')
    aliases=checked_aliases(path,before)
    with path.open('rb') as stream:
        opened=os.fstat(stream.fileno())
        # Windows stat and fstat expose ctime differently on some Python builds.
        # Compare ctime only within the same API, retaining both interval checks.
        if stamp(opened)[:-1]!=stamp(before)[:-1]:
            raise SourceGuardError('source_changed','Źródło zmieniło się przed odczytem.')
        data=stream.read()
        after=os.fstat(stream.fileno())
    if stamp(after)!=stamp(opened) or stamp(path.stat())!=stamp(before):
        raise SourceGuardError('source_changed','Źródło zmieniło się podczas odczytu.')
    if checked_aliases(path,after)!=aliases:
        raise SourceGuardError('source_changed','Lista dowiązań zmieniła się podczas odczytu.')
    checksum=hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and checksum!=expected_sha256:
        raise SourceGuardError('source_changed','Obraz źródłowy zmienił się od skanowania. Rozpocznij nową wersję skanu.')
    return data,dict(policy=POLICY,sha256=checksum,source_identity=identity(before),link_count=before.st_nlink,
        aliases=aliases,source_stamp=stamp(before),mode='READ_ONLY',alias_status='VERIFIED_COMPLETE')


def candidates(root,extensions):
    """One bounded walk; never descend a symbolic directory/junction."""
    root=plain_route(root,protect_final=True).resolve(strict=True)
    files=[];pruned=[]
    def enumeration_error(error):raise error
    for base,dirs,names in os.walk(root,followlinks=False,onerror=enumeration_error):
        for name in list(dirs):
            directory=Path(base)/name
            # Ordinary protected directories can be counted by filenames; their
            # files are rejected before byte reads. Reparse directories are not
            # traversed, so their unknown population is reported separately.
            try:plain_route(directory)
            except SourceGuardError as exc:
                dirs.remove(name);pruned.append(dict(path=str(directory),reason=exc.reason))
        for name in names:
            p=Path(base)/name
            if p.suffix.lower() in extensions:files.append(p)
    return sorted(files,key=lambda p:(p.relative_to(root).as_posix().casefold(),str(p))),pruned


def promote_without_links(temporary,target):
    """Preserve the new file's identity without creating any hard link."""
    if os.name=='nt':os.rename(temporary,target);return
    if sys.platform.startswith('linux'):
        library=ctypes.CDLL(None,use_errno=True)
        rename=getattr(library,'renameat2',None)
        if rename is not None:
            rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint];rename.restype=ctypes.c_int
            if rename(-100,os.fsencode(temporary),-100,os.fsencode(target),1)==0:return
            error=ctypes.get_errno();raise OSError(error,os.strerror(error),str(target))
    raise OSError('Brak bezpiecznego rename bez nadpisania na tej platformie; nie utworzono dowiązania.')
