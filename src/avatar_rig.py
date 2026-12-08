"""The avatar rig: the armature the add-on works with, marked with a tag.

A rig is tagged only when someone chooses it (the Use as Avatar Rig button or
the Rig field in Export Avatar), or when the add-on builds it. Nothing tags a
rig on its own, so adding control bones by mistake never makes one.
The tag is a registered property: it is not in Custom Properties or the name,
so renaming, appending and linking keep it.
"""
import bpy

TAG = 'rbx_avatar_rig'
NEEDED = 'Select your rig and press Use as Avatar Rig first'
_scheduled = False


def is_tagged(obj):
    return bool(obj and obj.type == 'ARMATURE' and getattr(obj, TAG, False))


def tagged_rigs(scene):
    return [obj for obj in scene.objects if is_tagged(obj)]


def avatar_rig(context):
    rig = getattr(context.scene, 'rbc_armature', None)
    return rig if is_tagged(rig) else None


def draw_needed(layout, context):
    """Shown where a panel needs the avatar rig and none is chosen yet."""
    box = layout.box().column(align=True)
    box.label(text='No avatar rig chosen', icon='ARMATURE_DATA')
    box.label(text='1. Click your rig in the viewport')
    box.label(text='    or in the Outliner')
    box.label(text='2. Press Use as Avatar Rig')
    box.separator()
    box.operator('rbx_suite.use_avatar_rig', icon='CHECKMARK')


def draw_current(layout, context):
    """The chosen rig with an X to stop using it."""
    rig = avatar_rig(context)
    if rig is None:
        return
    row = layout.row(align=True)
    row.label(text=f'Avatar Rig: {rig.name}', icon='ARMATURE_DATA')
    row.operator('rbx_suite.clear_avatar_rig', text='', icon='X', emboss=False)


class RBXSUITE_OT_use_avatar_rig(bpy.types.Operator):
    """Use the selected armature as the avatar rig the add-on works with"""
    bl_idname = 'rbx_suite.use_avatar_rig'
    bl_label = 'Use as Avatar Rig'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        if not (obj and obj.type == 'ARMATURE' and obj.select_get()):
            cls.poll_message_set('Select your rig first')
            return False
        return True

    def execute(self, context):
        context.scene.rbc_armature = context.active_object
        return {'FINISHED'}


class RBXSUITE_OT_clear_avatar_rig(bpy.types.Operator):
    """Stop using this rig as the avatar rig and remove its tag. The rig itself is not changed"""
    bl_idname = 'rbx_suite.clear_avatar_rig'
    bl_label = 'Stop Using as Avatar Rig'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        rig = context.scene.rbc_armature
        if rig is not None:
            setattr(rig, TAG, False)
        context.scene.rbc_armature = None
        return {'FINISHED'}


def chosen(scene):
    """Rig field update: choosing a rig tags it."""
    rig = getattr(scene, 'rbc_armature', None)
    if rig is not None and not is_tagged(rig):
        setattr(rig, TAG, True)


def fill(scene=None):
    """Old files: tag the rig already chosen. Empty field: use the scene's one tagged rig."""
    scene = scene or bpy.context.scene
    if scene is None or not hasattr(scene, 'rbc_armature'):
        return
    rig = scene.rbc_armature
    if rig is not None:
        chosen(scene)
        return
    rigs = tagged_rigs(scene)
    if len(rigs) == 1:
        scene.rbc_armature = rigs[0]


def _run():
    global _scheduled
    _scheduled = False
    try:
        for scene in bpy.data.scenes:
            fill(scene)
    except (AttributeError, ReferenceError, RuntimeError):
        pass
    return None


@bpy.app.handlers.persistent
def _schedule(*_):
    global _scheduled
    if not _scheduled:
        _scheduled = True
        bpy.app.timers.register(_run, first_interval=0.3)


CLASSES = (RBXSUITE_OT_use_avatar_rig, RBXSUITE_OT_clear_avatar_rig)
HANDLERS = (bpy.app.handlers.load_post,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    setattr(bpy.types.Object, TAG, bpy.props.BoolProperty(
        name='Avatar Rig', default=False, options={'HIDDEN'},
        description='This armature is the avatar rig the Roblox Avatar Suite works with'))
    for handlers in HANDLERS:
        if _schedule not in handlers:
            handlers.append(_schedule)
    _schedule()


def unregister():
    global _scheduled
    for handlers in HANDLERS:
        if _schedule in handlers:
            handlers.remove(_schedule)
    if bpy.app.timers.is_registered(_run):
        bpy.app.timers.unregister(_run)
    _scheduled = False
    delattr(bpy.types.Object, TAG)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
