"""Prepared FACS animations with a bounded cache and immediate pose posters."""
from collections import OrderedDict
from array import array
import json,zlib,sys,textwrap
from pathlib import Path
import time
import bpy
import bpy.utils.previews
from bpy.app.handlers import persistent
from ... import app_focus
_clock=app_focus.AnimationClock()
_redraw_state={}

MAX_PIXEL_BYTES=32*1024*1024
_poses=set();_loaded=OrderedDict();_errors={};_visible={}
_lru=OrderedDict();_pixel_bytes=0
_active=False;_priority=None;_started=False
SETTLE_SECONDS=.2
_last_frame_change=None
_last_frames={}
_playback_running=False
_title_hidden=False
_observed=set()
_last_reference={}
_root=Path(__file__).parents[2]/'data/facs_examples'


def frame_index(item,elapsed):
    return int(max(0.,elapsed)*item['info']['fps'])%len(item['info']['frames'])


@persistent
def _frame_changed(scene,*args):
    global _last_frame_change
    key=scene.as_pointer();frame=(scene.frame_current,scene.frame_subframe)
    if _last_frames.get(key)!=frame:
        _last_frames[key]=frame;_last_frame_change=time.monotonic()
        _notify_title_state(True)


def _timeline_busy(now):
    if _playback_running:return True
    if _last_frame_change is not None and now-_last_frame_change<SETTLE_SECONDS:return True
    return any(window.screen and (window.screen.is_animation_playing or getattr(window.screen,'is_scrubbing',False)) for window in bpy.context.window_manager.windows)


def redact_pose_name(context=None):
    screen=getattr(context,'screen',None)
    if screen and (screen.is_animation_playing or getattr(screen,'is_scrubbing',False)):return True
    wm=getattr(context,'window_manager',None)
    if wm and any(w.screen and (w.screen.is_animation_playing or getattr(w.screen,'is_scrubbing',False)) for w in wm.windows):return True
    from ... import pose_preview
    # Mix Poses stays on the current frame, so its reference still applies.
    return (pose_preview.running() and pose_preview.active_preview()!='MIX') or _timeline_busy(time.monotonic())


def _notify_title_state(hidden=None):
    global _title_hidden
    hidden=redact_pose_name() if hidden is None else hidden
    if hidden!=_title_hidden:
        _title_hidden=hidden
        _redraw(set(_visible)|_observed)


@persistent
def _playback_begin(*args):
    global _playback_running
    _playback_running=True;_notify_title_state(True)


@persistent
def _playback_end(*args):
    global _playback_running
    _playback_running=False;_notify_title_state()


def _watch_ui(context=None):
    if context is not None:_observed.add((context.window.as_pointer(),context.area.as_pointer()))
    for handlers,callback in ((bpy.app.handlers.load_pre,_load_pre),(bpy.app.handlers.frame_change_post,_frame_changed),(bpy.app.handlers.animation_playback_pre,_playback_begin),(bpy.app.handlers.animation_playback_post,_playback_end)):
        if callback not in handlers:handlers.append(callback)
    if not bpy.app.timers.is_registered(_timer):bpy.app.timers.register(_timer,first_interval=.01,persistent=True)


def _activate():
    global _started
    if _started:return
    _initialize(_poses);_started=True;_watch_ui()


def draw_placeholder(layout,context,title='No FACS Poses Added',message='Add facial poses below'):
    from . import descriptions
    box=layout.box();row=box.row();row.alignment='CENTER'
    row.template_icon(icon_value=descriptions.icon_value(),scale=4.)
    row=box.row();row.alignment='CENTER';row.label(text=title)
    width=max(16,int((context.region.width/context.preferences.system.ui_scale-64)/7))
    for line in textwrap.wrap(message,width):
        row=box.row();row.alignment='CENTER';row.label(text=line)


def draw_reference(layout,context):
    from . import pose_list,get_current_pose
    from .pose_data import entries
    obj=pose_list.active(context)
    if not entries(obj):
        draw_placeholder(layout,context);return
    _watch_ui(context)
    from . import descriptions
    key=(context.window.as_pointer(),context.area.as_pointer())
    if redact_pose_name(context):
        # Preserve the last illustration instead of chasing changing/unmapped frames.
        pose=_last_reference.get(key,'Neutral')
        draw(layout,context,pose);descriptions.draw(layout,context,pose);return
    pose='Neutral' if context.scene.frame_current==0 else get_current_pose(context)
    if pose is None:
        draw_placeholder(layout,context,'No Pose at This Frame','Choose a mapped FACS frame to view its reference.');return
    if pose not in _poses:
        draw_placeholder(layout,context,pose,'No built-in reference is available for this custom pose.');return
    _last_reference[key]=pose
    draw(layout,context,pose);descriptions.draw(layout,context,pose)


def draw(layout,context,pose):
    global _priority
    if not _active:return
    _activate()
    item=_loaded.get(pose)
    if not item:
        layout.label(text='Preview unavailable',icon='INFO');return
    real_now=time.monotonic();now=_clock.sample(real_now,app_focus.is_foreground(real_now) and not _timeline_busy(real_now));key=(context.window.as_pointer(),context.area.as_pointer())
    previous=_visible.get(key)
    start=previous['start'] if previous and previous['pose']==pose else now
    _visible[key]={'pose':pose,'start':start,'seen':now};_priority=pose
    index=frame_index(item,now-start)
    if index not in item['icons'] and item['icons']:
        count=len(item['info']['frames'])
        index=min(item['icons'],key=lambda n:(index-n)%count)
    icon=item['icons'].get(index,0)
    if (pose,index) in _lru:_lru.move_to_end((pose,index))
    row=layout.row();row.alignment='CENTER'
    scale=max(2.,min(40.,(context.region.width/context.preferences.system.ui_scale-36)/20))
    row.template_icon(icon_value=icon,scale=scale)
    if pose in _errors:
        layout.label(text='Preview unavailable',icon='INFO')
        layout.operator('roblox_facs.retry_preview',text='Retry',icon='FILE_REFRESH').pose=pose


def _redraw(keys=None):
    keys=set(_visible) if keys is None else keys
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=='VIEW_3D' and (window.as_pointer(),area.as_pointer()) in keys:
                for region in area.regions:
                    if region.type=='UI':region.tag_redraw()


def _initialize(poses):
    _poses.update(poses)
    for pose in sorted(_poses):
        if pose in _loaded:continue
        try:
            info=json.loads((_root/pose/'frames.json').read_text(encoding='utf8'))
            if not info['frames']:raise ValueError('No bundled frames')
            _loaded[pose]={'collection':bpy.utils.previews.new(),'icons':{},'info':info}
        except Exception as exc:_errors[pose]=str(exc)


def _ensure_room(size,protected):
    global _pixel_bytes
    while _pixel_bytes+size>MAX_PIXEL_BYTES:
        key=next((key for key in _lru if key[1]!=0 and key not in protected),None)
        if key is None:return False
        pose,index=key;item=_loaded[pose]
        del item['collection'][str(index)];del item['icons'][index]
        _pixel_bytes-=_lru.pop(key)
    return True


def _load_frame(pose,index,protected=frozenset()):
    global _pixel_bytes
    item=_loaded[pose];key=(pose,index)
    if index in item['icons']:_lru.move_to_end(key);return True
    width=item['info']['width'];height=item['info']['height'];size=width*height*4
    if not _ensure_room(size,protected):return False
    data=zlib.decompress((_root/pose/item['info']['frames'][index]['file']).read_bytes())
    if len(data)!=size:raise ValueError('Invalid bundled frame size')
    pixels=array('i');pixels.frombytes(data)
    if sys.byteorder!='little':pixels.byteswap()
    preview=item['collection'].new(str(index))
    preview.image_size=(width,height);preview.image_pixels=pixels
    item['icons'][index]=preview.icon_id;_lru[key]=size;_pixel_bytes+=size
    return True


def _tick():
    if not _active:return None
    real_now=time.monotonic();foreground=app_focus.is_foreground(real_now)
    timeline_busy=_timeline_busy(real_now) if foreground else False
    if foreground:_notify_title_state()
    now=_clock.sample(real_now,foreground and not timeline_busy)
    if not foreground:return .25
    if timeline_busy:return .05
    if not _loaded:return .25
    for key,view in list(_visible.items()):
        if now-view['seen']>2:
            del _visible[key];_redraw_state.pop(key,None)
    views=sorted(_visible.values(),key=lambda v:v['seen'],reverse=True)
    current=[(v['pose'],frame_index(_loaded[v['pose']],now-v['start'])) for v in views if v['pose'] in _loaded]
    protected=set(current)
    requests=[]
    # Current and near-future frames come first. Posters make every pose visible
    # immediately after their brief initial warm-up, without caching all movies.
    for offset in range(4):
        requests.extend((pose,(index+offset)%len(_loaded[pose]['info']['frames'])) for pose,index in current)
    requests.extend((pose,0) for pose in _loaded)
    # Finish warming visible animations only while they fit. Do not churn older
    # cached animations just to prefetch distant frames for multiple viewports.
    poster_bytes=sum(item['info']['width']*item['info']['height']*4 for item in _loaded.values())
    warm_bytes=sum((len(_loaded[p]['info']['frames'])-1)*_loaded[p]['info']['width']*_loaded[p]['info']['height']*4 for p in {p for p,i in current})
    for pose,index in current:
        if warm_bytes<=MAX_PIXEL_BYTES-poster_bytes:
            requests.extend((pose,(index+offset)%len(_loaded[pose]['info']['frames'])) for offset in range(4,len(_loaded[pose]['info']['frames'])))
    deadline=time.perf_counter()+.008;pending=False
    for pose,index in dict.fromkeys(requests):
        if pose in _errors or index in _loaded[pose]['icons']:continue
        pending=True
        try:_load_frame(pose,index,protected)
        except Exception as exc:_errors[pose]=str(exc)
        if time.perf_counter()>=deadline:break
    changed=set()
    for key,view in _visible.items():
        pose=view['pose'];index=frame_index(_loaded[pose],now-view['start'])
        state=(pose,index,index in _loaded[pose]['icons'])
        if _redraw_state.get(key)!=state:_redraw_state[key]=state;changed.add(key)
    if changed:_redraw(changed)
    if pending:return 1/120
    if not views or all(len(_loaded[v['pose']]['info']['frames'])==1 for v in views):return .25
    # Wake at the next actual source-frame boundary, not 120 times per second.
    end=_clock.sample(time.monotonic(),True)
    return max(.002,min((1./_loaded[v['pose']]['info']['fps'])-((end-v['start'])%(1./_loaded[v['pose']]['info']['fps'])) for v in views))


def _timer():
    try:return _tick()
    except Exception as exc:
        print('Roblox FACS reference:',exc);return .5 if _active else None


@persistent
def _load_pre(_dummy):
    global _last_frame_change,_playback_running,_title_hidden
    _playback_running=False;_title_hidden=False;_observed.clear();_last_reference.clear()
    _visible.clear();_redraw_state.clear();_last_frames.clear();_last_frame_change=None


class ROBLOXFACS_OT_retry_preview(bpy.types.Operator):
    bl_idname='roblox_facs.retry_preview';bl_label='Retry Preview'
    pose:bpy.props.StringProperty(options={'HIDDEN'})
    def execute(self,context):
        _errors.pop(self.pose,None);_initialize([self.pose]);_redraw();return {'FINISHED'}


def register(poses):
    global _active
    _poses.update(poses);_poses.add('Neutral')
    _active=True
    # Reference metadata, pixel buffers, timers and handlers start only on draw.


def unregister():
    global _active,_priority,_pixel_bytes,_last_frame_change,_started,_playback_running,_title_hidden
    _active=False;_priority=None;_started=False;_playback_running=False;_title_hidden=False;_observed.clear();_last_reference.clear()
    if bpy.app.timers.is_registered(_timer):bpy.app.timers.unregister(_timer)
    if _playback_begin in bpy.app.handlers.animation_playback_pre:bpy.app.handlers.animation_playback_pre.remove(_playback_begin)
    if _playback_end in bpy.app.handlers.animation_playback_post:bpy.app.handlers.animation_playback_post.remove(_playback_end)
    if _frame_changed in bpy.app.handlers.frame_change_post:bpy.app.handlers.frame_change_post.remove(_frame_changed)
    if _load_pre in bpy.app.handlers.load_pre:bpy.app.handlers.load_pre.remove(_load_pre)
    for item in _loaded.values():bpy.utils.previews.remove(item['collection'])
    _loaded.clear();_poses.clear();_visible.clear();_errors.clear();_lru.clear();_pixel_bytes=0;_redraw_state.clear();_clock.reset();_last_frames.clear();_last_frame_change=None
