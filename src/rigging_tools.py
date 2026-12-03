"""Explicit mapping refresh, shape mirroring, and Tool-tab pose settings."""
import bpy,json,re
from mathutils import Matrix,Vector

class RBC_OT_refresh_mapping(bpy.types.Operator):
    bl_idname='rbc.refresh_mapping';bl_label='Refresh Bone List';bl_options={'REGISTER','UNDO'}
    bl_description='Include added reference bones and remove deleted bones, preserving your assignments and Edit Mode'
    def execute(self,context):
        from .controls import selected_rig
        from .controls.v4 import sync_rows
        obj=selected_rig(context)
        if not obj:return {'CANCELLED'}
        sync_rows(obj);return {'FINISHED'}

def counterpart(obj,name):
    possibilities=[]
    for a,b in [('Left','Right'),('left','right'),('.L','.R'),('_L','_R'),('- L','- R'),(' L',' R')]:
        if a in name:possibilities.append(name.replace(a,b))
        if b in name:possibilities.append(name.replace(b,a))
    matches=[n for n in dict.fromkeys(possibilities) if n in obj.pose.bones and obj.pose.bones[n].custom_shape]
    if len(matches)!=1:raise ValueError('Select a controller shape with one matching left/right controller')
    return obj.pose.bones[matches[0]]

def shape_matrix(pb):
    bone=pb.custom_shape_transform or pb
    scale=Vector(pb.custom_shape_scale_xyz)
    if pb.use_custom_shape_bone_size:scale*=pb.length
    return bone.bone.matrix_local@Matrix.Translation(pb.custom_shape_translation)@pb.custom_shape_rotation_euler.to_matrix().to_4x4()@Matrix.Diagonal((*scale,1))

def mirror_shape(obj,p):
    if not p or not p.custom_shape or not p.name.startswith('RBC_C_'):raise ValueError('Select a controller bone with a custom shape')
    target=counterpart(obj,p.name)
    if 'shape_size' in p and 'shape_size' in target:
        target['shape_size']=p['shape_size'];obj.update_tag();bpy.context.view_layer.update()
    transform=shape_matrix(target).inverted()@Matrix.Diagonal((-1,1,1,1))@shape_matrix(p)
    mesh=p.custom_shape.data.copy();mesh.name='RBC Mirrored '+target.name
    for vertex in mesh.vertices:vertex.co=transform@vertex.co
    # Reversed winding keeps any solid custom-shape faces correctly oriented.
    if mesh.polygons:
        import bmesh
        bm=bmesh.new();bm.from_mesh(mesh);bmesh.ops.reverse_faces(bm,faces=list(bm.faces));bm.to_mesh(mesh);bm.free()
    shape=bpy.data.objects.new('RBC Shape '+obj.name+' '+target.name,mesh)
    shape['rbc_shape_owner']=obj.name;shape['rbc_customized']=True;shape.use_fake_user=True;shape.hide_render=True;shape.display_type='WIRE'
    previous=target.custom_shape;target.custom_shape=shape
    # Shape-size drivers are equal on the pair, so mirroring stays symmetric.
    data=json.loads(obj['rbc_manifest']);data['shape_objects']=[b.custom_shape.name for b in obj.pose.bones if b.name.startswith('RBC_C_') and b.custom_shape];obj['rbc_manifest']=json.dumps(data)
    if previous and previous!=p.custom_shape and previous.get('rbc_shape_owner')==obj.name and previous.users<=1:
        oldmesh=previous.data;bpy.data.objects.remove(previous,do_unlink=True)
        if not oldmesh.users:bpy.data.meshes.remove(oldmesh)
    return target.name

class RBC_OT_mirror_shape(bpy.types.Operator):
    bl_idname='rbc.mirror_shape';bl_label='Mirror Controller Shape';bl_options={'REGISTER','UNDO'}
    bl_description='Mirror the active controller shape across rig X to its matching left/right controller; source is unchanged'
    def execute(self,context):
        from .controls import selected_rig
        obj=selected_rig(context)
        try:name=mirror_shape(obj,context.active_pose_bone)
        except (ValueError,RuntimeError) as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.report({'INFO'},'Mirrored shape to '+name);return {'FINISHED'}

def draw_settings(layout,context,visibility=True):
    from .controls import ctl
    from .controls.v2 import limb_for
    obj=context.object;p=context.active_pose_bone;l=layout
    from . import pose_preview
    l.enabled=not pose_preview.running()
    l.use_property_split=True;l.use_property_decorate=False
    from .controls.maintenance import view_flags
    if visibility:
        controllers,reference=view_flags(obj)
        box=l.box();box.label(text='Bone Visibility')
        row=box.column(align=True)
        row.operator('rbx_suite.rig_view',text='Controller Bones',depress=controllers).original=False
        row.operator('rbx_suite.rig_view',text='Reference Bones',depress=reference).original=True
    limb=limb_for(obj,p)
    if limb:
        l.operator('rbc.toggle',text='Snap IK-FK').limb=limb
        l.prop(obj.pose.bones[ctl('Master')],'["'+limb+'"]',text='IK-FK Switch',slider=True)
    if p:
        for key,label in [('jaw_follow','Jaw Follow'),('eye_follow','Eye Follow')]:
            if key in p:l.prop(p,'["'+key+'"]',text=label,slider=True)
        if any(key in p for key in ('jaw_follow','eye_follow')):
            l.operator('rbc.bake_follow',icon='ACTION')
    if visibility and not limb and not (p and any(k in p for k in ('jaw_follow','eye_follow'))):l.label(text='Select a limb or facial controller')

def draw_in_existing_settings(self,context):
    if not supports_rig(context):return
    self.layout.separator()
    draw_settings(self.layout.column(),context,visibility=False)

def supports_rig(context):
    obj=context.object
    return bool(obj and obj.type=='ARMATURE' and obj.mode=='POSE' and obj.get('rbc_manifest'))

_attached=[]

def attach_settings():
    # Auto-Rig Pro owns its Bone Properties panel. Append a draw callback; never replace/register it.
    target=bpy.types.Panel.bl_rna_get_subclass_py('ARP_PT_BoneCustomProps',None)
    for cls in list(_attached):
        if cls is not target:
            try:cls.remove(draw_in_existing_settings)
            except (RuntimeError,ValueError):pass
            _attached.remove(cls)
    if target and target not in _attached:
        target.append(draw_in_existing_settings);_attached.append(target)
    return 1.

def has_existing_settings():return bool(_attached)

from .bake_follow import RBC_OT_bake_follow

CLASSES=(RBC_OT_refresh_mapping,RBC_OT_mirror_shape,RBC_OT_bake_follow)
def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    attach_settings()
    bpy.app.timers.register(attach_settings,first_interval=1.,persistent=True)
def unregister():
    if bpy.app.timers.is_registered(attach_settings):bpy.app.timers.unregister(attach_settings)
    for cls in _attached:
        try:cls.remove(draw_in_existing_settings)
        except (RuntimeError,ValueError):pass
    _attached.clear()
    for cls in reversed(CLASSES):
        if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)
