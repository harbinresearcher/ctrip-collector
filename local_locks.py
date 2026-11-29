"""Cross-process locks for local collector resources."""

import errno
import hashlib
import os
import threading
from contextlib import contextmanager
from pathlib import Path


class FileLockBusy(RuntimeError):
    """Another process has acquired the lock."""


_windows_owners = threading.local()
_WAIT_OBJECT_0 = 0
_WAIT_ABANDONED = 0x80
_WAIT_TIMEOUT = 0x102
_WAIT_FAILED = 0xFFFFFFFF
_SYNCHRONIZE = 0x00100000
_MUTEX_MODIFY_STATE = 0x0001


@contextmanager
def exclusive_file_lock(path):
    with Path(path).open('a+b') as stream:
        try:
            if os.name == 'nt':
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if (exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK)
                    or getattr(exc, 'winerror', None) == 33):
                raise FileLockBusy('此资源正在被另一个进程使用') from exc
            raise
        # Keep the shared filename stable. Closing the handle releases the lock.
        yield


@contextmanager
def _windows_device_mutex(name):
    import ctypes
    from ctypes import wintypes

    names = _windows_owners.__dict__.setdefault('names', set())
    # Windows mutexes allow repeated acquisition by the thread that already owns them.
    if name in names:
        raise FileLockBusy('此设备正在被另一个任务使用')

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateMutexExW
    create.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    create.restype = wintypes.HANDLE
    wait = kernel.WaitForSingleObject
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    release = kernel.ReleaseMutex
    release.argtypes = (wintypes.HANDLE,)
    release.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL

    handle = create(None, name, 0, _SYNCHRONIZE | _MUTEX_MODIFY_STATE)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        status = wait(handle, 0)
        if status == _WAIT_TIMEOUT:
            raise FileLockBusy('此设备正在被另一个任务使用')
        if status == _WAIT_FAILED:
            raise ctypes.WinError(ctypes.get_last_error())
        if status not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            raise RuntimeError(f'系统返回未知的设备锁状态 {status}')
        names.add(name)
        try:
            yield
        finally:
            names.remove(name)
            if not release(handle):
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        close(handle)


@contextmanager
def reserve_android_device(serial):
    if not isinstance(serial, str) or not serial:
        raise ValueError('需要已连接设备的序列号')
    digest = hashlib.sha256(serial.encode('utf-8')).hexdigest()
    if os.name == 'nt':
        with _windows_device_mutex('Global\\CtripCollector.AndroidDevice.' + digest):
            yield
        return
    local_appdata = os.environ.get('LOCALAPPDATA')
    state = Path(local_appdata) if local_appdata else Path.home() / '.local' / 'state'
    folder = state / 'CtripCollector' / 'android-device-locks'
    folder.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(folder / f'{digest}.lock'):
        yield
