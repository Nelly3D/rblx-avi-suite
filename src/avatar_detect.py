"""Pick up the avatar's Body and Rig on their own.

When the Body or Rig field is empty, the add-on looks for them, so every panel
works without filling in the Export Avatar fields first. A field that is
already set is never changed; the fields stay available to choose another.
"""
import bpy

_scheduled = False


def rigs_of(obj):
    """Armatures that deform or parent a mesh."""
    rigs = [m.object for m in obj.modifiers if m.type == 'ARMATURE' and m.object and m.object.type == 'ARMATURE']
    parent = obj.parent
    while parent:
        if parent.type == 'ARMATURE':
            rigs.append(parent)
        parent = parent.parent
    return list(dict.fromkeys(rigs))


def _marked(obj):
    from .avatar_parts import REGION
    from .suite_ui import is_facs
    return obj.data.attributes.get(REGION) is not None or any(is_facs(key) for key in obj.keys())


def _score(obj, rig):
    """Body first: add-on data, then the mesh skinned to most of the skeleton (not hair or clothes)."""
    bones = {bone.name for bone in rig.data.bones if bone.use_deform} if rig else set()
    covered = len(bones.intersection(group.name for group in obj.vertex_groups))
    return (_marked(obj), covered, len(obj.data.polygons), obj.name)


def detect(scene, view_layer):
    """Return (body, rig) to fill in, or None for a field that stays as it is."""
    from .avatar_parts import is_body_piece
    rig = getattr(scene, 'rbc_armature', None)
    body = getattr(scene, 'rbx_avatar_source', None)
    fill_body = body is None and getattr(scene, 'rbx_avatar_kind', 'OBJECT') == 'OBJECT'
    objects = list(view_layer.objects)
    pieces = [obj for obj in objects if is_body_piece(obj)]
    new_rig = None
    if rig is None:
        active = view_layer.objects.active
        if body is not None:
            found = rigs_of(body)
        elif active is not None and active.type == 'ARMATURE':
            found = [active]
        elif active is not None and active.type == 'MESH':
            found = rigs_of(active)
        else:
            found = []
        if len(found) != 1:
            # Otherwise the one rig that skins a body mesh, or the only rig there is.
            found = list(dict.fromkeys(r for obj in pieces for r in rigs_of(obj)))
            if len(found) != 1:
                found = [obj for obj in objects if obj.type == 'ARMATURE']
        if len(found) == 1:
            new_rig = rig = found[0]
    new_body = None
    if fill_body:
        # Without a rig yet (caging comes first), only a mesh with add-on data counts.
        pool = [obj for obj in pieces if rig in rigs_of(obj)] if rig else [obj for obj in pieces if _marked(obj)]
        if pool:
            new_body = max(pool, key=lambda obj: _score(obj, rig))
    return new_body, new_rig


def fill(scene=None, view_layer=None):
    context = bpy.context
    scene = scene or context.scene
    view_layer = view_layer or context.view_layer
    if scene is None or view_layer is None or not hasattr(scene, 'rbc_armature'):
        return
    body, rig = detect(scene, view_layer)
    if body is not None and scene.rbx_avatar_source is None:
        scene.rbx_avatar_source = body
    if rig is not None and scene.rbc_armature is None:
        scene.rbc_armature = rig


def _run():
    global _scheduled
    _scheduled = False
    try:
        fill()
    except (AttributeError, ReferenceError, RuntimeError):
        pass
    return None


@bpy.app.handlers.persistent
def _schedule(*_):
    global _scheduled
    scene = bpy.context.scene
    if _scheduled or scene is None or not hasattr(scene, 'rbc_armature'):
        return
    if scene.rbc_armature is None or scene.rbx_avatar_source is None:
        _scheduled = True
        bpy.app.timers.register(_run, first_interval=0.3)


HANDLERS = ((bpy.app.handlers.depsgraph_update_post, _schedule), (bpy.app.handlers.load_post, _schedule))


def register():
    for handlers, callback in HANDLERS:
        if callback not in handlers:
            handlers.append(callback)
    bpy.app.timers.register(_run, first_interval=0.5)


def unregister():
    global _scheduled
    for handlers, callback in HANDLERS:
        if callback in handlers:
            handlers.remove(callback)
    if bpy.app.timers.is_registered(_run):
        bpy.app.timers.unregister(_run)
    _scheduled = False
