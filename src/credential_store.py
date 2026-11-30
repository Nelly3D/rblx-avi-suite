"""Current-user Windows DPAPI storage; no plaintext credential fallback."""
import ctypes,sys,json
from ctypes import wintypes

def protect(data,decrypt=False):
    if sys.platform!='win32':raise RuntimeError('Persistent account storage currently requires Windows')
    class Blob(ctypes.Structure):_fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    buf=ctypes.create_string_buffer(data);source=Blob(len(data),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));target=Blob()
    crypt=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    function=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)];function.restype=wintypes.BOOL
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    if not function(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):raise RuntimeError('Windows could not access the saved account credential')
    try:return ctypes.string_at(target.data,target.size)
    finally:kernel.LocalFree(target.data)

def save(path,value):
    data=protect(json.dumps(value).encode());temp=path.with_suffix('.tmp');temp.write_bytes(data);temp.replace(path)

def load(path):
    if not path.exists():return {}
    if path.stat().st_size>128*1024:raise RuntimeError('Saved credential is invalid')
    return json.loads(protect(path.read_bytes(),True))
