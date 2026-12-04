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
from bpy.props import EnumProperty, FloatProperty, PointerProperty

SECTIONS = ('Mouth', 'Nose', 'Eyes', 'Brows', 'Tongue', 'Jaw')
_tab_cache = []


def tab_rows(tab):
    """Rows for one tab: a Left/Right pair shares a row as (label, left, right)."""
    from .controls.facs.pose_list import GROUP_POSES, pose_label
    names = GROUP_POSES[tab.lower()]
    rows = []
    for name in names:
        if name.startswith('Right') and 'Left' + name[5:] in names:
            continue
        if name.startswith('Left') and 'Right' + name[4:] in names:
            rows.append((pose_label(name[4:]), name, 'Right' + name[4:]))
        elif name == 'MouthLeft':
            rows.append(('Mouth Sideways', name, 'MouthRight'))
        elif name != 'MouthRight':
            rows.append((pose_label(name), name, None))
    # Paired rows first, under one Left/Right heading.
    return [row for row in rows if row[2]] + [row for row in rows if not row[2]]


def _tab_items(self, context):
    """Category tabs with the same icons as Add Poses; kept alive for Blender."""
    _tab_cache[:] = [(name.upper(), name, f'Show the {name} sliders', 0, index)
                     for index, name in enumerate(SECTIONS)]
    return _tab_cache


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


def draw_rows(column, rows, sliders, mapped, heading=None):
    if any(second for _, _, second in rows) or heading:
        split = column.split(factor=.5)
        split.label(text=heading or '')
        if any(second for _, _, second in rows):
            sides = split.row(align=True)
            for side in ('Left', 'Right'):
                cell = sides.row()
                cell.alignment = 'CENTER'
                cell.label(text=side)
    group = column.column(align=True)
    for label, first, second in rows:
        if second is None:
            line = group.row(align=True)
            line.enabled = first in mapped
            line.prop(sliders, first, text=label, slider=True)
            continue
        split = group.split(factor=.5, align=True)
        split.label(text=label)
        pair = split.row(align=True)
        for name in (first, second):
            cell = pair.row(align=True)
            cell.enabled = name in mapped
            cell.prop(sliders, name, text='', slider=True)


class RBXSUITE_PT_pose_mix_tab(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Tool'
    bl_label = 'Mix Poses'
    bl_options = {'HIDE_HEADER'}
    bl_order = 0

    @classmethod
    def poll(cls, context):
        # Only in the Mix Poses window (a Properties editor on its Tool tab).
        return context.space_data is not None and context.space_data.type == 'PROPERTIES'

    def draw(self, context):
        from . import pose_preview
        layout = self.layout
        active = pose_preview.active_preview()
        row = layout.row(align=True)
        if active == 'MIX':
            row.operator('rbx_suite.pose_mix_stop', icon='PAUSE', depress=True)
        elif any(weights(context).values()):
            row.operator('rbx_suite.pose_mix_start', icon='PLAY')
        else:
            row.label(text='Raise a slider to preview')
        row.operator('rbx_suite.pose_mix_reset', text='', icon='LOOP_BACK')
        sliders = context.window_manager.rbx_pose_mix
        mapped = set(pose_names(context))
        flow = layout.grid_flow(columns=0, even_columns=True, row_major=True)
        flow.enabled = active in (None, 'MIX')
        for section in SECTIONS:
            draw_rows(flow.column(), tab_rows(section), sliders, mapped, heading=section)


class RBXSUITE_OT_pose_mix_window(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_window'
    bl_label = 'Open Mix Window'
    bl_description = 'Open every Mix Poses slider in its own window'
    bl_options = {'INTERNAL'}

    def execute(self, context):
        before = set(context.window_manager.windows)
        bpy.ops.wm.window_new()
        window = next(w for w in context.window_manager.windows if w not in before)
        area = window.screen.areas[0]
        area.type = 'PROPERTIES'
        space = area.spaces.active
        space.context = 'TOOL'
        space.show_region_header = False
        for name in dir(space):
            if name.startswith('show_properties_') and name != 'show_properties_tool':
                setattr(space, name, False)
        return {'FINISHED'}


def draw(layout, context):
    import os
    if os.environ.get('MIXMOCK') == 'window':
        header, body = layout.panel('suite_pose_mix', default_closed=True)
        header.label(text='Mix Poses')
        if body is not None:
            body.operator('rbx_suite.pose_mix_window', icon='WINDOW')
        return
    from . import pose_preview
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
    import os
    picked = os.environ.get('MIXMOCK') == 'pick'
    raised = [name for name in all_poses() if getattr(sliders, name) > 0 or (picked and name in _picked)]
    if raised and os.environ.get('MIXMOCK') != 'list':
        box = column.box().column(align=True)
        box.label(text='In Mix')
        for name in raised:
            line = box.row(align=True)
            line.prop(sliders, name, text=pose_label(name), slider=True)
            if picked:
                line.operator('rbx_suite.pose_mix_reset', text='', icon='X')
    import os
    mode = os.environ.get('MIXMOCK', 'tabs')
    wm = context.window_manager
    if mode == 'list':
        column.template_list('RBXSUITE_UL_pose_mix', '', wm, 'rbx_pose_mix_items', wm, 'rbx_pose_mix_index', rows=8)
        return
    if mode == 'pick':
        column.operator('rbx_suite.pose_mix_add', text='Add Pose to Mix', icon='ADD')
        return
    for names in (SECTIONS[:3], SECTIONS[3:]):
        tabs = column.row(align=True)
        for tab in names:
            tabs.prop_enum(wm, 'rbx_pose_mix_tab', tab.upper())
    tab = next(name for name in SECTIONS if name.upper() == wm.rbx_pose_mix_tab)
    rows = tab_rows(tab)
    if any(second for _, _, second in rows):
        split = column.split(factor=.5)
        split.label()
        sides = split.row(align=True)
        for side in ('Left', 'Right'):
            cell = sides.row()
            cell.alignment = 'CENTER'
            cell.label(text=side)
    group = column.column(align=True)
    for label, first, second in rows:
        if second is None:
            line = group.row(align=True)
            line.enabled = first in mapped
            line.prop(sliders, first, text=label, slider=True)
            continue
        split = group.split(factor=.5, align=True)
        split.label(text=label)
        pair = split.row(align=True)
        for name in (first, second):
            cell = pair.row(align=True)
            cell.enabled = name in mapped
            cell.prop(sliders, name, text='', slider=True)


class RBXSUITE_PG_pose_mix(bpy.types.PropertyGroup):
    pass


_picked = []


class RBXSUITE_PG_pose_mix_item(bpy.types.PropertyGroup):
    pass


class RBXSUITE_UL_pose_mix(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        from .controls.facs.pose_list import pose_label
        if item.name.startswith('#'):
            layout.label(text=item.name[1:])
            return
        layout.prop(context.window_manager.rbx_pose_mix, item.name, text=pose_label(item.name), slider=True)

    def filter_items(self, context, data, propname):
        from .controls.facs.pose_list import pose_label
        items = getattr(data, propname)
        text = self.filter_name.lower().replace(' ', '')
        flags = [self.bitflag_filter_item if not text or (not it.name.startswith('#') and text in it.name.lower())
                 else 0 for it in items]
        return flags, []


def _pose_search(self, context):
    from .controls.facs.pose_list import pose_label
    return [(name, f'{section}: {pose_label(name)}', '') for section in SECTIONS
            for name in __import__('bl_ext.user_default.roblox_avatar_suite.controls.facs.pose_list', fromlist=['x']).GROUP_POSES[section.lower()]]


_search_cache = []


def _pose_search_items(self, context):
    _search_cache[:] = _pose_search(self, context)
    return _search_cache


class RBXSUITE_OT_pose_mix_add(bpy.types.Operator):
    bl_idname = 'rbx_suite.pose_mix_add'
    bl_label = 'Add Pose to Mix'
    bl_property = 'pose'
    bl_options = {'INTERNAL'}
    pose: EnumProperty(items=_pose_search_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if self.pose not in _picked:
            _picked.append(self.pose)
        return {'FINISHED'}


CLASSES = (RBXSUITE_PT_pose_mix_tab, RBXSUITE_OT_pose_mix_window, RBXSUITE_PG_pose_mix_item, RBXSUITE_UL_pose_mix, RBXSUITE_OT_pose_mix_add, RBXSUITE_OT_pose_mix_start, RBXSUITE_OT_pose_mix_stop, RBXSUITE_OT_pose_mix_reset)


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
    bpy.types.WindowManager.rbx_pose_mix_tab = EnumProperty(
        name='Category', description='Which group of poses to show sliders for',
        items=_tab_items, options={'SKIP_SAVE'})
    bpy.types.WindowManager.rbx_pose_mix_items = bpy.props.CollectionProperty(type=RBXSUITE_PG_pose_mix_item, options={'SKIP_SAVE'})
    bpy.types.WindowManager.rbx_pose_mix_index = bpy.props.IntProperty(options={'SKIP_SAVE'})


def unregister():
    if hasattr(bpy.types.WindowManager, 'rbx_pose_mix_tab'):
        del bpy.types.WindowManager.rbx_pose_mix_tab
    if hasattr(bpy.types.WindowManager, 'rbx_pose_mix'):
        del bpy.types.WindowManager.rbx_pose_mix
    for cls in (*reversed(CLASSES), RBXSUITE_PG_pose_mix):
        if getattr(cls, 'is_registered', False):
            bpy.utils.unregister_class(cls)
