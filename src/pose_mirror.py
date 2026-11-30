"""Mirror keyed facial controls across the armature's local X axis."""
import json
import re

import bpy
from mathutils import Matrix

from .controls.facs import pose_data, pose_list
from .controls.facs_generate import selected_pair

FOLLOW = ('eye_follow', 'jaw_follow')
DIRECTIONS = (
    ('LEFT_RIGHT', 'Left to Right', 'Copy left-side control motion to the right'),
    ('RIGHT_LEFT', 'Right to Left', 'Copy right-side control motion to the left'),
)


def counterpart(name):
    from .controls.facs import ALL_FACS_POSES
    parts = name.split('_')
    flipped = [re.sub(r'^Left|^Right|Left$|Right$',
                      lambda match: 'Right' if match[0] == 'Left' else 'Left',
                      part) for part in parts]
    if not set(flipped) <= set(ALL_FACS_POSES) or set(parts) == set(flipped):
        return None
    return '_'.join(sorted(flipped))


def mirror_basis(source, target):
    source_axes = source.bone.matrix_local.to_quaternion().to_matrix()
    target_axes = target.bone.matrix_local.to_quaternion().to_matrix()
    basis = (target_axes.transposed() @ Matrix.Diagonal((-1., 1., 1.)) @ source_axes).to_4x4()
    return source, target, basis, basis.inverted()
SCOPES = (
    ('CURRENT', 'Current Pose', 'Mirror the mapped pose at the playhead'),
    ('ALL', 'All Poses', 'Mirror all enabled expression frames'),
    ('SELECTED', 'Selected Poses', 'Mirror only the poses checked here'),
)


def control_pairs(rig, direction):
    manifest = json.loads(rig.get('rbc_manifest', '{}'))
    bones = {name: rig.pose.bones[name] for name in manifest.get('facial_controls', ())
             if name in rig.pose.bones}
    source_side = 'L' if direction == 'LEFT_RIGHT' else 'R'
    from .controls.v3 import side_of
    pairs = []
    for name, source in bones.items():
        other = bpy.utils.flip_name(name)
        if other == name:
            other = re.sub(r'(?i)(?<![a-z])(left|right)(?![a-z])',
                           lambda match: 'Right' if match[0].lower() == 'left' else 'Left', name)
        target = bones.get(other)
        if target is None or target == source or side_of(name, source.bone) != source_side:
            continue
        if side_of(other, target.bone) == source_side:
            continue
        pairs.append(mirror_basis(source, target))
    return pairs


def write_pose(frame, pairs, values):
    for (_, target, _, _), (matrix, follow) in zip(pairs, values):
        target.matrix_basis = matrix
        rotation = {'QUATERNION': 'rotation_quaternion', 'AXIS_ANGLE': 'rotation_axis_angle'}.get(
            target.rotation_mode, 'rotation_euler')
        for path in ('location', rotation, 'scale'):
            if not target.keyframe_insert(path, frame=frame, group=target.name):
                raise RuntimeError('Could not key ' + target.name)
        for key, value in follow.items():
            target[key] = value
            if not target.keyframe_insert('[' + json.dumps(key) + ']', frame=frame, group=target.name):
                raise RuntimeError(f'Could not key {key} on {target.name}')


def sample_pose(pairs, follow):
    return [(basis @ source.matrix_basis @ inverse,
             {key: source[key] for key in FOLLOW if follow and key in source and key in target})
            for source, target, basis, inverse in pairs]


def requested_frames(context, body, settings, chosen):
    rows = pose_data.enabled_entries(body)
    if settings.scope == 'CURRENT':
        return [frame for frame, _, _ in rows
                if frame == context.scene.frame_current and context.scene.frame_subframe == 0]
    if settings.scope == 'ALL':
        return [frame for frame, _, _ in rows]
    return [frame for frame, _, name in rows if name in chosen]


class RBXSUITE_PG_mirror_settings(bpy.types.PropertyGroup):
    direction: bpy.props.EnumProperty(name='Direction', items=DIRECTIONS)
    scope: bpy.props.EnumProperty(name='Poses', items=SCOPES)
    follow: bpy.props.BoolProperty(name='Copy Follow Values', default=True,
                                   description='Copy Eye Follow and Jaw Follow where both controls support them')
    selected: bpy.props.StringProperty(default='[]', options={'HIDDEN'})


class RBXSUITE_UL_mirror_poses(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.prop(item, 'enabled', text=pose_list.pose_label(item.name.replace('_', ' + ')))


class RBXSUITE_PG_mirror_pose_row(bpy.types.PropertyGroup):
    enabled: bpy.props.BoolProperty()


class MirrorSettingsUI:
    def load_settings(self, context):
        settings = context.scene.rbx_mirror_pose_settings
        self.direction, self.scope, self.follow = settings.direction, settings.scope, settings.follow
        self.rows.clear()
        chosen = set(json.loads(settings.selected))
        for _, _, name in pose_data.enabled_entries(pose_list.active(context)):
            row = self.rows.add()
            row.name, row.enabled = name, name in chosen

    def draw(self, context):
        self.layout.prop(self, 'direction', text='Direction')
        self.layout.prop(self, 'scope', text='Poses')
        if self.scope == 'SELECTED':
            self.layout.template_list('RBXSUITE_UL_mirror_poses', '', self, 'rows',
                                      self, 'index', rows=5, sort_lock=True)
        self.layout.prop(self, 'follow')


class RBXSUITE_OT_mirror_settings(MirrorSettingsUI, bpy.types.Operator):
    bl_idname = 'rbx_suite.mirror_pose_settings'
    bl_label = 'Mirror Poses Settings'
    bl_options = {'INTERNAL'}

    direction: bpy.props.EnumProperty(items=DIRECTIONS)
    scope: bpy.props.EnumProperty(items=SCOPES)
    follow: bpy.props.BoolProperty(name='Copy Follow Values')
    rows: bpy.props.CollectionProperty(type=RBXSUITE_PG_mirror_pose_row)
    index: bpy.props.IntProperty()

    def invoke(self, context, event):
        self.load_settings(context)
        return context.window_manager.invoke_props_dialog(self, width=340)

    def execute(self, context):
        settings = context.scene.rbx_mirror_pose_settings
        settings.direction, settings.scope, settings.follow = self.direction, self.scope, self.follow
        settings.selected = json.dumps([row.name for row in self.rows if row.enabled])
        return {'FINISHED'}


class RBXSUITE_OT_mirror_pose(MirrorSettingsUI, bpy.types.Operator):
    bl_idname = 'rbx_suite.mirror_pose'
    bl_label = 'Mirror Poses'
    bl_description = 'Mirror one side of the face onto the other at the chosen frames in the active Action'
    bl_options = {'REGISTER', 'UNDO'}

    direction: bpy.props.EnumProperty(items=DIRECTIONS, options={'SKIP_SAVE'})
    scope: bpy.props.EnumProperty(items=SCOPES, options={'SKIP_SAVE'})
    follow: bpy.props.BoolProperty(name='Copy Follow Values', options={'SKIP_SAVE'})
    rows: bpy.props.CollectionProperty(type=RBXSUITE_PG_mirror_pose_row, options={'SKIP_SAVE'})
    index: bpy.props.IntProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        self.load_settings(context)
        return self.execute(context)

    def execute(self, context):
        scene = context.scene
        if not any(self.properties.is_property_set(key) for key in ('scope', 'direction', 'follow')):
            self.load_settings(context)
        try:
            rig, body = selected_pair(context)
            animation = rig.animation_data
            if not animation or not animation.action or animation.use_tweak_mode:
                raise ValueError('Assign a facial Action and leave NLA Tweak Mode first')
            if not animation.action.is_editable:
                raise ValueError('The active Action is read-only')
            if rig.mode == 'EDIT':
                raise ValueError('Leave Edit Mode to mirror facial poses')
            frames = requested_frames(context, body, self, {row.name for row in self.rows if row.enabled})
            if not frames:
                raise ValueError('Choose a mapped expression frame or select poses in Mirror Pose Settings')
            pairs = control_pairs(rig, self.direction)
            if not pairs:
                raise ValueError('No left and right facial control pairs were found')
        except ValueError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}

        nla = animation.use_nla
        original_frame, subframe = scene.frame_current, scene.frame_subframe
        samples = {}
        writing = False
        try:
            animation.use_nla = False
            # Read all source frames before writing any new keys.
            for frame in frames:
                if frame != scene.frame_current or scene.frame_subframe:
                    scene.frame_set(frame)
                samples[frame] = sample_pose(pairs, self.follow)
            for frame, values in samples.items():
                scene.frame_set(frame)
                writing = True
                write_pose(frame, pairs, values)
        except Exception as error:
            if writing:
                # Keep Blender's undo step available if some keys were already written.
                self.report({'WARNING'}, f'Mirror Poses stopped. Undo to restore the previous pose keys. {error}')
                return {'FINISHED'}
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        finally:
            animation.use_nla = nla
            scene.frame_set(original_frame, subframe=subframe)
        count = len(frames)
        self.report({'INFO'}, f'Mirrored {count} {"pose" if count == 1 else "poses"} in {animation.action.name}')
        return {'FINISHED'}


# Pose menu labels. Keep them here so they are easy to rename.
FLIP_CURRENT_LABEL = 'Flip Pose to Other Side'
FLIP_ALL_LABEL = 'Flip All Poses to Other Side'
GO_TO_LABEL = 'Go to Other Side Pose'
AUTO_FLIP_LABEL = 'Auto Flip to Other Side'


def flip_setup(context):
    """Validate the rig and return what a counterpart flip needs. Raises ValueError."""
    from . import pose_preview
    rig, body = selected_pair(context)
    animation = rig.animation_data
    if (pose_preview.running() or rig.mode == 'EDIT' or not animation or
            not animation.action or not animation.action.is_editable or animation.use_tweak_mode):
        raise ValueError('Stop preview and select an editable facial Action in Object or Pose Mode')
    pairs = control_pairs(rig, 'LEFT_RIGHT') + control_pairs(rig, 'RIGHT_LEFT')
    if not pairs:
        raise ValueError('No paired facial controls were found')
    paired = {source.name for source, *_ in pairs}
    for name in json.loads(rig['rbc_manifest']).get('facial_controls', ()):
        bone = rig.pose.bones.get(name)
        if bone and name not in paired and abs(bone.bone.head_local.x) < max(1e-6, bone.length * 0.01):
            pairs.append(mirror_basis(bone, bone))
    frames = {name: frame for frame, _, name in pose_data.entries(body)}
    return rig, body, animation, pairs, frames


def check_new_counterpart(body, target_name):
    """Raise ValueError if a missing counterpart pose cannot be added to the pose list."""
    parts = target_name.split('_')
    if len(parts) > 1 and not set(parts) <= {name for _, _, name in pose_data.enabled_entries(body)}:
        raise ValueError('Enable the base poses for the mirrored combination first')
    obj = pose_data.preference_owner(body)
    if not obj or not obj.is_editable:
        raise ValueError('The pose list is read-only')


def pose_sides(name):
    parts = name.split('_')
    return (any(part.startswith('Left') or part.endswith('Left') for part in parts),
            any(part.startswith('Right') or part.endswith('Right') for part in parts))


def flip_poses(context, scene, body, animation, pairs, frames, jobs, jump=True):
    """Flip each (source, target) pose pair. Reads every source before writing.

    Returns the list of (target name, target frame, added). Raises on failure;
    the caller reports whether keys were already written via the 'writing' flag.
    """
    state = {'writing': False}
    next_frame = max(frames.values()) + 1
    plan = []
    for source_name, target_name in jobs:
        if target_name in frames:
            plan.append((source_name, target_name, frames[target_name], False))
        else:
            plan.append((source_name, target_name, next_frame, True))
            next_frame += 1
    nla = animation.use_nla
    original_frame, subframe = scene.frame_current, scene.frame_subframe
    finished = False
    try:
        animation.use_nla = False
        samples = []
        for source_name, _, _, _ in plan:
            source = frames[source_name]
            if (scene.frame_current, scene.frame_subframe) != (source, 0):
                scene.frame_set(source)
            samples.append(sample_pose(pairs, follow=True))
        added_any = False
        for (_, target_name, target, added), values in zip(plan, samples):
            scene.frame_set(target)
            state['writing'] = True
            write_pose(target, pairs, values)
            if added:
                if pose_data.append_pose(body, scene, target_name) != target:
                    raise RuntimeError('The pose list changed while flipping')
                scene.frame_end = max(scene.frame_end, target)
                added_any = True
        if added_any:
            pose_list.refresh(context)
        finished = True
    except Exception as error:
        error.rbx_writing = state['writing']
        raise
    finally:
        animation.use_nla = nla
        if finished and jump and len(plan) == 1:
            scene.frame_set(plan[0][2])
        else:
            scene.frame_set(original_frame, subframe=subframe)
    return [(target_name, target, added) for _, target_name, target, added in plan]


def report_failure(operator, error):
    writing = getattr(error, 'rbx_writing', False)
    operator.report({'WARNING'}, f'Flipping stopped. {error}' + (' Use Undo to restore previous keys.' if writing else ''))
    return {'FINISHED'} if writing else {'CANCELLED'}


def flip_single(operator, context, source_name):
    scene = context.scene
    try:
        rig, body, animation, pairs, frames = flip_setup(context)
        target_name = counterpart(source_name)
        if not target_name or source_name not in frames:
            raise ValueError('Choose a sided pose with a counterpart')
        if target_name not in frames:
            check_new_counterpart(body, target_name)
    except ValueError as error:
        operator.report({'WARNING'}, str(error))
        return {'CANCELLED'}
    try:
        (_, target, _), = flip_poses(context, scene, body, animation, pairs, frames,
                                     [(source_name, target_name)], jump=False)
    except Exception as error:
        return report_failure(operator, error)
    operator.report({'INFO'}, f'Mirrored to {pose_list.pose_label(target_name)} on frame {target}')
    return {'FINISHED'}


def current_pose_name(context):
    """Name of the mapped pose at the playhead, or None."""
    scene = context.scene
    if scene.frame_subframe:
        return None
    try:
        _, body = selected_pair(context)
    except ValueError:
        return None
    for frame, _, name in pose_data.entries(body):
        if frame == scene.frame_current:
            return name
    return None


class RBXSUITE_OT_mirror_to_counterpart(bpy.types.Operator):
    bl_idname = 'rbx_suite.mirror_to_counterpart'
    bl_label = 'Flip to Opposite Side'
    bl_description = 'Flip facial motion into the matching pose on the opposite side'
    bl_options = {'UNDO', 'INTERNAL'}

    source_name: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        return flip_single(self, context, self.source_name)


class RBXSUITE_OT_flip_current_pose(bpy.types.Operator):
    bl_idname = 'rbx_suite.flip_current_pose'
    bl_label = FLIP_CURRENT_LABEL
    bl_description = ('Flip the facial pose shown at the playhead into its matching pose '
                      'on the other side. The playhead stays on this pose')
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'POSE'

    def execute(self, context):
        name = current_pose_name(context)
        if not name:
            self.report({'WARNING'}, 'Move the playhead to a mapped facial pose frame first')
            return {'CANCELLED'}
        if not counterpart(name):
            self.report({'WARNING'}, f'{pose_list.pose_label(name)} has no pose on the other side')
            return {'CANCELLED'}
        return flip_single(self, context, name)


class RBXSUITE_OT_go_to_counterpart(bpy.types.Operator):
    bl_idname = 'rbx_suite.go_to_counterpart'
    bl_label = GO_TO_LABEL
    bl_description = 'Move the playhead to the matching pose on the other side'
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'POSE'

    def execute(self, context):
        name = current_pose_name(context)
        target = counterpart(name) if name else None
        try:
            _, body = selected_pair(context)
        except ValueError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        frames = {pose: frame for frame, _, pose in pose_data.entries(body)}
        if not target or target not in frames:
            self.report({'WARNING'}, 'Move the playhead to a sided pose whose other side exists')
            return {'CANCELLED'}
        context.scene.frame_set(frames[target])
        return {'FINISHED'}


class RBXSUITE_OT_flip_all_poses(bpy.types.Operator):
    bl_idname = 'rbx_suite.flip_all_poses'
    bl_label = FLIP_ALL_LABEL
    bl_description = ('Flip every enabled pose on one side into its matching pose on the other side. '
                      'Poses without a counterpart are skipped')
    bl_options = {'REGISTER', 'UNDO'}

    direction: bpy.props.EnumProperty(name='Direction', items=(
        ('LEFT_RIGHT', 'Left to Right', 'Flip poses with Left in their name into their Right counterparts'),
        ('RIGHT_LEFT', 'Right to Left', 'Flip poses with Right in their name into their Left counterparts'),
    ))

    @classmethod
    def poll(cls, context):
        return context.mode == 'POSE'

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=260, confirm_text='Flip')

    def draw(self, context):
        self.layout.prop(self, 'direction', expand=True)

    def execute(self, context):
        scene = context.scene
        try:
            rig, body, animation, pairs, frames = flip_setup(context)
        except ValueError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        left_first = self.direction == 'LEFT_RIGHT'
        jobs, skipped = [], 0
        for _, _, name in pose_data.enabled_entries(body):
            left, right = pose_sides(name)
            if not ((left and not right) if left_first else (right and not left)):
                continue
            target_name = counterpart(name)
            try:
                if not target_name:
                    raise ValueError
                if target_name not in frames:
                    check_new_counterpart(body, target_name)
            except ValueError:
                skipped += 1
                continue
            jobs.append((name, target_name))
        side = 'Left' if left_first else 'Right'
        if not jobs:
            self.report({'WARNING'}, f'No {side} poses with a counterpart were found'
                        + (f' ({skipped} skipped)' if skipped else ''))
            return {'CANCELLED'}
        try:
            results = flip_poses(context, scene, body, animation, pairs, frames, jobs)
        except Exception as error:
            return report_failure(self, error)
        added = sum(1 for *_, new in results if new)
        message = f'Flipped {len(results)} {"pose" if len(results) == 1 else "poses"} {self.direction_label()}'
        if added:
            message += f', added {added}'
        if skipped:
            message += f', skipped {skipped} without a counterpart'
        self.report({'INFO'}, message)
        return {'FINISHED'}

    def direction_label(self):
        return 'Left to Right' if self.direction == 'LEFT_RIGHT' else 'Right to Left'


class _MenuLayout:
    """Forwards to the Pose menu layout and adds the flip group after Paste Pose Flipped."""

    def __init__(self, layout):
        self._layout = layout
        self.inserted = False

    def __getattr__(self, name):
        return getattr(self._layout, name)

    def __setattr__(self, name, value):
        if name in ('_layout', 'inserted'):
            object.__setattr__(self, name, value)
        else:
            setattr(self._layout, name, value)

    def operator(self, idname, *args, **kwargs):
        props = self._layout.operator(idname, *args, **kwargs)
        if idname == 'pose.paste' and kwargs.get('icon') == 'PASTEFLIPDOWN' and not self.inserted:
            draw_flip_items(self._layout)
            self.inserted = True
        return props


class _MenuSelf:
    def __init__(self, menu, layout):
        object.__setattr__(self, '_menu', menu)
        object.__setattr__(self, 'layout', layout)

    def __getattr__(self, name):
        return getattr(self._menu, name)


def draw_flip_items(layout):
    layout.separator()
    layout.operator('rbx_suite.flip_current_pose', icon='ARROW_LEFTRIGHT')
    layout.operator('rbx_suite.go_to_counterpart', icon='FRAME_NEXT')
    layout.operator('rbx_suite.flip_all_poses', text=FLIP_ALL_LABEL, icon='POSE_HLT')
    scene = bpy.context.scene
    if scene is not None and hasattr(scene, 'rbx_auto_flip_poses'):
        layout.prop(scene, 'rbx_auto_flip_poses', text=AUTO_FLIP_LABEL)


def wrap_pose_menu_draw(original):
    def draw(menu, context):
        proxy = _MenuLayout(menu.layout)
        original(_MenuSelf(menu, proxy), context)
        if not proxy.inserted:
            # Fallback if Blender's Pose menu changes: keep the items reachable.
            draw_flip_items(menu.layout)
    draw._rbx_original = original
    return draw


def install_pose_menu():
    menu = getattr(bpy.types, 'VIEW3D_MT_pose', None)
    if menu is None:
        return
    funcs = menu._dyn_ui_initialize()
    for index, func in enumerate(funcs):
        if getattr(func, '__qualname__', '') == 'VIEW3D_MT_pose.draw':
            funcs[index] = wrap_pose_menu_draw(func)
            return
    menu.append(draw_flip_fallback)


def draw_flip_fallback(menu, context):
    menu.layout.separator()
    draw_flip_items(menu.layout)


def uninstall_pose_menu():
    menu = getattr(bpy.types, 'VIEW3D_MT_pose', None)
    if menu is None:
        return
    funcs = getattr(menu.draw, '_draw_funcs', None) or []
    for index, func in enumerate(funcs):
        original = getattr(func, '_rbx_original', None)
        if original is not None:
            funcs[index] = original
    menu.remove(draw_flip_fallback)


def draw_counterpart_menu(menu, context):
    from . import pose_preview
    item = getattr(context, 'rbx_facs_pose_item', None)
    if item is None:
        return
    row = menu.layout.row()
    row.enabled = bool(counterpart(item.name)) and not pose_preview.running()
    row.operator_context = 'EXEC_DEFAULT'
    row.operator('rbx_suite.mirror_to_counterpart', icon='MOD_MIRROR').source_name = item.name
    menu.layout.separator()


CLASSES = (RBXSUITE_PG_mirror_settings, RBXSUITE_PG_mirror_pose_row, RBXSUITE_UL_mirror_poses,
           RBXSUITE_OT_mirror_settings, RBXSUITE_OT_mirror_pose, RBXSUITE_OT_mirror_to_counterpart,
           RBXSUITE_OT_flip_current_pose, RBXSUITE_OT_go_to_counterpart, RBXSUITE_OT_flip_all_poses)


# ---------------------------------------------------------------------------
# Auto Flip to Other Side: when a keyed edit changes the sided pose shown at the
# playhead, flip it into its existing counterpart. Event driven: the depsgraph
# handler only notices Action updates and schedules one short debounced timer.

_auto = {'busy': False, 'pending': False, 'seen': {}}
AUTO_DELAY = 0.4


def _signature(pairs):
    """One comparable entry per control pair, so only edited controls are flipped."""
    values = sample_pose(pairs, follow=True)
    return tuple((tuple(round(v, 5) for row in matrix for v in row),
                  tuple(sorted((k, round(float(v), 5)) for k, v in follow.items())))
                 for matrix, follow in values)


def _auto_target(context):
    """(rig, body, animation, pairs, frames, source, target) for the pose at the playhead, or None."""
    from . import pose_preview
    scene = context.scene
    if scene is None or not getattr(scene, 'rbx_auto_flip_poses', False) or pose_preview.running():
        return None
    screen = getattr(context, 'screen', None)
    if screen is not None and screen.is_animation_playing:
        return None
    name = current_pose_name(context)
    target = counterpart(name) if name else None
    if not target:
        return None
    try:
        rig, body, animation, pairs, frames = flip_setup(context)
    except (ValueError, KeyError):
        return None
    if rig.mode != 'POSE' or target not in frames or name not in frames:
        return None
    return rig, body, animation, pairs, frames, name, target


def _remember(context):
    found = _auto_target(context)
    if found:
        rig, *_, pairs, _, name, _ = found
        _auto['seen'][(rig.name, rig.animation_data.action.name, name)] = _signature(pairs)


def _run_auto_flip():
    _auto['pending'] = False
    if _auto['busy']:
        return None
    context = bpy.context
    found = _auto_target(context)
    if not found:
        return None
    rig, body, animation, pairs, frames, name, target = found
    key = (rig.name, animation.action.name, name)
    signature = _signature(pairs)
    previous = _auto['seen'].get(key)
    _auto['seen'][key] = signature
    if previous is None or previous == signature:
        return None
    edited = [pair for pair, old, new in zip(pairs, previous, signature) if old != new]
    _auto['busy'] = True
    try:
        flip_poses(context, context.scene, body, animation, edited, frames, [(name, target)], jump=False)
        bpy.ops.ed.undo_push(message=AUTO_FLIP_LABEL)
    except Exception as error:
        print('Avatar Suite: auto flip stopped:', error)
    finally:
        _auto['busy'] = False
        # Our own frame changes may have restored the source pose; keep its signature current.
        _remember(context)
    return None


@bpy.app.handlers.persistent
def _auto_depsgraph(scene, depsgraph):
    if _auto['busy'] or _auto['pending'] or not getattr(scene, 'rbx_auto_flip_poses', False):
        return
    if any(isinstance(update.id, bpy.types.Action) for update in depsgraph.updates):
        _auto['pending'] = True
        bpy.app.timers.register(_run_auto_flip, first_interval=AUTO_DELAY)


@bpy.app.handlers.persistent
def _auto_frame(scene, depsgraph=None):
    if not _auto['busy'] and getattr(scene, 'rbx_auto_flip_poses', False):
        _remember(bpy.context)


def _auto_toggled(scene, context):
    _auto['seen'].clear()
    if scene.rbx_auto_flip_poses:
        _remember(context)


AUTO_HANDLERS = ((bpy.app.handlers.depsgraph_update_post, _auto_depsgraph),
                 (bpy.app.handlers.frame_change_post, _auto_frame))


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.rbx_mirror_pose_settings = bpy.props.PointerProperty(type=RBXSUITE_PG_mirror_settings)
    bpy.types.Scene.rbx_auto_flip_poses = bpy.props.BoolProperty(
        name=AUTO_FLIP_LABEL, default=False, update=_auto_toggled,
        description='While on, keyed changes to a sided facial pose at the playhead are flipped '
                    'into its existing pose on the other side')
    for handlers, func in AUTO_HANDLERS:
        handlers.append(func)
    install_pose_menu()


def unregister():
    uninstall_pose_menu()
    for handlers, func in AUTO_HANDLERS:
        if func in handlers:
            handlers.remove(func)
    if bpy.app.timers.is_registered(_run_auto_flip):
        bpy.app.timers.unregister(_run_auto_flip)
    _auto.update(busy=False, pending=False, seen={})
    del bpy.types.Scene.rbx_auto_flip_poses
    del bpy.types.Scene.rbx_mirror_pose_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
