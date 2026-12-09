"""Export pose ordering and matching timeline-marker synchronization."""
import re


def entries(obj):
    """(frame, 'FrameN', pose) rows of a pose list (a PoseStore), Neutral excluded."""
    if obj is None:
        return []
    result = []
    for key in obj.keys():
        match = re.fullmatch(r"Frame(\d+)", key)
        if match and int(match[1]) > 0:
            result.append((int(match[1]), key, str(obj[key])))
    return sorted(result)


DISABLED_KEY = 'rbc_facs_disabled_poses'


def preference_owner(obj):
    return obj.rig if obj is not None else None


def disabled_poses(obj):
    from . import CORE_FACS_POSES
    owner = preference_owner(obj)
    return set(owner.get(DISABLED_KEY, ())).difference(CORE_FACS_POSES) if owner else set()


def effective_disabled(obj, names):
    from . import ALL_FACS_POSES
    disabled = disabled_poses(obj)
    available = (set(names) & set(ALL_FACS_POSES)) - disabled
    disabled.update(name for name in names if '_' in name and not set(name.split('_')) <= available)
    return disabled


def enabled_entries(obj):
    rows = entries(obj)
    disabled = effective_disabled(obj, [row[2] for row in rows])
    return [row for row in rows if row[2] not in disabled]


def enabled_definitions(scene):
    from ...facs_workflow import definitions, store
    mapping = definitions(scene)
    expression_keys = [key for key in mapping if re.fullmatch(r'Frame[1-9]\d*', key)]
    disabled = effective_disabled(store(scene), [mapping[key] for key in expression_keys])
    return {key: name for key, name in mapping.items()
            if key not in expression_keys or name not in disabled}


def synchronize(obj, scene, poses, frames=None):
    old = entries(obj)
    if poses and 'Frame0' not in obj:
        obj['Frame0'] = 'Neutral'
    for frame, key, name in old:
        del obj[key]
    for frame, name in zip(frames if frames is not None else range(1, len(poses) + 1), poses):
        obj[f"Frame{frame}"] = name
    sync_markers(scene,obj)


def append_pose(obj, scene, name):
    """Append without closing pre-existing frame gaps or moving other poses."""
    frame = max((row[0] for row in entries(obj)), default=0) + 1
    if 'Frame0' not in obj:
        obj['Frame0'] = 'Neutral'
    obj[f'Frame{frame}'] = name
    sync_markers(scene,obj)
    return frame

def current_action(scene):
    rig=scene.rbc_armature or scene.roblox_facs_settings.root_armature
    return rig.animation_data.action if rig and rig.animation_data else None


def sync_markers(scene, obj, enabled=None):
    import json
    action=current_action(scene)
    if not action or not action.is_editable:
        return
    if enabled is None:
        enabled=bool(action.get('_rbx_owned_pose_markers'))
    if not enabled and '_rbx_owned_pose_markers' not in action:
        return
    key='_rbx_owned_pose_markers'
    owned={tuple(pair) for pair in json.loads(action.get(key,'[]'))}
    if not enabled:
        for marker in list(action.pose_markers):
            if (marker.name,marker.frame) in owned:
                action.pose_markers.remove(marker)
        del action[key]
        return
    desired={(name,frame) for frame,_,name in enabled_entries(obj)} if enabled else set()
    obsolete=owned-desired
    for marker in list(action.pose_markers):
        pair=(marker.name,marker.frame)
        if pair in obsolete:
            action.pose_markers.remove(marker)
    existing={(m.name,m.frame) for m in action.pose_markers}
    keep=owned & desired & existing
    for name,frame in sorted(desired-existing,key=lambda pair:pair[1]):
        # Blender requires unique marker names. Preserve user-created names.
        if action.pose_markers.get(name):
            continue
        marker=action.pose_markers.new(name)
        marker.frame=frame
        keep.add((marker.name,marker.frame))
    value=json.dumps(sorted(keep))
    if keep and action.get(key)!=value:
        action[key]=value
    elif not keep and key in action:
        del action[key]


def migrate(scene):
    import bpy,json
    settings=scene.roblox_facs_settings
    if not settings.marker_backup_valid:
        return
    from ...facs_workflow import store
    obj=store(scene)
    generated={(name,frame) for frame,_,name in entries(obj)}
    backup=json.loads(settings.saved_timeline_markers or '[]')
    for m in list(scene.timeline_markers):
        if not m.camera and (m.name,m.frame) in generated:
            scene.timeline_markers.remove(m)
    remaining=[(m.name,m.frame,m.camera.name if m.camera else None) for m in scene.timeline_markers]
    for item in backup:
        pair=item['name'],item['frame'],item.get('camera')
        if pair in remaining:
            remaining.remove(pair)
        else:
            m=scene.timeline_markers.new(pair[0],frame=pair[1])
            if pair[2]:
                m.camera=bpy.data.objects.get(pair[2])
    settings.marker_backup_valid=False
    settings.saved_timeline_markers=''
    sync_markers(scene,obj,enabled=settings.create_markers)




def move_keys(action, moved, names):
    """Move every whole-frame key on a frame in ``moved`` ({old: new}) to its new frame.

    Keys already on a new frame that is not itself moving are removed first, so
    two poses never share a frame. Pose markers named after the moved pose
    (``names`` = {old frame: pose}) move too. Returns the number of keys removed.
    """
    import json
    from ...facs_keys import _curves
    cleared = set(moved.values()) - set(moved)
    removed = 0
    for curve in _curves(action):
        points = curve.keyframe_points
        changed = False
        for index in reversed(range(len(points))):
            x = points[index].co.x
            if abs(x - round(x)) < 1e-4 and round(x) in cleared:
                points.remove(points[index], fast=True)
                removed += 1
                changed = True
        for key in points:
            frame = round(key.co.x)
            if abs(key.co.x - frame) < 1e-4 and frame in moved:
                delta = moved[frame] - key.co.x
                key.co.x += delta
                key.handle_left.x += delta
                key.handle_right.x += delta
                changed = True
        if changed:
            curve.update()
    markers = [m for m in action.pose_markers if m.frame in moved and m.name == names.get(m.frame)]
    for marker in markers:
        marker.frame = moved[marker.frame]
    owned_key = '_rbx_owned_pose_markers'
    if owned_key in action:
        owned = [[name, moved.get(frame, frame) if names.get(frame) == name else frame]
                 for name, frame in json.loads(action[owned_key])]
        action[owned_key] = json.dumps(sorted(owned))
    return removed


def renumber(obj, scene, order_key):
    """Reorder the pose list in place and move each pose's keys and markers with it.

    The same frame numbers are reused, so keys on other frames are never touched.
    Nothing changes when an action holding the poses can't be edited.
    """
    rows = entries(obj)
    frames = [frame for frame, _, _ in rows]
    ordered = sorted(rows, key=lambda row: order_key(row[2]))
    moved = {row[0]: frame for row, frame in zip(ordered, frames) if row[0] != frame}
    if not moved:
        return {}
    action = current_action(scene)
    if action and not action.is_editable:
        return {}
    names = {frame: name for frame, _, name in rows}
    if action:
        move_keys(action, moved, names)
    markers = [m for m in scene.timeline_markers if m.frame in moved and m.name == names[m.frame]]
    for marker in markers:
        marker.frame = moved[marker.frame]
    if scene.frame_subframe == 0 and scene.frame_current in moved:
        scene.frame_set(moved[scene.frame_current])
    synchronize(obj, scene, [row[2] for row in ordered], frames)
    return moved
