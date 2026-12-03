"""Small face bone total shown at the bottom of the Rigging panel."""


def count(context):
    """Reference bones under the face root joint; the root itself is not counted."""
    from .export_pose import facial_region
    from .facs_workflow import root_joint
    scene = context.scene
    names, _ = facial_region(scene.rbc_armature, scene)
    names.discard(root_joint(scene))
    return len(names)


def draw(layout, context):
    if not getattr(context.scene, 'rbc_armature', None):
        return
    try:
        total = count(context)
    except Exception:
        return
    row = layout.row()
    row.active = False
    row.label(text=f'Face Bones: {total}')
