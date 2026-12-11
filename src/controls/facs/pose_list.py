"""Pose-list UI for the pose list saved on the avatar rig."""
import re

import bpy
from .pose_data import entries, append_pose, renumber, move_keys, disabled_poses, preference_owner, sync_markers, DISABLED_KEY

_signature = None
_allowed = ()
_combination_items = ()


def active(context):
    """The avatar rig's pose list, or None while no avatar rig is chosen."""
    from ...avatar_rig import avatar_rig
    from ...facs_workflow import store
    return store(context.scene) if avatar_rig(context) else None


def pose_rig(context):
    """The avatar rig, or the rig picked in the Add Poses pop-up while none is chosen."""
    from ...avatar_rig import avatar_rig
    return avatar_rig(context) or context.window_manager.rbx_pose_rig


def needs_action(context):
    """True when OK will give the rig a new Action: no avatar rig yet, or the avatar rig has no Action."""
    from ...avatar_rig import avatar_rig
    rig = pose_rig(context)
    if rig is None:
        return False
    return avatar_rig(context) is None or not (rig.animation_data and rig.animation_data.action)


def new_action_name(rig):
    return rig.name + ' FACS Poses'


def key_rest(rig, frames):
    """Key every bone's location and rotation at rest on these frames, where it has no key yet."""
    from ...facs_keys import REST
    animation = rig.animation_data
    action = animation.action
    driven = {(d.data_path, d.array_index) for d in animation.drivers}
    frames = sorted(frames)
    for bone in rig.pose.bones:
        rotation = {'QUATERNION': 'rotation_quaternion', 'AXIS_ANGLE': 'rotation_axis_angle'}.get(
            bone.rotation_mode, 'rotation_euler')
        for prop in ('location', rotation):
            path = f'pose.bones["{bpy.utils.escape_identifier(bone.name)}"].{prop}'
            for index, value in enumerate(REST[prop]):
                if (path, index) in driven:
                    continue
                curve = action.fcurve_ensure_for_datablock(rig, path, index=index, group_name=bone.name)
                points = curve.keyframe_points
                keyed = {round(k.co.x) for k in points if abs(k.co.x - round(k.co.x)) < 1e-4}
                missing = [frame for frame in frames if frame not in keyed]
                if not missing:
                    continue
                start = len(points)
                points.add(len(missing))
                for offset, frame in enumerate(missing):
                    key = points[start + offset]
                    key.co = (frame, value)
                    key.interpolation = 'LINEAR'
                curve.update()


def display_entries(obj):
    poses = entries(obj)
    return [(0, 'Frame0', 'Neutral'), *poses] if poses else []


def refresh(context):
    global _signature
    wm = context.window_manager
    obj = active(context)
    values = display_entries(obj)
    disabled = disabled_poses(obj)
    signature = (obj.as_pointer() if obj else 0, tuple(values), frozenset(disabled))
    if signature != _signature or len(wm.roblox_facs_rows) != len(values):
        wm.roblox_facs_rows.clear()
        for frame, key, name in values:
            row = wm.roblox_facs_rows.add()
            row.name = name
            row.frame = frame
            row.enabled = name not in disabled or frame == 0
        _signature = signature
        # Keep an enabled preview of markers aligned with the displayed object.
        from . import refresh_facs_markers
        refresh_facs_markers(context)
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()


def tick():
    try:
        refresh(bpy.context)
    except (AttributeError, ReferenceError):
        pass
    return 0.25


class ROBLOXFACS_PG_pose_row(bpy.types.PropertyGroup):
    frame: bpy.props.IntProperty()
    enabled: bpy.props.BoolProperty(default=True)


class ROBLOXFACS_UL_poses(bpy.types.UIList):
    use_filter_show: bpy.props.BoolProperty(default=True)
    invert_search: bpy.props.BoolProperty(name='Invert search', default=False)

    def draw_filter(self, context, layout):
        row = layout.row(align=True)
        row.prop(self, 'filter_name', text='', icon='VIEWZOOM')
        row.prop(self, 'invert_search', text='', icon='ARROW_LEFTRIGHT')

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        query = self.filter_name.casefold().strip()
        flags = [self.bitflag_filter_item if ((query in item.name.casefold()) != self.invert_search)
                 else 0 for item in items] if query else [self.bitflag_filter_item] * len(items)
        return flags, []

    def draw_item(self, context, layout, data, item, icon, active_data,
                  active_propname, index):
        layout.context_pointer_set('rbx_facs_pose_item', item)
        row = layout.split(factor=0.18)
        row.active = item.enabled
        row.label(text=str(item.frame))
        row.label(text=item.name)


def playhead_pose_index(wm):
    scene = bpy.context.scene
    if scene is None or scene.frame_subframe != 0:
        return -1
    return next((index for index, row in enumerate(wm.roblox_facs_rows)
                 if row.frame == scene.frame_current), -1)


def select_pose_frame(wm, index):
    scene = bpy.context.scene
    if scene is None or not 0 <= index < len(wm.roblox_facs_rows):
        return
    frame = wm.roblox_facs_rows[index].frame
    if scene.frame_current != frame or scene.frame_subframe != 0:
        scene.frame_set(frame)


# A leading + denotes a left/right pair.
POSE_COLUMNS = (
    ('Mouth', ('+LipCornerPuller', '+LipCornerDown', '+LipStretcher', '+Dimpler', '+UpperLipRaiser', '+LowerLipDepressor',
               'ChinRaiser', 'ChinRaiserUpperLip', 'Pucker', 'FlatPucker', 'Funneler', 'LipsTogether', 'LipPresser', 'UpperLipSuck', 'LowerLipSuck', 'MouthLeft', 'MouthRight',
               '+CheekRaiser', '+CheekPuff')),
    ('Eyes', ('EyesLookLeft', 'EyesLookRight', 'EyesLookUp', 'EyesLookDown', '+EyeClosed', '+EyeUpperLidRaiser')),
)
SECONDARY_GROUPS = {
    'Eyes': (
        ('Brows', ('+InnerBrowRaiser', '+OuterBrowRaiser', '+BrowLowerer', 'Corrugator')),
        ('Tongue', ('TongueUp', 'TongueDown', 'TongueOut')),
        ('Jaw', ('JawDrop', 'JawLeft', 'JawRight')),
    ),
    'Mouth': (('Nose', ('+NoseWrinkler',)),),
}


def pose_label(name):
    return re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', name)



GROUP_POSES = {
    heading.lower(): tuple(name for key in keys for name in (
        ('Left' + key[1:], 'Right' + key[1:]) if key.startswith('+') else (key,)))
    for heading, keys in (*POSE_COLUMNS, *(group for groups in SECONDARY_GROUPS.values() for group in groups))
}


# Biggest category first. GROUP_POSES keeps each Left/Right pair next to each other.
POSE_ORDER = tuple(name for _, names in sorted(GROUP_POSES.items(), key=lambda item: -len(item[1]))
                   for name in names)


def pose_sort_key(name):
    """New poses get frames in POSE_ORDER; combinations follow the base poses."""
    return (0, POSE_ORDER.index(name)) if name in POSE_ORDER else (1, 0)


def object_pose_frames(obj):
    """(frame, pose) pairs saved as FrameN custom properties (or a rig's pose map) on an object."""
    import json
    from ...facs_workflow import MAP_KEY
    values = {}
    for owner in (obj, getattr(obj, 'data', None)):
        if owner is None or not hasattr(owner, 'keys'):
            continue
        for key in owner.keys():
            if re.fullmatch(r'Frame[1-9]\d*', key):
                values.setdefault(key, str(owner[key]))
    if obj.type == 'ARMATURE' and MAP_KEY in obj:
        try:
            mapping = json.loads(obj[MAP_KEY])
        except (ValueError, TypeError):
            mapping = {}
        for key, name in mapping.items():
            if re.fullmatch(r'Frame[1-9]\d*', key):
                values.setdefault(key, str(name))
    base = set(POSE_ORDER)
    return [(int(key[5:]), name) for key, name in sorted(values.items(), key=lambda item: int(item[0][5:]))
            if name in base or ('_' in name and set(name.split('_')) <= base)]


def import_source(context):
    """(object, {pose: frame}) for Import: the active object, else another selected object, with poses."""
    objects = [obj for obj in getattr(context, 'selected_objects', None) or ()]
    focus = context.active_object
    if focus in objects:
        objects.remove(focus)
        objects.insert(0, focus)
    for obj in objects:
        found = {}
        for frame, name in object_pose_frames(obj):
            found.setdefault(name, frame)
        if found:
            return obj, found
    return None, {}


def rig_candidates(context, source):
    """[(rig, where it was found)] for the imported object, most likely first.

    The object itself when it is a rig, the rigs in its Armature modifiers, an
    armature it is parented to, then the avatar rig.
    """
    found = []
    def add(rig, origin):
        if rig and rig.type == 'ARMATURE' and rig not in (item[0] for item in found):
            found.append((rig, origin))
    if source is None:
        return found
    if source.type == 'ARMATURE':
        add(source, 'selected')
    for modifier in getattr(source, 'modifiers', ()):
        if modifier.type == 'ARMATURE':
            add(modifier.object, 'Armature modifier')
    parent = source.parent
    while parent:
        if parent.type == 'ARMATURE':
            add(parent, 'parent')
            break
        parent = parent.parent
    add(context.scene.rbc_armature, 'avatar rig')
    return found


_rig_items = {}


def rig_choices(self, context):
    # Blender keeps pointers to these strings, so each list is built once and kept.
    found = tuple((rig.name, origin) for rig, origin in rig_candidates(context, import_source(context)[0]))
    if found not in _rig_items:
        _rig_items[found] = [(name, f'{name}  ({origin})', f'Found as the {origin}', 'ARMATURE_DATA', index)
                             for index, (name, origin) in enumerate(found)] or [('NONE', 'No rig found', '', 'ERROR', 0)]
    return _rig_items[found]


def reorder_rig(operator, context, source):
    """The rig whose current Action Import changes, or None."""
    picked = context.window_manager.rbx_import_rig
    if picked is not None:
        return picked
    found = [rig for rig, _ in rig_candidates(context, source)]
    return next((rig for rig in found if rig.name == operator.rig), found[0] if found else None)


def combination_choices(self, context):
    return _combination_items


def bulk_selection(operator, value):
    core = {item[0] for item in _allowed[:17]}
    for row in [*operator.rows, *operator.combinations]:
        if value == 1:
            row.enabled = row.name in core
        elif value == 2:
            row.enabled = True


def combination_components(operator):
    return [name for name in (operator.first, operator.second, operator.third) if name != 'NONE']


def combination_error(operator):
    components = combination_components(operator)
    selected = {row.name for row in operator.rows if row.enabled}
    if len(set(components)) != len(components) or len(components) < 2 or not set(components) <= selected:
        return 'Choose two or three distinct, enabled base poses'
    if any(set(row.name.split('_')) == set(components) for row in operator.combinations):
        return 'This combination is already in the list'
    return ''


def edit_combinations(operator, value):
    rows = operator.combinations
    if value == 1 and not combination_error(operator):
        row = rows.add()
        row.name = '_'.join(sorted(combination_components(operator)))
        row.frame = -1
        row.enabled = True
        operator.combination_index = len(rows) - 1
        operator.first = operator.second = operator.third = 'NONE'
    elif value == 2 and 0 <= operator.combination_index < len(rows):
        index = operator.combination_index
        rows.remove(index)
        operator.combination_index = min(index, len(rows) - 1)
    elif value == 3:
        rows.clear()
        operator.combination_index = -1



class ROBLOXFACS_OT_select_combination(bpy.types.Operator):
    bl_idname = 'roblox_facs.select_combination'
    bl_label = 'Select Combination'
    bl_options = {'INTERNAL'}

    index: bpy.props.IntProperty(min=0)

    def execute(self, context):
        dialog = getattr(context, 'facs_manage_dialog', None)
        if dialog is None or self.index >= len(dialog.combinations):
            return {'CANCELLED'}
        dialog.combination_index = self.index
        return {'FINISHED'}


class ROBLOXFACS_PT_add_combination(bpy.types.Panel):
    bl_idname = 'ROBLOXFACS_PT_add_combination'
    bl_label = 'Add Combination'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_ui_units_x = 16

    @classmethod
    def poll(cls, context):
        return getattr(context, 'facs_manage_dialog', None) is not None

    def draw(self, context):
        dialog = context.facs_manage_dialog
        picker = self.layout.column(align=True)
        for field, label in (('first', 'First'), ('second', 'Second'), ('third', 'Third (Optional)')):
            line = picker.split(factor=0.32, align=True)
            line.label(text=label)
            line.prop(dialog, field, text='')
        add = self.layout.row()
        add.enabled = not combination_error(dialog)
        # This edits the parent dialog's staged data while both popups are open.
        add.prop_enum(dialog, 'combination_command', 'ADD', text='Add Combination')
        if dialog.combination_index >= 0 and not combination_components(dialog):
            item = dialog.combinations[dialog.combination_index]
            if item.frame < 0:
                self.layout.label(text='Added to Manage Poses', icon='CHECKMARK')


class ROBLOXFACS_PT_generate_settings(bpy.types.Panel):
    bl_idname = 'ROBLOXFACS_PT_generate_settings'
    bl_label = 'Pose Settings'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_ui_units_x = 12

    def draw(self, context):
        from ..facs_generate import selected_pair
        try:
            rig, _ = selected_pair(context, pose_rig(context))
        except ValueError:
            return
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.label(text='Pose Settings')
        layout.prop(rig.rbc_settings, 'facs_strength', text='Strength')
        layout.prop(rig.rbc_settings, 'facs_jaw_angle', text='Jaw Angle')
        layout.prop(rig.rbc_settings, 'facs_eye_angle', text='Eye Angle')


class ROBLOXFACS_OT_manage_poses(bpy.types.Operator):
    bl_idname = 'roblox_facs.manage_poses'
    bl_label = 'FACS Poses'
    bl_description = ('Add base poses, enable or disable poses, and add a combination pose. With no avatar rig yet, '
                      'pick the rig in the pop-up: OK makes it the avatar rig and gives it a new Action')
    bl_options = {'INTERNAL', 'UNDO'}

    rows: bpy.props.CollectionProperty(type=ROBLOXFACS_PG_pose_row)
    combinations: bpy.props.CollectionProperty(type=ROBLOXFACS_PG_pose_row)
    combination_index: bpy.props.IntProperty(default=-1, min=-1, options={'SKIP_SAVE'})
    combination_command: bpy.props.EnumProperty(
        items=[
            ('IDLE', 'Idle', '', 0),
            ('ADD', 'Add Combination', 'Add the selected base poses as a combination', 1),
            ('REMOVE', 'Remove Combination', 'Remove the selected combination', 2),
            ('CLEAR', 'Remove All Combinations', 'Remove all combination poses', 3),
        ],
        get=lambda self: 0,
        set=edit_combinations,
        options={'SKIP_SAVE'})
    bulk: bpy.props.EnumProperty(items=[
        ('IDLE', 'Idle', '', 0),
        ('DESELECT', 'Deselect All', 'Uncheck every optional pose', 1),
        ('SELECT', 'Select All', 'Check every optional pose', 2)],
        get=lambda self: 0, set=bulk_selection, options={'SKIP_SAVE'})
    generate_mode: bpy.props.EnumProperty(
        name='Generate',
        items=[('EMPTY', 'Generate Missing Poses', 'Create keys for the ticked poses that have none yet. '
                'Poses that already have keys are left as they are', 0),
               ('ALL', 'Generate All Poses', 'Clear the face keys on every ticked pose and create new ones. '
                'Neutral and body keys are kept. Ctrl+Z undoes it', 1)],
        default='EMPTY', options={'SKIP_SAVE'})
    first: bpy.props.EnumProperty(name='First Pose', items=combination_choices)
    second: bpy.props.EnumProperty(name='Second Pose', items=combination_choices)
    third: bpy.props.EnumProperty(name='Third Pose', items=combination_choices)

    @classmethod
    def poll(cls, context):
        obj = active(context)
        return context.scene is not None and (obj is None or obj.is_editable)

    def invoke(self, context, event):
        obj = active(context)
        wm = context.window_manager
        wm.rbx_pose_rig = None
        if obj is None:
            # Start with the rig of the active object, else the scene's only armature.
            focus = context.active_object
            found = [rig for rig, _ in rig_candidates(context, focus)] if focus and focus.select_get() else []
            armatures = [item for item in context.scene.objects if item.type == 'ARMATURE']
            wm.rbx_pose_rig = found[0] if found else armatures[0] if len(armatures) == 1 else None
        disabled = disabled_poses(obj)
        self.rows.clear()
        self.combinations.clear()
        self.combination_index = -1
        existing = {name: frame for frame, _, name in entries(obj)}
        core_names = {item[0] for item in _allowed[:17]}
        base_names = [name for group in GROUP_POSES.values() for name in group]
        for name in base_names:
            row = self.rows.add()
            row.frame = existing.get(name, -1)
            row.name = name
            row.enabled = name in core_names or (name in existing and name not in disabled)
        for name, frame in existing.items():
            if '_' in name and name not in base_names:
                row = self.combinations.add()
                row.name = name
                row.frame = frame
                row.enabled = name not in disabled
        self.first = self.second = self.third = 'NONE'
        title = 'Manage Poses' if existing else 'Add Poses'
        return context.window_manager.invoke_props_dialog(self, width=380, title=title)

    def draw(self, context):
        layout = self.layout
        self.draw_setup(context, layout)
        pair = layout.row(align=True)
        pair.prop_enum(self, 'bulk', 'DESELECT')
        pair.prop_enum(self, 'bulk', 'SELECT')
        pose_panels = layout.column(align=True)
        panel = pose_panels.box()
        from .descriptions import icon_value
        panel.label(text='Combination Poses', icon_value=icon_value('combination'))
        panel.separator(type='LINE', factor=0.45)
        row = panel.row()
        combinations = row.box().column(align=True)
        if not self.combinations:
            combinations.label(text='No combinations')
        for index, item in enumerate(self.combinations):
            line = combinations.row(align=True)
            line.prop(item, 'enabled', text='')
            name = ' + '.join(pose_label(part) for part in item.name.split('_'))
            selection = line.row(align=True)
            selection.operator_context = 'EXEC_DEFAULT'
            selection.context_pointer_set('facs_manage_dialog', self.properties)
            selected = index == self.combination_index
            selection.operator('roblox_facs.select_combination', text=name,
                               emboss=selected, depress=selected).index = index
        visible_rows = max(1, len(self.combinations))
        if visible_rows < 3:
            spacer = combinations.row()
            spacer.scale_y = 2.7 - visible_rows
            spacer.label(text='')
        buttons = row.column()
        pair = buttons.column(align=True)
        pair.context_pointer_set('facs_manage_dialog', self.properties)
        pair.popover(panel='ROBLOXFACS_PT_add_combination', text='', icon='ADD')
        remove = pair.row(align=True)
        remove.enabled = 0 <= self.combination_index < len(self.combinations)
        remove.prop_enum(self, 'combination_command', 'REMOVE', text='', icon='REMOVE')
        buttons.separator()
        clear = buttons.row()
        clear.enabled = bool(self.combinations)
        clear.prop_enum(self, 'combination_command', 'CLEAR', text='', icon='TRASH')
        pose_panels.separator()
        poses = {row.name: row for row in self.rows}
        base_names = [item[0] for item in _allowed]
        core = set(base_names[:17])
        grid = pose_panels.row()
        for heading, items in POSE_COLUMNS:
            column = grid.column(align=True)
            sections = ((heading, items), *SECONDARY_GROUPS.get(heading, ()))
            for index, (section, _) in enumerate(sections):
                if index:
                    column.separator()
                panel = column.box()
                panel.label(text=section, icon_value=icon_value(section.lower()))
                panel.separator(type='LINE', factor=0.45)
                rows = panel.column(align=True)
                for name in GROUP_POSES[section.lower()]:
                    option = rows.row(align=True)
                    option.enabled = name not in core
                    option.prop(poses[name], 'enabled', text=pose_label(name))
            if heading == 'Eyes':
                enabled_count = sum(poses[name].enabled for name in base_names)
                column.separator()
                summary = column.box().column(align=True)
                summary.scale_y = 0.9
                summary.label(text='Pose Summary')
                summary.separator(type='LINE', factor=0.45)
                summary.label(text=f'Enabled Poses  {enabled_count} / {len(base_names)}')

        if pose_rig(context) is None:
            # OK stays greyed until a rig is picked; this button never runs.
            footer = layout.split(factor=0.5)
            footer.scale_y = 1.2
            ok = footer.row()
            ok.enabled = False
            ok.operator(self.bl_idname, text='OK')
            footer.row().template_popup_confirm('', cancel_text='Cancel')
            return
        footer = layout.row(align=True)
        footer.scale_y = 1.2
        # Confirm the staged edits directly instead of invoking a second dialog.
        footer.operator_context = 'EXEC_DEFAULT'
        confirm = footer.template_popup_confirm(
            self.bl_idname, text='OK', cancel_text='Cancel')
        for source, target in ((self.rows, confirm.rows), (self.combinations, confirm.combinations)):
            for item in source:
                copy = target.add()
                copy.name = item.name
                copy.frame = item.frame
                copy.enabled = item.enabled
        confirm.generate_mode = self.generate_mode

    def draw_setup(self, context, layout):
        """Rig (only while no avatar rig is chosen), the Action the poses use, and Generate Poses."""
        from ..facs_generate import generate_problem
        from ...avatar_rig import avatar_rig
        wm = context.window_manager
        rig = pose_rig(context)
        new = needs_action(context)
        box = layout.box()
        info = box.column(align=True)
        if avatar_rig(context) is None:
            line = info.split(factor=0.2, align=True)
            line.label(text='Rig')
            line.prop(wm, 'rbx_pose_rig', text='', icon='ARMATURE_DATA')
        line = info.split(factor=0.2, align=True)
        line.label(text='Action')
        name = line.row()
        name.active = False
        if rig is None:
            name.label(text='Pick a rig first', icon='ACTION')
        elif new:
            name.label(text=new_action_name(rig) + '  (new)', icon='ADD')
        else:
            name.label(text=rig.animation_data.action.name, icon='ACTION')
        box.separator(type='LINE', factor=0.45)
        problem = generate_problem(context, rig, new) if rig else ''
        head = box.row(align=True)
        head.enabled = rig is not None
        toggle = head.row()
        toggle.enabled = not problem
        toggle.prop(context.scene, 'rbx_generate_poses')
        settings = head.row()
        settings.enabled = context.scene.rbx_generate_poses and not problem
        settings.popover(panel='ROBLOXFACS_PT_generate_settings', text='', icon='PREFERENCES')
        if problem:
            line = box.row()
            line.enabled = False
            line.label(text=problem)
            return
        ticked, missing = self.generate_counts(context) if rig else (0, 0)
        choices = box.row(align=True)
        choices.enabled = rig is not None and context.scene.rbx_generate_poses
        option = choices.row(align=True)
        option.enabled = bool(ticked)
        option.prop_enum(self, 'generate_mode', 'ALL')
        option = choices.row(align=True)
        option.enabled = bool(missing)
        option.prop_enum(self, 'generate_mode', 'EMPTY')

    def generate_counts(self, context):
        """(ticked poses, ticked poses with no face keys) for the staged choices."""
        from ..facs_generate import keyed_frames
        keyed = set() if needs_action(context) else keyed_frames(pose_rig(context))
        frames = {name: frame for frame, _, name in entries(active(context))}
        core = {item[0] for item in _allowed[:17]}
        names = [row.name for row in self.rows if row.enabled or row.name in core]
        names += [row.name for row in self.combinations if row.enabled]
        return len(names), sum(frames.get(name) not in keyed for name in names)

    def execute(self, context):
        from ...avatar_rig import avatar_rig
        rig = pose_rig(context)
        if rig is None:
            self.report({'ERROR'}, 'Pick the rig for the poses first')
            return {'CANCELLED'}
        new = needs_action(context)
        if avatar_rig(context) is None:
            context.scene.rbc_armature = rig
        if new:
            animation = rig.animation_data_create()
            if animation.action is not None:
                # The old Action stays in the file; nothing else may be using it.
                animation.action.use_fake_user = True
            animation.action = bpy.data.actions.new(new_action_name(rig))
        obj = active(context)
        existing = {name: key for _, key, name in entries(obj)}
        names = set(existing)
        disabled = disabled_poses(obj) & names
        base_names = [item[0] for item in _allowed]
        required = base_names[:17]
        additions = [name for name in required if name not in names]
        core = set(required)
        for row in self.rows:
            if row.enabled or row.name in core:
                disabled.discard(row.name)
                if row.name not in names and row.name in base_names and row.name not in additions:
                    additions.append(row.name)
            elif row.name in names:
                disabled.add(row.name)
        kept = {row.name for row in self.combinations}
        removed = {name for name in names - kept if '_' in name and name not in base_names}
        disabled.difference_update(removed)
        for row in self.combinations:
            if row.enabled:
                disabled.discard(row.name)
            elif row.name in names:
                disabled.add(row.name)
            if row.name not in names and row.enabled:
                additions.append(row.name)
        additions.sort(key=pose_sort_key)
        owner = preference_owner(obj)
        if disabled:
            owner[DISABLED_KEY] = sorted(disabled)
        elif DISABLED_KEY in owner:
            del owner[DISABLED_KEY]
        for name in removed:
            del obj[existing[name]]
        for name in additions:
            append_pose(obj, context.scene, name)
        if additions:
            context.scene.frame_end = max(context.scene.frame_end, *(frame for frame, _, _ in entries(obj)))
        sync_markers(context.scene, obj)
        refresh(context)
        from .pose_data import enabled_entries
        from ..facs_generate import generate_chosen
        try:
            result = generate_chosen(context, [(frame, name) for frame, _, name in enabled_entries(obj)],
                                     self.generate_mode if context.scene.rbx_generate_poses else 'NONE')
        except Exception as exc:
            result = 'ERROR', str(exc)
        if new:
            key_rest(rig, {0, *(frame for frame, _, _ in enabled_entries(obj))})
            context.scene.frame_start = min(context.scene.frame_start, 0)
            context.scene.roblox_facs_settings.create_markers = True
            sync_markers(context.scene, obj, enabled=True)
            note = f'Made {rig.animation_data.action.name} on {rig.name}'
            result = (result[0], note + '. ' + result[1]) if result else ('INFO', note)
        if result:
            self.report({result[0]}, result[1])
        return {'FINISHED'}


class ROBLOXFACS_OT_import_poses(bpy.types.Operator):
    """Use the FACS poses saved as custom properties on the selected object, including its combinations. Other poses are switched off, except the required ones"""
    bl_idname = 'roblox_facs.import_poses'
    bl_label = 'Import Poses'
    bl_options = {'UNDO'}

    move: bpy.props.BoolProperty(
        name='Move Keys to Match',
        description="Imported poses go into category order, so their frames change. Move each pose's keys to "
                    "its new frame in the rig's Action so every pose still looks the same. Off: poses keep their "
                    'frames and no keys move',
        default=True, options={'SKIP_SAVE'})
    rig: bpy.props.EnumProperty(name='Rig', description="The rig whose Action holds the poses", items=rig_choices)
    copy: bpy.props.BoolProperty(
        name='Duplicate Action and Reorder',
        description='Move the keys in a copy of the Action and put the copy on the rig. The original Action is kept '
                    'as it is',
        default=True, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        obj = active(context)
        if not (obj and obj.is_editable):
            return False
        if import_source(context)[0] is None:
            cls.poll_message_set('Select an object that has FACS pose custom properties (Frame1, Frame2...)')
            return False
        return True

    def invoke(self, context, event):
        context.window_manager.rbx_import_rig = None
        return context.window_manager.invoke_props_dialog(self, width=360, title='Import FACS Poses', confirm_text='Import')

    def draw(self, context):
        layout = self.layout
        source, found = import_source(context)
        combos = sum('_' in name for name in found)
        layout.label(text=f'{source.name}: {len(found) - combos} poses, {combos} combinations', icon='IMPORT')
        layout.prop(self, 'move')
        if not self.move:
            return
        wm = context.window_manager
        box = layout.column()
        box.label(text='Rig with the poses:')
        found = box.column(align=True)
        found.active = wm.rbx_import_rig is None
        found.prop(self, 'rig', expand=True)
        box.prop(wm, 'rbx_import_rig', text='Other Rig')
        rig = reorder_rig(self, context, source)
        action = rig.animation_data.action if rig and rig.animation_data else None
        info = box.row()
        info.enabled = False
        info.label(text='Action: ' + (action.name if action else ('no rig found' if rig is None else 'none')),
                   icon='ACTION' if action else 'ERROR')
        row = box.row()
        row.enabled = action is not None
        row.prop(self, 'copy')

    def execute(self, context):
        obj = active(context)
        source, found = import_source(context)
        if source is None:
            self.report({'WARNING'}, 'Select an object with FACS pose custom properties')
            return {'CANCELLED'}
        existing = {name: frame for frame, _, name in entries(obj)}
        base_names = [item[0] for item in _allowed]
        core = set(base_names[:17])
        # Combinations match by their parts, in any order.
        listed = {frozenset(name.split('_')): name for name in existing if '_' in name}
        sources = {}
        for name, frame in found.items():
            if '_' in name:
                name = listed.get(frozenset(name.split('_')), '_'.join(sorted(name.split('_'))))
            sources[name] = frame
        additions = [name for name in base_names[:17] if name not in existing and name not in sources]
        additions += sorted((name for name in sources if name not in existing), key=pose_sort_key)
        disabled = {name for name in existing if name not in sources and name not in core}
        owner = preference_owner(obj)
        if disabled:
            owner[DISABLED_KEY] = sorted(disabled)
        elif DISABLED_KEY in owner:
            del owner[DISABLED_KEY]
        if not self.move:
            # Nothing is reordered, so imported poses keep the frame they had on that object.
            taken = set(existing.values())
            placed = []
            for name in additions:
                frame = sources.get(name, 0)
                if frame and frame not in taken:
                    if 'Frame0' not in obj:
                        obj['Frame0'] = 'Neutral'
                    obj[f'Frame{frame}'] = name
                    taken.add(frame)
                    placed.append(name)
            additions = [name for name in additions if name not in placed]
        for name in additions:
            append_pose(obj, context.scene, name)
        context.scene.frame_end = max([context.scene.frame_end, *(frame for frame, _, _ in entries(obj))])
        note = f'Imported {len(found)} poses from {source.name}'
        if self.move:
            note = self.reorder_action(context, obj, source, sources, note)
        sync_markers(context.scene, obj)
        refresh(context)
        self.report({'INFO'}, note)
        return {'FINISHED'}

    def reorder_action(self, context, obj, source, sources, note):
        """Move each imported pose's keys from its frame on the imported object to its frame in the list."""
        rig = reorder_rig(self, context, source)
        animation = rig.animation_data if rig else None
        action = animation.action if animation else None
        if action is None:
            return note + '. No Action reordered: ' + ('no rig found' if rig is None else rig.name + ' has no Action')
        frames = {name: frame for frame, _, name in entries(obj)}
        moved = {frame: frames[name] for name, frame in sources.items() if name in frames and frame != frames[name]}
        if not moved:
            return note + f'. {action.name} already matches the pose list'
        if self.copy:
            slot = animation.action_slot
            target = action.copy()
            target.name = action.name + ' Reordered'
            action.use_fake_user = True
            animation.action = target
            if slot is not None and animation.action_slot is None:
                match = next((s for s in target.slots if s.identifier == slot.identifier), None)
                if match:
                    animation.action_slot = match
        elif not action.is_editable:
            return note + f". {action.name} is linked and can't be reordered"
        else:
            target = action
        removed = move_keys(target, moved, {frame: name for name, frame in sources.items()})
        context.scene.frame_end = max(context.scene.frame_end, *moved.values())
        note += f'. Reordered {len(moved)} poses in {target.name}'
        if self.copy:
            note += f' (copy of {action.name}, which is kept)'
        if removed:
            note += f'. Removed {removed} keys on frames that now hold another pose'
        return note


def draw_pose_actions(layout, obj, has_poses):
    buttons = layout.column(align=True)
    buttons.enabled = obj.is_editable
    actions = buttons.row(align=True)
    actions.operator('roblox_facs.manage_poses', text='Manage Poses' if has_poses else 'Add Poses')
    if has_poses:
        actions.operator('object.remove_facs_poses', text='', icon='TRASH')
    buttons.operator('roblox_facs.import_poses', text='Import', icon='IMPORT')


def draw(layout, context):
    body = layout
    obj = active(context)
    if obj is None:
        body.label(text='Select an object', icon='INFO')
        return
    wm = context.window_manager
    values = display_entries(obj)
    expected = (obj.as_pointer(), tuple(values), frozenset(disabled_poses(obj)))
    if expected != _signature:
        body.label(text='Updating pose list...', icon='TIME')
        return
    frame = body.column(align=True)
    frame.template_list('ROBLOXFACS_UL_poses', 'pose_slots_v2', wm, 'roblox_facs_rows',
                        wm, 'roblox_facs_row_index', rows=6, sort_lock=True)
    draw_pose_actions(frame, obj, bool(values))



_jump_items = []


def jump_choices(self, context):
    # Blender needs the strings kept alive while the search is open.
    global _jump_items
    _jump_items = [(str(index), row.name, f'Frame {row.frame}', index)
                   for index, row in enumerate(context.window_manager.roblox_facs_rows)]
    return _jump_items or [('NONE', 'No poses', '', 0)]


def needs_sort(context):
    """True when the pose list (and so its keys) is not in category order yet."""
    from .pose_data import current_action
    obj = active(context)
    action = current_action(context.scene)
    if obj is None or action is None or not action.is_editable:
        return False
    rows = entries(obj)
    ordered = sorted(rows, key=lambda row: pose_sort_key(row[2]))
    return [row[2] for row in rows] != [row[2] for row in ordered]


class ROBLOXFACS_OT_sort_poses(bpy.types.Operator):
    """Reorder the FACS poses by category, with each left pose next to its right pose. Each pose's keys and markers in this Action move with it, so every pose still looks the same"""
    bl_idname = 'roblox_facs.sort_poses'
    bl_label = 'Sort FACS Poses'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return needs_sort(context)

    def execute(self, context):
        obj = active(context)
        moved = renumber(obj, context.scene, pose_sort_key)
        sync_markers(context.scene, obj)
        refresh(context)
        self.report({'INFO'}, f'Moved {len(moved)} poses into category order')
        return {'FINISHED'}


class ROBLOXFACS_OT_jump_to_pose(bpy.types.Operator):
    """Search FACS poses by name and move the playhead to that pose's frame"""
    bl_idname = 'roblox_facs.jump_to_pose'
    bl_label = 'Jump to Pose'
    bl_property = 'pose'
    bl_options = {'REGISTER'}

    pose: bpy.props.EnumProperty(name='Pose', items=jump_choices)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and active(context) is not None

    def invoke(self, context, event):
        refresh(context)
        if not context.window_manager.roblox_facs_rows:
            self.report({'INFO'}, 'No FACS poses yet')
            return {'CANCELLED'}
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if self.pose == 'NONE':
            return {'CANCELLED'}
        rows = context.window_manager.roblox_facs_rows
        index = int(self.pose)
        if not 0 <= index < len(rows):
            return {'CANCELLED'}
        context.scene.frame_set(rows[index].frame)
        return {'FINISHED'}


# Shift+F is free in these editors in Blender's default keymap.
JUMP_KEYMAPS = (('Pose', 'EMPTY', 'WINDOW'), ('Object Mode', 'EMPTY', 'WINDOW'),
                ('Dopesheet', 'DOPESHEET_EDITOR', 'WINDOW'), ('Graph Editor', 'GRAPH_EDITOR', 'WINDOW'))
_keymap_items = []


def register_keymaps():
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is None:
        return
    for name, space, region in JUMP_KEYMAPS:
        keymap = keyconfig.keymaps.new(name=name, space_type=space, region_type=region)
        item = keymap.keymap_items.new(ROBLOXFACS_OT_jump_to_pose.bl_idname, 'F', 'PRESS', shift=True)
        _keymap_items.append((keymap, item))


def unregister_keymaps():
    for keymap, item in _keymap_items:
        try:
            keymap.keymap_items.remove(item)
        except (ReferenceError, RuntimeError):
            pass
    _keymap_items.clear()


classes = (ROBLOXFACS_PG_pose_row, ROBLOXFACS_UL_poses, ROBLOXFACS_OT_select_combination,
           ROBLOXFACS_PT_add_combination, ROBLOXFACS_PT_generate_settings, ROBLOXFACS_OT_manage_poses, ROBLOXFACS_OT_import_poses, ROBLOXFACS_OT_sort_poses, ROBLOXFACS_OT_jump_to_pose)


def register(poses):
    global _allowed, _combination_items, _signature
    _allowed = tuple((pose, pose, '', index + 1) for index, pose in enumerate(poses))
    _combination_items = (('NONE', 'None', '', 0), *((key, pose_label(key), desc, index)
                          for key, _, desc, index in _allowed))
    _signature = None
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.roblox_facs_rows = bpy.props.CollectionProperty(
        type=ROBLOXFACS_PG_pose_row, options={'SKIP_SAVE'})
    # Saved in each .blend file, so the choice is remembered per file.
    bpy.types.Scene.rbx_generate_poses = bpy.props.BoolProperty(
        name='Generate Poses', description='Create face keys for the ticked poses when you press OK',
        default=True)
    # The Add Poses pop-up's rig pick while no avatar rig is chosen.
    bpy.types.WindowManager.rbx_pose_rig = bpy.props.PointerProperty(
        type=bpy.types.Object, name='Rig',
        description='The rig the poses are for. OK makes it the avatar rig and gives it a new Action with '
                    'the ticked poses keyed (location and rotation at rest) and FACS Pose Markers on',
        poll=lambda self, obj: obj.type == 'ARMATURE' and obj.is_editable, options={'SKIP_SAVE'})
    # The Import pop-up's own rig pick; operators can't hold object pointers.
    bpy.types.WindowManager.rbx_import_rig = bpy.props.PointerProperty(
        type=bpy.types.Object, name='Other Rig', description='Pick another rig, in the viewport or from the list',
        poll=lambda self, obj: obj.type == 'ARMATURE', options={'SKIP_SAVE'})
    bpy.types.WindowManager.roblox_facs_row_index = bpy.props.IntProperty(
        min=-1, options={'SKIP_SAVE'}, get=playhead_pose_index, set=select_pose_frame)
    bpy.app.timers.register(tick, first_interval=0.1, persistent=True)
    register_keymaps()


def unregister():
    global _signature
    unregister_keymaps()
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    for name in ('roblox_facs_rows', 'roblox_facs_row_index', 'rbx_import_rig', 'rbx_pose_rig'):
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    if hasattr(bpy.types.Scene, 'rbx_generate_poses'):
        del bpy.types.Scene.rbx_generate_poses
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    _signature = None
