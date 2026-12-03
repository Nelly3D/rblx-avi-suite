"""Face Bones row under Blender's viewport statistics in Pose Mode.

Shows selected / total face bones. A face bone counts once whether its
reference bone, its control, or both are selected.
"""
import time
import bpy

LABEL = 'Face Bones'
# Every label Blender's statistics can show; the value column sits after the widest.
_NATIVE_LABELS = ('Objects', 'Vertices', 'Edges', 'Faces', 'Triangles', 'Joints', 'Bones',
                  'Layers', 'Frames', 'Strokes', 'Points', 'Lights')
_cache = {'key': None, 'time': 0., 'pairs': None}
_handle = None


def _rig(context):
    rig = getattr(context.scene, 'rbc_armature', None)
    obj = context.active_object
    if not rig or obj is not rig or obj.mode != 'POSE':
        return None
    return rig


def face_pairs(context, rig):
    """[(reference bone, its control or None)] for bones under the face root."""
    scene = context.scene
    key = (rig.as_pointer(), len(rig.data.bones), scene.rbx_face_root_override, len(rig.get('rbc_manifest', '')))
    now = time.monotonic()
    if _cache['key'] == key and now - _cache['time'] < 1.:
        return _cache['pairs']
    from .export_pose import facial_region
    from .facs_workflow import root_joint
    try:
        names, _ = facial_region(rig, scene)
        names.discard(root_joint(scene))
    except Exception:
        names = set()
    pairs = []
    for name in sorted(names):
        control = None
        pose_bone = rig.pose.bones.get(name)
        for c in pose_bone.constraints if pose_bone else ():
            if c.type == 'COPY_TRANSFORMS' and not c.mute and getattr(c, 'target', None) == rig \
                    and c.subtarget in rig.data.bones:
                control = c.subtarget
                break
        pairs.append((name, control))
    _cache.update(key=key, time=now, pairs=pairs)
    return pairs


def _selected(rig, name):
    bone = rig.pose.bones.get(name)
    if bone is None:
        return False
    if hasattr(bone, 'select'):
        return bone.select
    return rig.data.bones[name].select


def counts(context, rig):
    pairs = face_pairs(context, rig)
    chosen = sum(1 for name, control in pairs
                 if _selected(rig, name) or (control and _selected(rig, control)))
    return chosen, len(pairs)


def overlay_visible(context):
    space = context.space_data
    if not space or space.type != 'VIEW_3D':
        return False
    overlay = space.overlay
    if not (overlay.show_overlays and overlay.show_stats):
        return False
    rig = _rig(context)
    return bool(rig and face_pairs(context, rig))


def draw_overlay():
    context = bpy.context
    try:
        if not overlay_visible(context):
            return
        import blf
        from .viewport_text import info_anchor
        rig = _rig(context)
        chosen, total = counts(context, rig)
        x, anchor, _right, _bottom, line, font_size, scale = info_anchor(context)
        y = anchor + 2 * line  # info_anchor puts its heading two lines below the last stats row
        font = 0
        blf.size(font, font_size)
        unit = round(20 * scale)
        col2 = x + max(blf.dimensions(font, t)[0] for t in _NATIVE_LABELS + (LABEL,)) + int(.5 * unit)
        colour = tuple(context.preferences.themes[0].view_3d.space.text_hi)
        blf.enable(font, blf.SHADOW)
        blf.shadow(font, 5, 0., 0., 0., 1.)
        blf.shadow_offset(font, 1, -1)
        try:
            blf.color(font, *colour[:3], 1.)
            blf.position(font, x, y, 0)
            blf.draw(font, LABEL)
            blf.position(font, col2, y, 0)
            blf.draw(font, f'{chosen} / {total}')
        finally:
            blf.disable(font, blf.SHADOW)
    except Exception:
        pass


def register():
    global _handle
    if _handle is None and not bpy.app.background:
        _handle = bpy.types.SpaceView3D.draw_handler_add(draw_overlay, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        _handle = None
    _cache.update(key=None, pairs=None)
