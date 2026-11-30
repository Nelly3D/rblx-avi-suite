"""Guided attachment placement with reversible sessions and point-scoped previews."""
import bpy,json,math
from pathlib import Path
from mathutils import Matrix,Vector
from bpy.props import BoolProperty,StringProperty,PointerProperty,IntProperty,EnumProperty
from . import attachments as a

ORDER=[
    'Hair_Att','Hat_Att','FaceCenter_Att','FaceFront_Att','Neck_Att',
    'BodyFront_Att','BodyBack_Att','WaistFront_Att','WaistBack_Att','WaistCenter_Att','Root_Att',
    'LeftCollar_Att','RightCollar_Att','LeftShoulder_Att','RightShoulder_Att',
    'LeftGrip_Att','RightGrip_Att','LeftFoot_Att','RightFoot_Att',
]
LABELS={'Root_Att':'Root','Neck_Att':'Neck','Hat_Att':'Hat','Hair_Att':'Hair','FaceFront_Att':'Face Front','FaceCenter_Att':'Face Centre','LeftCollar_Att':'Left Collar','RightCollar_Att':'Right Collar','LeftShoulder_Att':'Left Shoulder','RightShoulder_Att':'Right Shoulder','BodyFront_Att':'Chest / Front','BodyBack_Att':'Back','WaistCenter_Att':'Waist Centre','WaistFront_Att':'Waist Front','WaistBack_Att':'Waist Back','LeftGrip_Att':'Left Hand / Grip','RightGrip_Att':'Right Hand / Grip','LeftFoot_Att':'Left Foot','RightFoot_Att':'Right Foot'}
HINTS={'Root_Att':'At the lower torso origin.','Neck_Att':'At the base of the neck for necklaces and scarves.','Hat_Att':'At the upper head surface where hats and hair should sit.','Hair_Att':'At the upper head surface for hair.','FaceFront_Att':'On the front half of the face, near the bridge of the nose.','FaceCenter_Att':'Inside the head bounds for face-centred accessories.','Collar_Att':'Near the upper chest and collarbone; halfway into the body.','Shoulder_Att':'In the top half of the upper arm.','BodyFront_Att':'In the front half of the upper torso.','BodyBack_Att':'In the back half of the upper torso.','WaistCenter_Att':'Inside the lower torso.','WaistFront_Att':'In the front half of the lower torso.','WaistBack_Att':'In the back half of the lower torso.','Grip_Att':'Inside the hand; rotate the grip across the lower-arm direction.','Foot_Att':'Inside the foot for foot attachment references.'}
PROGRESS_KEY='rbx_attachment_setup_progress'
CENTRAL=set(ORDER)-{n for n in ORDER if n.startswith(("Left","Right"))}
DEFAULT_CENTRES=sorted(CENTRAL)
_pickers=set()
_sessions={};_guides=None;_hover=None;_pending_cleanup=[]


def steps(scene):
    return [name for name in ORDER if scene.rbx_attachment_single or not(scene.rbx_attachment_mirror and name.startswith('Right'))]


def guided_step(scene):
    point = scene.rbx_attachment_step
    if not scene.rbx_attachment_single and scene.rbx_attachment_mirror and point.startswith('Right'):
        return 'Left' + point[5:]
    return point

def label(scene,name):
    if not scene.rbx_attachment_single and scene.rbx_attachment_mirror and name.startswith(('Left','Right')):
        base=name.removeprefix('Left').removeprefix('Right')
        return {'Collar_Att':'Collars','Shoulder_Att':'Shoulders','Grip_Att':'Hands / Grips','Foot_Att':'Feet'}[base]
    return LABELS.get(name,name.removesuffix('_Att'))

def focused_names(scene,name=None):
    name=name or scene.rbx_attachment_step;result=[name]
    if scene.rbx_attachment_mirror and name.startswith(('Left','Right')):result.append(('Right'+name[4:]) if name.startswith('Left') else ('Left'+name[5:]))
    return result

def allowed_names(scene):
    return {scene.rbx_attachment_step} if getattr(scene,'rbx_attachment_setup_active',False) else set()

def progress(rig):
    try:return json.loads(rig.get(PROGRESS_KEY,'{}'))
    except (ValueError,TypeError):return {}

def completed_points(scene,rig):
    target=scene.rbx_attachment_set or rig
    if not target:return set()
    present={a.canonical(obj) for obj in a.owned(scene,rig) if obj.type=='MESH'}
    return set(progress(target).get('done',[])) & present


def save_progress(scene,done=None):
    rig=scene.rbx_attachment_set or a.target_rig(scene)
    if not rig:return
    values=progress(rig)
    if done is not None:values['done']=sorted(done)
    values['centre']=json.loads(scene.rbx_attachment_centres)
    values.update(last=scene.rbx_attachment_step,mirror=scene.rbx_attachment_mirror,link_head=scene.rbx_attachment_link_head)
    rig[PROGRESS_KEY]=json.dumps(values)

def remember_session(scene):
    if getattr(scene,'rbx_attachment_setup_active',False):_sessions[scene.as_pointer()]=scene


def infer_rig(context):
    obj=context.active_object
    if obj:
        if obj.type=='ARMATURE':return obj
        if obj.type=='MESH':
            rig=obj.find_armature()
            if rig:return rig
            if obj.parent and obj.parent.type=='ARMATURE':return obj.parent
    return getattr(context.scene,'rbx_attachment_rig',None) or getattr(context.scene,'rbc_armature',None)


def body_objects(scene,rig):
    from .avatar_parts import _related_rigs
    return [o for o in scene.objects if o.type=='MESH' and not a.canonical(o) and not o.name.endswith(('_OuterCage','_InnerCage')) and not o.get('_rbx_accessory_preview') and not o.get('_rbx_cage_preview') and rig in _related_rigs(o)]


def _snapshot_object(obj):
    return {'name':obj.name,'created':False,'mesh':obj.data.name if obj.data else '', 'mesh_fake':obj.data.use_fake_user if obj.data else False, 'parent':obj.parent.name if obj.parent else '', 'parent_type':obj.parent_type,'parent_bone':obj.parent_bone,'inverse':[list(row) for row in obj.matrix_parent_inverse],'basis':[list(row) for row in obj.matrix_basis],'world':[list(row) for row in obj.matrix_world],'hidden':obj.hide_get(),'disabled':obj.hide_viewport,'render':obj.hide_render,'front':obj.show_in_front,'display':obj.display_type,'toolprops':{key:obj[key] for key in ('rbx_attachment_name','_rbx_suite_attachment',a.GRIP_PITCH) if key in obj}}


def clear_previews(scene):
    for entry in getattr(scene,'rbx_catalog_items',[]):
        if entry.root:a.remove_preview(entry.root);entry.root=None


def _restore_view(scene,state):
    for name,locked in state.get('selection_locks',{}).items():
        obj=bpy.data.objects.get(name)
        if obj:obj.hide_select=locked
    scene.frame_set(state['frame'],subframe=state['subframe'])
    scene.tool_settings.use_keyframe_insert_auto=state['auto_key']
    for record in state.get('body_visibility',[]):
        obj=bpy.data.objects.get(record['name'])
        if obj:obj.hide_viewport=record['disabled'];obj.hide_set(record['hidden'])
    for obj in scene.objects:
        if obj.select_get():obj.select_set(False)
    for name in state['selected']:
        obj=bpy.data.objects.get(name)
        if obj and obj.name in scene.objects and not obj.hide_get():obj.select_set(True)
    active=bpy.data.objects.get(state['active'])
    if active and active.name in scene.objects:
        scene.view_layers[0].objects.active=active
        if state['mode']!='OBJECT' and active.select_get():
            try:
                with bpy.context.temp_override(scene=scene,view_layer=scene.view_layers[0],active_object=active,object=active):bpy.ops.object.mode_set(mode=state['mode'])
            except RuntimeError:pass


def restore(scene,state):
    if bpy.context.object and bpy.context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    clear_previews(scene);a._busy=True
    try:
        for record in reversed(state['points']):
            obj=bpy.data.objects.get(record['name'])
            if not obj:continue
            if record['created']:
                mesh=obj.data;bpy.data.objects.remove(obj,do_unlink=True)
                if mesh and not mesh.users:bpy.data.meshes.remove(mesh)
                continue
            if record['mesh'] in bpy.data.meshes:
                obj.data=bpy.data.meshes[record['mesh']];obj.data.use_fake_user=record.get('mesh_fake',False)
            obj.parent=bpy.data.objects.get(record['parent']);obj.parent_type=record['parent_type'];obj.parent_bone=record['parent_bone'];obj.matrix_parent_inverse=Matrix(record['inverse']);obj.matrix_basis=Matrix(record['basis'])
            obj.hide_viewport=record['disabled'];obj.hide_set(record['hidden']);obj.hide_render=record['render'];obj.show_in_front=record['front'];obj.display_type=record['display']
            for key in ('rbx_attachment_name','_rbx_suite_attachment',a.GRIP_PITCH):
                if key in record['toolprops']:obj[key]=record['toolprops'][key]
                elif key in obj:del obj[key]
        collection=bpy.data.collections.get(state.get('attachment_set',''))
        rig=collection or bpy.data.objects.get(state['rig'])
        if rig:
            if state['old_progress'] is None:
                if PROGRESS_KEY in rig:del rig[PROGRESS_KEY]
            else:rig[PROGRESS_KEY]=state['old_progress']
        if hasattr(scene,'rbx_attachment_setup_active'):scene.rbx_attachment_setup_active=False
        scene.rbx_attachment_centres=state.get('centres','[]')
        if hasattr(scene,'rbx_attachment_markers'):scene.rbx_attachment_markers=state['markers']
        if hasattr(scene,'rbx_attachment_mirror'):scene.rbx_attachment_mirror=state.get('mirror',True)
        if hasattr(scene,'rbx_attachment_link_head'):scene.rbx_attachment_link_head=state.get('link_head',True)
        if hasattr(scene,'rbx_attachment_rig'):scene.rbx_attachment_rig=bpy.data.objects.get(state.get('old_att_rig',''))
        if hasattr(scene,'rbc_armature'):scene.rbc_armature=bpy.data.objects.get(state.get('old_suite_rig',''))
        if 'attachment_set' in state:
            if state.get('set_created') and collection:
                bpy.data.collections.remove(collection)
            elif collection:
                collection['rbx_front_axis']=state.get('previous_axis','NEG_Y')
                if 'previous_fit' in state:
                    for key in ('rbx_marker_spacing','rbx_ground_z','rbx_placement_origin'):
                        if key in state['previous_fit']:
                            collection[key]=state['previous_fit'][key]
                        elif key in collection:
                            del collection[key]
            scene.rbx_attachment_set=bpy.data.collections.get(state.get('previous_set',''))
            show_attachment_collection(scene, False)
        _restore_view(scene,state)
    finally:a._busy=False;a._matrices.clear()


def start(context,point=None):
    scene=context.scene
    if scene.rbx_attachment_setup_active:
        rig=a.target_rig(scene)
        if rig:
            missing=set(a.marker_names())-{a.canonical(o) for o in a.owned(scene,rig)}
            if missing:
                state=json.loads(scene.rbx_attachment_snapshot)
                objects=a.setup(scene)
                replaced={o.name for o in objects if a.canonical(o) in missing}
                state['points']=[r for r in state['points'] if r['name'] not in replaced]
                state['points'].extend({'name':name,'created':True} for name in replaced)
                scene.rbx_attachment_snapshot=json.dumps(state)
                save_progress(scene,completed_points(scene,rig)-missing)
            if point:scene.rbx_attachment_step=point
            elif missing:scene.rbx_attachment_step=next((name for name in steps(scene) if name in missing),steps(scene)[0])
            show_focus(context)
            return
        scene.rbx_attachment_setup_active=False

    rig=infer_rig(context)
    if not rig:raise ValueError('Select your character mesh or rig first')
    from . import pose_preview
    pose_preview.stop()
    obj=context.object
    state={'rig':rig.name,'old_progress':rig.get(PROGRESS_KEY),'frame':scene.frame_current,'subframe':scene.frame_subframe,'auto_key':scene.tool_settings.use_keyframe_insert_auto,'active':obj.name if obj else '', 'mode':obj.mode if obj else 'OBJECT','selected':[o.name for o in context.selected_objects],'markers':scene.rbx_attachment_markers,'mirror':scene.rbx_attachment_mirror,'link_head':scene.rbx_attachment_link_head,'old_att_rig':scene.rbx_attachment_rig.name if scene.rbx_attachment_rig else '', 'old_suite_rig':scene.rbc_armature.name if scene.rbc_armature else '', 'points':[_snapshot_object(o) for o in a.owned(scene,rig)],'body_visibility':[{'name':o.name,'disabled':o.hide_viewport,'hidden':o.hide_get()} for o in body_objects(scene,rig)]}
    if obj and obj.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    scene.rbx_attachment_rig=rig;scene.rbc_armature=rig;scene.frame_set(0);scene.tool_settings.use_keyframe_insert_auto=False
    state['selection_locks']={o.name:o.hide_select for o in scene.objects}
    state['centres']=scene.rbx_attachment_centres
    old={record['name'] for record in state['points']}
    try:
        objects=a.setup(scene)
        for o in objects:
            if o.name not in old:state['points'].append({'name':o.name,'created':True})
        for record in state['points']:
            if not record['created'] and record['mesh'] in bpy.data.meshes:
                original=bpy.data.meshes[record['mesh']]
                if bpy.data.objects[record['name']].data!=original:original.use_fake_user=True
        scene.rbx_attachment_snapshot=json.dumps(state)
        prefs=progress(rig)
        present_before={a.canonical(o) for o in objects if o.name in old}
        prefs['done']=sorted(set(prefs.get('done',[])) & present_before)
        if not present_before:prefs['last']=ORDER[0]
        rig[PROGRESS_KEY]=json.dumps(prefs)
        scene.rbx_attachment_mirror=prefs.get('mirror',True)
        hat=a.find(scene,rig,'Hat_Att');hair=a.find(scene,rig,'Hair_Att')
        coincident=(hat.matrix_world.translation-hair.matrix_world.translation).length<1e-5
        scene.rbx_attachment_link_head=prefs.get('link_head',coincident)
        inverse=rig.matrix_world.inverted_safe()
        scene.rbx_attachment_centres=json.dumps(prefs.get('centre',[a.canonical(o) for o in objects if a.canonical(o) in CENTRAL and abs((inverse@o.matrix_world.translation).x)<1e-5]))
        scene.rbx_attachment_setup_active=True;scene.rbx_attachment_single=bool(point);_sessions[scene.as_pointer()]=scene
        scene.rbx_attachment_step=point or prefs.get('last',ORDER[0])
        if scene.rbx_attachment_step not in steps(scene):scene.rbx_attachment_step=steps(scene)[0]
        clear_previews(scene);show_focus(context)
    except Exception:
        restore(scene,state);raise


def selected_markers(context):
    names = set(a.marker_names())
    return [obj for obj in context.selected_objects
            if obj.type == 'MESH' and a.canonical(obj) in names]


def selected_body_meshes(context):
    return [obj for obj in context.selected_objects
            if obj.type=='MESH' and not a.canonical(obj)
            and not obj.name.lower().endswith(('_outercage','_innercage'))
            and not obj.get('_rbx_accessory_preview') and not obj.get('_rbx_cage_preview')]


def begin_front_step(context):
    meshes = selected_body_meshes(context)
    if not meshes:
        raise ValueError('Select the body mesh or its separate body parts first')
    depsgraph = context.evaluated_depsgraph_get()
    points = []
    for obj in meshes:
        evaluated = obj.evaluated_get(depsgraph)
        if evaluated.type=='MESH' and evaluated.data.vertices:
            points.extend(evaluated.matrix_world @ Vector(corner) for corner in evaluated.bound_box)
    if not points or not all(math.isfinite(value) for point in points for value in point):
        raise ValueError('The selected meshes have no usable bounds')
    lower = [min(point[i] for point in points) for i in range(3)]
    upper = [max(point[i] for point in points) for i in range(3)]
    if upper[2]-lower[2]<1e-5:
        raise ValueError('The selected body needs a measurable height')
    scene = context.scene
    scene.rbx_attachment_body_bounds = json.dumps((lower,upper))
    scene.rbx_attachment_choose_front = True


def fit_marker_layout(collection, bounds, frames):
    lower, upper = bounds
    height = upper[2] - lower[2]
    foot = min(frames[name][2][3] for name in ('LeftFoot_Att','RightFoot_Att'))
    head = max(frames[name][2][3] for name in ('Hat_Att','Hair_Att'))
    # Place the ankle/foot and hat markers slightly inside the body bounds.
    spacing = height*.94/(head-foot)
    collection['rbx_marker_spacing'] = spacing
    collection['rbx_ground_z'] = lower[2]
    collection['rbx_placement_origin'] = [
        (lower[0]+upper[0])/2, (lower[1]+upper[1])/2,
        lower[2]+height*.03-foot*spacing,
    ]


AXIS_ANGLES = {'NEG_Y': 0, 'POS_X': math.pi/2, 'POS_Y': math.pi, 'NEG_X': -math.pi/2}


def starter_marker_frame(frame, template, marker):
    # The template's local +Z points toward the body front, but a Roblox
    # attachment's LookVector is local -Z. Correct the orientation in place.
    if a.grip_uses_spike(marker):
        return a.level_marker_roll(frame @ template)
    world = a.rotate_in_place(frame @ template, Matrix.Diagonal((-1, -1, 1, 1)))
    if a.canonical(marker) in ('LeftShoulder_Att', 'RightShoulder_Att'):
        return a.level_marker_roll(world)
    return world


def front_arrow_geometry(scene):
    if not scene.rbx_attachment_choose_front:
        return None
    axis = scene.rbx_attachment_axis
    bounds=json.loads(scene.rbx_attachment_body_bounds)
    if not bounds:
        return None
    lower,upper=bounds
    origin=Vector(((lower[0]+upper[0])/2,(lower[1]+upper[1])/2,lower[2]))
    arrow_scale=(upper[2]-lower[2])/5.6
    rotation = Matrix.Rotation(AXIS_ANGLES[axis], 3, 'Z')
    outline = ((-.12,0,0),(.12,0,0),(.12,-1.65,0),(-.12,-1.65,0),
               (-.36,-1.65,0),(.36,-1.65,0),(0,-2.35,0))
    points = tuple(origin + rotation @ (Vector(point)*arrow_scale) for point in outline)
    return points, {'NEG_Y':'-Y','POS_Y':'+Y','POS_X':'+X','NEG_X':'-X'}[axis]


def draw_front_arrow():
    scene = bpy.context.scene
    if not scene or not getattr(scene,'rbx_attachment_choose_front',False):
        return
    arrow = front_arrow_geometry(scene)
    if arrow is None:
        return
    import gpu
    from gpu_extras.batch import batch_for_shader
    points, _ = arrow
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    shader.bind()
    shader.uniform_float('color',(.05,.8,1.,.85))
    batch = batch_for_shader(shader,'TRIS',{'pos':points},indices=((0,1,2),(0,2,3),(4,5,6)))
    previous = gpu.state.blend_get()
    try:
        gpu.state.blend_set('ALPHA')
        batch.draw(shader)
    finally:
        gpu.state.blend_set(previous)


def placement_frame(scene):
    collection = scene.rbx_attachment_set
    if collection is None:
        rig = a.target_rig(scene)
        return rig.matrix_world if rig else Matrix.Identity(4)
    frame = Matrix.Rotation(AXIS_ANGLES.get(collection.get('rbx_front_axis','NEG_Y'),0),4,'Z')
    frame.translation = Vector(collection.get('rbx_placement_origin',(0,0,0)))
    return frame


def show_attachment_collection(scene, visible):
    collection = scene.rbx_attachment_set
    if not collection:
        return
    linked = collection.name in scene.collection.children
    if visible and not linked:
        scene.collection.children.link(collection)
    elif not visible and linked:
        scene.collection.children.unlink(collection)


def start_placement(context, editing=False):
    scene = context.scene
    bounds=json.loads(scene.rbx_attachment_body_bounds) if not editing else None
    if not editing and (not scene.rbx_attachment_choose_front or not bounds):
        raise ValueError('Select the body and start attachment setup first')
    collection = scene.rbx_attachment_set
    existing = a.owned(scene,None) if collection else selected_markers(context)
    if editing and not existing:
        raise ValueError('Select attachment markers to edit')
    by_name = {a.canonical(obj):obj for obj in existing}
    if len(by_name) != len(existing):
        raise ValueError('The attachment set has duplicate points')
    obj = context.object
    state = {
        'rig':'', 'attachment_set':'', 'set_created':collection is None,
        'previous_set':collection.name if collection else '',
        'previous_axis':collection.get('rbx_front_axis','NEG_Y') if collection else 'NEG_Y',
        'previous_fit':{key: list(collection[key]) if key=='rbx_placement_origin' else collection[key]
                        for key in ('rbx_marker_spacing','rbx_ground_z','rbx_placement_origin')
                        if collection and key in collection},
        'old_progress':collection.get(PROGRESS_KEY) if collection else None,
        'frame':scene.frame_current, 'subframe':scene.frame_subframe,
        'auto_key':scene.tool_settings.use_keyframe_insert_auto,
        'active':obj.name if obj else '', 'mode':obj.mode if obj else 'OBJECT',
        'selected':[item.name for item in context.selected_objects],
        'markers':scene.rbx_attachment_markers, 'mirror':scene.rbx_attachment_mirror,
        'link_head':scene.rbx_attachment_link_head, 'centres':scene.rbx_attachment_centres,
        'old_att_rig':scene.rbx_attachment_rig.name if scene.rbx_attachment_rig else '',
        'old_suite_rig':scene.rbc_armature.name if scene.rbc_armature else '',
        'points':[_snapshot_object(item) for item in existing],
        'selection_locks':{item.name:item.hide_select for item in scene.objects},
    }
    if obj and obj.mode!='OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    if collection is None:
        collection=bpy.data.collections.new('Avatar Attachments')
        scene.collection.children.link(collection)
        collection['rbx_front_axis']=scene.rbx_attachment_axis
        collection['rbx_placement_origin']=list(scene.cursor.location)
        for marker in existing:
            collection.objects.link(marker)
    scene.rbx_attachment_set=collection
    state['attachment_set']=collection.name
    show_attachment_collection(scene, True)
    context.view_layer.update()
    if not editing:collection['rbx_front_axis']=scene.rbx_attachment_axis
    try:
        scene.tool_settings.use_keyframe_insert_auto=False
        if not editing:
            frames=json.loads(Path(__file__).with_name('data').joinpath('attachment_placement.json').read_text())
            if not existing:
                fit_marker_layout(collection,bounds,frames)
            frame=placement_frame(scene)
            spacing=collection.get('rbx_marker_spacing',1.)
            for name in a.marker_names():
                if name in by_name:
                    continue
                marker=a.new_marker(scene,None,name,collection)
                state['points'].append({'name':marker.name,'created':True})
                marker['rbx_attachment_name']=name
                marker['_rbx_suite_attachment']=True
                template=Matrix(frames[name])
                template.translation*=spacing
                marker.matrix_world=starter_marker_frame(frame,template,marker)
                marker.hide_render=True
                marker.show_in_front=True
                marker.display_type='WIRE'
        prefs=progress(collection)
        scene.rbx_attachment_mirror=prefs.get('mirror',True)
        scene.rbx_attachment_link_head=prefs.get('link_head',False)
        scene.rbx_attachment_centres=json.dumps(prefs.get('centre',DEFAULT_CENTRES))
        scene.rbx_attachment_snapshot=json.dumps(state)
        scene.rbx_attachment_setup_active=True
        scene.rbx_attachment_single=editing
        scene.rbx_attachment_choose_front=False
        scene.rbx_attachment_body_bounds='null'
        _sessions[scene.as_pointer()]=scene
        sequence=steps(scene)
        candidates=[name for name in sequence if a.find(scene,None,name)]
        last=prefs.get('last')
        scene.rbx_attachment_step=last if last in candidates else candidates[0]
        context.view_layer.update()
        clear_previews(scene)
        show_focus(context)
    except Exception:
        restore(scene,state)
        raise


def apply_front_direction(context):
    scene = context.scene
    rig = a.target_rig(scene)
    markers = a.owned(scene, rig)
    chest = a.find(scene, rig, 'BodyFront_Att')
    if chest is None:
        raise ValueError('Chest attachment is required to align existing markers')
    visibility = [(obj, obj.hide_viewport, obj.hide_get()) for obj in markers]
    previous = a._busy
    a._busy = True
    try:
        for obj, _, _ in visibility:
            obj.hide_viewport = False
            obj.hide_set(False)
        context.view_layer.update()
        scale = a.rig_height(rig) / max(a.profile(rig)['height'], 1e-6)
        rotation = a.front_rotation(rig, scene.rbx_attachment_front, scale, chest.matrix_world)
        for obj in markers:
            obj.matrix_world = a.rotate_in_place(obj.matrix_world, rotation)
        context.view_layer.update()
    finally:
        for obj, disabled, hidden in visibility:
            obj.hide_viewport = disabled
            obj.hide_set(hidden)
        a._busy = previous
    show_focus(context)


def lock_selection(scene):
    rig=a.target_rig(scene);markers=set(a.owned(scene,rig))
    for obj in scene.objects:
        locked=obj not in markers
        if obj.hide_select!=locked:obj.hide_select=locked
        if obj not in markers and obj.select_get():obj.select_set(False)


def show_focus(context):
    scene=context.scene;rig=a.target_rig(scene)
    if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    names=focused_names(scene)
    if scene.rbx_attachment_step in ('Hat_Att','Hair_Att') and scene.rbx_attachment_link_head:names=['Hat_Att','Hair_Att']
    lock_selection(scene)
    for obj in a.owned(scene,rig):
        visible=a.canonical(obj) in names
        if visible:obj.hide_viewport=False
        if obj.hide_get()==visible:obj.hide_set(not visible)
    obj=a.find(scene,rig,scene.rbx_attachment_step)
    for selected in context.selected_objects:selected.select_set(False)
    if obj:
        obj.hide_viewport=False;obj.hide_set(False);obj.select_set(True);context.view_layer.objects.active=obj
    scene.rbx_attachment_markers=True
    scene.rbx_catalog_page=0
    relevant=[i for i,e in enumerate(scene.rbx_catalog_items) if a.preview_point(scene,e)]
    scene.rbx_catalog_index=relevant[0] if relevant else -1
    for marker in a.owned(scene,rig):a._matrices[marker.as_pointer()]=a.matrix_key(marker.matrix_basis)
    a.request_selected(scene)
    if context.area and context.area.type=='VIEW_3D' and not bpy.app.background:bpy.ops.wm.tool_set_by_id(name='builtin.move')


def sync_point(scene,obj):
    if obj is None:return []
    rig=a.target_rig(scene);name=a.canonical(obj);names=[]
    frame=placement_frame(scene)
    if name in CENTRAL and not (name=='Hat_Att' and scene.rbx_attachment_link_head) and name in json.loads(scene.rbx_attachment_centres):
        world=obj.matrix_world.copy();local=frame.inverted_safe()@world.translation;local.x=0;world.translation=frame@local;obj.matrix_world=world
    if scene.rbx_attachment_link_head and name in ('Hat_Att','Hair_Att'):
        hat=a.find(scene,rig,'Hat_Att')
        hair=a.find(scene,rig,'Hair_Att')
        if hat and hair:
            world=hat.matrix_world.copy()
            if (world.translation-hair.matrix_world.translation).length>1e-7:
                world.translation=hair.matrix_world.translation
                hat.matrix_world=world
                names.append(hat)
    if scene.rbx_attachment_mirror and name.startswith(('Left','Right')):
        pair='Right'+name[4:] if name.startswith('Left') else 'Left'+name[5:];target=a.find(scene,rig,pair)
        if target:
            reflection=Matrix.Diagonal((-1,1,1,1));target.matrix_world=frame@reflection@frame.inverted_safe()@obj.matrix_world@reflection;names.append(target)
    for target in names:
        a._matrices[target.as_pointer()]=a.matrix_key(target.matrix_basis)
    return names


def sync(scene,depsgraph):
    if a._busy:return
    rig=a.target_rig(scene)
    if not rig and not scene.rbx_attachment_set:return
    a._busy=True
    try:
        if getattr(scene,'rbx_attachment_setup_active',False):
            updated={getattr(u.id,'original',u.id) for u in depsgraph.updates if u.is_updated_transform}
            candidates=[o for o in updated if isinstance(o,bpy.types.Object) and a.canonical(o) in ORDER and not o.get('_rbx_accessory_preview') and (o.name in scene.rbx_attachment_set.objects if scene.rbx_attachment_set else o.parent==rig) and a._matrices.get(o.as_pointer())!=a.matrix_key(o.matrix_basis)]
            active=bpy.context.view_layer.objects.active;candidates.sort(key=lambda o:o!=active);done=set()
            for obj in candidates:
                if obj in done:continue
                done.update(sync_point(scene,obj));done.add(obj);a._matrices[obj.as_pointer()]=a.matrix_key(obj.matrix_basis)
        entry=a.selected_entry(scene)
        if scene.rbx_catalog_show and entry and entry.root:a.update_preview_root(entry.root)
    finally:a._busy=False


def head_link_changed(scene,context):
    if not scene.rbx_attachment_setup_active:return
    if scene.rbx_attachment_link_head:
        previous=a._busy
        a._busy=True
        try:
            show_focus(context)
            context.view_layer.update()
            sync_point(scene,a.find(scene,a.target_rig(scene),'Hat_Att'))
        finally:
            a._busy=previous
    else:
        show_focus(context)
    save_progress(scene)


def centre_get(scene):return scene.rbx_attachment_step in json.loads(scene.rbx_attachment_centres)


def centre_set(scene,value):
    names=set(json.loads(scene.rbx_attachment_centres));point=scene.rbx_attachment_step
    if value:names.add(point)
    else:names.discard(point)
    scene.rbx_attachment_centres=json.dumps(sorted(names))
    if value:
        obj=a.find(scene,a.target_rig(scene),point)
        if obj:sync_point(scene,obj)
    save_progress(scene)


def options_changed(scene,context):
    if not getattr(scene,'rbx_attachment_setup_active',False) or a._busy:return
    rig=a.target_rig(scene);previous=a.find(scene,rig,scene.rbx_attachment_step)
    a._busy=True
    try:
        if previous:sync_point(scene,previous)
        name=scene.rbx_attachment_step
        if name not in a.GRIP_POINTS and not scene.rbx_attachment_single and scene.rbx_attachment_mirror and name.startswith('Right'):name='Left'+name[5:]
        scene.rbx_attachment_step=name;save_progress(scene)
        if context and getattr(context,'view_layer',None):show_focus(context)
    finally:a._busy=False


ROOT_OFFSET_WARNING = "Root attachment is offset from the rig origin"

def audit(scene,rig,require_all=True):
    errors=[];warnings=[];by_name={}
    for obj in a.owned(scene,rig):by_name.setdefault(a.canonical(obj),[]).append(obj)
    for name in a.marker_names():
        objects=by_name.get(name,[])
        if len(objects)!=1:
            if require_all:errors.append(('Missing ' if not objects else 'Duplicate ')+name)
            continue
        obj=objects[0]
        if obj.type!='MESH' or not obj.data.polygons:errors.append(name+': needs a mesh marker');continue
        if rig:
            try:expected_bone=a.parent_bone(rig,name)
            except ValueError as exc:errors.append(str(exc));continue
            if obj.parent!=rig or obj.parent_type!='BONE' or obj.parent_bone!=expected_bone:errors.append(name+': incorrect reference-bone parent')
        matrix=obj.matrix_world
        if not all(math.isfinite(v) for m in (matrix,obj.matrix_basis,obj.matrix_parent_inverse) for row in m for v in row) or abs(matrix.determinant())<1e-10:errors.append(name+': invalid transform')
        if matrix.to_3x3().determinant()<0:errors.append(name+': reflected/negative-scale transform')
        if rig and name=='Root_Att' and obj.parent==rig and obj.parent_type=='BONE' and obj.parent_bone in rig.data.bones:
            bone=rig.data.bones[obj.parent_bone]
            if not bone.use_relative_parent:
                local=Matrix.Translation((0,bone.length,0))@obj.matrix_parent_inverse@obj.matrix_basis
                if local.translation.length>1e-4:warnings.append(ROOT_OFFSET_WARNING)
        if obj.constraints:warnings.append(name+': object constraints need an export review')
    return {'errors':errors,'warnings':warnings,'count':sum(len(v) for v in by_name.values())}


def finish(context):
    if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    scene=context.scene;rig=a.target_rig(scene);result=audit(scene,rig,require_all=not scene.rbx_attachment_single)
    if result['errors']:raise ValueError(result['errors'][0])
    done=set(progress(scene.rbx_attachment_set or rig).get('done',[]));done.update(focused_names(scene));save_progress(scene,done)
    state=json.loads(scene.rbx_attachment_snapshot)
    clear_previews(scene)
    for obj in a.owned(scene,rig):obj.hide_set(True)
    scene.rbx_attachment_setup_active=False;scene.rbx_attachment_markers=False;_sessions.pop(scene.as_pointer(),None)
    for record in state['points']:
        if not record['created'] and record['mesh'] in bpy.data.meshes:bpy.data.meshes[record['mesh']].use_fake_user=record.get('mesh_fake',False)
    _restore_view(scene,state)
    collection = scene.rbx_attachment_set
    if collection:
        # Adopt locally owned markers into the dedicated collection on commit.
        for marker in a.owned(scene,None):
            if marker.library or marker.override_library or len(marker.users_scene) != 1:
                continue
            for other in tuple(marker.users_collection):
                if other != collection and not other.library and not other.override_library:
                    other.objects.unlink(marker)
        show_attachment_collection(scene, False)



def select_point(context, point):
    scene=context.scene
    if point not in ORDER:raise ValueError('Unknown attachment point')
    if point not in a.GRIP_POINTS and not scene.rbx_attachment_single and scene.rbx_attachment_mirror and point.startswith('Right'):point='Left'+point[5:]
    scene.rbx_attachment_step=point
    show_focus(context)
    save_progress(scene)
    for area in context.screen.areas if context.screen else []:area.tag_redraw()


def point_items(self,context):
    groups=(('Head',ORDER[:4]),('Torso',['Neck_Att','BodyFront_Att','BodyBack_Att','WaistCenter_Att','WaistFront_Att','WaistBack_Att','Root_Att']),('Arms',['LeftCollar_Att','RightCollar_Att','LeftShoulder_Att','RightShoulder_Att','LeftGrip_Att','RightGrip_Att']),('Legs',['LeftFoot_Att','RightFoot_Att']))
    items=[]
    for group,names in groups:
        items.append(('',group,''))
        items.extend((name,LABELS[name],group+' attachment',ORDER.index(name)) for name in names)
    return items


class RBXSUITE_OT_choose_attachment(bpy.types.Operator):
    bl_idname='rbx_suite.choose_attachment';bl_label='Choose Attachment';bl_property='point'
    bl_description='Search for an attachment or choose one by body region'
    point:EnumProperty(items=point_items)
    def invoke(self,context,event):
        context.window_manager.invoke_search_popup(self);return {'FINISHED'}
    def execute(self,context):
        if not context.scene.rbx_attachment_setup_active:return {'CANCELLED'}
        select_point(context,self.point);return {'FINISHED'}


class RBXSUITE_OT_pick_attachment(bpy.types.Operator):
    bl_idname='rbx_suite.pick_attachment';bl_label='Select Attachment Markers'
    def invoke(self,context,event):
        self.key=context.scene.as_pointer()
        if self.key in _pickers or bpy.app.background:return {'CANCELLED'}
        _pickers.add(self.key);context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}
    def modal(self,context,event):
        scene=context.scene
        if not getattr(scene,'rbx_attachment_setup_active',False) or not scene.rbx_attachment_single:
            _pickers.discard(self.key);return {'CANCELLED'}
        if event.type!='LEFTMOUSE' or event.value!='PRESS':return {'PASS_THROUGH'}
        if context.object and context.object.mode!='OBJECT':return {'PASS_THROUGH'}
        area=context.area
        if not area or area.type!='VIEW_3D':return {'PASS_THROUGH'}
        region=next((r for r in area.regions if r.type=='WINDOW' and r.x<=event.mouse_x<r.x+r.width and r.y<=event.mouse_y<r.y+r.height),None)
        if not region:return {'PASS_THROUGH'}
        # Leave move/rotate/scale gizmos and active transforms to Blender.
        if any(op.bl_idname.startswith('TRANSFORM_OT') for op in context.window.modal_operators):return {'PASS_THROUGH'}
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        cursor=Vector((event.mouse_x-region.x,event.mouse_y-region.y));hits=[]
        for obj in a.owned(scene,a.target_rig(scene)):
            name=a.canonical(obj)
            if name not in ORDER or name==scene.rbx_attachment_step:continue
            point=location_3d_to_region_2d(region,area.spaces.active.region_3d,obj.matrix_world.translation)
            if point is not None and (point-cursor).length<=14:hits.append(((point-cursor).length,name))
        if not hits:return {'PASS_THROUGH'}
        select_point(context,min(hits)[1]);return {'RUNNING_MODAL'}

class RBXSUITE_OT_attachment_session(bpy.types.Operator):
    bl_idname='rbx_suite.attachment_session';bl_label='Attachment Setup';bl_options={'REGISTER','UNDO'}
    action:StringProperty(default='START');point:StringProperty()
    def execute(self,context):
        scene=context.scene
        try:
            if self.action=='START':begin_front_step(context)
            elif self.action=='BEGIN_PLACEMENT':start_placement(context)
            elif self.action=='CANCEL_FRONT':
                scene.rbx_attachment_choose_front=False
                scene.rbx_attachment_body_bounds='null'
            elif self.action=='FOCUS':select_point(context,self.point)
            elif self.action=='COPY_HAT':
                if scene.rbx_attachment_step!='Hair_Att' or not scene.rbx_attachment_setup_active:raise ValueError('Choose the Hair attachment first')
                rig=a.target_rig(scene);hat=a.find(scene,rig,'Hat_Att');hair=a.find(scene,rig,'Hair_Att')
                if not hat or not hair:raise ValueError('Hat and Hair attachment markers are required')
                hat.hide_set(False);context.view_layer.update();hair.matrix_world=hat.matrix_world.copy();hat.hide_set(True);context.view_layer.update()
            elif self.action=='EDIT':
                start_placement(context,editing=True)
                scene.rbx_attachment_single=True
                if not bpy.app.background:bpy.ops.rbx_suite.pick_attachment('INVOKE_DEFAULT')
            elif self.action=='CANCEL':restore(scene,json.loads(scene.rbx_attachment_snapshot));_sessions.pop(scene.as_pointer(),None)
            elif self.action=='FINISH':finish(context)
            elif self.action in ('HAT_LOCK','HAT_OWN'):
                if not scene.rbx_attachment_setup_active or scene.rbx_attachment_step!='Hat_Att':
                    return {'CANCELLED'}
                scene.rbx_attachment_link_head=self.action=='HAT_LOCK'
            elif self.action=='ALIGN_FRONT':
                if not scene.rbx_attachment_setup_active or scene.rbx_attachment_front=='TEMPLATE':
                    return {'CANCELLED'}
                apply_front_direction(context)
            elif self.action=='ALIGN_ROOT':
                if not scene.rbx_attachment_setup_active:return {'CANCELLED'}
                rig=a.target_rig(scene)
                root=a.find(scene,rig,'Root_Att')
                if not root:raise ValueError('Root attachment is missing')
                bone=a.parent_bone(rig,'Root_Att')
                # The hidden root needs an evaluated matrix before retaining its orientation.
                hidden=root.hide_get();disabled=root.hide_viewport
                try:
                    root.hide_viewport=False;root.hide_set(False)
                    context.view_layer.update()
                    world=root.matrix_world.copy()
                    world.translation=(rig.matrix_world@rig.pose.bones[bone].matrix).translation
                    a.parent_keep_world(root,rig,bone,world)
                finally:
                    root.hide_viewport=disabled;root.hide_set(hidden)
            elif self.action in ('NEXT','BACK'):
                sequence=steps(scene);index=sequence.index(guided_step(scene))
                if self.action=='NEXT':
                    obj=a.find(scene,a.target_rig(scene),scene.rbx_attachment_step);a._busy=True
                    try:sync_point(scene,obj)
                    finally:a._busy=False
                    done=set(progress(scene.rbx_attachment_set or a.target_rig(scene)).get('done',[]));done.update(focused_names(scene));save_progress(scene,done)
                    if index==len(sequence)-1:finish(context);return {'FINISHED'}
                    index+=1
                else:index=max(0,index-1)
                scene.rbx_attachment_step=sequence[index];show_focus(context)
            elif self.action=='CHECK':
                rig=infer_rig(context);result=audit(scene,rig) if rig else {'errors':['Select a character rig first']}
                if result['errors']:raise ValueError(result['errors'][0])
                self.report({'INFO'},'19 attachment meshes: names, reference-bone parents and transforms checked')
            elif self.action=='SHOW':
                scene.rbx_attachment_markers=not scene.rbx_attachment_markers
                show_attachment_collection(scene, False)
                if context.area:context.area.tag_redraw()
            return {'FINISHED'}
        except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}


class RBXSUITE_OT_place_attachment(bpy.types.Operator):
    bl_idname='rbx_suite.place_attachment';bl_label='Place on Body';bl_description='Click the character surface to place this marker; Esc cancels, then G/R or the gizmo refine its position'
    def invoke(self,context,event):
        if not context.scene.rbx_attachment_setup_active:return {'CANCELLED'}
        if not context.area or context.area.type!='VIEW_3D':return {'CANCELLED'}
        self.area=context.area;self.region=next(r for r in context.area.regions if r.type=='WINDOW');self.rv3d=context.space_data.region_3d;self.step=context.scene.rbx_attachment_step
        self.area.header_text_set('Click the body to place '+label(context.scene,self.step)+'; Esc cancels')
        context.window.cursor_modal_set('CROSSHAIR');context.window_manager.modal_handler_add(self);return {'RUNNING_MODAL'}
    def cleanup(self,context):
        global _hover
        _hover=None;self.area.header_text_set(None);context.window.cursor_modal_restore()
    def modal(self,context,event):
        global _hover
        if not context.scene.rbx_attachment_setup_active or context.scene.rbx_attachment_step!=self.step:self.cleanup(context);return {'CANCELLED'}
        if event.type in {'ESC','RIGHTMOUSE'}:self.cleanup(context);return {'CANCELLED'}
        if event.type in {'MOUSEMOVE','LEFTMOUSE'}:
            from bpy_extras.view3d_utils import region_2d_to_origin_3d,region_2d_to_vector_3d
            co=(event.mouse_x-self.region.x,event.mouse_y-self.region.y)
            if not(0<=co[0]<self.region.width and 0<=co[1]<self.region.height):return {'PASS_THROUGH'}
            origin=region_2d_to_origin_3d(self.region,self.rv3d,co);direction=region_2d_to_vector_3d(self.region,self.rv3d,co)
            point=surface_hit(context,origin,direction);_hover=point;self.area.tag_redraw()
            if event.type=='LEFTMOUSE' and event.value=='PRESS' and point is not None:
                obj=a.find(context.scene,a.target_rig(context.scene),self.step);world=obj.matrix_world.copy();world.translation=point;obj.matrix_world=world;context.view_layer.update();self.cleanup(context);return {'FINISHED'}
        return {'PASS_THROUGH'}
    def cancel(self,context):self.cleanup(context)


def surface_hit(context,origin,direction):
    from mathutils.bvhtree import BVHTree
    best=None;distance=float('inf');rig=a.target_rig(context.scene);depsgraph=context.evaluated_depsgraph_get()
    for obj in body_objects(context.scene,rig):
        if not obj.visible_get():continue
        tree=BVHTree.FromObject(obj,depsgraph);inverse=obj.matrix_world.inverted_safe()
        hit,normal,index,length=tree.ray_cast(inverse@origin,(inverse.to_3x3()@direction).normalized())
        if hit is not None:
            world=obj.matrix_world@hit;value=(world-origin).length
            if value<distance:distance=value;best=world
    return best


def stored_marker_position(obj):
    matrix=obj.matrix_basis
    if obj.parent:
        parent=obj.parent.matrix_world
        if obj.parent_type=='BONE' and obj.parent.pose:
            bone=obj.parent.pose.bones.get(obj.parent_bone)
            if bone:
                offset=Vector((0,bone.bone.length,0)) if not bone.bone.use_relative_parent else Vector()
                parent=parent @ bone.matrix @ Matrix.Translation(offset)
        matrix=parent @ obj.matrix_parent_inverse @ matrix
    return matrix.translation


def draw_markers():
    context=bpy.context;scene=context.scene
    if not context.region_data:return
    arrow = front_arrow_geometry(scene)
    if arrow is not None:
        import blf
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        points, axis = arrow
        tip = location_3d_to_region_2d(context.region,context.region_data,points[-1])
        if tip is not None:
            blf.position(0,tip.x+8,tip.y+8,0)
            blf.size(0,14)
            blf.color(0,.25,.9,1.,1.)
            blf.draw(0,'Front '+axis)
    if not getattr(scene,'rbx_attachment_markers',False):return
    rig=a.target_rig(scene)
    if not rig and not scene.rbx_attachment_set:return
    import gpu,blf
    from gpu_extras.batch import batch_for_shader
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    shader=gpu.shader.from_builtin('UNIFORM_COLOR');gpu.state.blend_set('ALPHA');gpu.state.depth_test_set('NONE')
    def circle(point,radius,colour,fill=False):
        coords=[(point.x+radius*math.cos(i*math.tau/40),point.y+radius*math.sin(i*math.tau/40),0) for i in range(41)]
        if fill:coords=[v for i in range(40) for v in ((point.x,point.y,0),coords[i],coords[i+1])]
        shader.bind();shader.uniform_float('color',colour);batch_for_shader(shader,'TRIS' if fill else 'LINE_STRIP',{'pos':coords}).draw(shader)
    try:
        setup=scene.rbx_attachment_setup_active
        markers=a.owned(scene,rig if setup else None);active_object=context.view_layer.objects.active
        # Draw the active marker last so overlapping attachment points cannot cover it.
        for obj in sorted(markers,key=lambda marker:marker==active_object):
            if setup and not scene.rbx_attachment_single and (obj.hide_get() or obj.hide_viewport):continue
            position=obj.matrix_world.translation if setup else stored_marker_position(obj)
            p=location_3d_to_region_2d(context.region,context.region_data,position)
            if p is None:continue
            active=obj==context.view_layer.objects.active
            if active:
                circle(p,15,(.05,1,.25,1),True)
                circle(p,15,(.65,1,.75,1))
            else:
                circle(p,10,(.15,1,.4,.18),True)
                circle(p,10,(.15,1,.4,1))
            if active:
                blf.position(0,p.x+20,p.y+7,0);blf.size(0,13);blf.color(0,.7,1,.8,1);blf.draw(0,label(scene,a.canonical(obj)))
        if _hover is not None:
            point=location_3d_to_region_2d(context.region,context.region_data,_hover)
            if point:circle(point,10,(1,.8,.2,.9))
    finally:gpu.state.blend_set('NONE');gpu.state.depth_test_set('LESS_EQUAL')


def guide_icon(name):
    global _guides
    if _guides is None:
        import bpy.utils.previews
        _guides=bpy.utils.previews.new()
    if name not in _guides:
        path=Path(__file__).with_name('data')/'attachment_guides'/(name+'.png')
        if path.exists():_guides.load(name,str(path),'IMAGE')
    return _guides[name].icon_id if name in _guides else 0


def _wrapped(layout,text,context):
    import textwrap
    width=max(16,int((context.region.width/(context.preferences.system.ui_scale or 1)-36)/7))
    for line in textwrap.wrap(text,width):layout.label(text=line)


class RBXSUITE_OT_attachment_info(bpy.types.Operator):
    bl_idname = 'rbx_suite.attachment_info'
    bl_label = 'Attachment Placement'
    point: StringProperty(options={'HIDDEN'})

    @classmethod
    def description(cls, context, properties):
        point = properties.point
        return HINTS.get(point, HINTS.get(point.removeprefix('Left').removeprefix('Right'), ''))

    def execute(self, context):
        return {'FINISHED'}


def card_grid(width,ui_scale,count):
    available=max(40.,width/(ui_scale or 1.)-48.)
    columns=max(1,min(max(1,count),int(available/124.)))
    units=min(8.,max(2.,(available-6.*(columns-1))/columns/20.))
    return columns,units

class RBXSUITE_OT_catalog_page(bpy.types.Operator):
    bl_idname='rbx_suite.catalog_page'
    bl_label='Change Preview Item Page'
    page:IntProperty(min=0,options={'SKIP_SAVE'})

    def execute(self,context):
        context.scene.rbx_catalog_page=self.page
        return {'FINISHED'}


def draw_library(layout,context):
    scene=context.scene
    header,col=layout.panel('suite_attachment_items_library',default_closed=False)
    header.prop(scene,'rbx_catalog_show',text='')
    header.label(text='Preview Items')
    if col is None:return
    items=col.column();items.enabled=scene.rbx_catalog_show
    relevant=[(i,e) for i,e in enumerate(scene.rbx_catalog_items) if a.preview_point(scene,e)]
    columns,units=card_grid(context.region.width,context.preferences.system.ui_scale,len(relevant))
    page_size=columns*2
    pages=max(1,(len(relevant)+page_size-1)//page_size)
    page=min(scene.rbx_catalog_page,pages-1)
    relevant=relevant[page*page_size:(page+1)*page_size]
    if relevant:
        from . import catalog_thumbnails
        # The fixed-height button layer reserves almost no vertical space; the
        # passive image layer is drawn over the same square. Both are native UI.
        for offset in range(0,len(relevant),columns):
            row=items.row(align=False);row.alignment='LEFT'
            for index,entry in relevant[offset:offset+columns]:
                card=row.column(align=True);card.ui_units_x=units;card.ui_units_y=units
                hit=card.column(align=True);hit.ui_units_y=.01
                button=hit.row(align=True);button.scale_y=units
                key=a.card_property(entry)
                if key:
                    # An unlabelled Boolean keeps a one-unit intrinsic width.
                    # Match its horizontal scale to the square's vertical scale.
                    button.scale_x=units
                    button.prop(scene,key,text='',toggle=True)
                else:
                    op=button.operator('rbx_suite.catalog',text='',depress=scene.rbx_catalog_index==index)
                    op.action='SHOW';op.index=index
                image=card.column(align=True);image.alignment='CENTER'
                icon=catalog_thumbnails.icon(entry.asset_id)
                if icon:image.template_icon(icon_value=icon,scale=max(1.,units-.5))
                else:
                    image.scale_y=max(1.,units-.5)
                    image.label(text='',icon='IMAGE_DATA')
            for _ in range(columns-len(relevant[offset:offset+columns])):
                spacer=row.column(align=True)
                spacer.ui_units_x=units
                spacer.ui_units_y=units
                spacer.label(text='')
    else:
        items.label(text='No compatible items',icon='INFO')
    if pages>1:
        row=items.row(align=True)
        previous=row.row(align=True)
        previous.enabled=page>0
        previous.operator('rbx_suite.catalog_page',text='',icon='TRIA_LEFT').page=max(0,page-1)
        row.label(text=f'{page+1} / {pages}')
        following=row.row(align=True)
        following.enabled=page+1<pages
        following.operator('rbx_suite.catalog_page',text='',icon='TRIA_RIGHT').page=min(pages-1,page+1)
    row=items.row(align=False)
    row.operator('rbx_suite.manage_catalog',text='Manage Items')
    selected=a.selected_entry(scene)
    if selected and a.preview_point(scene,selected) and selected.asset_id.isascii() and selected.asset_id.isdecimal():
        row.operator('wm.url_open',text='',icon='URL').url='https://www.roblox.com/catalog/'+selected.asset_id
    if a._batch_pending:col.label(text='Adding items...',icon='TIME')
    if a._pending:col.label(text='Downloading item…',icon='TIME')
    if a._error:_wrapped(col,a._error,context)
    col.separator()
    from . import roblox_auth
    roblox_auth.draw(col,context)


def draw_attachment_status(layout, markers):
    count=len({a.canonical(obj) for obj in markers if obj.type=='MESH'})
    layout.label(text=f'Attachments: {count} / {len(a.marker_names())}')


def draw(layout,context):
    scene=context.scene
    layout.use_property_split=False
    if scene.rbx_attachment_choose_front:
        layout.label(text='Front Direction')
        layout.row(align=True).prop(scene,'rbx_attachment_axis',expand=True)
        layout.operator('rbx_suite.attachment_session',text='Continue',icon='TRIA_RIGHT').action='BEGIN_PLACEMENT'
        layout.operator('rbx_suite.attachment_session',text='Cancel Setup',icon='X').action='CANCEL_FRONT'
        return
    if not scene.rbx_attachment_setup_active:
        markers=a.owned(scene,None) if scene.rbx_attachment_set else selected_markers(context)
        draw_attachment_status(layout,markers)
        done=completed_points(scene,None)
        if len(done)<len(a.marker_names()):
            can_start=bool(selected_body_meshes(context))
            row=layout.row()
            row.enabled=can_start
            row.operator('rbx_suite.attachment_session',text='Resume Attachment Setup' if done else 'Start Attachment Setup',icon='EMPTY_AXIS').action='START'
            if not can_start:
                layout.label(text='Select the body mesh or body parts',icon='INFO')
        if markers:
            if scene.rbx_attachment_set:
                layout.operator('rbx_suite.attachment_session',text='Hide Attachments' if scene.rbx_attachment_markers else 'Show Attachments',icon='HIDE_OFF' if scene.rbx_attachment_markers else 'HIDE_ON').action='SHOW'
            layout.operator('rbx_suite.attachment_session',text='Edit Attachments',icon='EDITMODE_HLT').action='EDIT'
            if scene.rbx_attachment_set:
                row=layout.row()
                row.operator_context='INVOKE_DEFAULT'
                row.operator('rbx_suite.delete_attachments',icon='TRASH').set_name=scene.rbx_attachment_set.name
        return
    rig=a.target_rig(scene);sequence=steps(scene);point=scene.rbx_attachment_step
    draw_attachment_status(layout,a.owned(scene,rig))
    title=label(scene,point)
    if not scene.rbx_attachment_single:
        title+=f'  ({sequence.index(point)+1}/{len(sequence)})'
    image=layout.row();image.alignment='CENTER';image.template_icon(icon_value=guide_icon(point),scale=6.)
    footer=layout.box().row(align=True);footer.scale_y=1.3
    footer.operator('rbx_suite.attachment_info',text=title,emboss=False).point=point
    footer.operator('rbx_suite.attachment_info',text='',icon='INFO',emboss=False).point=point
    row=layout.row(align=True)
    if scene.rbx_attachment_single:row.operator('rbx_suite.attachment_session',text='Done',icon='CHECKMARK').action='FINISH'
    else:
        step=guided_step(scene)
        back=row.row(align=True);back.enabled=step!=sequence[0];back.operator('rbx_suite.attachment_session',text='Back',icon='TRIA_LEFT').action='BACK'
        row.operator('rbx_suite.attachment_session',text='Finish Setup' if step==sequence[-1] else 'Next  ▸').action='NEXT'
    cancel_layout=row if scene.rbx_attachment_single else layout
    cancel_layout.operator('rbx_suite.attachment_session',text='Cancel' if scene.rbx_attachment_single else 'Cancel Setup',icon='X').action='CANCEL'
    if point.startswith(('Left','Right')):layout.prop(scene,'rbx_attachment_mirror',text='Mirror')
    elif point!='Hat_Att' or not scene.rbx_attachment_link_head:
        layout.prop(scene,'rbx_attachment_centre',text='Centre')
    if point in a.GRIP_POINTS and scene.rbx_attachment_mirror and not scene.rbx_attachment_single:
        row=layout.row(align=True)
        for name, side in zip(a.GRIP_POINTS, ('Left Grip', 'Right Grip')):
            op=row.operator('rbx_suite.attachment_session',text=side,depress=point==name)
            op.action='FOCUS'
            op.point=name
    if scene.rbx_attachment_single and point in ('Hat_Att','Hair_Att'):
        row=layout.row(align=True)
        for name in ('Hat_Att','Hair_Att'):
            op=row.operator('rbx_suite.attachment_session',text=LABELS[name],depress=point==name);op.action='FOCUS';op.point=name
    if scene.rbx_attachment_single and point in ('WaistCenter_Att','Root_Att'):
        row=layout.row(align=True)
        for name in ('WaistCenter_Att','Root_Att'):
            if a.find(scene,rig,name):
                op=row.operator('rbx_suite.attachment_session',text=LABELS[name],depress=point==name)
                op.action='FOCUS'
                op.point=name
    if point=='Hat_Att':
        layout.label(text='Hat Position')
        choices=layout.column(align=True)
        choices.operator('rbx_suite.attachment_session',text='Use Hair Position (Recommended)',depress=scene.rbx_attachment_link_head).action='HAT_LOCK'
        choices.operator('rbx_suite.attachment_session',text='Place Hat Separately',depress=not scene.rbx_attachment_link_head).action='HAT_OWN'
    elif scene.rbx_attachment_single and point=='Hair_Att' and not scene.rbx_attachment_link_head:
        layout.operator('rbx_suite.attachment_session',text='Use Hat Position',icon='DUPLICATE').action='COPY_HAT'
    draw_library(layout,context)



def _cleanup_callback():
    pending=list(_pending_cleanup);_pending_cleanup.clear()
    for scene,state in pending:
        try:restore(scene,state)
        except (ReferenceError,RuntimeError,AttributeError) as exc:print('Attachment session cleanup:',exc)
    return None

class RBXSUITE_OT_delete_attachments(bpy.types.Operator):
    bl_idname = 'rbx_suite.delete_attachments'
    bl_label = 'Delete All Attachments'
    bl_description = 'Delete the current attachment set and reset setup progress'
    bl_options = {'UNDO'}

    rig_name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    set_name: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and not context.scene.rbx_attachment_setup_active

    def invoke(self, context, event):
        scene=context.scene
        collection=scene.rbx_attachment_set
        rig=scene.objects.get(self.rig_name) if self.rig_name else None
        if self.set_name and (not collection or collection.name!=self.set_name):
            return {'CANCELLED'}
        markers=a.owned(scene,rig)
        if not markers:
            return {'CANCELLED'}
        message=f'Delete {len(markers)} attachment markers in the current set?'
        return context.window_manager.invoke_confirm(
            self, event, title=self.bl_label, message=message, confirm_text='Delete', icon='WARNING')

    def execute(self, context):
        scene = context.scene
        collection=scene.rbx_attachment_set
        rig=scene.objects.get(self.rig_name) if self.rig_name else None
        if self.set_name and (not collection or collection.name!=self.set_name):
            return {'CANCELLED'}
        markers=a.owned(scene,rig)
        if not markers:
            return {'CANCELLED'}
        if any(obj.library or obj.override_library or len(obj.users_scene)>1 for obj in markers):
            self.report({'ERROR'}, 'Some attachment markers are linked or shared with another scene')
            return {'CANCELLED'}
        targets = set(markers)
        if any(child not in targets and not child.get('_rbx_accessory_preview')
               for obj in markers for child in obj.children):
            self.report({'ERROR'}, 'An attachment marker is the parent of another scene object')
            return {'CANCELLED'}
        clear_previews(scene)
        for obj in markers:
            key=obj.as_pointer()
            a._matrices.pop(key,None)
            bpy.data.objects.remove(obj,do_unlink=True)
        target=collection or rig
        if target and PROGRESS_KEY in target:
            del target[PROGRESS_KEY]
        scene.rbx_attachment_markers=False
        self.report({'INFO'}, f'Deleted {len(markers)} attachment markers')
        return {'FINISHED'}


CLASSES=(RBXSUITE_OT_attachment_info,RBXSUITE_OT_choose_attachment,RBXSUITE_OT_pick_attachment,RBXSUITE_OT_attachment_session,RBXSUITE_OT_place_attachment,RBXSUITE_OT_delete_attachments,RBXSUITE_OT_catalog_page)
PROPS={'rbx_attachment_rig':PointerProperty(type=bpy.types.Object),'rbx_attachment_single':BoolProperty(default=False,options=set()),'rbx_attachment_setup_active':BoolProperty(default=False,options=set()),'rbx_attachment_step':StringProperty(default=ORDER[0]),'rbx_attachment_link_head':BoolProperty(default=True,update=head_link_changed,options=set()),'rbx_attachment_centres':StringProperty(default='[]'),'rbx_attachment_centre':BoolProperty(name='Centre',description='Keep this attachment on the rig centre plane while moving it',get=centre_get,set=centre_set),'rbx_attachment_snapshot':StringProperty(options={'HIDDEN'})}

PROPS['rbx_catalog_page'] = IntProperty(default=0, min=0, options={'SKIP_SAVE'})
PROPS['rbx_attachment_set'] = PointerProperty(type=bpy.types.Collection, options={'HIDDEN'})
PROPS['rbx_attachment_choose_front'] = BoolProperty(default=False, options={'SKIP_SAVE'})
PROPS['rbx_attachment_body_bounds'] = StringProperty(default='null', options={'HIDDEN','SKIP_SAVE'})
PROPS['rbx_attachment_axis'] = EnumProperty(
    name='Front Direction',
    items=[
        ('NEG_Y','-Y','Negative world Y'),
        ('POS_Y','+Y','Positive world Y'),
        ('POS_X','+X','Positive world X'),
        ('NEG_X','-X','Negative world X'),
    ],
    default='NEG_Y',
)

PROPS['rbx_attachment_front'] = EnumProperty(
    name='Front Direction',
    description='Turn attachment markers in place around Blender world Z to match the avatar front',
    items=[
        ('TEMPLATE', 'Template Default', 'Keep the template orientation'),
        ('AUTO', 'Automatic', 'Infer front from the rig’s left and right upper-arm bones'),
        ('POS_X', '+X', 'Avatar faces positive world X'),
        ('NEG_X', '−X', 'Avatar faces negative world X'),
        ('POS_Y', '+Y', 'Avatar faces positive world Y'),
        ('NEG_Y', '−Y', 'Avatar faces negative world Y'),
    ],
    default='TEMPLATE',
)

def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    for key,value in PROPS.items():setattr(bpy.types.Scene,key,value)
    # The existing mirror preference shares the same update/normalization logic.
    del bpy.types.Scene.rbx_attachment_mirror
    bpy.types.Scene.rbx_attachment_mirror=BoolProperty(default=True,update=options_changed,options=set())


def unregister():
    global _guides,_hover
    for scene in list(_sessions.values()):
        try:
            if scene.rbx_attachment_setup_active:
                state=json.loads(scene.rbx_attachment_snapshot)
                try:restore(scene,state)
                except (AttributeError,RuntimeError):_pending_cleanup.append((scene,state))
        except ReferenceError:pass
    _sessions.clear();_pickers.clear();_hover=None
    if _pending_cleanup and not bpy.app.timers.is_registered(_cleanup_callback):bpy.app.timers.register(_cleanup_callback,first_interval=.01)
    if _guides is not None:bpy.utils.previews.remove(_guides);_guides=None
    for key in PROPS:
        if hasattr(bpy.types.Scene,key):delattr(bpy.types.Scene,key)
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
