"""Face mapping, evaluated animation transfer and rest-pose maintenance."""
import bpy
import json
import math
import re
from mathutils import Matrix, Vector
from bpy.props import StringProperty
from bpy.app.handlers import persistent


def side_of(name, bone):
    n=name.lower()
    if 'left' in n or re.search(r'(^|[_. -])l($|[_. -])',n):return 'L'
    if 'right' in n or re.search(r'(^|[_. -])r($|[_. -])',n):return 'R'
    return 'L' if bone.head_local.x>=0 else 'R'


def lip_positions(obj):
    rows=[r for r in obj.rbc_settings.rows if r.role in ('UPPER','LOWER','CORNER')]
    if not rows:return
    xs=[obj.data.bones[r.bone].head_local.x for r in rows]
    center=(min(xs)+max(xs))/2
    extent=max((max(xs)-min(xs))/2,1e-6)
    for role in ('UPPER','LOWER','CORNER'):
        group=sorted((r for r in rows if r.role==role),key=lambda r:obj.data.bones[r.bone].head_local.x,reverse=True)
        near_center=[r for r in group if abs(obj.data.bones[r.bone].head_local.x-center)<extent*.05]
        for i,r in enumerate(group):
            x=obj.data.bones[r.bone].head_local.x-center
            ambiguous=(abs(x)<extent*.05 and len(near_center)>1) or (role=='CORNER' and len(group)>2)
            r.position=(('Center?' if ambiguous else 'Center') if abs(x)<extent*.05 else ('Left' if x>0 else 'Right'))+' · '+str(i+1)
            if ambiguous and r.status=='AUTO':r.status='UNASSIGNED'
            if role=='LOWER':r.follow=max(0.0,1-abs(x)/extent)
            elif role=='CORNER':r.follow=0


def detect_face(obj):
    from . import LIMBS
    # Edit bones must be flushed before reading rest data. Return to the same mode.
    mode=obj.mode
    if mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
    s=obj.rbc_settings
    bones=[b for b in obj.data.bones if not b.get('rbc_generated')]
    names={b.name for b in bones}
    previous={r.bone:(r.role,r.follow,r.status) for r in s.rows}
    for limb,defaults in LIMBS.items():
        for i,n in enumerate(defaults):setattr(s,limb+'_'+str(i),n if n in names else '')
    if s.head not in names:s.head=next((n for n in ('DynamicHead','HeadBase','Head') if n in names),'')
    jaws=[b.name for b in bones if 'jaw' in b.name.lower()]
    exact=[n for n in jaws if re.sub(r'[^a-z]','',n.lower()).replace('def','')=='jaw']
    if s.jaw not in names:s.jaw=exact[0] if len(exact)==1 else jaws[0] if len(jaws)==1 else ''
    s.rows.clear()
    for b in bones:
        r=s.rows.add();r.bone=b.name;r.status='AUTO';r.role='BODY'
        n=b.name.lower();side=side_of(n,b)
        facial=bool(s.head and (b.name==s.head or any(p.name==s.head for p in b.parent_recursive)))
        if 'brow' in n:r.role='BROW_'+side
        elif 'lid' in n or 'lash' in n:r.role='LID_'+side
        elif 'eye' in n:
            clean=re.sub(r'[^a-z]','',n).replace('left','').replace('right','').replace('def','')
            r.role='EYE_'+side if clean in ('eye','eyel','eyer','eyeball','eyeballl','eyeballr') and not re.search(r'\.\d+',n) else 'LID_'+side
        elif 'lip' in n or 'mouth' in n:
            if 'corner' in n:r.role='CORNER'
            elif any(x in n for x in ('lower','bottom','down')):r.role='LOWER'
            elif any(x in n for x in ('upper','top')):r.role='UPPER'
            else:r.role='POINT';r.status='UNASSIGNED'
        elif 'cheek' in n:r.role='CHEEK';r.follow=.2
        elif 'tongue' in n:r.role='TONGUE'
        elif facial and b.name not in (s.head,s.jaw):r.role='POINT';r.status='UNASSIGNED'
        if b.name in (s.head,s.jaw):r.role='BODY'
        manual=b.get('rbc_face_manual')
        if manual:
            role=b.get('rbc_face_role','POINT')
            if role in ('JAW','HEAD_ROOT'):
                if role=='JAW':s.jaw=b.name
                else:s.head=b.name
                r.role='BODY'
            else:r.role='POINT' if role=='CLEAR' else 'CORNER' if role.startswith('CORNER_') else role
            r.status='UNASSIGNED' if role=='CLEAR' else 'CONFIRMED'
        elif b.name in previous and previous[b.name][2]=='CONFIRMED':
            r.role,r.follow,r.status=previous[b.name]
        if b.name==s.jaw:r.position='Jaw'
    lip_positions(obj)
    color_map(obj)
    if mode=='EDIT':bpy.ops.object.mode_set(mode='EDIT')


def color_map(obj):
    for r in obj.rbc_settings.rows:
        b=obj.data.bones.get(r.bone)
        if not b or r.role=='BODY':continue
        if 'rbc_original_color' not in b:
            b['rbc_original_color']=json.dumps([b.color.palette,list(b.color.custom.normal),list(b.color.custom.select),list(b.color.custom.active)])
        b.color.palette='CUSTOM'
        b.color.custom.normal={'AUTO':(.15,.5,.85),'CONFIRMED':(.18,.75,.35),'UNASSIGNED':(.95,.4,.07)}[r.status]
        b.color.custom.select=(1,.65,.1);b.color.custom.active=(1,1,.3)


def restore_colors(obj):
    for b in obj.data.bones:
        if 'rbc_original_color' in b:
            palette,normal,select,active=json.loads(b['rbc_original_color'])
            b.color.palette=palette;b.color.custom.normal=normal;b.color.custom.select=select;b.color.custom.active=active
            del b['rbc_original_color']


def selected_names(obj):
    if obj.mode=='EDIT':return [b.name for b in obj.data.edit_bones if b.select]
    if obj.mode=='POSE':return [p.name for p in obj.pose.bones if getattr(p,'select',getattr(p.bone,'select',False))]
    return []


def draw_panel_v3(layout,context):
    from .v4 import draw_panel
    return draw_panel(layout,context)


def draw_generated(layout,context):
    from . import selected_rig,ctl
    from .v2 import limb_for
    if context.scene.rbc_edit_shape:
        from .. import custom_shapes
        custom_shapes.draw(layout,context);return
    obj=selected_rig(context)
    if not obj:layout.label(text='Choose the character rig in Export Avatar.');return
    s=obj.rbc_settings
    from .maintenance import view_flags
    controllers,reference=view_flags(obj)
    box=layout.box();box.label(text='Bone Visibility')
    col=box.column(align=True)
    col.operator('rbx_suite.rig_view',text='Controller Bones',depress=controllers).original=False
    col.operator('rbx_suite.rig_view',text='Reference Bones',depress=reference).original=True
    layout.separator()
    if obj.get('rbc_editing_original'):
        layout.label(text='Editing Reference Bones',icon='EDITMODE_HLT')
        edits=layout.box().column(align=True)
        edits.operator('rbc.finish_original',icon='CHECKMARK')
        edits.operator('rbc.mapping',text='Map Reference Bones',icon='BONE_DATA');return
    edits=layout.box().column(align=True)
    edits.operator('rbc.edit_original',text='Edit Reference Bones',icon='EDITMODE_HLT')
    edits.operator('rbc.mapping',text='Map Reference Bones',icon='BONE_DATA')
    row=edits.row(align=True)
    row.enabled=bool(context.active_pose_bone and context.active_pose_bone.custom_shape)
    row.operator('rbc.edit_shape',text='Edit Custom Shapes',icon='EDITMODE_HLT')
    row.operator('rbc.mirror_shape',text='',icon='MOD_MIRROR')
    from .. import rigging_tools
    if not rigging_tools.has_existing_settings() and obj.mode=='POSE':
        header,settings=layout.panel('suite_pose_settings',default_closed=False);header.label(text='Pose Settings')
        if settings:rigging_tools.draw_settings(settings,context)
    if obj.get('rbc_sync_error'):layout.label(text=obj['rbc_sync_error'],icon='ERROR')
    layout.separator()
    layout.box().operator('rbc.remove',text='Delete Controls',icon='TRASH')



def finish_v3(obj,context,data,scale):
    from . import ctl,mch
    from .v2 import replace_outline
    # Reuse the pivots as hidden mechanics. One translating roll control drives both.
    for limb,info in data['limbs'].items():
        if not info['pivots']:continue
        heel,tip,ball=info['pivots'];helpers=info['pivot_helpers']
        for n in helpers:obj.pose.bones[n].driver_remove('rotation_euler',0)
        bpy.ops.object.mode_set(mode='EDIT')
        eb=obj.data.edit_bones
        for n in (heel,tip):
            b=eb[n]
            for c in list(b.collections):c.unassign(b)
            obj.data.collections_all['RBC Mechanism'].assign(b)
        eb[tip].parent=eb[heel];eb[ball].parent=eb[tip];eb[heel].parent=eb[info['goal']]
        if len(info['chain'])>3:eb[ctl('Toe.'+limb)].parent=eb[tip]
        for n in helpers:eb.remove(eb[n])
        bpy.ops.object.mode_set(mode='POSE')
        data['generated']=[n for n in data['generated'] if n not in helpers]
        # Names distinguish hidden pivots from animatable controls.
        hidden=[]
        for n in (heel,tip):
            p=obj.pose.bones[n];new=mch(n.removeprefix('RBC_C_'));p.name=new
            data['generated']=[new if x==n else x for x in data['generated']]
            oldshape=p.custom_shape;p.custom_shape=None
            if oldshape:
                mesh=oldshape.data;bpy.data.objects.remove(oldshape,do_unlink=True)
                if mesh.users==0:bpy.data.meshes.remove(mesh)
            p.bone.hide=True;p.bone.hide_select=True;hidden.append(new)
        roll=obj.pose.bones[info['roll_control']]
        roll.lock_location=(True,True,False);roll.lock_rotation=(True,True,True)
        length=max(obj.data.bones[info['chain'][2]].length,scale*.02)
        for n,expr in zip(hidden,('min(v,0)','max(v,0)')):
            fc=obj.pose.bones[n].driver_add('rotation_euler',0);d=fc.driver;d.type='SCRIPTED'
            v=d.variables.new();v.name='v';v.type='SINGLE_PROP';v.targets[0].id=obj
            v.targets[0].data_path='pose.bones['+json.dumps(roll.name)+'].location[2]'
            d.expression=f'{expr}*{math.pi/(2*length):.12g}'
        goal=obj.pose.bones[info['goal']]
        for key in ('foot_roll','heel_lift','toe_lift','ball_lift'):
            if key in goal:del goal[key]
        info['pivots']=[ball];info['pivot_helpers']=hidden
        # Low shoe outline follows the actual ankle-to-tip direction in rest space.
        a=obj.data.bones[info['chain'][2]].head_local.copy()
        end=obj.data.bones[info['chain'][-1]].tail_local.copy()
        forward=end-a;forward.z=0
        if forward.length<1e-6:forward=Vector((0,-length,0))
        unit=forward.normalized();width=Vector((-unit.y,unit.x,0))*scale*.034
        center=(a+end)/2;center.z=min(a.z,end.z)
        coords=[center+unit*math.cos(i*math.tau/48)*(forward.length*.65)+width*math.sin(i*math.tau/48) for i in range(48)]
        replace_outline(obj,goal,coords,True)
        p=obj.pose.bones[ball]
        coords=[(0,math.cos(t)*length*.5,math.sin(t)*length*.5) for t in [i*math.pi/24 for i in range(25)]]
        coords.extend([(0,length*.13,length*.08),(0,length*.5,0)])
        replace_outline(obj,p,coords)
        if len(info['chain'])>3:
            p=obj.pose.bones[ctl('Toe.'+limb)]
            for vertex in p.custom_shape.data.vertices:vertex.co.y+=p.bone.length
    data['shape_objects']=[p.custom_shape.name for p in obj.pose.bones if p.name in data['generated'] and p.custom_shape]
    for limb in data['limbs']:obj.pose.bones[ctl('Master')][limb]=1.0
    data['control_collections']=[n for n in data['collections'] if n!='RBC Mechanism']
    obj['rbc_solo_restore']=json.dumps({c.name:c.is_solo for c in obj.data.collections_all})
    # Soloing a parent does not bypass the IK/FK visibility drivers on its children.
    from .v4 import isolate_controls,finish_shapes
    isolate_controls(obj)
    finish_shapes(obj,data,scale)
    obj['rbc_controls_isolated']=True
    restore_colors(obj)
    obj.update_tag();context.view_layer.update()


def action_curves(action):
    if not action:return []
    if hasattr(action,'fcurves'):return list(action.fcurves)
    curves=[]
    for layer in action.layers:
        for strip in layer.strips:
            for bag in getattr(strip,'channelbags',[]):curves.extend(bag.fcurves)
    return curves


def source_state(obj,context):
    ad=obj.animation_data
    return {'action':ad.action.name if ad and ad.action else None,
            'slot':ad.action_slot.identifier if ad and ad.action_slot else None,
            'animation_settings':{k:getattr(ad,k) for k in ('action_blend_type','action_extrapolation','action_influence','use_nla')} if ad else {},
            'tracks':{t.name:t.mute for t in ad.nla_tracks} if ad else {},
            'drivers':[[f.data_path,f.array_index,f.mute] for f in ad.drivers] if ad else [],
            'constraints':{p.name:{c.name:c.mute for c in p.constraints} for p in obj.pose.bones},
            'pose':{p.name:[list(r) for r in p.matrix_basis] for p in obj.pose.bones},
            'object_basis':[list(r) for r in obj.matrix_basis],
            'frame':context.scene.frame_current,'subframe':context.scene.frame_subframe}


def mute_source(obj):
    ad=obj.animation_data
    if ad:
        if ad.action:ad.action.use_fake_user=True
        ad.action=None
        ad.use_nla=False;ad.action_blend_type='REPLACE';ad.action_influence=1.0
        for t in ad.nla_tracks:t.mute=True
        for f in ad.drivers:
            if f.data_path.startswith('pose.bones['):f.mute=True
    for p in obj.pose.bones:
        for c in p.constraints:c.mute=True


def restore_source(obj,state):
    ad=obj.animation_data_create();ad.action=bpy.data.actions.get(state.get('action') or '')
    if ad.action and hasattr(ad.action,'slots'):
        slot=next((s for s in ad.action.slots if s.identifier==state.get('slot')),None)
        if slot:ad.action_slot=slot
    for k,v in state.get('animation_settings',{}).items():setattr(ad,k,v)
    for t in ad.nla_tracks:t.mute=state['tracks'].get(t.name,t.mute)
    for path,index,mute in state['drivers']:
        for f in ad.drivers:
            if f.data_path==path and f.array_index==index:f.mute=mute
    for name,states in state['constraints'].items():
        p=obj.pose.bones.get(name)
        if p:
            for c in p.constraints:
                if c.name in states:c.mute=states[c.name]
    for name,mat in state['pose'].items():
        if name in obj.pose.bones:obj.pose.bones[name].matrix_basis=Matrix(mat)
    obj.matrix_basis=Matrix(state['object_basis'])
    bpy.context.scene.frame_set(state['frame'],subframe=state.get('subframe',0))
    bpy.context.view_layer.update()


def sample_frames(obj,context):
    ad=obj.animation_data;frames=set()
    if ad:
        for f in action_curves(ad.action):frames.update(float(k.co.x) for k in f.keyframe_points)
        for t in ad.nla_tracks:
            if not t.mute:
                for strip in t.strips:
                    if strip.mute or not strip.action:continue
                    span=strip.action_frame_end-strip.action_frame_start
                    for repeat in range(math.ceil(strip.repeat)):
                        for curve in action_curves(strip.action):
                            for key in curve.keyframe_points:
                                offset=float(key.co.x)-strip.action_frame_start
                                if getattr(strip,'use_reverse',False):offset=span-offset
                                time=strip.frame_start+(repeat*span+offset)*strip.scale
                                if strip.frame_start<=time<=strip.frame_end:frames.add(float(time))
    return sorted(frames)


def set_frame(scene,frame):scene.frame_set(math.floor(frame),subframe=frame-math.floor(frame))


def key_transform(pb,frame):
    for path in ('location','rotation_euler' if pb.rotation_mode=='XYZ' else 'rotation_quaternion' if pb.rotation_mode=='QUATERNION' else 'rotation_axis_angle','scale'):
        pb.keyframe_insert(path,frame=frame,group=pb.name)


def generate_with_animation(obj,context):
    from . import _generate_core,auto_map,validate,ctl,mch,snapshot
    from .v2 import remove_rig,key_limb
    if obj.mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
    auto_map(obj);validate(obj)
    settings=obj.rbc_settings
    mode='BOTH' if settings.transfer_body and settings.transfer_face else 'BODY' if settings.transfer_body else 'FACE' if settings.transfer_face else 'NONE'
    state=source_state(obj,context)
    rotation_modes={p.name:p.rotation_mode for p in obj.pose.bones}
    recovery={'original':snapshot(obj),'generated':[],'source_state':state,
              'visibility':{c.name:c.is_visible for c in obj.data.collections_all},
              'solo':{c.name:c.is_solo for c in obj.data.collections_all},
              'hidden':{b.name:b.hide for b in obj.data.bones},
              'display_type':obj.data.display_type,'in_front':obj.show_in_front}
    names=list(obj.data.bones.keys());frames=sample_frames(obj,context) if mode!='NONE' else []
    samples=[];obj['rbc_busy']=True
    wm=context.window_manager;wm.progress_begin(0,max(len(frames)*2,1))
    auto_key=context.scene.tool_settings.use_keyframe_insert_auto
    context.scene.tool_settings.use_keyframe_insert_auto=False
    try:
        for i,frame in enumerate(frames):
            set_frame(context.scene,frame);context.view_layer.update()
            evaluated=obj.evaluated_get(context.evaluated_depsgraph_get())
            samples.append((frame,{n:evaluated.pose.bones[n].matrix.copy() for n in names},evaluated.matrix_basis.copy()))
            wm.progress_update(i)
        mute_source(obj)
        data=_generate_core(obj,context);data['source_state']=state
        data['transfer_mode']=mode
        obj['rbc_manifest']=json.dumps(data)
        if samples:
            face={r.bone for r in obj.rbc_settings.rows if r.role!='BODY'}|{obj.rbc_settings.jaw}
            selected=set(names) if mode=='BOTH' else set(names)-face if mode=='BODY' else face
            selected.discard('')
            selected={n for n in selected if ctl(n) in obj.pose.bones}
            for n in selected:
                if n not in face:obj.pose.bones[ctl(n)].rotation_mode=rotation_modes[n]
            # Untransferred regions retain evaluated motion on the original bones.
            for n in set(names)-selected:
                for c in obj.pose.bones[n].constraints:
                    if c.name.startswith('RBC_'):c.mute=True
            roles={r.bone:r.role for r in obj.rbc_settings.rows}
            order=sorted(names,key=lambda n:(len(obj.data.bones[n].parent_recursive),0 if n==obj.rbc_settings.jaw else 1 if roles.get(n) in ('EYE_L','EYE_R') else 2 if roles.get(n)=='BODY' else 3))
            worst=0.0
            baked=[]
            for index,(frame,matrices,basis) in enumerate(samples):
                set_frame(context.scene,frame);obj.matrix_basis=basis
                for limb in data['limbs']:obj.pose.bones[ctl('Master')][limb]=0.0
                obj.update_tag();context.view_layer.update()
                for n in order:
                    p=obj.pose.bones[ctl(n)] if n in selected else obj.pose.bones[n]
                    desired=matrices[n]
                    out=obj.data.bones.get(mch('LipOutput.'+n))
                    if out and n in selected:desired=desired@(p.bone.matrix_local.inverted()@out.matrix_local).inverted()
                    previous=p.rotation_euler.copy();p.matrix=desired
                    if p.rotation_mode=='XYZ':p.rotation_euler.make_compatible(previous)
                    context.view_layer.update()
                for limb,info in data['limbs'].items():
                    if info['chain'][0] not in selected:obj.pose.bones[ctl('Master')][limb]=1.0
                obj.update_tag();context.view_layer.update()
                errors={n:max(abs(obj.pose.bones[n].matrix[i][j]-matrices[n][i][j]) for i in range(4) for j in range(4)) for n in names}
                error=max(errors.values())
                if error>.002:print('RBC transfer mismatch',frame,sorted(errors.items(),key=lambda x:x[1],reverse=True)[:8],flush=True)
                worst=max(worst,error)
                if error>0.002:raise ValueError(f'Animation transfer could not match frame {frame:g} (error {error:.4g}). Original rig restored. Choose No transfer to generate without baking.')
                key_names={ctl(n) if n in selected else n for n in order}
                poses={}
                for n in key_names:
                    p=obj.pose.bones[n]
                    rotation='rotation_euler' if p.rotation_mode=='XYZ' else 'rotation_quaternion' if p.rotation_mode=='QUATERNION' else 'rotation_axis_angle'
                    poses[n]=({'location':list(p.location),rotation:list(getattr(p,rotation)),'scale':list(p.scale)},
                              {k:p[k] for k in p.keys() if isinstance(p[k],(int,float)) and k!='shape_size'})
                baked.append((frame,poses,basis))
                wm.progress_update(len(frames)+index)
            action=bpy.data.actions.new((state['action'] or obj.name)+' · Controls')
            obj.animation_data_create().action=action
            for frame,poses,basis in baked:
                for n,(transforms,props) in poses.items():
                    p=obj.pose.bones[n]
                    for path,value in transforms.items():setattr(p,path,value);p.keyframe_insert(path,frame=frame,group=n)
                    for key,value in props.items():p[key]=value;p.keyframe_insert('['+json.dumps(key)+']',frame=frame,group=n)
                obj.matrix_basis=basis
                for path in ('location','rotation_euler' if obj.rotation_mode=='XYZ' else 'rotation_quaternion','scale'):obj.keyframe_insert(path,frame=frame)
            # Use original FK transform curves when no source constraint/driver modifies
            # them. This retains their exact key spacing, Bezier handles and easing.
            from .animation_sparse import preserve_fk_curves
            preserve_fk_curves(obj,action,state,selected-face)
            for frame,matrices,basis in samples:
                set_frame(context.scene,frame);context.view_layer.update()
                error=max(abs(obj.pose.bones[n].matrix[i][j]-matrices[n][i][j]) for n in names for i in range(4) for j in range(4))
                worst=max(worst,error)
                if error>.002:raise ValueError(f'Baked playback could not match frame {frame:g}. Original rig restored; use No transfer to generate without baking.')
            data['animation_transfer']={'frames':len(frames),'key_times':frames,'max_error':worst,'action':action.name,'body_mode':'FK'}
            obj['rbc_manifest']=json.dumps(data)
        set_frame(context.scene,state['frame']+state.get('subframe',0));context.view_layer.update()
        return data
    except Exception:
        if obj.mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
        if not obj.get('rbc_manifest') and any(b.name.startswith('RBC_') for b in obj.data.bones):
            recovery['generated']=[b.name for b in obj.data.bones if b.name.startswith('RBC_')]
            recovery['collections']=[c.name for c in obj.data.collections_all if c.name not in recovery['visibility']]
            obj['rbc_manifest']=json.dumps(recovery)
        if obj.get('rbc_manifest'):remove_rig(obj,context)
        restore_source(obj,state)
        raise
    finally:
        obj['rbc_busy']=False;context.scene.tool_settings.use_keyframe_insert_auto=auto_key;wm.progress_end()


def rest_changed(obj):
    from . import snapshot
    old=json.loads(obj['rbc_manifest'])['original'];now=snapshot(obj)
    return old!=now


def sync_rest(obj,context,force=False):
    from . import _generate_core,auto_map,validate
    from .v2 import remove_rig,mesh_shape
    if not obj.get('rbc_manifest'):return
    if context.object and context.object!=obj and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    context.view_layer.objects.active=obj;obj.select_set(True)
    if obj.mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
    old=json.loads(obj['rbc_manifest'])
    old['display_type']=obj.data.display_type
    obj['rbc_manifest']=json.dumps(old)
    if not force and not obj.get('rbc_mapping_dirty') and not rest_changed(obj):
        obj['rbc_editing_original']=False
        from .maintenance import restore_visibility
        restore_visibility(obj)
        bpy.ops.object.mode_set(mode='POSE');return
    from .v4 import sync_rows
    obj.rbc_settings.map_initialized=True
    sync_rows(obj)
    validate(obj,allow_generated=True)
    action=obj.animation_data.action if obj.animation_data else None
    frame=context.scene.frame_current+context.scene.frame_subframe
    poses={p.name:p.matrix_basis.copy() for p in obj.pose.bones if p.name.startswith('RBC_C_')}
    properties={p.name:{k:p[k] for k in p.keys() if isinstance(p[k],(int,float))} for p in obj.pose.bones if p.bone.get('rbc_generated')}
    shapes={p.name:([list(v.co) for v in p.custom_shape.data.vertices],[list(e.vertices) for e in p.custom_shape.data.edges]) for p in obj.pose.bones if p.custom_shape and p.custom_shape.get('rbc_customized')}
    obj['rbc_busy']=True
    try:
        remove_rig(obj,context);mute_source(obj)
        data=_generate_core(obj,context)
        for key in ('source_state','transfer_mode','animation_transfer'):
            if key in old:data[key]=old[key]
        for n,props in properties.items():
            if n in obj.pose.bones:
                for k,v in props.items():obj.pose.bones[n][k]=v
        for n,mat in poses.items():
            if n in obj.pose.bones:obj.pose.bones[n].matrix_basis=mat
        for n,(verts,edges) in shapes.items():
            if n in obj.pose.bones:
                previous=obj.pose.bones[n].custom_shape
                mesh_shape(obj,obj.pose.bones[n],verts,edges)['rbc_customized']=True
                if previous:
                    mesh=previous.data;bpy.data.objects.remove(previous,do_unlink=True)
                    if mesh.users==0:bpy.data.meshes.remove(mesh)
        if action:obj.animation_data_create().action=action
        mode=old.get('transfer_mode','BOTH')
        if mode in ('BODY','FACE'):
            face={r.bone for r in obj.rbc_settings.rows if r.role!='BODY'}|{obj.rbc_settings.jaw}
            untouched=face if mode=='BODY' else set(data['original'])-face
            for n in untouched:
                if n in obj.pose.bones:
                    for c in obj.pose.bones[n].constraints:
                        if c.name.startswith('RBC_'):c.mute=True
        data['shape_objects']=[p.custom_shape.name for p in obj.pose.bones if p.bone.get('rbc_generated') and p.custom_shape]
        obj['rbc_manifest']=json.dumps(data);obj['rbc_editing_original']=False;obj['rbc_mapping_dirty']=False;obj['rbc_mapping_open']=False
        if 'rbc_sync_error' in obj:del obj['rbc_sync_error']
        if 'rbc_failed_rest' in obj:del obj['rbc_failed_rest']
        from .maintenance import restore_visibility
        restore_visibility(obj)
        set_frame(context.scene,frame);context.view_layer.update()
    finally:obj['rbc_busy']=False


class RBC_OT_edit_original(bpy.types.Operator):
    bl_idname='rbc.edit_original';bl_label='Edit Reference Bones';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        obj=selected_rig(context)
        if not obj or not obj.get('rbc_manifest'):return {'CANCELLED'}
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        context.view_layer.objects.active=obj;obj.select_set(True)
        from .maintenance import capture_visibility, is_generated
        capture_visibility(obj)
        from .maintenance import visibility_drivers
        visibility_drivers(obj,True)
        obj['rbc_editing_original']=True
        for c in obj.data.collections_all:c.is_solo=False;c.is_visible=True
        for b in obj.data.bones:
            b.hide=is_generated(obj,b)
            obj.pose.bones[b.name].hide=is_generated(obj,b)
        bpy.ops.object.mode_set(mode='EDIT')
        for b in obj.data.edit_bones:
            b.hide=is_generated(obj,b)
            if b.hide:b.select=b.select_head=b.select_tail=False
        return {'FINISHED'}


class RBC_OT_finish_original(bpy.types.Operator):
    bl_idname='rbc.finish_original';bl_label='Finish Rig Editing';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        obj=selected_rig(context)
        if not obj:return {'CANCELLED'}
        try:sync_rest(obj,context)
        except Exception as e:obj['rbc_sync_error']=str(e);self.report({'ERROR'},str(e));return {'CANCELLED'}
        return {'FINISHED'}


_pending=set()


@persistent
def watch_rest(scene,depsgraph):
    if bpy.app.background:return
    obj=bpy.context.view_layer.objects.active
    if not obj or obj.type!='ARMATURE' or obj.mode=='EDIT' or not obj.get('rbc_manifest') or obj.get('rbc_busy') or obj.name in _pending:return
    from . import snapshot
    if obj.get('rbc_failed_rest')==json.dumps(snapshot(obj),sort_keys=True):return
    if not obj.get('rbc_editing_original') and not rest_changed(obj):return
    name=obj.name;_pending.add(name)
    def update():
        try:
            o=bpy.data.objects.get(name)
            if o and o.mode!='EDIT' and bpy.context.view_layer.objects.active==o:sync_rest(o,bpy.context)
        except Exception as e:
            if o:o['rbc_sync_error']=str(e);o['rbc_failed_rest']=json.dumps(snapshot(o),sort_keys=True)
        finally:_pending.discard(name)
    bpy.app.timers.register(update,first_interval=.1)


CLASSES=(RBC_OT_edit_original,RBC_OT_finish_original)


def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    # Rebuilds are explicit. Imported FBX metadata must never trigger generation.


def unregister():
    if watch_rest in bpy.app.handlers.depsgraph_update_post:bpy.app.handlers.depsgraph_update_post.remove(watch_rest)
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)

