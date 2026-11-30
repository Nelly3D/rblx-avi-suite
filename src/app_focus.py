"""Read-only Windows foreground check and a pause-aware animation clock."""
import os,sys
_last_check=None
_last_active=True
_user32=None


def is_foreground(now):
    global _last_check,_last_active,_user32
    if sys.platform!='win32':return True
    if _last_check is not None and 0<=now-_last_check<.15:return _last_active
    _last_check=now
    try:
        import ctypes
        from ctypes import wintypes
        if _user32 is None:
            _user32=ctypes.WinDLL('user32',use_last_error=True)
            _user32.GetForegroundWindow.restype=wintypes.HWND
            _user32.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
            _user32.GetWindowThreadProcessId.restype=wintypes.DWORD
        hwnd=_user32.GetForegroundWindow();pid=wintypes.DWORD()
        _last_active=bool(hwnd and _user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid)) and pid.value==os.getpid())
    except (OSError,AttributeError):_last_active=True
    return _last_active


class AnimationClock:
    def __init__(self):self.reset()
    def sample(self,now,active):
        if not active:
            if self.paused_at is None:
                self.paused_at=now
                self.frozen=self.last if self.last is not None else now-self.offset
            return self.frozen
        if self.paused_at is not None:
            self.offset=now-self.frozen;self.paused_at=None
        self.last=now-self.offset
        return self.last
    def reset(self):
        self.paused_at=None;self.offset=0.;self.last=None;self.frozen=None
