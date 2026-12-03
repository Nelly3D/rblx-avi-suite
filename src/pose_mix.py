"""Mix the rig's FACS poses with weights, preview the result and key it.

The mix adds poses together the way Roblox does: each pose's change from
Neutral is scaled by its weight, and mapped combination poses add their own
correction when all of their parts are in the mix. Previewing never inserts
keys; only Key Mix writes to the rig's Action, on the current frame.
"""
import re

import bpy
from bpy.props import CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

_choices = ()


def pose_names(context):
    """Base FACS poses mapped on the rig, in pose-list order (no Neutral or combinations)."""
    from .controls.facs.pose_data import enabled_definitions
    scene = context.scene
    try:
        mapping = enabled_definitions(scene.rbx_avatar_source, scene)
    except RuntimeError:
        return []
    rows = sorted((int(key[5:]), name) for key, name in mapping.items()
                  if re.fullmatch(r'Frame\d+', key) and isinstance(name, str))
    return [name for _, name in rows if name != 'Neutral' and '_' not in name]


def weights(scene):
    return {item.name: item.weight for item in scene.rbx_pose_mix}


def neutral_frame(scene):
    from .controls.facs.pose_data import enabled_definitions
    try:
        mapping = enabled_definitions(scene.rbx_avatar_source, scene)
    except RuntimeError:
        return 0
    return next((int(key[5:]) for key, name in mapping.items()
                 if name == 'Neutral' and re.fullmatch(r'Frame\d+', key)), 0)


def frame_pose(scene):
    """Name of the FACS pose on the current frame, or ''."""
    from .controls.facs.pose_data import enabled_definitions
    try:
        mapping = enabled_definitions(scene.rbx_avatar_source, scene)
    except RuntimeError:
        return ''
    name = mapping.get(f'Frame{scene.frame_current}')
    return name if isinstance(name, str) else ''


def _refresh(self, context):
    from . import pose_preview
    pose_preview.apply_mix(context)


def _channels(bone, matrix):
    location, rotation, scale = matrix.decompose()
    mode = bone.rotation_mode
    if mode == 'QUATERNION':
        if rotation.dot(bone.rotation_quaternion) < 0:
            rotation.negate()
        return {'location': location, 'rotation_quaternion': rotation, 'scale': scale}
    if mode == 'AXIS_ANGLE':
        axis, angle = rotation.to_axis_angle()
        return {'location': location, 'rotation_axis_angle': (angle, *axis), 'scale': scale}
    return {'location': location, 'rotation_euler': rotation.to_euler(mode, bone.rotation_euler), 'scale': scale}


def key_mix(context):
    """Key the mix on the current frame of the rig's Action; returns the number of bones keyed."""
    from . import check_face, pose_preview
    scene = context.scene
    rig = scene.rbc_armature
    if not rig or rig.mode == 'EDIT':
        raise RuntimeError('Choose a character rig and finish editing bones')
    pose_preview.stop()
    animation = rig.animation_data
    if animation is None or animation.action is None:
        raise RuntimeError('The rig needs its FACS pose Action')
    if scene.frame_current == neutral_frame(scene):
        raise RuntimeError('Neutral stays as it is. Move to another frame to key the mix')
    mix = weights(scene)
    if not any(value > 0 for value in mix.values()):
        raise RuntimeError('Add a pose and raise its weight first')
    # Sample every pose so bones the mix leaves alone are keyed at Neutral and
    # nothing left over from a pose already on this frame shows through.
    neutral, parts, by_bone, _ = check_face.prepare_poses(context, rig, set(pose_names(context)) | set(mix),
                                                          resolve_follow=False)
    frame = scene.frame_current
    for name, (matrix, props) in check_face.blended(neutral, parts, by_bone, mix).items():
        bone = rig.pose.bones[name]
        for path, value in _channels(bone, matrix).items():
            setattr(bone, path, value)
            bone.keyframe_insert(path, frame=frame, group=name)
        for prop, value in props.items():
            bone[prop] = value
            bone.keyframe_insert(f'["{prop}"]', frame=frame, group=name)
    rig.update_tag()
    scene.frame_set(frame)
    pose_preview.redraw()
    return len(by_bone)


def _add_items(self, context):
    global _choices
    _choices = tuple((name, re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', name), '') for name in pose_names(context)) \
        or (('NONE', 'No FACS poses', ''),)
    return _choices


class RBXSUITE_PG_pose_mix(bpy.types.PropertyGroup):
    weight: FloatProperty(name='Weight', description='How much of this pose goes into the mix',
                          default=1., min=0., max=1., update=_refresh)


class RBXSUITE_OT_pose_mix_add(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_add'
    bl_label = 'Add Pose'
    bl_description = 'Add one of the rig\'s FACS poses to the mix'
    bl_property = 'pose'
    bl_options = {'INTERNAL'}
    pose: EnumProperty(items=_add_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if self.pose == 'NONE':
            self.report({'WARNING'}, 'Map FACS poses on the rig first')
            return {'CANCELLED'}
        items = context.scene.rbx_pose_mix
        if not any(item.name == self.pose for item in items):
            item = items.add()
            item.name = self.pose
        _refresh(None, context)
        return {'FINISHED'}


class RBXSUITE_OT_pose_mix_remove(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_remove'
    bl_label = 'Remove Pose'
    bl_description = 'Take this pose out of the mix; with no pose given, clear the mix'
    bl_options = {'INTERNAL'}
    index: IntProperty(default=-1)

    def execute(self, context):
        items = context.scene.rbx_pose_mix
        if self.index < 0:
            items.clear()
        elif self.index < len(items):
            items.remove(self.index)
        _refresh(None, context)
        return {'FINISHED'}


class RBXSUITE_OT_pose_mix_key(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_key'
    bl_label = 'Key Mix'
    bl_description = 'Key the mixed pose on the current frame of the rig\'s Action. Ctrl+Z undoes it'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(getattr(context.scene, 'rbc_armature', None)) and any(
            item.weight > 0 for item in context.scene.rbx_pose_mix)

    def invoke(self, context, event):
        name = frame_pose(context.scene)
        if name:
            return context.window_manager.invoke_confirm(
                self, event, title='Key Mix', message=f'Replace the {name} pose on frame {context.scene.frame_current}?',
                confirm_text='Replace')
        return self.execute(context)

    def execute(self, context):
        try:
            count = key_mix(context)
        except (RuntimeError, ValueError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        self.report({'INFO'}, f'Keyed the mix on {count} bones at frame {context.scene.frame_current}')
        return {'FINISHED'}


def draw(layout, context):
    from . import pose_preview
    header, body = layout.panel('suite_pose_mix', default_closed=True)
    header.label(text='Mix Poses')
    if body is None:
        return
    scene = context.scene
    active = pose_preview.active_preview()
    mixing = active == 'MIX'
    items = scene.rbx_pose_mix
    row = body.row(align=True)
    row.operator_context = 'INVOKE_DEFAULT'
    row.operator('rbx_suite.pose_mix_add', text='Add Pose', icon='ADD')
    clear = row.row(align=True)
    clear.enabled = bool(items)
    clear.operator('rbx_suite.pose_mix_remove', text='', icon='TRASH').index = -1
    column = body.column(align=True)
    column.use_property_split = False
    for index, item in enumerate(items):
        line = column.row(align=True)
        line.prop(item, 'weight', text=re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', item.name), slider=True)
        line.operator('rbx_suite.pose_mix_remove', text='', icon='X').index = index
    if not items:
        body.label(text='Add poses, then set how much of each')
        return
    row = body.row()
    row.enabled = active is None or mixing
    row.operator('rbx_suite.face_preview', text='Stop Mixing' if mixing else 'Preview Mix',
                 icon='PAUSE' if mixing else 'PLAY', depress=mixing).clip = 'MIX'
    row = body.row()
    row.operator_context = 'INVOKE_DEFAULT'
    row.enabled = active is None or mixing
    row.operator('rbx_suite.pose_mix_key', text=f'Key Mix on Frame {scene.frame_current}', icon='KEY_HLT')


CLASSES = (RBXSUITE_PG_pose_mix, RBXSUITE_OT_pose_mix_add, RBXSUITE_OT_pose_mix_remove, RBXSUITE_OT_pose_mix_key)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.rbx_pose_mix = CollectionProperty(type=RBXSUITE_PG_pose_mix)


def unregister():
    if hasattr(bpy.types.Scene, 'rbx_pose_mix'):
        del bpy.types.Scene.rbx_pose_mix
    for cls in reversed(CLASSES):
        if getattr(cls, 'is_registered', False):
            bpy.utils.unregister_class(cls)
