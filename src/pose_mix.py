"""Mix Poses: preview the rig's FACS poses together, for testing only.

A dialog laid out like Add Poses gives every base pose a slider (all at 0
when it opens). Poses add together the way Roblox does: each pose's change
from Neutral is scaled by its slider, and mapped combination poses add their
correction when all of their parts are in. The preview never keys or edits
the Action; closing the dialog puts the rig back.
"""
import re

import bpy
from bpy.props import CollectionProperty, FloatProperty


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


def weights(context):
    return {item.name: item.weight for item in context.window_manager.rbx_pose_mix}


def _refresh(self, context):
    from . import pose_preview
    pose_preview.apply_mix(context)


class RBXSUITE_PG_pose_mix(bpy.types.PropertyGroup):
    weight: FloatProperty(name='Weight', description='How much of this pose to show',
                          default=0., min=0., max=1., update=_refresh)


class RBXSUITE_OT_pose_mix_reset(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_reset'
    bl_label = 'Reset All'
    bl_description = 'Set every slider back to 0'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        for item in context.window_manager.rbx_pose_mix:
            if item.weight:
                item.weight = 0.
        return {'FINISHED'}


class RBXSUITE_OT_pose_mix(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix'
    bl_label = 'Mix Poses'
    bl_description = 'Preview FACS poses together with a slider for each. Nothing is keyed; closing puts the rig back'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        from . import pose_preview
        scene = context.scene
        # The dialog's Close button runs this operator while its own preview is on.
        return bool(getattr(scene, 'rbc_armature', None)) and pose_preview.active_preview() in (None, 'MIX')

    def invoke(self, context, event):
        from . import pose_preview
        from .controls.facs.pose_list import GROUP_POSES
        items = context.window_manager.rbx_pose_mix
        items.clear()
        for name in (name for group in GROUP_POSES.values() for name in group):
            items.add().name = name
        try:
            missing = pose_preview.start_mix(context)
        except (RuntimeError, ValueError) as error:
            pose_preview.stop()
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        if missing:
            self.report({'INFO'}, 'No keyed pose for: ' + ', '.join(missing))
        return context.window_manager.invoke_props_dialog(self, width=520, title='Mix Poses')

    def draw(self, context):
        from .controls.facs.descriptions import icon_value
        from .controls.facs.pose_list import GROUP_POSES, POSE_COLUMNS, SECONDARY_GROUPS, pose_label
        layout = self.layout
        sliders = {item.name: item for item in context.window_manager.rbx_pose_mix}
        from . import pose_preview
        mapped = pose_preview.mix_poses()
        grid = layout.row()
        for heading, _ in POSE_COLUMNS:
            column = grid.column(align=True)
            sections = ((heading, None), *SECONDARY_GROUPS.get(heading, ()))
            for index, (section, _) in enumerate(sections):
                if index:
                    column.separator()
                panel = column.box()
                panel.label(text=section, icon_value=icon_value(section.lower()))
                panel.separator(type='LINE', factor=0.45)
                rows = panel.column(align=True)
                for name in GROUP_POSES[section.lower()]:
                    option = rows.row(align=True)
                    option.enabled = name in mapped
                    if name in sliders:
                        option.prop(sliders[name], 'weight', text=pose_label(name), slider=True)
        layout.separator(factor=0.5)
        footer = layout.row(align=True)
        footer.scale_y = 1.2
        footer.operator('rbx_suite.pose_mix_reset', icon='LOOP_BACK')
        footer.operator_context = 'EXEC_DEFAULT'
        footer.template_popup_confirm(self.bl_idname, text='Close', cancel_text='')

    def execute(self, context):
        from . import pose_preview
        pose_preview.stop()
        return {'FINISHED'}

    def cancel(self, context):
        from . import pose_preview
        pose_preview.stop()


def draw(layout, context):
    header, body = layout.panel('suite_pose_mix', default_closed=True)
    header.label(text='Mix Poses')
    if body is None:
        return
    row = body.row()
    row.operator_context = 'INVOKE_DEFAULT'
    row.operator('rbx_suite.pose_mix', text='Mix Poses', icon='POSE_HLT')


CLASSES = (RBXSUITE_PG_pose_mix, RBXSUITE_OT_pose_mix_reset, RBXSUITE_OT_pose_mix)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.rbx_pose_mix = CollectionProperty(type=RBXSUITE_PG_pose_mix, options={'SKIP_SAVE'})


def unregister():
    if hasattr(bpy.types.WindowManager, 'rbx_pose_mix'):
        del bpy.types.WindowManager.rbx_pose_mix
    for cls in reversed(CLASSES):
        if getattr(cls, 'is_registered', False):
            bpy.utils.unregister_class(cls)
