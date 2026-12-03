"""Give every FACS frame its own key on the export copy of the rig action.

Bones added after poses were authored are often keyed on only some FACS
frames. Blender then fills the gaps by interpolating from neighbouring poses,
and the Neutral frame can inherit a later pose. Blender's face preview measures
poses against Neutral so this goes unnoticed, but Roblox measures every pose
against the bind pose and adds active poses together, which multiplies the
offset and stretches the mesh. Missing frames are keyed at the bone's Neutral
key, or at rest when Neutral is not keyed either.
"""
import re

REST = {'location': (0., 0., 0.), 'rotation_euler': (0., 0., 0.),
        'rotation_quaternion': (1., 0., 0., 0.), 'rotation_axis_angle': (0., 0., 1., 0.),
        'scale': (1., 1., 1.)}
_BONE_PATH = re.compile(r'^pose\.bones\["(?:[^"\\]|\\.)*"\]\.(\w+)$')


def facs_frames(values):
    return sorted({int(m.group(1)) for key in values for m in [re.fullmatch(r'Frame(\d+)', key)] if m})


def _curves(action, slot=None):
    from bpy_extras import anim_utils
    if slot is not None:
        bag = anim_utils.action_get_channelbag_for_slot(action, slot)
        return list(bag.fcurves) if bag else []
    return [curve for layer in action.layers for strip in layer.strips
            for bag in strip.channelbags for curve in bag.fcurves]


def fill_missing_keys(action, frames, slot=None):
    """Key each pose-bone transform curve on every FACS frame it skips."""
    if not frames:
        return 0
    added = 0
    for curve in _curves(action, slot):
        match = _BONE_PATH.match(curve.data_path)
        if not match or match.group(1) not in REST or not len(curve.keyframe_points):
            continue
        keyed = {round(key.co.x) for key in curve.keyframe_points if abs(key.co.x - round(key.co.x)) < 1e-4}
        missing = [frame for frame in frames if frame not in keyed]
        if not missing:
            continue
        neutral = frames[0]
        value = next((key.co.y for key in curve.keyframe_points if abs(key.co.x - neutral) < 1e-4), None)
        if value is None:
            rest = REST[match.group(1)]
            if curve.array_index >= len(rest):
                continue
            value = rest[curve.array_index]
        for frame in missing:
            curve.keyframe_points.insert(frame, value, options={'FAST'})
            added += 1
        curve.update()
    return added


def prepare_export_action(clone, values, owned):
    """Swap the export clone onto a filled copy; the user's action is untouched."""
    animation = clone.animation_data
    action = animation.action if animation else None
    frames = facs_frames(values)
    if action is None or not frames:
        return 0
    slot = animation.action_slot
    copy = action.copy()
    owned.append(copy)
    animation.action = copy
    if slot is not None:
        animation.action_slot = copy.slots[slot.identifier]
        slot = animation.action_slot
    return fill_missing_keys(copy, frames, slot)

def _bone_channels(rig):
    """Transform curves of the rig's active action, grouped by pose bone."""
    animation = rig.animation_data
    action = animation.action if animation else None
    if action is None:
        return {}
    bones = {}
    for curve in _curves(action, animation.action_slot):
        match = _BONE_PATH.match(curve.data_path)
        if match and match.group(1) in REST:
            name = curve.data_path[len('pose.bones["'):curve.data_path.index('"]')]
            bones.setdefault(name, []).append(curve)
    return bones


def bone_channels(rig):
    """Per pose bone: its transform curves and the whole frames it has keys on."""
    import array
    channels = {}
    for name, curves in _bone_channels(rig).items():
        keyed = set()
        for curve in curves:
            points = curve.keyframe_points
            co = array.array('f', bytes(8 * len(points)))
            points.foreach_get('co', co)
            keyed.update(round(x) for x in co[0::2] if abs(x - round(x)) < 1e-4)
        channels[name] = (curves, keyed)
    return channels


def authored_pose(rig, frame, sampled, neutral=None, channels=None):
    """Replace in-between values for bones with no key on a FACS frame.

    A bone keyed on only some poses takes values interpolated from its
    neighbouring keys on the others. Those values were never authored, so a
    preview treats the bone as staying at Neutral there (rest on Neutral
    itself). A bone the user has moved by hand since the frame was evaluated
    keeps its live pose. Pass ``channels`` from ``bone_channels`` when
    sampling many frames.
    """
    from mathutils import Matrix
    result = dict(sampled)
    for name, (curves, keyed) in (channels or bone_channels(rig)).items():
        if name not in result or frame in keyed:
            continue
        bone = rig.pose.bones.get(name)
        if bone is None:
            continue
        hand_moved = any(abs(curve.evaluate(frame) - getattr(bone, curve.data_path.rsplit('.', 1)[1])[curve.array_index]) > 1e-5
                         for curve in curves if curve.array_index < len(getattr(bone, curve.data_path.rsplit('.', 1)[1])))
        if hand_moved:
            continue
        matrix, props = result[name]
        result[name] = ((neutral[name][0].copy() if neutral and name in neutral else Matrix.Identity(4)), props)
    return result
