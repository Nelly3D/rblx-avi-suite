"""Export pose ordering and matching timeline-marker synchronization."""
import re


def entries(obj):
    if obj is None:
        return []
    from ...facs_workflow import store
    obj=store(obj)
    result = []
    for key in obj.keys():
        match = re.fullmatch(r"Frame(\d+)", key)
        if match and int(match[1]) > 0:
            result.append((int(match[1]), key, str(obj[key])))
    return sorted(result)


DISABLED_KEY = 'rbc_facs_disabled_poses'


def preference_owner(obj):
    from ...facs_workflow import PoseStore, store
    obj = store(obj)
    return obj.scene.rbc_armature if isinstance(obj, PoseStore) else obj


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


def enabled_definitions(body, scene):
    from ...facs_workflow import definitions, store
    mapping = definitions(body, scene)
    expression_keys = [key for key in mapping if re.fullmatch(r'Frame[1-9]\d*', key)]
    disabled = effective_disabled(store(body, scene), [mapping[key] for key in expression_keys])
    return {key: name for key, name in mapping.items()
            if key not in expression_keys or name not in disabled}


def markers_enabled(scene):
    settings = getattr(scene, 'roblox_facs_settings', None)
    return bool(settings and settings.create_markers)


def synchronize(obj, scene, poses, frames=None):
    from ...facs_workflow import store
    obj=store(obj,scene)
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
    from ...facs_workflow import store
    obj=store(obj,scene)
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
    obj=store(scene.rbx_avatar_source,scene)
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
