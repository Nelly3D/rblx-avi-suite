"""Template-based Roblox attachment markers and online rigid-accessory previews."""
import bpy,json,gzip,math,queue,threading,re,time
from pathlib import Path
from functools import lru_cache
from mathutils import Matrix,Vector
from bpy.props import StringProperty,BoolProperty,IntProperty,FloatProperty,CollectionProperty,PointerProperty,EnumProperty
from bpy.app.handlers import persistent

GRIP_POINTS = ('LeftGrip_Att', 'RightGrip_Att')
GRIP_PITCH = 'rbx_grip_pitch'

@lru_cache(maxsize=1)
def templates():return json.loads(gzip.decompress(Path(__file__).with_name('data').joinpath('roblox_templates.json.gz').read_bytes()))
def rig_height(rig):
    from .controls.maintenance import is_generated
    rot=rig.matrix_world.to_quaternion();values=[(rot@p).z for b in rig.data.bones if not is_generated(rig,b) for p in (b.head_local,b.tail_local)]
    return max(values)-min(values) if values else 1.
def profile(rig):return templates()['profiles']['ADVANCED' if 'HeadBase' in rig.data.bones else 'STANDARD']
def canonical(obj):return obj.get('rbx_attachment_name') or (obj.name if obj.name.endswith('_Att') else '')
def owned(scene,rig):
    from .avatar_parts import _related_rigs
    names=set(marker_names())
    if rig is None:
        collection=getattr(scene,'rbx_attachment_set',None)
        return [obj for obj in collection.objects if canonical(obj) in names] if collection else []
    return [obj for obj in scene.objects if canonical(obj) in names and not obj.get('_rbx_preparation_backup')
            and not obj.get('_rbx_accessory_preview')
            and (not _related_rigs(obj) or rig in _related_rigs(obj))]
def find(scene,rig,name):return next((o for o in owned(scene,rig) if canonical(o)==name),None)
def marker_names():return list(templates()['profiles']['STANDARD']['attachments'])
def parent_bone(rig,name):
    entry=profile(rig)['attachments'][name];bone=entry['bone']
    if bone not in rig.data.bones:
        bone=templates()['profiles']['STANDARD']['attachments'][name]['bone']
    if bone not in rig.data.bones:
        from .controls import LIMBS
        settings=getattr(rig,'rbc_settings',None)
        for limb, names in LIMBS.items():
            if bone in names:
                mapped=getattr(settings,f'{limb}_{names.index(bone)}','')
                if mapped in rig.data.bones:
                    return mapped
        raise ValueError('Attachment '+name+' needs reference bone '+bone)
    return bone

def parent_keep_world(obj,rig,bone,world):
    obj.parent=rig;obj.parent_type='BONE';obj.parent_bone=bone
    bpy.context.view_layer.update();obj.matrix_world=world

def new_marker(scene, rig, name, collection=None):
    variant = 'advanced' if rig and 'HeadBase' in rig.data.bones else 'standard'
    path = Path(__file__).with_name('data') / f'attachment_{variant}.blend'
    key = f'{variant.upper()}_{name}'
    with bpy.data.libraries.load(str(path)) as (source, imported):
        if key not in source.objects:
            raise ValueError(f'Missing {name} in the {variant} attachment template')
        imported.objects = [key]
    marker = imported.objects[0]
    marker.name = name
    (collection or scene.collection).objects.link(marker)
    return marker


def target_rig(scene):
    if getattr(scene,'rbx_attachment_set',None):
        return None
    chosen=getattr(scene,'rbx_attachment_rig',None)
    return chosen if chosen else getattr(scene,'rbc_armature',None)


def template_marker_frame(rig, name, scale):
    local = Matrix(profile(rig)['attachments'][name]['local'])
    local.translation *= scale
    if name == 'Root_Att':
        local.translation = Vector((0, 0, 0))
    return rig.matrix_world @ rig.pose.bones[parent_bone(rig, name)].matrix @ local


def front_rotation(rig, mode, scale, current_front_marker=None):
    """Return a world-Z correction from the template or current chest marker."""
    if mode == 'TEMPLATE':
        return Matrix.Identity(4)
    if mode == 'AUTO':
        left = rig.data.bones.get('LeftUpperArm')
        right = rig.data.bones.get('RightUpperArm')
        if not left or not right:
            raise ValueError('Front direction could not be detected. Choose a front axis manually.')
        shoulder_line = rig.matrix_world.to_3x3() @ (right.head_local - left.head_local)
        target = Vector((0, 0, 1)).cross(shoulder_line)
    else:
        target = Vector({'POS_X': (1, 0, 0), 'NEG_X': (-1, 0, 0),
                         'POS_Y': (0, 1, 0), 'NEG_Y': (0, -1, 0)}[mode])
    chest = template_marker_frame(rig, 'BodyFront_Att', scale)
    back = template_marker_frame(rig, 'BodyBack_Att', scale)
    front = chest.translation - back.translation
    if current_front_marker is not None:
        front = current_front_marker.to_3x3() @ chest.to_3x3().inverted_safe() @ front
    front.z = 0
    if min(front.length, target.length) < 1e-6:
        raise ValueError('Front direction is ambiguous. Check the rig and chest attachment orientation.')
    angle = math.atan2(front.cross(target).z, front.dot(target))
    return Matrix.Rotation(angle, 4, 'Z')


def rotate_in_place(world, rotation):
    result = rotation @ world
    result.translation = world.translation
    return result


def level_marker_roll(world):
    """Keep the marker aim and align its local up with projected world up."""
    rotation = world.to_quaternion()
    aim = rotation @ Vector((0, 0, 1))
    up = rotation @ Vector((0, 1, 0))
    target = Vector((0, 0, 1))
    target -= aim * target.dot(aim)
    if target.length_squared < 1e-8:
        return world.copy()
    target.normalize()
    angle = math.atan2(aim.dot(up.cross(target)), up.dot(target))
    return rotate_in_place(world, Matrix.Rotation(angle, 4, aim))


def _setup(scene,reset=False):
    rig=target_rig(scene)
    if not rig:raise ValueError('Select your character or rig before starting attachment setup')
    values=profile(rig);scale=rig_height(rig)/max(values['height'],1e-6)
    names=marker_names();bindings={name:parent_bone(rig,name) for name in names}
    existing={}
    for obj in owned(scene,rig):
        name=canonical(obj)
        if name in existing:
            raise ValueError('Duplicate '+name+' on this rig')
        existing[name]=obj
    existing={name:existing.get(name) for name in names}
    for name,obj in existing.items():
        if obj and obj.type!='MESH':raise ValueError(name+' must be a mesh attachment marker, not '+obj.type)
    visibility={obj:(obj.hide_viewport,obj.hide_get()) for obj in existing.values() if obj}
    # Hidden markers can have unevaluated world matrices. Evaluate before binding.
    for obj in visibility:obj.hide_viewport=False;obj.hide_set(False)
    bpy.context.view_layer.update();result=[]
    try:
        rotation = front_rotation(rig, scene.rbx_attachment_front, scale) if reset or any(
            obj is None for obj in existing.values()) else Matrix.Identity(4)
        for name in names:
            obj=existing[name];new=obj is None
            if new:
                obj=new_marker(scene,rig,name)
            world=obj.matrix_world.copy()
            needs_binding=(new or reset or obj.parent!=rig or
                           obj.parent_type!='BONE' or obj.parent_bone!=bindings[name])
            if new or reset:
                world=rotate_in_place(template_marker_frame(rig,name,scale),rotation)
            if new:
                obj['rbx_attachment_name']=name
                obj['_rbx_suite_attachment']=True
            obj.show_in_front=True;obj.display_type='WIRE';obj.hide_render=True
            if needs_binding:parent_keep_world(obj,rig,bindings[name],world)
            result.append(obj)
        scene.rbx_attachment_markers=True
        return result
    finally:
        for obj,(disabled,hidden) in visibility.items():obj.hide_viewport=disabled;obj.hide_set(hidden)


def setup(scene,reset=False):
    global _busy
    previous=_busy;_busy=True
    try:return _setup(scene,reset)
    finally:_busy=previous

_busy=False;_matrices={};_handle=None;_front_handle=None;_jobs=queue.Queue();_generation=0;_pending=False;_error=''

def matrix_key(matrix):return tuple(float(v) for row in matrix for v in row)
@persistent
def sync_mirror(scene,depsgraph):
    from . import attachment_setup
    attachment_setup.sync(scene,depsgraph)


def draw_markers():
    from . import attachment_setup
    attachment_setup.draw_markers()


class RBXSUITE_OT_attachments_setup(bpy.types.Operator):
    bl_idname='rbx_suite.attachments_setup';bl_label='Create / Bind Attachments';bl_options={'REGISTER','UNDO'}
    reset:BoolProperty(default=False)
    def execute(self,context):
        try:setup(context.scene,self.reset)
        except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}
class RBXSUITE_OT_attachment_pick(bpy.types.Operator):
    bl_idname='rbx_suite.attachment_pick';bl_label='Place Attachment'
    name:StringProperty()
    def execute(self,context):
        rig=context.scene.rbc_armature;obj=find(context.scene,rig,self.name) if rig else None
        if not obj:return {'CANCELLED'}
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        for o in context.selected_objects:o.select_set(False)
        obj.hide_set(False);obj.select_set(True);context.view_layer.objects.active=obj
        if context.area and context.area.type=='VIEW_3D' and not bpy.app.background:bpy.ops.wm.tool_set_by_id(name='builtin.move')
        return {'FINISHED'}

class RBXSUITE_PG_catalog(bpy.types.PropertyGroup):
    asset_id:StringProperty();attachment:StringProperty();gear:BoolProperty(default=False);root:PointerProperty(type=bpy.types.Object)
    scale:FloatProperty(default=1,options={'HIDDEN'}) # legacy storage, ignored by native-size previews
class RBXSUITE_UL_catalog(bpy.types.UIList):
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):layout.label(text=item.name,icon='ASSET_MANAGER')
    def filter_items(self,context,data,propname):
        from .attachment_setup import allowed_names
        allowed=allowed_names(context.scene)
        return [self.bitflag_filter_item if any(compatible(item,point) for point in allowed) else 0 for item in getattr(data,propname)],[]

SEEDS=[('Classic ROBLOX Fedora','1029025','Hat_Att'),('ROBLOX Girl Hair','48474294','Hair_Att'),('Crimson Winter Scarf','99860652','Neck_Att'),('Totally Loaded Backpack','501965064','BodyBack_Att'),('Spider Shoulder Friend','64485985','LeftCollar_Att'),('Snake Eyes','19380685','FaceFront_Att')]
def cache_dir():return Path(bpy.utils.user_resource('DATAFILES',path='roblox_avatar_suite/catalog',create=True))

ADDITIONAL_SEEDS=[
    ('Face Mask','14205126050','FaceCenter_Att'),
    ('Cool Crab Shoulder Friend','915185141','RightCollar_Att'),
    ('Left Shoulder Spikes of Darkness','4571966232','LeftShoulder_Att'),
    ('Right Shoulder Spikes of Darkness','4571967579','RightShoulder_Att'),
    ('Black Vest v2.0','17478519936','BodyFront_Att'),
    ('Belt','13838693969','WaistCenter_Att'),
    ('Walkie Talkie - Blue','117496321492825','WaistFront_Att'),
    ('Tail','14687177103','WaistBack_Att'),
    ('Gravity Coil (Gear)','16688968','RightGrip_Att'),
]
GRIP_SEEDS=[('Blue Stratobloxxer (Gear)','12504077','RightGrip_Att')]
SEEDS=SEEDS+ADDITIONAL_SEEDS+GRIP_SEEDS
DEFAULT_GEAR_IDS={'16688968','12504077'}

_card_properties={}


def item_title(name):return name.strip().rstrip('.').rstrip()


def ensure_card(entry):
    aid=entry.asset_id
    if not aid.isdigit():return None
    title=item_title(entry.name);key='rbx_item_card_'+aid
    if _card_properties.get(aid)==(key,title):return key
    def get_card(scene):
        entry=selected_entry(scene)
        return bool(entry and entry.asset_id==aid)
    def set_card(scene,value):
        # A card selects an item; clicking it again never clears the selection.
        index=next((i for i,e in enumerate(scene.rbx_catalog_items) if e.asset_id==aid),-1)
        if index>=0:scene.rbx_catalog_index=index
    setattr(bpy.types.Scene,key,BoolProperty(name=title,description='',get=get_card,set=set_card,options=set()))
    _card_properties[aid]=(key,title)
    return key


def card_property(entry):
    record=_card_properties.get(entry.asset_id)
    return record[0] if record else None


def upsert_entry(scene,data):
    entry=next((e for e in scene.rbx_catalog_items if e.asset_id==data['asset_id']),None)
    if entry is None:entry=scene.rbx_catalog_items.add();entry.asset_id=data['asset_id']
    if entry.root and entry.attachment!=data['attachment']:
        remove_preview(entry.root);entry.root=None
    entry.name=data['name'];entry.attachment=data['attachment'];entry.scale=1
    entry.gear=data.get('gear',entry.gear or entry.asset_id in DEFAULT_GEAR_IDS)
    ensure_card(entry)
    return entry


def grip_uses_spike(obj):
    if canonical(obj) not in GRIP_POINTS or obj.type!='MESH':
        return False
    if not obj.data.vertices:
        return False
    # The template grip is a sphere with a narrow spike on local +Z.
    vertices = obj.data.vertices
    width = max(max(abs(v.co.x),abs(v.co.y)) for v in vertices)
    return width > 0 and max(v.co.z for v in vertices) > 3*width


def grip_pitch(obj, spiked):
    if canonical(obj) not in GRIP_POINTS:
        return 0.0
    # Retain corrections saved by 2.9.6. Suite spike markers point along the
    # gear's length, which the Studio gear previews author along attachment Y.
    saved = obj.get(GRIP_PITCH)
    if saved is not None:
        return saved
    if obj.get('_rbx_suite_attachment') and spiked:
        return -math.pi / 2
    return 0.0


def accessory_marker_frame(obj, world):
    spiked = grip_uses_spike(obj)
    if spiked:
        world = world @ Matrix.Diagonal((-1,1,-1,1))
    pitch = grip_pitch(obj, spiked)
    if pitch:
        axis = world.to_quaternion() @ Vector((1, 0, 0))
        return rotate_in_place(world, Matrix.Rotation(pitch, 4, axis))
    return world


def studio_export_frame(world,global_matrix):
    """Compensate caged-body _Att conversion (Studio Front/Top import).

    Measured with Studio 0.745: marker orientations are converted with a
    Y-axis reflection on each side, independently of positional axis conversion.
    Encode the frame that reproduces the preview's rigid attachment alignment.
    Only private export copies call this; never change source markers.
    """
    reflect=Matrix.Diagonal((1,-1,1,1))
    forward=Matrix.Rotation(math.pi,4,'Y')@global_matrix.to_quaternion().to_matrix().to_4x4()
    rotation=world.to_quaternion().normalized().to_matrix().to_4x4()
    result=reflect@forward@rotation@reflect
    result.translation=world.translation
    return result


_preview_linear={}
_preview_used={}

def restore_face_mask_material(root):
    if root.get('_rbx_catalog_id') != '14205126050':
        return
    # This mask ships with a blank transparent placeholder, but the Handle
    # itself is opaque. Keep the mesh visible in the Blender preview.
    for child in root.children:
        if child.type != 'MESH':
            continue
        for material in child.data.materials:
            if not material or not material.use_nodes:
                continue
            nodes = material.node_tree
            shader = nodes.nodes.get('Principled BSDF')
            if not shader:
                continue
            alpha = shader.inputs['Alpha']
            if not alpha.is_linked:
                continue
            texture = alpha.links[0].from_node
            if texture.type != 'TEX_IMAGE' or not texture.image:
                continue
            if Path(texture.image.filepath).name != '14203313474.asset':
                continue
            nodes.links.remove(alpha.links[0])
            color = shader.inputs['Base Color']
            for link in list(color.links):
                nodes.links.remove(link)
            color.default_value = (0.025, 0.025, 0.025, 1.0)


def update_preview_root(root):
    if not root or not root.parent:return
    linear=tuple(float(v) for row in root.parent.matrix_world.to_3x3() for v in row)
    linear += (root.parent.get(GRIP_PITCH),)
    if _preview_linear.get(root.as_pointer())==linear:return
    _preview_linear[root.as_pointer()]=linear
    if '_rbx_catalog_anchor' not in root:
        if '_rbx_catalog_matrix' not in root:return
        old=Matrix(json.loads(root['_rbx_catalog_matrix']));scale=sum(abs(v) for v in old.to_scale())/3
        if scale<1e-8:return
        root['_rbx_catalog_anchor']=json.dumps([list(row) for row in Matrix.Diagonal((1/scale,1/scale,1/scale,1))@old])
    if root.get('_rbx_catalog_frame_version',1)<2:
        correction=Matrix.Rotation(-math.pi/2,4,'X')@Matrix(json.loads(root['_rbx_catalog_anchor']))
        root['_rbx_catalog_anchor']=json.dumps([list(row) for row in correction]);root['_rbx_catalog_frame_version']=2
    target=root.parent;world=target.matrix_world
    attachment_world=accessory_marker_frame(target,world)
    rigid=attachment_world.to_quaternion().normalized().to_matrix().to_4x4()
    rigid.translation=attachment_world.translation
    basis=world.inverted_safe()@rigid@Matrix(json.loads(root['_rbx_catalog_anchor']))
    if max(abs(root.matrix_basis[i][j]-basis[i][j]) for i in range(4) for j in range(4))>1e-6:root.matrix_basis=basis


def _build_accessory(scene,data):
    rig=target_rig(scene)
    entry=upsert_entry(scene,data)
    point=preview_point(scene,entry)
    if point is None:
        raise ValueError('This item does not fit the selected attachment')
    target=find(scene,rig,point)
    if not target and rig:setup(scene);target=find(scene,rig,point)
    if not target:raise ValueError('Missing attachment '+point)
    if entry.root:
        remove_preview(entry.root)
        entry.root=None
    mirrored=point=='LeftGrip_Att' and entry.attachment=='RightGrip_Att' and (entry.gear or entry.asset_id in DEFAULT_GEAR_IDS)
    # Keep a single equipped accessory, including across different attachment types.
    root=bpy.data.objects.new('_RBX Catalog '+data['name'],None);scene.collection.objects.link(root);root['_rbx_accessory_preview']=True;root.hide_select=True;root.parent=target
    axis=Matrix.Rotation(math.pi/2,4,'X');root.matrix_parent_inverse=Matrix.Identity(4)
    anchor=Matrix(data['frame']).inverted()@axis.inverted()
    root['_rbx_catalog_frame_version']=2
    root['_rbx_catalog_anchor']=json.dumps([list(row) for row in anchor]);update_preview_root(root)
    for part in data['parts']:
        geo=part['geometry'];mesh=bpy.data.meshes.new('Roblox Preview Mesh');transform=axis@Matrix(part['frame'])
        faces=geo['faces']
        if mirrored:
            # Reflect in grip coordinates and preserve outward winding.
            transform=anchor.inverted()@Matrix.Diagonal((-1,1,1,1))@anchor@transform
            faces=[tuple(reversed(face)) for face in faces]
        mesh.from_pydata([transform@Vector(v) for v in geo['vertices']],[],faces);mesh.update()
        uv=mesh.uv_layers.new(name='UVMap')
        for poly in mesh.polygons:
            poly.use_smooth=True
            for loop in poly.loop_indices:uv.data[loop].uv=geo['uvs'][mesh.loops[loop].vertex_index]
        if geo.get('normals'):
            normals=[(transform.to_3x3()@Vector(n)).normalized() for n in geo['normals']]
            mesh.normals_split_custom_set_from_vertices(normals)
        obj=bpy.data.objects.new('_RBX Preview '+data['name'],mesh);scene.collection.objects.link(obj);obj.parent=root;obj['_rbx_accessory_preview']=True;obj.hide_render=True;obj.hide_select=True
        mat=bpy.data.materials.new('_RBX Catalog Material');mat.use_nodes=True
        if part['texture']:
            previous_images=set(bpy.data.images);image=bpy.data.images.load(part['texture'],check_existing=True)
            if image not in previous_images:image['_rbx_catalog_image']=True
            node=mat.node_tree.nodes.new('ShaderNodeTexImage');node.image=image;shader=mat.node_tree.nodes.get('Principled BSDF');mat.node_tree.links.new(node.outputs['Color'],shader.inputs['Base Color']);mat.node_tree.links.new(node.outputs['Alpha'],shader.inputs['Alpha'])
        mesh.materials.append(mat)
    root['_rbx_catalog_id']=data['asset_id'];root['_rbx_catalog_matrix']=json.dumps([list(row) for row in root.matrix_basis]);entry.root=root;update_preview_root(root)
    restore_face_mask_material(root)
    scene.rbx_catalog_index=list(scene.rbx_catalog_items).index(entry)
    trim_preview_cache(scene)
    set_item_visibility(scene,None)
    return root

def show_accessory(scene,data):
    before=set(scene.objects)
    try:return _build_accessory(scene,data)
    except Exception:
        for obj in list(scene.objects):
            if obj not in before and obj.type=='EMPTY' and obj.get('_rbx_accessory_preview'):
                remove_preview(obj)
        raise


def remove_preview(root):
    _preview_linear.pop(root.as_pointer(),None);_preview_used.pop(root.as_pointer(),None)
    children=list(root.children_recursive)+[root]
    for obj in reversed(children):
        mesh=obj.data if obj.type=='MESH' else None;materials=list(mesh.materials) if mesh else []
        images={node.image for material in materials if material and material.use_nodes for node in material.node_tree.nodes if node.type=='TEX_IMAGE' and node.image}
        bpy.data.objects.remove(obj,do_unlink=True)
        if mesh and not mesh.users:bpy.data.meshes.remove(mesh)
        for material in materials:
            if material and not material.users and material.name.startswith('_RBX Catalog'):bpy.data.materials.remove(material)
        for image in images:
            if image.get('_rbx_catalog_image') and not image.users:bpy.data.images.remove(image)

_wanted={}
_selecting=False


def selected_entry(scene):
    index=scene.rbx_catalog_index
    return scene.rbx_catalog_items[index] if 0<=index<len(scene.rbx_catalog_items) else None


def compatible(entry, point):
    return entry.attachment==point or (
        point=='LeftGrip_Att' and entry.attachment=='RightGrip_Att'
        and (entry.gear or entry.asset_id in DEFAULT_GEAR_IDS)
    )


def preview_point(scene, entry):
    from .attachment_setup import allowed_names
    return next((point for point in allowed_names(scene) if compatible(entry,point)),None)


def ensure_selection(scene):
    global _selecting
    if not scene.rbx_catalog_show:return selected_entry(scene)
    entry=selected_entry(scene)
    if entry and preview_point(scene,entry):return entry
    index=next((i for i,e in enumerate(scene.rbx_catalog_items) if preview_point(scene,e)),-1)
    if index!=scene.rbx_catalog_index:
        _selecting=True
        try:scene.rbx_catalog_index=index
        finally:_selecting=False
    return selected_entry(scene)


def filtered_library(scene):
    from .attachment_setup import allowed_names
    kind=scene.rbx_catalog_filter
    allowed=allowed_names(scene) if kind=='CURRENT' else None if kind=='ALL' else {kind}
    return [e for e in scene.rbx_catalog_items if allowed is None or any(compatible(e,point) for point in allowed)]

def preview_scope(scene):
    collection = getattr(scene,'rbx_attachment_set',None)
    if collection:
        return 'SET:'+collection.name
    rig = target_rig(scene)
    return rig.name if rig else ''


def request_selected(scene):
    """Queue the latest visible selection; stale downloads never equip an old card."""
    global _pending,_error
    entry=ensure_selection(scene);rig=target_rig(scene)
    point=preview_point(scene,entry) if entry else None
    scope=preview_scope(scene)
    if not scene.rbx_catalog_show or not point or not scope:
        _wanted.pop(scene.name,None);return
    _wanted[scene.name]=(entry.asset_id,scope)
    if entry.root and entry.root.parent!=find(scene,rig,point):
        remove_preview(entry.root);entry.root=None
    if entry.root:
        apply_item_visibility(scene);return
    if _pending:return
    _pending=True;_error=''
    threading.Thread(target=download_worker,args=(int(entry.asset_id),cache_dir(),'',scene.name,_generation,bpy.app.online_access,scope),daemon=True).start()


def trim_preview_cache(scene):
    selected=selected_entry(scene)
    if selected and selected.root:_preview_used[selected.root.as_pointer()]=time.monotonic()
    cached=sorted((e for e in scene.rbx_catalog_items if e.root and e!=selected),key=lambda e:_preview_used.get(e.root.as_pointer(),0))
    while len(cached)>3:
        entry=cached.pop(0);remove_preview(entry.root);entry.root=None


def selected_changed(scene,context):
    if _selecting:return
    entry=ensure_selection(scene)
    trim_preview_cache(scene)
    apply_item_visibility(scene)
    request_selected(scene)


def download_worker(aid,folder,key,scene_name,generation,allow_network=True,rig_name=''):
    try:
        from .catalog_io import load_accessory
        from .roblox_auth import delivery_credential
        key=delivery_credential() if allow_network else ''
        value=load_accessory(aid,folder,key,allow_network);_jobs.put((generation,scene_name,value,'',rig_name))
    except Exception as exc:_jobs.put((generation,scene_name,{'asset_id':str(aid)},str(exc),rig_name))

def tick():
    global _pending,_error
    finish_batches()
    while not _jobs.empty():
        generation,name,data,error,rig_name=_jobs.get()
        if generation!=_generation:continue
        _pending=False;_error=error
        if not error:
            scene=bpy.data.scenes.get(name)
            if scene:
                try:
                    entry=upsert_entry(scene,data)
                    if scene.rbx_catalog_show and _wanted.get(scene.name)==(data['asset_id'],rig_name) and preview_scope(scene)==rig_name and preview_point(scene,entry):show_accessory(scene,data)
                    else:
                        _error=''
                        ensure_selection(scene);apply_item_visibility(scene);request_selected(scene)
                except Exception as exc:_error=str(exc)
        # Drain the latest selection after the old request, even if the old one failed.
        for scene_name,(aid,wanted_rig) in list(_wanted.items()):
            if _pending:break
            if scene_name==name and data and aid==data.get('asset_id'):continue
            queued_scene=bpy.data.scenes.get(scene_name)
            if queued_scene:request_selected(queued_scene)
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':area.tag_redraw()
    return .2
_batch_pending=False
_batch_generation=0
_batch_jobs=queue.Queue()


def parse_item_ids(value):
    from .catalog_io import asset_id
    values=[]
    for token in re.split(r'[\s,]+',value.strip()):
        if not token:continue
        aid=asset_id(token)
        if aid<=0:raise ValueError('Item IDs must be positive numbers')
        if aid not in values:values.append(aid)
    if not values:raise ValueError('Enter at least one Roblox item URL or ID')
    if len(values)>20:raise ValueError('Add up to 20 items at a time')
    return values


def batch_worker(ids,folder,scene_name,generation,online):
    from .catalog_io import load_accessory
    from .roblox_auth import delivery_credential
    results=[]
    for aid in ids:
        try:
            credential=delivery_credential() if online else ''
            data=load_accessory(aid,folder,credential,online)
            results.append({'data':data,'id':str(aid)})
        except Exception as exc:results.append({'id':str(aid),'error':str(exc)})
    _batch_jobs.put((generation,scene_name,results))


def finish_batches():
    global _batch_pending
    while not _batch_jobs.empty():
        generation,name,results=_batch_jobs.get()
        if generation!=_batch_generation:continue
        _batch_pending=False;scene=bpy.data.scenes.get(name)
        if scene is None:continue
        summary=[]
        for result in results:
            if 'data' in result:
                entry=upsert_entry(scene,result['data'])
                summary.append({'id':entry.asset_id,'name':entry.name})
            else:summary.append(result)
        ensure_selection(scene);apply_item_visibility(scene);request_selected(scene)
        if not bpy.app.background:
            try:bpy.ops.rbx_suite.catalog_results('INVOKE_DEFAULT',items=json.dumps(summary))
            except RuntimeError:pass
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':area.tag_redraw()


class RBXSUITE_OT_add_catalog_items(bpy.types.Operator):
    bl_idname='rbx_suite.add_catalog_items';bl_label='Add Roblox Items'
    bl_description='Add Roblox item URLs or IDs, separated by spaces or commas'
    values:StringProperty(name='URLs / IDs',options={'SKIP_SAVE'})
    def invoke(self,context,event):return context.window_manager.invoke_props_dialog(self,width=420)
    def draw(self,context):
        self.layout.prop(self,'values',text='URLs / IDs')
        self.layout.label(text='Separate multiple items with spaces or commas')
    def execute(self,context):
        global _batch_pending
        if _batch_pending:self.report({'INFO'},'Items are already being added');return {'CANCELLED'}
        try:ids=parse_item_ids(self.values)
        except ValueError as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        _batch_pending=True
        threading.Thread(target=batch_worker,args=(ids,cache_dir(),context.scene.name,_batch_generation,bpy.app.online_access),daemon=True).start()
        return {'FINISHED'}


class RBXSUITE_OT_catalog_results(bpy.types.Operator):
    bl_idname='rbx_suite.catalog_results';bl_label='Added Roblox Items'
    items:StringProperty(options={'HIDDEN','SKIP_SAVE'})
    def invoke(self,context,event):return context.window_manager.invoke_props_dialog(self,width=420)
    def draw(self,context):
        from . import catalog_thumbnails
        import textwrap
        for item in json.loads(self.items):
            row=self.layout.row();icon=catalog_thumbnails.icon(item['id'])
            if icon:row.template_icon(icon_value=icon,scale=3.)
            else:
                image=row.column();image.scale_y=3.;image.label(text='',icon='IMAGE_DATA')
            col=row.column()
            for line in textwrap.wrap(item.get('name','Item '+item['id']),42):col.label(text=line)
            if 'error' in item:
                for line in textwrap.wrap(item['error'],48):col.label(text=line)
                retry=col.row();retry.enabled=not _batch_pending;retry.operator_context='EXEC_DEFAULT'
                retry.operator('rbx_suite.add_catalog_items',text='Retry',icon='FILE_REFRESH').values=item['id']
    def execute(self,context):return {'FINISHED'}


class RBXSUITE_OT_manage_catalog(bpy.types.Operator):
    bl_idname='rbx_suite.manage_catalog';bl_label='Manage Items'
    bl_description='Add Roblox items or remove individual items from your library'
    def invoke(self,context,event):return context.window_manager.invoke_popup(self,width=340)
    def draw(self,context):
        from . import catalog_thumbnails
        import textwrap
        layout=self.layout
        row=layout.row();row.enabled=not _batch_pending
        row.operator('rbx_suite.add_catalog_items',text='Add Items',icon='ADD')
        layout.prop(context.scene,'rbx_catalog_filter',text='Show')
        entries=filtered_library(context.scene)
        if not entries:layout.label(text='No items match this filter')
        for entry in entries:
            row=layout.row(align=True)
            icon=catalog_thumbnails.icon(entry.asset_id)
            if icon:row.template_icon(icon_value=icon,scale=2.)
            else:
                image=row.column();image.scale_y=2.;image.label(text='',icon='IMAGE_DATA')
            col=row.column(align=True)
            for line in textwrap.wrap(entry.name,30):col.label(text=line)
            if entry.asset_id.isascii() and entry.asset_id.isdecimal():
                row.operator('wm.url_open',text='',icon='URL').url='https://www.roblox.com/catalog/'+entry.asset_id
            button=row.operator('rbx_suite.remove_catalog_item',text='',icon='X');button.asset_id=entry.asset_id
    def execute(self,context):return {'FINISHED'}


class RBXSUITE_OT_remove_catalog_item(bpy.types.Operator):
    bl_idname='rbx_suite.remove_catalog_item';bl_label='Remove Item'
    bl_description='Remove this item from the library'
    asset_id:StringProperty(options={'SKIP_SAVE'})
    @classmethod
    def description(cls,context,properties):
        entry=next((e for e in context.scene.rbx_catalog_items if e.asset_id==properties.asset_id),None)
        return 'Remove '+entry.name+' from the library' if entry else cls.bl_description
    def execute(self,context):
        global _pending,_generation
        scene=context.scene;selected=selected_entry(scene);selected_id=selected.asset_id if selected else ''
        index=next((i for i,e in enumerate(scene.rbx_catalog_items) if e.asset_id==self.asset_id),-1)
        if index<0:return {'CANCELLED'}
        entry=scene.rbx_catalog_items[index]
        if entry.root:remove_preview(entry.root);entry.root=None
        if _wanted.get(scene.name,('',))[0]==self.asset_id:
            _wanted.pop(scene.name,None)
            if _pending:_generation+=1;_pending=False
        scene.rbx_catalog_items.remove(index)
        scene.rbx_catalog_index=next((i for i,e in enumerate(scene.rbx_catalog_items) if e.asset_id==selected_id),-1)
        apply_item_visibility(scene);request_selected(scene)
        return {'FINISHED'}

class RBXSUITE_OT_catalog(bpy.types.Operator):
    bl_idname='rbx_suite.catalog';bl_label='Show Roblox Item';bl_description='Download a real rigid Roblox accessory from its catalog URL or ID, cache it automatically, and align its attachment'
    action:EnumProperty(items=[('SHOW','Show',''),('ADD','Add',''),('HIDE','Hide',''),('REMOVE','Remove','')],default='SHOW')
    index:IntProperty(default=-1,options={'SKIP_SAVE'})
    @classmethod
    def description(cls,context,properties):
        scene=getattr(context,'scene',None)
        index=properties.index
        if properties.action=='SHOW' and scene and 0<=index<len(scene.rbx_catalog_items):
            return scene.rbx_catalog_items[index].name
        return cls.bl_description
    def execute(self,context):
        global _pending,_error,_generation
        s=context.scene
        if self.index>=0:s.rbx_catalog_index=self.index
        entry=s.rbx_catalog_items[s.rbx_catalog_index] if 0<=s.rbx_catalog_index<len(s.rbx_catalog_items) else None
        if self.action in ('HIDE','REMOVE'):
            if not entry:return {'CANCELLED'}
            if entry.root:remove_preview(entry.root);entry.root=None
            if self.action=='REMOVE':
                if _pending:_generation+=1;_pending=False
                s.rbx_catalog_items.remove(s.rbx_catalog_index)
                s.rbx_catalog_index=min(s.rbx_catalog_index,len(s.rbx_catalog_items)-1)
                request_selected(s)
            return {'FINISHED'}
        if self.action=='SHOW':
            if not entry or not preview_point(s,entry):self.report({'INFO'},'Select the matching attachment point first');return {'CANCELLED'}
            request_selected(s);return {'FINISHED'}
        if _pending:self.report({'INFO'},'An item is still downloading');return {'CANCELLED'}
        value=s.rbx_catalog_link if self.action=='ADD' else entry.asset_id if entry else ''
        try:
            from .catalog_io import asset_id
            aid=asset_id(value)
        except ValueError as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        _wanted[s.name]=(str(aid),preview_scope(s))
        _pending=True;_error='';folder=cache_dir();threading.Thread(target=download_worker,args=(aid,folder,'',s.name,_generation,bpy.app.online_access,preview_scope(s)),daemon=True).start()
        return {'FINISHED'}

class RBXSUITE_PT_attachments(bpy.types.Panel):
    bl_label='Attachments';bl_idname='RBXSUITE_PT_attachments';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Roblox';bl_order=2;bl_options={'DEFAULT_CLOSED'}
    def draw_header(self,context):self.layout.label(text='',icon='EMPTY_AXIS')
    def draw(self,context):
        from . import attachment_setup
        attachment_setup.draw(self.layout,context)

@persistent
def initialize(*args):
    if not hasattr(bpy.data,'scenes'):return .1
    from . import catalog_io
    catalog_folder=cache_dir()
    _preview_linear.clear();_preview_used.clear()
    for scene in bpy.data.scenes:
        for entry in scene.rbx_catalog_items:
            entry.scale=1
            if not entry.gear and entry.attachment=='RightGrip_Att' and entry.asset_id.isascii() and entry.asset_id.isdecimal():
                try:
                    if entry.asset_id in DEFAULT_GEAR_IDS:
                        entry.gear=True
                    else:
                        model=catalog_io.model((catalog_folder/(entry.asset_id+'.asset')).read_bytes())
                        entry.gear=catalog_io.accessory_handle(model)[2]['class']=='Tool'
                except (OSError, ValueError, KeyError, StopIteration, UnicodeError):
                    pass
            ensure_card(entry)
            if entry.root:
                restore_face_mask_material(entry.root)
                update_preview_root(entry.root)
        from .attachment_setup import remember_session, show_attachment_collection
        remember_session(scene)
        if not scene.rbx_attachment_setup_active and not scene.rbx_attachment_markers:
            show_attachment_collection(scene, False)
        selected_changed(scene,None)
        revision=scene.get('_rbx_catalog_seed_revision',0)
        if not scene.rbx_catalog_items:
            seeds=SEEDS
        elif revision<2:
            seeds=ADDITIONAL_SEEDS+GRIP_SEEDS
        elif revision<3:
            seeds=GRIP_SEEDS
        else:
            seeds=[]
        existing={e.asset_id for e in scene.rbx_catalog_items}
        for name,aid,attachment in seeds:
            if aid in existing:continue
            item=scene.rbx_catalog_items.add();item.name=name;item.asset_id=aid;item.attachment=attachment
            item.gear=aid in DEFAULT_GEAR_IDS
            ensure_card(item)
        scene['_rbx_catalog_seed_revision']=3
        if seeds:
            ensure_selection(scene);apply_item_visibility(scene);request_selected(scene)
    return None
def apply_item_visibility(scene):
    selected=selected_entry(scene);rig=target_rig(scene)
    for entry in scene.rbx_catalog_items:
        point=preview_point(scene,entry) if entry==selected else None
        hidden=not scene.rbx_catalog_show or not point
        if entry.root:
            hidden=hidden or entry.root.parent is None or canonical(entry.root.parent)!=point or entry.root.parent!=find(scene,rig,point)
            if not hidden:update_preview_root(entry.root)
            for obj in [entry.root]+list(entry.root.children_recursive):
                if obj.hide_get()!=hidden:obj.hide_set(hidden)


def set_item_visibility(scene,context):
    ensure_selection(scene)
    apply_item_visibility(scene)
    request_selected(scene)

_api_key=''
def get_key(self):return _api_key
def set_key(self,value):
    global _api_key
    _api_key=value

CLASSES=(RBXSUITE_OT_attachments_setup,RBXSUITE_OT_attachment_pick,RBXSUITE_PG_catalog,RBXSUITE_UL_catalog,RBXSUITE_OT_catalog,RBXSUITE_OT_add_catalog_items,RBXSUITE_OT_catalog_results,RBXSUITE_OT_manage_catalog,RBXSUITE_OT_remove_catalog_item,RBXSUITE_PT_attachments)
def register():
    global _handle,_front_handle
    for cls in CLASSES:bpy.utils.register_class(cls)
    for name,prop in {'rbx_catalog_show':BoolProperty(name='Show Items',default=True,update=set_item_visibility,options=set()),'rbx_attachment_markers':BoolProperty(default=False),'rbx_attachment_mirror':BoolProperty(default=True),'rbx_catalog_items':CollectionProperty(type=RBXSUITE_PG_catalog),'rbx_catalog_index':IntProperty(default=-1,min=-1,update=selected_changed,options=set()),'rbx_catalog_link':StringProperty(),'rbx_catalog_api_key':StringProperty(subtype='PASSWORD',get=get_key,set=set_key)}.items():setattr(bpy.types.Scene,name,prop)
    from . import attachment_setup
    choices=[('CURRENT','Current Type','Items for the current attachment'),('ALL','All Types','Show the whole library')]+[(name,attachment_setup.LABELS[name],'Items for this attachment type') for name in attachment_setup.ORDER if name!='Root_Att']
    bpy.types.Scene.rbx_catalog_filter=EnumProperty(name='Accessory Type',items=choices,default='CURRENT')
    attachment_setup.register()
    from . import catalog_thumbnails,roblox_auth,catalog_io
    catalog_io.configure_decoder()
    catalog_thumbnails.register();roblox_auth.register()
    bpy.app.timers.register(initialize,first_interval=0.);bpy.app.timers.register(tick,first_interval=.2,persistent=True)
    bpy.app.handlers.load_post.append(initialize);bpy.app.handlers.depsgraph_update_post.append(sync_mirror)
    if not bpy.app.background:
        _handle=bpy.types.SpaceView3D.draw_handler_add(draw_markers,(),'WINDOW','POST_PIXEL')
        _front_handle=bpy.types.SpaceView3D.draw_handler_add(attachment_setup.draw_front_arrow,(),'WINDOW','POST_VIEW')
def unregister():
    global _handle,_front_handle,_generation,_pending,_api_key,_batch_pending,_batch_generation
    from . import attachment_setup
    attachment_setup.unregister()
    from . import catalog_thumbnails,roblox_auth
    catalog_thumbnails.unregister();roblox_auth.unregister()
    _api_key=''
    _generation+=1;_pending=False;_batch_pending=False;_batch_generation+=1
    for fn in (initialize,tick):
        if bpy.app.timers.is_registered(fn):bpy.app.timers.unregister(fn)
    for handlers,fn in ((bpy.app.handlers.load_post,initialize),(bpy.app.handlers.depsgraph_update_post,sync_mirror)):
        if fn in handlers:handlers.remove(fn)
    if _handle is not None:bpy.types.SpaceView3D.draw_handler_remove(_handle,'WINDOW');_handle=None
    if _front_handle is not None:bpy.types.SpaceView3D.draw_handler_remove(_front_handle,'WINDOW');_front_handle=None
    for name in ('rbx_catalog_filter','rbx_catalog_show','rbx_attachment_markers','rbx_attachment_mirror','rbx_catalog_items','rbx_catalog_index','rbx_catalog_link','rbx_catalog_api_key'):
        if hasattr(bpy.types.Scene,name):delattr(bpy.types.Scene,name)
    for key,title in list(_card_properties.values()):
        if hasattr(bpy.types.Scene,key):delattr(bpy.types.Scene,key)
    _card_properties.clear()
    for cls in reversed(CLASSES):
        if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)
    _matrices.clear();_wanted.clear();_preview_linear.clear();_preview_used.clear()
