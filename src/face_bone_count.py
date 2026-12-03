"""Face bone count shown in the Rigging panel."""

GROUPS = (('BROW', 'Brows'), ('EYE', 'Eyes'), ('LID', 'Eyelids'), ('LIP', 'Lips'),
          ('JAW', 'Jaw'), ('CHEEK', 'Cheeks'), ('TONGUE', 'Tongue'), ('POINT', 'General'),
          ('UNASSIGNED', 'Unassigned'))


def _group(role):
    if role in ('UPPER', 'LOWER') or role.startswith('CORNER'):
        return 'LIP'
    for key, _ in GROUPS[:-1]:
        if role.startswith(key):
            return key
    return 'UNASSIGNED'


def counts(context):
    """Reference bones under the face root joint (the root itself is not counted), by group."""
    from .export_pose import facial_region
    from .facs_workflow import root_joint
    scene = context.scene
    rig = scene.rbc_armature
    names, _ = facial_region(rig, scene)
    names.discard(root_joint(scene))
    groups = {key: 0 for key, _ in GROUPS}
    bones = rig.data.bones
    for name in names:
        groups[_group(bones[name].get('rbc_face_role', 'UNASSIGNED'))] += 1
    return len(names), groups


def draw(layout, context):
    if not getattr(context.scene, 'rbc_armature', None):
        return
    try:
        total, groups = counts(context)
    except Exception:
        total, groups = None, None
    header, section = layout.panel('suite_face_bones', default_closed=True)
    header.label(text='Face Bones')
    header.label(text=str(total) if total is not None else 'No face root')
    if not section or not groups:
        return
    column = section.column(align=True)
    for key, label in GROUPS:
        if groups[key]:
            row = column.row()
            row.label(text=label)
            row.label(text=str(groups[key]))
