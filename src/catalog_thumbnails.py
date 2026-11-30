"""Small, lazy thumbnail cache. Network and image decoding never block panel draw."""
import bpy,json,threading,time,queue
from pathlib import Path
from .catalog_io import request
_previews=None;_jobs=queue.Queue();_pending=set();_retry={};_folder=None;_generation=0

def download(aid,folder,generation):
    ok=False
    try:
        info=json.loads(request('https://thumbnails.roblox.com/v1/assets?assetIds='+aid+'&size=150x150&format=Png&isCircular=false'))
        row=next((r for r in info.get('data',[]) if str(r.get('targetId'))==aid and r.get('state')=='Completed'),None)
        if row:
            data=request(row['imageUrl'])
            if not data.startswith(b'\x89PNG\r\n\x1a\n') or len(data)>1024*1024:raise ValueError('Invalid thumbnail')
            path=folder/(aid+'.png');temp=folder/(aid+'.tmp');temp.write_bytes(data);temp.replace(path);ok=True
    except Exception:pass
    _jobs.put((generation,aid,ok))

def icon(aid):
    global _previews
    if not str(aid).isdigit() or _folder is None:return 0
    if _previews is None:
        from bpy.utils import previews
        _previews=previews.new()
    if aid in _previews:return _previews[aid].icon_id
    path=_folder/(aid+'.png')
    if path.exists():
        try:return _previews.load(aid,str(path),'IMAGE').icon_id
        except Exception:path.unlink(missing_ok=True)
    if len(_pending)<4 and aid not in _pending and time.monotonic()>=_retry.get(aid,0) and bpy.app.online_access:
        _pending.add(aid);threading.Thread(target=download,args=(aid,_folder,_generation),daemon=True).start()
    return 0

def tick():
    changed=False
    while not _jobs.empty():
        generation,aid,ok=_jobs.get()
        if generation!=_generation:continue
        _pending.discard(aid);_retry[aid]=time.monotonic()+(0 if ok else 60);changed=True
    if changed:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':area.tag_redraw()
    return .3

def register():
    global _folder
    _folder=Path(bpy.utils.user_resource('DATAFILES',path='roblox_avatar_suite/thumbnails',create=True))
    bpy.app.timers.register(tick,first_interval=.3,persistent=True)

def unregister():
    global _generation,_previews
    _generation+=1;_pending.clear();_retry.clear()
    if bpy.app.timers.is_registered(tick):bpy.app.timers.unregister(tick)
    if _previews is not None:
        from bpy.utils import previews
        previews.remove(_previews);_previews=None
