"""Mirror keyed facial controls across the armature's local X axis."""
import json
import re

import bpy
from mathutils import Matrix

from .controls.facs import pose_data, pose_list
from .controls.facs_generate import selected_pair

FOLLOW = ('eye_follow', 'jaw_follow')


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


def _rotation_path(bone):
    return {'QUATERNION': 'rotation_quaternion', 'AXIS_ANGLE': 'rotation_axis_angle'}.get(
        bone.rotation_mode, 'rotation_euler')


def write_pose(frame, pairs, values):
    """Key the flipped values on ``frame`` without moving the playhead.

    Each target bone takes the value only while it is keyed and gets its own pose
    back straight after, so the viewport never shows another frame (rendered
    viewports such as Cycles would flash it) and unkeyed edits stay as they are.
    """
    saved = {}
    for (_, target, _, _), _ in zip(pairs, values):
        if target.name not in saved:
            saved[target.name] = (target, target.matrix_basis.copy(),
                                  {key: target[key] for key in FOLLOW if key in target})
    try:
        for (_, target, _, _), (matrix, follow) in zip(pairs, values):
            target.matrix_basis = matrix
            for path in ('location', _rotation_path(target), 'scale'):
                if not target.keyframe_insert(path, frame=frame, group=target.name):
                    raise RuntimeError('Could not key ' + target.name)
            for key, value in follow.items():
                target[key] = value
                if not target.keyframe_insert('[' + json.dumps(key) + ']', frame=frame, group=target.name):
                    raise RuntimeError(f'Could not key {key} on {target.name}')
    finally:
        for target, matrix, follow in saved.values():
            target.matrix_basis = matrix
            for key, value in follow.items():
                target[key] = value


def key_unkeyed_edits(rig, frame, bones):
    """Key these bones on ``frame`` where what is shown differs from their keys.

    Clearing or moving one bone with X-Axis Mirror also changes the other side,
    but Auto Keying keys only the selected bone; without a key the other bone
    jumps back on the next frame change, and the pose stops matching its
    counterpart that Auto Flip just keyed.
    """
    from .facs_keys import _curves
    animation = rig.animation_data
    curves = {}
    for curve in _curves(animation.action, animation.action_slot):
        curves[(curve.data_path, curve.array_index)] = curve
    for bone in bones:
        stale = []
        for path in ('location', _rotation_path(bone), 'scale'):
            values = getattr(bone, path)
            for index in range(len(values)):
                curve = curves.get((bone.path_from_id(path), index))
                if curve is None or curve.mute or abs(curve.evaluate(frame) - values[index]) > 1e-5:
                    stale.append(path)
                    break
        for path in stale:
            bone.keyframe_insert(path, frame=frame, group=bone.name)


def sample_pose(pairs, follow):
    return [(basis @ source.matrix_basis @ inverse,
             {key: source[key] for key in FOLLOW if follow and key in source and key in target})
            for source, target, basis, inverse in pairs]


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
    # The pose list lives on the avatar rig; old Frame properties left on the
    # body mesh are not read (they go stale after an import reorder).
    poses = pose_list.active(context)
    if poses is None:
        raise ValueError('Choose the avatar rig first')
    frames = {name: frame for frame, _, name in pose_data.entries(poses)}
    return rig, poses, animation, pairs, frames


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
    moved = False
    finished = False
    try:
        samples = []
        for source_name, _, _, _ in plan:
            source = frames[source_name]
            # The pose at the playhead is read as shown. Other poses need a frame change,
            # which only the Flip menu items do (Auto Flip always reads the shown pose).
            if (scene.frame_current, scene.frame_subframe) != (source, 0):
                animation.use_nla = False
                scene.frame_set(source)
                moved = True
            samples.append(sample_pose(pairs, follow=True))
        added_any = False
        for (_, target_name, target, added), values in zip(plan, samples):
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
        elif moved:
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
    for frame, _, name in pose_data.entries(pose_list.active(context)):
        if frame == scene.frame_current:
            return name
    return None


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
        frames = {pose: frame for frame, _, pose in pose_data.entries(pose_list.active(context))}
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


CLASSES = (RBXSUITE_OT_flip_current_pose, RBXSUITE_OT_go_to_counterpart, RBXSUITE_OT_flip_all_poses)


# ---------------------------------------------------------------------------
# Auto Flip to Other Side: when a keyed edit changes the sided pose shown at the
# playhead, flip it into its existing counterpart. Event driven: the depsgraph
# handler only notices Action updates and schedules one short debounced timer.

# seen: last pose read per (rig, action, pose), to find which controls an edit changed.
# history: per (rig, action, pose, pose reading), the controls Auto Flip copied for it.
# The copy has no undo step of its own, so after Undo or Redo the other side can be one
# edit behind; history lets _resync copy those controls again.
_auto = {'busy': False, 'pending': False, 'seen': {}, 'history': {}}
HISTORY_LIMIT = 500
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
    if _auto['busy'] or _auto.get('resync'):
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
    changed = [index for index, (old, new) in enumerate(zip(previous, signature)) if old != new]
    _record(key, signature, changed)
    _flip_now(context, found, changed)
    return None


def _record(key, signature, changed):
    history = _auto['history']
    entry = history.pop((*key, signature), set())
    history[(*key, signature)] = entry | set(changed)
    while len(history) > HISTORY_LIMIT:
        history.pop(next(iter(history)))


def _flip_now(context, found, indexes):
    rig, body, animation, pairs, frames, name, target = found
    edited = [pairs[index] for index in sorted(indexes) if index < len(pairs)]
    if not edited:
        return
    _auto['busy'] = True
    try:
        # No undo step of its own: the flip rides along with the user's edit, so one
        # Ctrl+Z takes back both sides (a separate step made undo need two presses).
        flip_poses(context, context.scene, body, animation, edited, frames, [(name, target)], jump=False)
        # Keep the shown pose equal to its counterpart: edited bones that Auto Keying
        # left unkeyed (the mirrored side of an X-Axis Mirror edit) get keyed here too.
        key_unkeyed_edits(rig, frames[name], {source.name: source for source, *_ in edited}.values())
    except Exception as error:
        print('Avatar Suite: auto flip stopped:', error)
    finally:
        _auto['busy'] = False
        _remember(context)
        # Our own keys are not an edit to react to.
        from . import action_edits
        action_edits.remember('auto_flip', animation.action)


def _resync():
    """After Undo or Redo: copy again what Auto Flip copied for the pose as it is now."""
    _auto['resync'] = False
    if _auto['busy']:
        return None
    context = bpy.context
    found = _auto_target(context)
    if not found:
        return None
    rig, body, animation, pairs, frames, name, target = found
    key = (rig.name, animation.action.name, name)
    signature = _signature(pairs)
    _auto['seen'][key] = signature
    indexes = _auto['history'].get((*key, signature))
    if indexes:
        _flip_now(context, found, indexes)
    return None


@bpy.app.handlers.persistent
def _auto_before_undo_redo(scene, *args):
    # An edit made just before Undo/Redo may not have been flipped yet: note which
    # controls it changed, so _resync can copy them if Redo brings that edit back.
    if not _auto['pending'] or _auto['busy'] or not getattr(scene, 'rbx_auto_flip_poses', False):
        return
    found = _auto_target(bpy.context)
    if not found:
        return
    rig, body, animation, pairs, frames, name, target = found
    key = (rig.name, animation.action.name, name)
    previous = _auto['seen'].get(key)
    signature = _signature(pairs)
    if previous is not None and previous != signature:
        _record(key, signature, [index for index, (old, new) in enumerate(zip(previous, signature))
                                 if old != new])


@bpy.app.handlers.persistent
def _auto_undo_redo(scene, *args):
    if not getattr(scene, 'rbx_auto_flip_poses', False):
        return
    # Undo/Redo restored older data: the remembered pose readings no longer describe it.
    _auto['resync'] = True
    if not bpy.app.timers.is_registered(_resync):
        bpy.app.timers.register(_resync, first_interval=0.0)


@bpy.app.handlers.persistent
def _auto_depsgraph(scene, depsgraph):
    if _auto['busy'] or not getattr(scene, 'rbx_auto_flip_poses', False):
        return
    from . import action_edits
    # Only real key edits count: showing or hiding a collection also lists the Action.
    rig = getattr(scene, 'rbc_armature', None)
    animation = rig.animation_data if rig else None
    if (action_edits.keys_changed('auto_flip', depsgraph, animation.action if animation else None)
            and not _auto['pending']):
        _auto['pending'] = True
        bpy.app.timers.register(_run_auto_flip, first_interval=AUTO_DELAY)


@bpy.app.handlers.persistent
def _auto_frame(scene, depsgraph=None):
    if not _auto['busy'] and getattr(scene, 'rbx_auto_flip_poses', False):
        _remember(bpy.context)


def _auto_toggled(scene, context):
    _auto['seen'].clear()
    _auto['history'].clear()
    if scene.rbx_auto_flip_poses:
        _remember(context)
        rig = getattr(scene, 'rbc_armature', None)
        if rig and rig.animation_data:
            from . import action_edits
            action_edits.remember('auto_flip', rig.animation_data.action)


AUTO_HANDLERS = ((bpy.app.handlers.depsgraph_update_post, _auto_depsgraph),
                 (bpy.app.handlers.frame_change_post, _auto_frame),
                 (bpy.app.handlers.undo_pre, _auto_before_undo_redo),
                 (bpy.app.handlers.redo_pre, _auto_before_undo_redo),
                 (bpy.app.handlers.undo_post, _auto_undo_redo),
                 (bpy.app.handlers.redo_post, _auto_undo_redo))


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.rbx_auto_flip_poses = bpy.props.BoolProperty(
        name=AUTO_FLIP_LABEL, default=False, update=_auto_toggled,
        description='While on, keyed changes to a sided facial pose at the playhead are flipped '
                    'into its existing pose on the other side')
    for handlers, func in AUTO_HANDLERS:
        handlers.append(func)


def unregister():
    for handlers, func in AUTO_HANDLERS:
        if func in handlers:
            handlers.remove(func)
    for timer in (_run_auto_flip, _resync):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    _auto.update(busy=False, pending=False, resync=False, seen={}, history={})
    del bpy.types.Scene.rbx_auto_flip_poses
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
