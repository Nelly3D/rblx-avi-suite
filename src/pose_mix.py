"""Mix Poses: preview the rig's FACS poses together, for testing only.

The sidebar lists every base pose by category (like Add Poses) with a slider,
all at 0 by default. Raising a slider starts the preview, which stays on while
the viewport is orbited, panned or zoomed, until Stop Mixing. Poses add
together the way Roblox does: each pose's change from Neutral is scaled by its
slider, and mapped combination poses add their correction when all of their
parts are in. The preview never keys or edits the Action; stopping puts the
rig back.
"""
import re

import bpy
from bpy.props import FloatProperty, PointerProperty

SECTIONS = ('Mouth', 'Nose', 'Eyes', 'Brows', 'Tongue', 'Jaw')


def pose_names(context):
    """Base FACS poses mapped on the rig (no Neutral or combinations)."""
    from .controls.facs.pose_data import enabled_definitions
    scene = context.scene
    try:
        mapping = enabled_definitions(scene.rbx_avatar_source, scene)
    except RuntimeError:
        return []
    return [name for key, name in mapping.items() if re.fullmatch(r'Frame\d+', key)
            and isinstance(name, str) and name != 'Neutral' and '_' not in name]


def all_poses():
    from .controls.facs.pose_list import GROUP_POSES
    return [name for section in SECTIONS for name in GROUP_POSES[section.lower()]]


def weights(context):
    sliders = context.window_manager.rbx_pose_mix
    return {name: getattr(sliders, name) for name in all_poses()}


def _start_later():
    """Start the preview outside the slider's update callback."""
    from . import pose_preview
    context = bpy.context
    if pose_preview.active_preview() is None and any(weights(context).values()):
        try:
            missing = pose_preview.start_mix(context)
        except (RuntimeError, ValueError) as error:
            pose_preview.stop()
            print('Mix Poses:', error)
            return None
        if missing:
            print('Mix Poses: no keyed pose for', ', '.join(missing))
    return None


def _refresh(self, context):
    from . import pose_preview
    if pose_preview.active_preview() == 'MIX':
        pose_preview.apply_mix(context)
    elif pose_preview.active_preview() is None and any(weights(context).values()):
        bpy.app.timers.register(_start_later, first_interval=0.)


class RBXSUITE_OT_pose_mix_start(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_start'
    bl_label = 'Preview Mix'
    bl_description = 'Show the slider mix on the rig again'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        from . import pose_preview
        return pose_preview.active_preview() is None and any(weights(context).values())

    def execute(self, context):
        from . import pose_preview
        try:
            missing = pose_preview.start_mix(context)
        except (RuntimeError, ValueError) as error:
            pose_preview.stop()
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        if missing:
            self.report({'INFO'}, 'No keyed pose for: ' + ', '.join(missing))
        return {'FINISHED'}


class RBXSUITE_OT_pose_mix_stop(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_stop'
    bl_label = 'Stop Mixing'
    bl_description = 'Stop the mix preview and put the rig back; the sliders keep their values'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        from . import pose_preview
        return pose_preview.active_preview() == 'MIX'

    def execute(self, context):
        from . import pose_preview
        pose_preview.stop()
        return {'FINISHED'}


class RBXSUITE_OT_pose_mix_reset(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_reset'
    bl_label = 'Reset All'
    bl_description = 'Set every slider back to 0'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        sliders = context.window_manager.rbx_pose_mix
        for name in all_poses():
            if getattr(sliders, name):
                setattr(sliders, name, 0.)
        return {'FINISHED'}


def draw(layout, context):
    from . import pose_preview
    from .controls.facs.descriptions import icon_value
    from .controls.facs.pose_list import GROUP_POSES, pose_label
    header, body = layout.panel('suite_pose_mix', default_closed=True)
    header.label(text='Mix Poses')
    if body is None:
        return
    active = pose_preview.active_preview()
    if active is None:
        pose_preview.warm_mix(context)
    row = body.row(align=True)
    if active == 'MIX':
        row.operator('rbx_suite.pose_mix_stop', icon='PAUSE', depress=True)
    elif any(weights(context).values()):
        row.operator('rbx_suite.pose_mix_start', icon='PLAY')
    else:
        row.label(text='Raise a slider to preview')
    row.operator('rbx_suite.pose_mix_reset', text='', icon='LOOP_BACK')
    sliders = context.window_manager.rbx_pose_mix
    mapped = set(pose_names(context))
    column = body.column()
    column.enabled = active in (None, 'MIX')
    column.use_property_split = False
    for section in SECTIONS:
        head, poses = column.panel('suite_pose_mix_' + section.lower(), default_closed=section != 'Mouth')
        head.label(text=section, icon_value=icon_value(section.lower()))
        if poses is None:
            continue
        group = poses.column(align=True)
        for name in GROUP_POSES[section.lower()]:
            line = group.row(align=True)
            line.enabled = name in mapped
            line.prop(sliders, name, text=pose_label(name), slider=True)


class RBXSUITE_PG_pose_mix(bpy.types.PropertyGroup):
    pass


CLASSES = (RBXSUITE_OT_pose_mix_start, RBXSUITE_OT_pose_mix_stop, RBXSUITE_OT_pose_mix_reset)


def register():
    from .controls.facs.pose_list import pose_label
    RBXSUITE_PG_pose_mix.__annotations__ = {
        name: FloatProperty(name=pose_label(name), description='How much of this pose to show',
                            default=0., min=0., max=1., update=_refresh)
        for name in all_poses()}
    bpy.utils.register_class(RBXSUITE_PG_pose_mix)
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rbx_pose_mix = PointerProperty(type=RBXSUITE_PG_pose_mix, options={'SKIP_SAVE'})


def unregister():
    if hasattr(bpy.types.WindowManager, 'rbx_pose_mix'):
        del bpy.types.WindowManager.rbx_pose_mix
    for cls in (*reversed(CLASSES), RBXSUITE_PG_pose_mix):
        if getattr(cls, 'is_registered', False):
            bpy.utils.unregister_class(cls)
