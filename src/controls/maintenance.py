"""Explicit maintenance and visibility, never driven by selection/depsgraph events."""
import bpy,json
from functools import lru_cache

@lru_cache(maxsize=4)
def manifest(text):
    try:return json.loads(text)
    except (ValueError,TypeError):return {}

def activate_rig(obj,context):
    if context.object and context.object!=obj and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    obj.hide_set(False);obj.select_set(True);context.view_layer.objects.active=obj

def is_generated(obj,bone):
    if bone.get('rbc_generated'):return True
    data=manifest(obj.get('rbc_manifest','{}'))
    return bone.name in data.get('generated',()) or bone.name.startswith('RBC_')

def view_flags(obj):
    return (bool(obj.get('rbc_show_controllers',not obj.get('rbc_controls_hidden',False))),
            bool(obj.get('rbc_show_reference',obj.get('rbc_controls_hidden',False))))

def capture_visibility(obj):
    controllers,reference=view_flags(obj)
    obj['rbc_edit_visibility']=json.dumps({'controllers':controllers,'reference':reference})

def migrate_visibility_drivers(obj):
    """Blender 5.2 moved pose visibility from Bone.hide to PoseBone.hide."""
    animation=obj.data.animation_data
    if not animation:return
    saved=json.loads(obj.get('rbc_visibility_drivers','{}'))
    for old in list(animation.drivers):
        path=old.data_path
        if not(path.startswith('bones[') and path.endswith('.hide') and 'RBC_' in path):continue
        newpath='pose.'+path
        current=obj.animation_data.drivers.find(newpath) if obj.animation_data else None
        if current is None:
            current=obj.driver_add(newpath);current.driver.type=old.driver.type
            for v in list(current.driver.variables):current.driver.variables.remove(v)
            for variable in old.driver.variables:
                v=current.driver.variables.new();v.name=variable.name;v.type=variable.type
                for source,target in zip(variable.targets,v.targets):
                    for name in ('id_type','id','data_path','bone_target','transform_type','transform_space','rotation_mode'):
                        try:setattr(target,name,getattr(source,name))
                        except (AttributeError,TypeError,ValueError):pass
            current.driver.expression=old.driver.expression;current.driver.use_self=old.driver.use_self;current.mute=old.mute
        if path in saved:saved[newpath]=saved.pop(path)
        animation.drivers.remove(old)
    if saved:obj['rbc_visibility_drivers']=json.dumps(saved)

def visibility_drivers(obj,muted):
    migrate_visibility_drivers(obj)
    saved=json.loads(obj.get('rbc_visibility_drivers','{}'))
    for block in (obj,obj.data):
        animation=block.animation_data
        if not animation:continue
        for fc in animation.drivers:
            if fc.data_path.endswith('.hide') and 'RBC_' in fc.data_path:
                if muted:
                    saved.setdefault(fc.data_path,bool(fc.mute));fc.mute=True
                else:fc.mute=saved.get(fc.data_path,False)
    if muted:obj['rbc_visibility_drivers']=json.dumps(saved)
    elif 'rbc_visibility_drivers' in obj:del obj['rbc_visibility_drivers']

def apply_visibility(obj,controllers,reference):
    visibility_drivers(obj,not controllers)
    obj['rbc_show_controllers']=controllers;obj['rbc_show_reference']=reference
    obj['rbc_controls_hidden']=not controllers;obj['rbc_controls_isolated']=not reference
    for col in obj.data.collections_all:
        col.is_solo=False;col.is_visible=True
    for bone in obj.data.bones:
        generated=is_generated(obj,bone)
        controller=generated and bone.name.startswith('RBC_C_') and not bone.hide_select
        hidden=not (controllers if controller else reference if not generated else False)
        bone.hide=hidden
        pb=obj.pose.bones.get(bone.name)
        if pb:pb.hide=hidden
        if not generated:bone.hide_select=False
    if obj.mode=='EDIT':
        for bone in obj.data.edit_bones:
            # Editing the reference rig must never expose generated helpers.
            bone.hide=is_generated(obj,bone) or not reference
            if bone.hide:bone.select=bone.select_head=bone.select_tail=False
    obj.update_tag();obj.data.update_tag()

def show_original(obj):apply_visibility(obj,False,True)

def show_controls(obj):apply_visibility(obj,True,False)

def restore_visibility(obj):
    try:s=json.loads(obj.get('rbc_edit_visibility','{}'))
    except (ValueError,TypeError):s={}
    controllers,reference=view_flags(obj)
    apply_visibility(obj,s.get('controllers',controllers),s.get('reference',reference))

def live_controls(obj):
    return bool(obj.get('rbc_manifest')) and any(is_generated(obj,b) for b in obj.data.bones) and any(p.constraints and any(c.name.startswith('RBC_') for c in p.constraints) for p in obj.pose.bones)

class RBC_OT_mapping(bpy.types.Operator):
    bl_idname='rbc.mapping';bl_label='Map Bones';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        from .v4 import sync_rows
        obj=selected_rig(context)
        if not obj:return {'CANCELLED'}
        opened=not obj.get('rbc_mapping_open',False)
        if opened:
            activate_rig(obj,context)
            if not obj.get('rbc_editing_original'):capture_visibility(obj)
            show_original(obj)
            obj.rbc_settings.map_initialized=True;sync_rows(obj)
        else:
            if not obj.get('rbc_editing_original'):restore_visibility(obj)
        obj['rbc_mapping_open']=opened
        return {'FINISHED'}

class RBC_OT_apply_mapping(bpy.types.Operator):
    bl_idname='rbc.apply_mapping';bl_label='Update Controls';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        from .v3 import sync_rest
        obj=selected_rig(context)
        if not obj:return {'CANCELLED'}
        try:
            if obj.get('rbc_editing_original'):
                self.report({'INFO'},'Finish editing reference bones to update the controls');return {'CANCELLED'}
            sync_rest(obj,context,force=True)
            obj['rbc_mapping_open']=False;obj['rbc_mapping_dirty']=False
            return {'FINISHED'}
        except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}

class RBC_OT_clear_imported(bpy.types.Operator):
    bl_idname='rbc.clear_imported';bl_label='Clear Imported Tool Metadata';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        obj=selected_rig(context)
        if not obj or live_controls(obj):return {'CANCELLED'}
        for block in [obj,obj.data]+list(obj.data.bones)+list(obj.pose.bones):
            for key in list(block.keys()):
                if key.startswith('rbc_'):del block[key]
        return {'FINISHED'}

CLASSES=(RBC_OT_mapping,RBC_OT_apply_mapping,RBC_OT_clear_imported)
def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
def unregister():
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
