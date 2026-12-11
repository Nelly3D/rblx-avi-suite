import bpy
# Blender reloads the package on add-on updates, but Python otherwise keeps
# imported child modules cached. Reload children after the old unregister.
if "pose_list" in locals():
    import importlib
    from . import pose_data
    importlib.reload(pose_data)
    importlib.reload(preview)
    importlib.reload(pose_list)
    if "descriptions" in locals():importlib.reload(descriptions)
from . import preview, pose_list, descriptions
from .pose_data import entries as object_pose_entries


# =========================================================
# Roblox FACS Pose Lists
# =========================================================

ALL_FACS_POSES = [
    "LeftEyeClosed",
    "RightEyeClosed",
    "EyesLookDown",
    "JawDrop",
    "Pucker",
    "LeftLipCornerPuller",
    "RightLipCornerPuller",
    "ChinRaiser",
    "ChinRaiserUpperLip",
    "LeftCheekRaiser",
    "RightCheekRaiser",
    "LeftInnerBrowRaiser",
    "RightInnerBrowRaiser",
    "LeftLipCornerDown",
    "RightLipCornerDown",
    "LeftLowerLipDepressor",
    "RightLowerLipDepressor",

    "EyesLookLeft",
    "EyesLookRight",
    "EyesLookUp",
    "LeftLipStretcher",
    "LeftUpperLipRaiser",
    "LipsTogether",
    "RightLipStretcher",
    "RightUpperLipRaiser",
    "FlatPucker",
    "Funneler",
    "LowerLipSuck",
    "LipPresser",
    "MouthLeft",
    "MouthRight",
    "UpperLipSuck",
    "LeftCheekPuff",
    "LeftDimpler",
    "RightCheekPuff",
    "RightDimpler",
    "JawLeft",
    "JawRight",
    "Corrugator",
    "LeftBrowLowerer",
    "LeftOuterBrowRaiser",
    "LeftNoseWrinkler",
    "RightBrowLowerer",
    "RightOuterBrowRaiser",
    "RightNoseWrinkler",
    "LeftEyeUpperLidRaiser",
    "RightEyeUpperLidRaiser",
    "TongueDown",
    "TongueOut",
    "TongueUp",
]

CORE_FACS_POSES = ALL_FACS_POSES[:17]


# =========================================================
# FACS Pose Markers
# =========================================================

def refresh_facs_markers(context):
    if context:
        from .pose_data import sync_markers
        sync_markers(context.scene,pose_list.active(context))


def timeline_markers_update(self, context):
    if context:
        from .pose_data import sync_markers
        sync_markers(context.scene,pose_list.active(context),enabled=self.create_markers)
        if self.create_markers:
            for window in context.window_manager.windows:
                for area in window.screen.areas:
                    if area.type=='DOPESHEET_EDITOR' and area.spaces.active.mode in {'ACTION','SHAPEKEY'}:
                        area.spaces.active.show_markers=True
                        area.spaces.active.show_pose_markers=True


# Settings
# =========================================================

class RobloxFACSProperties(bpy.types.PropertyGroup):

    create_markers: bpy.props.BoolProperty(
        name="FACS Pose Markers",
        description=(
            "Label the mapped frames within the facial Action"
        ),
        default=False,
        update=timeline_markers_update,
    )



# =========================================================
# Current Pose
# =========================================================

def get_current_pose(context):

    obj = pose_list.active(context)

    if obj is None:
        return None

    current_frame = context.scene.frame_current

    property_name = f"Frame{current_frame}"

    if property_name in obj:

        return str(
            obj[property_name]
        )

    return None


# =========================================================
# Remove FACS Poses
# =========================================================

class OBJECT_OT_remove_facs_poses(bpy.types.Operator):

    bl_idname = "object.remove_facs_poses"
    bl_label = "Remove FACS Poses"
    bl_description = (
        "Clear the pose list saved on the avatar rig. "
        "Keys in the rig's Actions are kept"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = pose_list.active(context)
        return bool(obj and obj.is_editable and object_pose_entries(obj))

    def execute(self, context):
        from .pose_data import DISABLED_KEY, sync_markers
        obj = pose_list.active(context)
        if DISABLED_KEY in obj.rig:
            del obj.rig[DISABLED_KEY]
        obj.clear()
        sync_markers(context.scene, obj)
        self.report({'INFO'}, "Removed the FACS pose list")
        return {'FINISHED'}


# =========================================================
# UI Panel
# =========================================================

# =========================================================
# Registration
# =========================================================

classes = (
    RobloxFACSProperties,
    OBJECT_OT_remove_facs_poses,
    preview.ROBLOXFACS_OT_retry_preview,
    descriptions.ROBLOXFACS_OT_pose_info,
)


def register():

    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.roblox_facs_settings = (
        bpy.props.PointerProperty(
            type=RobloxFACSProperties
        )
    )
    descriptions.register_icons()
    preview.register(ALL_FACS_POSES)
    pose_list.register(ALL_FACS_POSES)


def unregister():

    descriptions.unregister_icons()
    pose_list.unregister()
    preview.unregister()

    if hasattr(
        bpy.types.Scene,
        "roblox_facs_settings"
    ):
        del bpy.types.Scene.roblox_facs_settings

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)




