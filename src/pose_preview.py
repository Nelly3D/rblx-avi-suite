"""Transient viewport face playback. Never inserts keys or edits an action."""
import bpy,time,math,json
from bpy.props import BoolProperty,FloatProperty,EnumProperty,IntProperty,CollectionProperty,StringProperty
from bpy.app.handlers import persistent
from mathutils import Matrix
_state=None
_draw=None
_font=None
from . import app_focus
from .check_face import CLIPS
_clock=app_focus.AnimationClock()

def running():return _state is not None


def active_preview():
    return _state.get('clip_name','CURRENT') if _state else None

def ease(value,ease_in,ease_out):
    """Horizontal endpoint Bezier handles; invert time, not curve parameter."""
    x=max(0.,min(1.,value));a=max(0.,min(1.,ease_in))*.5;b=max(0.,min(1.,ease_out))*.5
    if x in (0.,1.) or a==b==0.:return x
    lo=0.;hi=1.
    for _ in range(32):
        t=(lo+hi)*.5;u=1.-t
        time=3*u*u*t*a+3*u*t*t*(1.-b)+t*t*t
        if time<x:lo=t
        else:hi=t
    t=(lo+hi)*.5
    return t*t*(3.-2.*t)

def advance_cycle(cycle,delta,speed,bounce,pause,loop,hold=0.):
    """Move the preview along its cycle by delta seconds and return the pose amount.

    Progress is kept per segment (to the pose, hold, back, pause) and read
    against the current settings each tick, so changing an option while the
    preview plays takes effect at once without the pose jumping."""
    speed=max(1e-3,speed);hold=max(0.,hold);pause=max(0.,pause)
    seg=cycle.setdefault('seg','in');t=cycle.setdefault('t',0.)
    # Options switched mid-cycle: continue smoothly from the shown pose.
    if seg=='out' and not bounce:seg,t='in',1.-t
    elif seg=='pause' and not loop:seg,t='end',0.
    for _ in range(8):
        if seg=='in':
            t+=delta*speed;delta=0.
            if t<1.:break
            delta=(t-1.)/speed;seg,t='hold',0.
        elif seg=='hold':
            t+=delta;delta=0.
            if t<hold:break
            delta=t-hold;t=0.
            seg='out' if bounce else ('pause' if loop else 'end')
        elif seg=='out':
            t+=delta*speed;delta=0.
            if t<1.:break
            delta=(t-1.)/speed;t=0.;seg='pause' if loop else 'end'
        elif seg=='pause':
            t+=delta;delta=0.
            if t<pause:break
            delta=t-pause;seg,t='in',0.
        else:break
    cycle['seg']=seg;cycle['t']=t
    if seg=='end':return None
    if seg=='in':return t
    if seg=='out':return 1.-t
    if seg=='pause':return 0. if bounce else 1.
    return 1.

def preview_names(rig,neutral,target):
    from .controls.maintenance import manifest,is_generated
    data=manifest(rig.get('rbc_manifest','{}'))
    names=set(data.get('facial_controls',[]))
    settings=rig.rbc_settings
    originals={r.bone for r in settings.rows if r.role not in ('BODY','UNASSIGNED') and r.bone in rig.pose.bones and not is_generated(rig,rig.data.bones[r.bone])}
    if settings.jaw in rig.pose.bones:originals.add(settings.jaw)
    names|=originals
    for name in originals:
        for c in rig.pose.bones[name].constraints:
            targetname=getattr(c,'subtarget','')
            if getattr(c,'target',None)==rig and targetname.startswith('RBC_C_'):names.add(targetname)
    if names:return names
    # Generic rigs still preview their changed pose channels. Playback never
    # depends on the Studio export root or on the user's bone naming scheme.
    for name,(matrix,props) in target.items():
        before,beforeprops=neutral[name]
        changed=max(abs(matrix[i][j]-before[i][j]) for i in range(4) for j in range(4))>1e-8
        if changed or any(abs(v-beforeprops.get(k,v))>1e-8 for k,v in props.items() if k!='shape_size'):names.add(name)
    return names

def follow_helpers(rig,names):
    """Find mechanism constraints driven by previewed follow properties."""
    animation=rig.animation_data
    if not animation:return []
    paths={p.path_from_id()+'['+json.dumps(key)+']' for p in rig.pose.bones if p.name in names for key in p.keys() if key.endswith('_follow') and isinstance(p[key],(int,float))}
    driven={fc.data_path for fc in animation.drivers if any(t.id==rig and t.data_path in paths for v in fc.driver.variables for t in v.targets)}
    return [p.name for p in rig.pose.bones if p.name.startswith('RBC_M_') and any(not c.mute and c.path_from_id('influence') in driven for c in p.constraints)]


def resolved_follow_pose(rig,names):
    evaluated=rig.evaluated_get(bpy.context.evaluated_depsgraph_get());result={}
    for name in names:
        p=evaluated.pose.bones[name]
        parent={'parent_matrix':p.parent.matrix,'parent_matrix_local':p.parent.bone.matrix_local} if p.parent else {}
        result[name]=p.bone.convert_local_to_pose(p.matrix,p.bone.matrix_local,invert=True,**parent)
    return result


def blend_matrix(a,b,weight):
    al,ar,asc=a.decompose();bl,br,bsc=b.decompose()
    return Matrix.LocRotScale(al.lerp(bl,weight),ar.slerp(br,weight),asc.lerp(bsc,weight))


def pose(rig):
    return {p.name:(p.matrix_basis.copy(),{k:p[k] for k in p.keys() if isinstance(p[k],(int,float)) and not k.startswith('rbc_')}) for p in rig.pose.bones}

def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=='VIEW_3D':area.tag_redraw()

def start_check_face(context, name):
    global _state, _draw
    from . import check_face

    stop()
    scene = context.scene
    rig = scene.rbc_armature
    if not rig or rig.mode=='EDIT':
        raise RuntimeError('Choose a character rig and finish editing bones')
    if context.screen and context.screen.is_animation_playing:
        raise RuntimeError('Stop timeline playback before previewing a clip')
    prepared = check_face.prepare(context, rig, name)
    animation = rig.animation_data
    saved = pose(rig)
    transforms = {p.name:(tuple(p.location),tuple(p.rotation_euler),tuple(p.rotation_quaternion),
                          tuple(p.rotation_axis_angle),tuple(p.scale),p.rotation_mode) for p in rig.pose.bones}
    _state = {'scene':scene, 'rig':rig, 'saved':saved, 'transforms':transforms,
              'auto_key':scene.tool_settings.use_keyframe_insert_auto,
              'action':animation.action if animation else None, 'slot':animation.action_slot if animation else None,
              'nla':[(track,track.mute) for track in animation.nla_tracks] if animation else [],
              'constraints':[], 'timer':None, 'clip':prepared, 'clip_name':name,
              'started':_clock.sample(time.monotonic(),app_focus.is_foreground(time.monotonic())),
              'window':context.window, 'position':0., 'last_elapsed':0., 'paused':False, 'peaks':check_face.pose_times(prepared)}
    helpers=follow_helpers(rig,set(prepared[4]))
    for name in helpers:
        for constraint in rig.pose.bones[name].constraints:
            _state['constraints'].append((constraint,constraint.mute))
            constraint.mute=True
    if animation:
        animation.action=None
        for track,_ in _state['nla']:
            track.mute=True
    for bone,(matrix,properties) in saved.items():
        p=rig.pose.bones[bone]
        p.matrix_basis=matrix
        for prop,value in properties.items():
            p[prop]=value
    scene.tool_settings.use_keyframe_insert_auto=False
    # The slider's range follows the open clip so it reads in seconds.
    bpy.types.Scene.rbx_check_face_position=position_property(prepared[1])
    if not bpy.app.background:
        _draw=bpy.types.SpaceView3D.draw_handler_add(banner,(),'WINDOW','POST_PIXEL')
    step(0)
    return prepared[-1]


def start_camera(context):
    """Drive the rig's own FACS poses from the browser self-view page."""
    global _state,_draw
    from . import check_face,camera_link
    stop()
    scene=context.scene;rig=scene.rbc_armature
    if not rig or rig.mode=='EDIT':
        raise RuntimeError('Choose a character rig and finish editing bones')
    if context.screen and context.screen.is_animation_playing:
        raise RuntimeError('Stop timeline playback before starting the camera')
    live=check_face.prepare_poses(context,rig,set(camera_link.FACS_NAMES))
    if not live[2]:raise RuntimeError('The camera needs keyed FACS poses on the selected rig')
    animation=rig.animation_data
    saved=pose(rig)
    transforms={p.name:(tuple(p.location),tuple(p.rotation_euler),tuple(p.rotation_quaternion),
                        tuple(p.rotation_axis_angle),tuple(p.scale),p.rotation_mode) for p in rig.pose.bones}
    _state={'scene':scene,'rig':rig,'saved':saved,'transforms':transforms,
            'auto_key':scene.tool_settings.use_keyframe_insert_auto,
            'action':animation.action if animation else None,'slot':animation.action_slot if animation else None,
            'nla':[(track,track.mute) for track in animation.nla_tracks] if animation else [],
            'constraints':[],'timer':None,'live':live,'clip_name':'CAMERA','label':'CAMERA PREVIEW',
            'weights':{},'window':context.window,'paused':False}
    for name in follow_helpers(rig,set(live[2])):
        for constraint in rig.pose.bones[name].constraints:
            _state['constraints'].append((constraint,constraint.mute))
            constraint.mute=True
    if animation:
        animation.action=None
        for track,_ in _state['nla']:track.mute=True
    for bone,(matrix,properties) in saved.items():
        p=rig.pose.bones[bone]
        p.matrix_basis=matrix
        for prop,value in properties.items():p[prop]=value
    scene.tool_settings.use_keyframe_insert_auto=False
    link=camera_link.start()
    _state['link']=link
    if not bpy.app.background:
        _draw=bpy.types.SpaceView3D.draw_handler_add(banner,(),'WINDOW','POST_PIXEL')
    step_camera(_state)
    return live[3],link.url


def start_mix(context):
    """Show the Mix Poses weights on the rig until stopped; never keys."""
    global _state,_draw
    from . import check_face,pose_mix
    stop()
    scene=context.scene;rig=scene.rbc_armature
    if not rig or rig.mode=='EDIT':
        raise RuntimeError('Choose a character rig and finish editing bones')
    if context.screen and context.screen.is_animation_playing:
        raise RuntimeError('Stop timeline playback before previewing a mix')
    mix=mix_poses(context,rig)
    animation=rig.animation_data
    saved=pose(rig)
    transforms={p.name:(tuple(p.location),tuple(p.rotation_euler),tuple(p.rotation_quaternion),
                        tuple(p.rotation_axis_angle),tuple(p.scale),p.rotation_mode) for p in rig.pose.bones}
    _state={'scene':scene,'rig':rig,'saved':saved,'transforms':transforms,
            'auto_key':scene.tool_settings.use_keyframe_insert_auto,
            'action':animation.action if animation else None,'slot':animation.action_slot if animation else None,
            'nla':[(track,track.mute) for track in animation.nla_tracks] if animation else [],
            'constraints':[],'timer':None,'mix':mix,'clip_name':'MIX','label':'MIX POSES PREVIEW',
            'window':context.window,'paused':False}
    for name in follow_helpers(rig,set(mix[2])):
        for constraint in rig.pose.bones[name].constraints:
            _state['constraints'].append((constraint,constraint.mute))
            constraint.mute=True
    if animation:
        animation.action=None
        for track,_ in _state['nla']:track.mute=True
    for bone,(matrix,properties) in saved.items():
        p=rig.pose.bones[bone]
        p.matrix_basis=matrix
        for prop,value in properties.items():p[prop]=value
    scene.tool_settings.use_keyframe_insert_auto=False
    if not bpy.app.background:
        _draw=bpy.types.SpaceView3D.draw_handler_add(banner,(),'WINDOW','POST_PIXEL')
    apply_mix(context)
    return mix[3]


_mix_cache={'key':None,'prepared':None,'sampler':None,'timer':False,'version':0}


@persistent
def _note_action_edits(scene,depsgraph):
    """Any Action edit (keys added, moved or changed) makes the read-ahead poses stale."""
    for update in depsgraph.updates:
        if isinstance(update.id,bpy.types.Action):
            _mix_cache['version']+=1
            return


def mix_signature(context,rig):
    """Cheap identity of the rig's FACS poses: rig, Action, pose list and edit count."""
    from . import pose_mix
    animation=rig.animation_data
    action=animation.action if animation else None
    return (rig.as_pointer(),action.as_pointer() if action else 0,
            tuple(sorted(pose_mix.pose_names(context))),_mix_cache['version'])


def mix_poses(context,rig):
    """The sampled FACS poses for Mix Poses, reusing what was sampled ahead."""
    from . import check_face,pose_mix
    cache=_mix_cache
    key=mix_signature(context,rig)
    if cache['key']==key and cache['prepared']:
        return cache['prepared']
    sampler=cache['sampler'] if cache['sampler'] and cache['sampler'].key==key else None
    if sampler is None:
        sampler=check_face.PoseSampler(context,rig,set(pose_mix.pose_names(context)))
    sampler.step(context)
    cache.update(key=key,prepared=sampler.build(),sampler=None)
    return cache['prepared']


def _quiet(context):
    """True when sampling frames can't disturb the user: no preview, playback or tool running."""
    scene=context.scene;rig=getattr(scene,'rbc_armature',None)
    if _state or not rig or rig.mode=='EDIT':return False
    for window in context.window_manager.windows:
        screen=window.screen
        if screen and (screen.is_animation_playing or getattr(screen,'is_scrubbing',False)):return False
        if len(getattr(window,'modal_operators',())):return False
    return True


def _warm_tick():
    """Sample a few FACS frames per tick so the first slider drag starts at once."""
    from . import check_face,pose_mix
    cache=_mix_cache
    context=bpy.context
    try:
        if not _quiet(context):
            cache['timer']=False;return None
        rig=context.scene.rbc_armature
        sampler=cache['sampler']
        if sampler is not None and sampler.key!=mix_signature(context,rig):
            sampler=cache['sampler']=None
        if sampler is None:
            key=mix_signature(context,rig)
            if key==cache['key'] or not pose_mix.pose_names(context):
                cache['timer']=False;return None
            sampler=check_face.PoseSampler(context,rig,set(pose_mix.pose_names(context)))
            sampler.key=key;cache['sampler']=sampler
        # Frame changes reset unkeyed bone edits; put the user's pose back each tick.
        saved=pose(rig)
        try:sampler.step(context,budget=.03)
        finally:
            for name,(matrix,props) in saved.items():
                bone=rig.pose.bones.get(name)
                if bone:
                    bone.matrix_basis=matrix
                    for prop,value in props.items():bone[prop]=value
            rig.update_tag();context.view_layer.update()
        if sampler.done:
            if mix_signature(context,rig)==sampler.key:
                cache.update(key=sampler.key,prepared=sampler.build())
            cache['sampler']=None
            cache['timer']=False;return None
        return .02
    except (ReferenceError,AttributeError,RuntimeError,ValueError):
        cache.update(sampler=None,timer=False)
        return None


def warm_mix(context):
    """From the Mix Poses panel: read the poses ahead in the background when they changed."""
    cache=_mix_cache
    if cache['timer'] or not _quiet(context):return
    rig=context.scene.rbc_armature
    key=mix_signature(context,rig)
    if key==cache['key'] or (cache['sampler'] and cache['sampler'].key==key):return
    cache['timer']=True
    bpy.app.timers.register(_warm_tick,first_interval=.3)


def apply_mix(context):
    """Re-pose the rig from the Mix Poses weights while the mix preview runs."""
    state=_state
    if not state or 'mix' not in state or context.scene!=state['scene']:return
    from . import check_face,pose_mix
    neutral,parts,by_bone,_=state['mix']
    check_face.apply_weights(state['rig'],neutral,parts,by_bone,pose_mix.weights(context))
    state['rig'].update_tag();context.view_layer.update();redraw()


def step_camera(state):
    """Ease toward the latest camera weights; hold the last pose if tracking drops."""
    from . import check_face,camera_link
    scene=state['scene']
    raw,neutral,received=state['link'].snapshot()
    target=camera_link.facs_weights(raw,neutral,scene.rbx_camera_strength,scene.rbx_camera_swap)
    keep=min(.95,max(0.,scene.rbx_camera_smoothing))
    weights=state['weights']
    weights.update({k:weights.get(k,0.)*keep+v*(1.-keep) for k,v in target.items()})
    state['link'].show(weights)
    neutral_pose,parts,by_bone,_=state['live']
    check_face.apply_weights(state['rig'],neutral_pose,parts,by_bone,weights)
    state['rig'].update_tag();bpy.context.view_layer.update();redraw()


def start(context):
    global _state,_draw
    from .facs_keys import authored_pose
    stop()
    scene=context.scene;rig=scene.rbc_armature
    if not rig:raise RuntimeError('Select your rig and press Use as Avatar Rig first')
    if rig.mode=='EDIT':raise RuntimeError('Finish editing reference bones before previewing a face pose')
    if scene.frame_current==0 and scene.frame_subframe==0:raise RuntimeError('Choose a face-pose frame after frame 0')
    if context.screen and context.screen.is_animation_playing:raise RuntimeError('Stop timeline playback before previewing a face pose')
    current=scene.frame_current;sub=scene.frame_subframe
    saved=pose(rig)
    transforms={p.name:(tuple(p.location),tuple(p.rotation_euler),tuple(p.rotation_quaternion),tuple(p.rotation_axis_angle),tuple(p.scale),p.rotation_mode) for p in rig.pose.bones}
    auto_key=scene.tool_settings.use_keyframe_insert_auto
    helpers=follow_helpers(rig,preview_names(rig,saved,saved))
    # Sampling animation evaluates the real frame-0 neutral; Blender's rest pose
    # is not necessarily the authored neutral FACS pose.
    try:
        scene.frame_set(0);context.view_layer.update();neutral=authored_pose(rig,0,pose(rig));follow_neutral=resolved_follow_pose(rig,helpers)
    finally:scene.frame_set(current,subframe=sub);context.view_layer.update()
    target=authored_pose(rig,current,saved,neutral) if not sub else saved
    names=preview_names(rig,neutral,target)
    animation=rig.animation_data
    action=animation.action if animation else None;slot=animation.action_slot if animation else None
    nla=[(track,track.mute) for track in animation.nla_tracks] if animation else []
    if animation:
        animation.action=None
        for track,_ in nla:track.mute=True
    for name,(basis,props) in saved.items():
        p=rig.pose.bones.get(name)
        if p:
            p.matrix_basis=basis
            for k,v in props.items():p[k]=v
    rig.update_tag();context.view_layer.update()
    follow_target=resolved_follow_pose(rig,helpers)
    scene.tool_settings.use_keyframe_insert_auto=False
    _state={'transforms':transforms,'auto_key':auto_key,'scene':scene,'rig':rig,'frame':(current,sub),'saved':saved,'neutral':neutral,'target':target,'names':names,'action':action,'slot':slot,'nla':nla,'started':_clock.sample(time.monotonic(),app_focus.is_foreground(time.monotonic())),'timer':None,'follow_neutral':follow_neutral,'follow_target':follow_target,'constraints':[],'cycle':{},'last_elapsed':0.}
    # Bake only the preview's follow helpers; blend their resolved motion once.
    # Their live drivers and every original action remain intact.
    for name in helpers:
        for constraint in rig.pose.bones[name].constraints:
            _state['constraints'].append((constraint,constraint.mute));constraint.mute=True
    if not bpy.app.background:_draw=bpy.types.SpaceView3D.draw_handler_add(banner,(),'WINDOW','POST_PIXEL')
    step(0);redraw()

def step(elapsed=None):
    state=_state
    if not state:return False
    scene=state['scene'];rig=state['rig']
    if 'mix' in state:return True
    if elapsed is None and 'live' not in state:
        now=time.monotonic();foreground=app_focus.is_foreground(now)
        elapsed=_clock.sample(now,foreground)-state['started']
        if not foreground:return True
    if 'live' in state:
        # The browser is usually the focused window; keep following it.
        step_camera(state)
        return True
    if 'clip' in state:
        from . import check_face
        delta=max(0.,elapsed-state['last_elapsed'])
        state['last_elapsed']=elapsed
        if state['paused']:return True
        if not state['paused']:
            position=state['position']+delta*scene.rbx_check_face_speed
            duration=state['clip'][1]
            if scene.rbx_check_face_loop:
                position %= duration
            elif position>=duration:
                stop()
                return False
            state['position']=position
        apply_clip_position(state)
        return True
    delta=max(0.,elapsed-state.get('last_elapsed',0.));state['last_elapsed']=elapsed
    value=advance_cycle(state['cycle'],delta,scene.rbx_face_preview_speed,scene.rbx_face_preview_bounce,scene.rbx_face_preview_pause,scene.rbx_face_preview_loop,scene.rbx_face_preview_hold)
    if value is None:stop();return False
    weight=ease(value,scene.rbx_face_preview_ease_in,scene.rbx_face_preview_ease_out)
    for name in state['names']:
        p=rig.pose.bones.get(name)
        if not p or name not in state['neutral'] or name not in state['target']:continue
        a,ap=state['neutral'][name];b,bp=state['target'][name]
        p.matrix_basis=blend_matrix(a,b,weight)
        for key,value in bp.items():
            if key in ap and key!='shape_size':p[key]=ap[key]+(value-ap[key])*weight
    for name,a in state['follow_neutral'].items():
        rig.pose.bones[name].matrix_basis=blend_matrix(a,state['follow_target'][name],weight)
    rig.update_tag();bpy.context.view_layer.update();redraw();return True

def stop():
    global _state,_draw
    state=_state;_state=None
    if _draw is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw,'WINDOW');_draw=None
    if not state:return
    if 'link' in state:
        from . import camera_link
        camera_link.stop()
    from . import viewport_text
    viewport_text.reset_motion()
    state['scene'].rbx_check_face_influences.clear()
    try:
        if state['timer']:bpy.context.window_manager.event_timer_remove(state['timer'])
        rig=state['rig']
        for constraint,mute in state['constraints']:constraint.mute=mute
        state['scene'].tool_settings.use_keyframe_insert_auto=state['auto_key']
        if rig.animation_data:rig.animation_data.action=state['action']
        if state['action']:
            rig.animation_data_create().action=state['action']
            if state['slot']:rig.animation_data.action_slot=state['slot']
        for track,mute in state['nla']:track.mute=mute
        rig.update_tag();bpy.context.view_layer.update()
        for name,(basis,props) in state['saved'].items():
            p=rig.pose.bones.get(name)
            if p:
                p.matrix_basis=basis
                for k,v in props.items():p[k]=v
                loc,euler,quat,axis,scale,mode=state['transforms'][name]
                p.rotation_mode=mode;p.location=loc;p.rotation_euler=euler;p.rotation_quaternion=quat;p.rotation_axis_angle=axis;p.scale=scale
        rig.update_tag();bpy.context.view_layer.update();redraw()
    except ReferenceError:pass

def banner():
    if not _state:return
    draw_influence_overlay()
    import blf
    font=overlay_font()
    blf.position(font,24,64,0);blf.size(font,18);blf.color(font,1,.62,.12,1)
    blf.draw(font,(_state.get('label') or _state.get('clip_name') or 'FACS POSE PREVIEW')+(' (Paused)' if _state.get('paused') else '')+('  |  Stop Mixing in the sidebar to stop' if 'mix' in _state else '  |  Space / Esc to stop'))

def overlay_font():
    # Keep our font size and shadow settings separate from Blender's own labels.
    global _font
    if _font is None:
        import blf
        from pathlib import Path
        path=Path(bpy.utils.system_resource('DATAFILES',path='fonts'))/'Inter.woff2'
        _font=blf.load(str(path)) if path.is_file() else 0
        if _font<0:_font=0
    return _font


def influence_overlay_layout(rows,x,top,right,bottom,line,scale,measure):
    """One column anchored to Blender's visible rectangle and native text."""
    capacity=max(0,int((top-bottom-3*line)/line))
    names=[row.name.replace('_',' + ')+(' [unkeyed]' if row.missing else '') for row in rows]
    column_width=min(right-x-10*scale,max([220*scale]+[measure(name)+76*scale for name in names]))
    placed=[]
    for i,(row,name) in enumerate(zip(rows,names)):
        if i>=capacity:break
        placed.append((name,row.weight,x,top-(i+1)*line,column_width))
    return top,placed,max(0,len(rows)-capacity)


def draw_influence_overlay():
    state=_state
    context=bpy.context
    if not state or 'clip' not in state or not state.get('paused') or context.scene!=state['scene']:return
    if not context.scene.rbx_check_face_overlay:return
    region=context.region;space=context.space_data
    if not region or not space or space.type!='VIEW_3D' or not space.overlay.show_overlays:return
    import blf
    from .viewport_text import info_anchor
    x,anchor,right,bottom,line,font_size,scale=info_anchor(context)
    font=overlay_font()
    blf.size(font,font_size)
    rows=[row for row in state['scene'].rbx_check_face_influences if row.weight>.0001]
    top,placed,hidden=influence_overlay_layout(rows,x,anchor,right,bottom,line,scale,
        lambda text:blf.dimensions(font,text)[0])
    # Match Blender's small viewport labels, with a shadow over light materials.
    colour=tuple(context.preferences.themes[0].view_3d.space.text_hi)
    blf.enable(font,blf.SHADOW)
    blf.shadow(font,3,0.,0.,0.,.8)
    blf.shadow_offset(font,1,-1)
    def text(value,x,y):
        blf.position(font,x,y,0);blf.color(font,*colour[:3],1.);blf.draw(font,value)
    try:
        text('FACS Influences',x,top)
        if not rows:text('Neutral',x,top-line)
        for name,weight,x,y,width in placed:
            text(name,x,y)
            label=f'{weight*100:.1f}%'
            text(label,x+width-14*scale-blf.dimensions(font,label)[0],y)
        if hidden:
            text(f'+ {hidden} more — enlarge the viewport',x,bottom+line)
    finally:
        blf.disable(font,blf.SHADOW)


def apply_clip_position(state):
    from . import check_face
    scene=state['scene']
    position=state['position']
    check_face.apply(state['rig'],state['clip'],position)
    if state['paused']:
        refresh_influences(state)
    state['rig'].update_tag();bpy.context.view_layer.update();redraw()


def refresh_influences(state):
    from . import check_face
    entries=check_face.influences(state['clip'],state['position'])
    rows=state['scene'].rbx_check_face_influences
    if len(rows)!=len(entries):
        rows.clear()
        for _ in entries:rows.add()
    for row,(name,weight,missing,corrective) in zip(rows,entries):
        row.name=name;row.weight=weight;row.missing=missing;row.corrective=corrective


def set_clip_paused(state,paused,refresh=True):
    if paused and not state['paused']:
        from . import viewport_text
        viewport_text.reset_motion()
    state['paused']=paused
    manager=bpy.context.window_manager
    if paused:
        if state['timer']:
            manager.event_timer_remove(state['timer']);state['timer']=None
        if refresh:refresh_influences(state)
    else:
        now=time.monotonic()
        state['last_elapsed']=_clock.sample(now,app_focus.is_foreground(now))-state['started']
        if not bpy.app.background and state.get('window') and state['timer'] is None:
            state['timer']=manager.event_timer_add(1/30,window=state['window'])
    redraw()


def clip_position(scene):
    if _state and 'clip' in _state and _state['scene']==scene:
        return _state['position']
    return 0.


def set_clip_position(scene,value):
    if _state and 'clip' in _state and _state['scene']==scene:
        seek_clip(value)


def position_property(duration=1.):
    return FloatProperty(name='Position',description='Scrub the facial animation and pause at this time',
                         default=0,min=0,max=max(.01,duration),precision=4,unit='TIME_ABSOLUTE',
                         get=clip_position,set=set_clip_position,options={'SKIP_SAVE'})


def seek_clip(position):
    state=_state
    if not state or 'clip' not in state:return
    state['position']=max(0.,min(state['clip'][1],position))
    set_clip_paused(state,True,refresh=False)
    apply_clip_position(state)


class RBXSUITE_PG_face_influence(bpy.types.PropertyGroup):
    weight:FloatProperty()
    missing:BoolProperty()
    corrective:BoolProperty()


class RBXSUITE_OT_clip_control(bpy.types.Operator):
    bl_idname='rbx_suite.clip_control'
    bl_label='Inspect Facial Animation'
    bl_description='Pause or resume playback; arrows jump to the nearest distinct peak expression, skipping transitions and repeated poses'
    command:EnumProperty(items=[('PREVIOUS','Previous',''),('PAUSE','Pause / Resume',''),('NEXT','Next','')])
    @classmethod
    def description(cls,context,properties):
        if properties.command=='PREVIOUS':return 'Go back to the previous pose in the facial animation'
        if properties.command=='NEXT':return 'Go to the next pose in the facial animation'
        return 'Resume playing the facial animation' if _state and _state.get('paused') else 'Pause the facial animation'
    @classmethod
    def poll(cls,context):
        return bool(_state and 'clip' in _state and _state['scene']==context.scene)
    def execute(self,context):
        from .check_face import next_peak
        state=_state
        if self.command=='PAUSE':
            set_clip_paused(state,not state['paused'])
        else:
            target=next_peak(state['clip'],state['peaks'],state['position'],self.command=='NEXT')
            if target is not None:seek_clip(target)
        return {'FINISHED'}


class RBXSUITE_OT_face_preview(bpy.types.Operator):
    bl_idname='rbx_suite.face_preview';bl_label='Preview Face Pose'
    bl_description='Preview facial animation without changing keys; Space or Esc restores the pose'
    clip:EnumProperty(items=[('CURRENT','Current Pose',''),('CAMERA','Camera','')]+[(name,name,'') for name in CLIPS],
                      default='CURRENT',options={'SKIP_SAVE'})
    pose:EnumProperty(items=[('NONE','Play',''),('FIRST','First Pose',''),('LAST','Last Pose','')],default='NONE',options={'SKIP_SAVE'})
    @classmethod
    def description(cls,context,properties):
        if properties.pose=='FIRST':return 'Open the facial animation paused on its first pose'
        if properties.pose=='LAST':return 'Open the facial animation paused on its last pose'
        if properties.clip in CLIPS:return 'Stop the facial animation and restore the pose' if active_preview()==properties.clip else 'Play the chosen facial animation without changing keys; Space or Esc stops'
        return cls.bl_description
    def execute(self,context):
        if running():
            if self.clip!=active_preview():
                return {'CANCELLED'}
            stop()
            return {'FINISHED'}
        try:
            if self.clip=='CURRENT':
                start(context)
            elif self.clip=='CAMERA':
                missing,url=start_camera(context)
                if missing:
                    self.report({'INFO'},'No keyed pose for: '+', '.join(missing))
                if not bpy.app.background:
                    import webbrowser
                    webbrowser.open(url)
            else:
                missing=start_check_face(context,self.clip)
                if missing:
                    self.report({'WARNING'},'Missing or unkeyed FACS poses: '+', '.join(missing))
        except Exception as exc:stop();self.report({'ERROR'},str(exc));return {'CANCELLED'}
        if not bpy.app.background:
            _state['timer']=context.window_manager.event_timer_add(1/30,window=context.window)
            context.window_manager.modal_handler_add(self)
        if self.pose!='NONE' and 'clip' in _state:
            peaks=_state['peaks']
            seek_clip(peaks[0] if self.pose=='FIRST' else peaks[-1])
            refresh_influences(_state)
        return {'FINISHED'} if bpy.app.background else {'RUNNING_MODAL'}
    def modal(self,context,event):
        if not running():return {'FINISHED'}
        if context.scene!=_state['scene'] or context.scene.rbc_armature!=_state['rig'] or context.scene.rbc_armature.mode=='EDIT':stop();return {'CANCELLED'}
        if event.type in {'ESC','SPACE'} and event.value=='PRESS':stop();return {'CANCELLED'}
        if event.type=='TIMER':
            if _state.get('paused') or _state['timer'] is None:return {'PASS_THROUGH'}
            try:
                if not step():return {'FINISHED'}
            except Exception as exc:stop();self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'PASS_THROUGH'}
    def cancel(self,context):stop()

class RBXSUITE_OT_camera_page(bpy.types.Operator):
    bl_idname='rbx_suite.camera_page';bl_label='Open Camera Page'
    bl_description='Open the camera self-view page again in your web browser'
    @classmethod
    def poll(cls,context):
        return bool(_state and 'link' in _state)
    def execute(self,context):
        import webbrowser
        webbrowser.open(_state['link'].url)
        return {'FINISHED'}


@persistent
def restore_before_change(*args):stop()

def draw(layout,context):
    header,preview=layout.panel('suite_facs_preview',default_closed=True)
    header.label(text='Animation Preview')
    if preview is None:
        return
    active=active_preview()
    current=active=='CURRENT'
    header,col=preview.panel('suite_face_playback',default_closed=False)
    header.label(text='Current Pose')
    if col:
        col.enabled=active is None or current
        col.operator('rbx_suite.face_preview',
                     text='Stop Pose Preview' if current else 'Play Current Pose',
                     icon='PAUSE' if current else 'PLAY',depress=current)
        # Options stay live while this preview plays; other previews lock them.
        settings=col.column()
        settings.enabled=active is None or current
        s=context.scene
        row=settings.row(align=True)
        row.prop(s,'rbx_face_preview_bounce',text='Bounce')
        row.prop(s,'rbx_face_preview_loop',text='Loop')
        settings.prop(s,'rbx_face_preview_speed',text='Speed',slider=True)
        settings.prop(s,'rbx_face_preview_hold',text='Hold Pose')
        row=settings.row()
        row.enabled=s.rbx_face_preview_loop
        row.prop(s,'rbx_face_preview_pause',text='Pause Between Loops')
        settings.prop(s,'rbx_face_preview_ease_in',text='Ease In',slider=True)
        settings.prop(s,'rbx_face_preview_ease_out',text='Ease Out',slider=True)
    header,clips=preview.panel('suite_check_face',default_closed=True)
    header.label(text='Facial Animation')
    if clips:draw_clips(clips,context,active)
    header,camera=preview.panel('suite_camera_preview',default_closed=True)
    header.label(text='Camera')
    if camera:
        live=active=='CAMERA'
        row=camera.row(align=True)
        row.enabled=active is None or live
        row.operator('rbx_suite.face_preview',text='Stop Camera' if live else 'Start Camera',
                     icon='PAUSE' if live else 'OUTLINER_OB_CAMERA',depress=live).clip='CAMERA'
        if live:row.operator('rbx_suite.camera_page',text='',icon='URL')
        s=context.scene
        camera.prop(s,'rbx_camera_strength',text='Strength',slider=True)
        camera.prop(s,'rbx_camera_smoothing',text='Smoothing',slider=True)
        camera.prop(s,'rbx_camera_swap',text='Swap Left and Right')


def draw_clips(layout,context,active):
    from .check_face import next_peak
    s=context.scene
    layout=layout.column()
    layout.use_property_split=False
    layout.enabled=active is None or active in CLIPS
    clip=_state.get('clip') if _state else None
    picker=layout.grid_flow(row_major=True,columns=2,even_columns=True,align=True)
    picker.enabled=clip is None
    picker.prop(s,'rbx_check_face_clip',expand=True)
    row=layout.row(align=True)
    if clip:
        back=row.row(align=True)
        back.enabled=next_peak(clip,_state['peaks'],_state['position'],False) is not None
        back.operator('rbx_suite.clip_control',text='',icon='PREV_KEYFRAME').command='PREVIOUS'
        paused=_state['paused']
        row.operator('rbx_suite.clip_control',text='',icon='PLAY' if paused else 'PAUSE').command='PAUSE'
        forward=row.row(align=True)
        forward.enabled=next_peak(clip,_state['peaks'],_state['position'],True) is not None
        forward.operator('rbx_suite.clip_control',text='',icon='NEXT_KEYFRAME').command='NEXT'
    else:
        name=s.rbx_check_face_clip
        op=row.operator('rbx_suite.face_preview',text='',icon='PREV_KEYFRAME');op.clip=name;op.pose='LAST'
        row.operator('rbx_suite.face_preview',text='',icon='PLAY').clip=name
        op=row.operator('rbx_suite.face_preview',text='',icon='NEXT_KEYFRAME');op.clip=name;op.pose='FIRST'
    scrub=row.row(align=True)
    scrub.enabled=clip is not None
    scrub.prop(s,'rbx_check_face_position',text='',slider=True)
    end=row.row(align=True)
    end.enabled=clip is not None
    end.operator('rbx_suite.face_preview',text='',icon='SNAP_FACE').clip=active if clip else s.rbx_check_face_clip
    row=layout.row(align=True)
    row.prop(s,'rbx_check_face_loop',text='',icon='LOOP_FORWARDS')
    row.prop(s,'rbx_check_face_speed',text='Speed')
    row.prop(s,'rbx_check_face_overlay',text='',icon='HIDE_OFF')

# Two columns: animations on the left, ROM clips on the right.
CLIP_ORDER=('Expressions','Mouth ROM','Dialogue','Brows ROM','FACS','Eyes ROM')

PROPS={'rbx_camera_strength':FloatProperty(name='Strength',description='Multiplies how strongly your face drives each FACS pose',default=1.,min=.1,max=3.,soft_max=2.),'rbx_camera_smoothing':FloatProperty(name='Smoothing',description='Higher values steady jitter but follow your face more slowly',default=.4,min=0.,max=.9),'rbx_camera_swap':BoolProperty(name='Swap Left and Right',description='Drive the opposite side, like a mirror, if the avatar winks the wrong eye',default=False),'rbx_check_face_overlay':BoolProperty(name='FACS Influences',description='Show FACS names and percentages beneath the viewport statistics only while facial animation is paused',default=True,update=lambda self,context:redraw()),'rbx_check_face_speed':FloatProperty(name='Speed',description='Facial animation playback multiplier; 1 is normal speed',default=1.,min=.1,max=4.),'rbx_check_face_position':position_property(),'rbx_check_face_clip':EnumProperty(name='Facial Animation',description='Facial animation that Play and the pose arrows use',items=[(name,name,'') for name in CLIP_ORDER],default='Expressions'),'rbx_check_face_influences':CollectionProperty(type=RBXSUITE_PG_face_influence,options={'SKIP_SAVE'}),'rbx_check_face_influence_index':IntProperty(options={'SKIP_SAVE'}),'rbx_check_face_loop':BoolProperty(name='Loop',description='Repeat the facial animation until stopped',default=False),'rbx_face_preview_hold':FloatProperty(name='Hold Pose',description='Seconds to hold the current face pose before returning or starting the next cycle; independent of playback speed',default=0,min=0,max=30,subtype='TIME'),'rbx_face_preview_pause':FloatProperty(name='Loop Pause',description='Seconds to hold after each complete loop; bounce holds the neutral pose',default=0,min=0,max=30,subtype='TIME'),'rbx_face_preview_bounce':BoolProperty(default=False),'rbx_face_preview_loop':BoolProperty(default=True),'rbx_face_preview_speed':FloatProperty(default=1,min=.1,max=4),'rbx_face_preview_ease_in':FloatProperty(name='Ease In',description='Slow start strength; zero gives a linear start',default=1,min=0,max=1),'rbx_face_preview_ease_out':FloatProperty(name='Ease Out',description='Slow finish strength; zero gives a linear finish',default=1,min=0,max=1)}
HANDLERS=('save_pre','load_pre','undo_pre','render_pre','frame_change_pre')
CLASSES=(RBXSUITE_PG_face_influence,RBXSUITE_OT_clip_control,RBXSUITE_OT_face_preview,RBXSUITE_OT_camera_page)

def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.app.handlers.depsgraph_update_post.append(_note_action_edits)
    for name,prop in PROPS.items():setattr(bpy.types.Scene,name,prop)
    for name in HANDLERS:getattr(bpy.app.handlers,name).append(restore_before_change)
def unregister():
    global _font
    stop()
    if bpy.app.timers.is_registered(_warm_tick):bpy.app.timers.unregister(_warm_tick)
    if _note_action_edits in bpy.app.handlers.depsgraph_update_post:bpy.app.handlers.depsgraph_update_post.remove(_note_action_edits)
    _mix_cache.update(key=None,prepared=None,sampler=None,timer=False)
    if _font not in (None,0):
        import blf
        blf.unload(_font)
    _font=None
    for name in HANDLERS:
        handlers=getattr(bpy.app.handlers,name)
        if restore_before_change in handlers:handlers.remove(restore_before_change)
    for name in PROPS:
        if hasattr(bpy.types.Scene,name):delattr(bpy.types.Scene,name)
    for cls in reversed(CLASSES):
        if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)

