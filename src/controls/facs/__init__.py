bl_info = {
    "name": "Roblox FACS",
    "author": "M3D",
    "version": (1, 16, 2),
    "blender": (5, 2, 1),
    "location": "3D Viewport > Sidebar > Roblox FACS",
    "description": "Set and manage Roblox FACS custom properties",
    "category": "Object",
}

import bpy
import re
import json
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
from .pose_data import entries as object_pose_entries, synchronize as synchronize_object_poses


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
# General Helpers
# =========================================================

def armature_poll(self, obj):
    return obj is not None and obj.type == 'ARMATURE'


def remove_existing_frame_properties(obj):

    pattern = re.compile(r"^Frame\d+$")

    for key in list(obj.keys()):
        if pattern.match(key):
            del obj[key]


def remove_all_facs_properties(obj):

    remove_existing_frame_properties(obj)

    if "RootFaceJoint" in obj:
        del obj["RootFaceJoint"]


# =========================================================
# Custom Pose Helpers
# =========================================================

def get_custom_pose_list(settings):

    if not settings.custom_pose_names:
        return []

    selected = settings.custom_pose_names.split("|")

    return [
        pose
        for pose in ALL_FACS_POSES
        if pose in selected
    ]


def get_selected_pose_list_from_settings(settings):

    if settings.pose_mode == 'CORE':
        poses = list(CORE_FACS_POSES)

    elif settings.pose_mode == 'ALL':
        poses = list(ALL_FACS_POSES)

    elif settings.pose_mode == 'CUSTOM':
        poses = get_custom_pose_list(settings)

    else:
        poses = []

    if settings.alphabetical_order:
        poses = sorted(
            poses,
            key=str.lower
        )

    return poses


# =========================================================
# Timeline Marker Backup
# =========================================================

def refresh_facs_markers(context):
    if context:
        from .pose_data import sync_markers
        sync_markers(context.scene,pose_list.active(context))


def timeline_markers_update(self, context):
    if context:
        from .pose_data import migrate,sync_markers
        migrate(context.scene)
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

    pose_mode: bpy.props.EnumProperty(
        name="Pose Set",
        items=[
            ('CORE', "Core", ""),
            ('ALL', "All", ""),
            ('CUSTOM', "Custom", ""),
            ('NONE', "None", ""),
        ],
        default='NONE',
    )

    alphabetical_order: bpy.props.BoolProperty(
        name="Alphabetical Order",
        description=(
            "Set FACS poses alphabetically instead of "
            "using Roblox's default order"
        ),
        default=False,
    )

    create_markers: bpy.props.BoolProperty(
        name="FACS Pose Markers",
        description=(
            "Label the mapped frames within the facial Action"
        ),
        default=False,
        update=timeline_markers_update,
    )

    root_face_joint: bpy.props.StringProperty(
        name="Root Face Joint",
        description="Value used for RootFaceJoint",
        default="DynamicHead",
    )

    root_armature: bpy.props.PointerProperty(
        name="Rig",
        description=(
            "Rig used to find the immediate "
            "child of HeadBase"
        ),
        type=bpy.types.Object,
        poll=armature_poll,
    )

    custom_pose_names: bpy.props.StringProperty(
        name="Custom Poses",
        default="",
        options={'HIDDEN'},
    )

    saved_timeline_markers: bpy.props.StringProperty(
        name="Saved Timeline Markers",
        default="",
        options={'HIDDEN'},
    )

    marker_backup_valid: bpy.props.BoolProperty(
        name="Marker Backup Valid",
        default=False,
        options={'HIDDEN'},
    )


# =========================================================
# Pose Helpers
# =========================================================

def get_selected_pose_list(context):

    return get_selected_pose_list_from_settings(
        context.scene.roblox_facs_settings
    )


def set_facs_properties(context):

    selected_objects = [pose_list.active(context)] if pose_list.active(context) else []

    if not selected_objects:
        return 0, 0

    settings = context.scene.roblox_facs_settings

    poses = get_selected_pose_list(context)

    if not poses:
        return 0, 0

    root_value = settings.root_face_joint.strip()

    if not root_value:
        root_value = "DynamicHead"

    for obj in selected_objects:

        synchronize_object_poses(obj, context.scene, poses)
        remove_existing_frame_properties(obj)

        obj["Frame0"] = "Neutral"

        for index, pose in enumerate(
            poses,
            start=1
        ):

            obj[f"Frame{index}"] = pose

        obj["RootFaceJoint"] = root_value

    if settings.create_markers:

        refresh_facs_markers(context)

    return len(selected_objects), len(poses)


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
# Core Selector
# =========================================================

class OBJECT_OT_select_core_facs(bpy.types.Operator):

    bl_idname = "object.select_core_facs"
    bl_label = "Core"

    bl_description = (
        "Select the core Roblox FACS pose set"
    )

    def execute(self, context):

        settings = context.scene.roblox_facs_settings

        settings.pose_mode = 'CORE'

        refresh_facs_markers(context)

        return {'FINISHED'}


# =========================================================
# All Selector
# =========================================================

class OBJECT_OT_select_all_facs(bpy.types.Operator):

    bl_idname = "object.select_all_facs"
    bl_label = "All"

    bl_description = (
        "Select all Roblox FACS poses"
    )

    def execute(self, context):

        settings = context.scene.roblox_facs_settings

        settings.pose_mode = 'ALL'

        refresh_facs_markers(context)

        return {'FINISHED'}


# =========================================================
# Custom Selector
# =========================================================

class OBJECT_OT_select_custom_facs(bpy.types.Operator):

    bl_idname = "object.select_custom_facs"
    bl_label = "Custom"

    bl_description = (
        "Choose exactly which FACS poses to use"
    )

    def invoke(self, context, event):

        settings = context.scene.roblox_facs_settings

        current_custom = set(
            get_custom_pose_list(settings)
        )

        for index, pose in enumerate(
            ALL_FACS_POSES
        ):

            setattr(
                self,
                f"pose_{index}",
                pose in current_custom
            )

        return context.window_manager.invoke_props_dialog(
            self,
            width=650
        )

    def draw(self, context):

        layout = self.layout

        layout.label(
            text="Select FACS Poses"
        )

        layout.separator()

        row = layout.row()

        columns = [
            row.column(),
            row.column(),
            row.column(),
        ]

        total = len(ALL_FACS_POSES)

        for index, pose in enumerate(
            ALL_FACS_POSES
        ):

            column_index = (
                index * 3 // total
            )

            column_index = min(
                column_index,
                2
            )

            columns[column_index].prop(
                self,
                f"pose_{index}",
                text=pose
            )

    def execute(self, context):

        settings = context.scene.roblox_facs_settings

        selected_poses = []

        for index, pose in enumerate(
            ALL_FACS_POSES
        ):

            if getattr(
                self,
                f"pose_{index}"
            ):

                selected_poses.append(
                    pose
                )

        settings.custom_pose_names = "|".join(
            selected_poses
        )

        settings.pose_mode = 'CUSTOM'

        refresh_facs_markers(context)

        if selected_poses:

            self.report(
                {'INFO'},
                f"{len(selected_poses)} custom pose(s) selected"
            )

        else:

            self.report(
                {'WARNING'},
                "Select at least one pose"
            )

        return {'FINISHED'}


# =========================================================
# Dynamic Custom Checkboxes
# =========================================================

for index, pose in enumerate(ALL_FACS_POSES):

    OBJECT_OT_select_custom_facs.__annotations__[
        f"pose_{index}"
    ] = bpy.props.BoolProperty(
        name=pose,
        default=False
    )


# =========================================================
# Alphabetical Toggle
# =========================================================

class OBJECT_OT_toggle_alphabetical(bpy.types.Operator):

    bl_idname = "object.toggle_facs_alphabetical"
    bl_label = "Alphabetical Order"

    bl_description = (
        "Toggle alphabetical FACS pose ordering"
    )

    def execute(self, context):

        settings = context.scene.roblox_facs_settings

        settings.alphabetical_order = (
            not settings.alphabetical_order
        )

        refresh_facs_markers(context)

        return {'FINISHED'}


# =========================================================
# Set FACS Poses
# =========================================================

class OBJECT_OT_set_facs_poses(bpy.types.Operator):

    bl_idname = "object.set_facs_poses"
    bl_label = "Set FACS Poses"

    bl_description = (
        "Set the chosen FACS pose mappings and RootFaceJoint "
        "on the selected objects"
    )

    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):

        settings = getattr(
            context.scene,
            "roblox_facs_settings",
            None
        )

        if settings is None:
            return False

        if settings.pose_mode == 'CUSTOM':

            return len(
                get_custom_pose_list(settings)
            ) > 0

        return True

    def execute(self, context):

        object_count, pose_count = (
            set_facs_properties(context)
        )

        if object_count == 0:

            self.report(
                {'WARNING'},
                "No objects selected"
            )

            return {'CANCELLED'}

        label = (
            "pose"
            if pose_count == 1
            else "poses"
        )

        self.report(
            {'INFO'},
            f"Set {pose_count} FACS {label} "
            f"on {object_count} object(s)"
        )

        return {'FINISHED'}


# =========================================================
# Find RootFaceJoint
# =========================================================

class OBJECT_OT_find_root_face_joint(bpy.types.Operator):
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = pose_list.active(context)
        return obj is not None and obj.is_editable


    bl_idname = "object.find_root_face_joint"
    bl_label = "Find RootFaceJoint"

    bl_description = (
        "Find the immediate child of HeadBase "
        "in the chosen rig"
    )

    def execute(self, context):

        settings = context.scene.roblox_facs_settings

        armature_obj = settings.root_armature

        if armature_obj is None:

            self.report(
                {'WARNING'},
                "Select a rig first"
            )

            return {'CANCELLED'}

        bones = armature_obj.data.bones

        head_base = bones.get(
            "HeadBase"
        )

        if head_base is None:

            self.report(
                {'WARNING'},
                'Could not find a bone named "HeadBase"'
            )

            return {'CANCELLED'}

        direct_children = [b for b in head_base.children if not b.get('rbc_generated')]

        if len(direct_children) == 0:

            self.report(
                {'WARNING'},
                "HeadBase has no immediate child"
            )

            return {'CANCELLED'}

        if len(direct_children) > 1:

            names = ", ".join(
                bone.name
                for bone in direct_children
            )

            self.report(
                {'WARNING'},
                f"HeadBase has multiple immediate children: {names}"
            )

            return {'CANCELLED'}

        child = direct_children[0]

        settings.root_face_joint = child.name
        pose_list.active(context)["RootFaceJoint"] = child.name

        self.report(
            {'INFO'},
            f'RootFaceJoint found: "{child.name}"'
        )

        return {'FINISHED'}


# =========================================================
# Update RootFaceJoint
# =========================================================

class OBJECT_OT_update_root_face_joint(bpy.types.Operator):
    bl_idname = "object.update_root_face_joint"
    bl_label = "Set RootFaceJoint"
    bl_description = "Create or update RootFaceJoint on the active selected object"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = pose_list.active(context)
        return obj is not None and obj.is_editable

    def execute(self, context):
        value = context.scene.roblox_facs_settings.root_face_joint
        if not value.strip():
            self.report({'ERROR'}, 'RootFaceJoint cannot be empty')
            return {'CANCELLED'}
        pose_list.active(context)['RootFaceJoint'] = value
        return {'FINISHED'}


class OBJECT_OT_clear_root_face_joint(bpy.types.Operator):
    bl_idname = "object.clear_root_face_joint"
    bl_label = "Remove RootFaceJoint"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = pose_list.active(context)
        return obj is not None and obj.is_editable and 'RootFaceJoint' in obj

    def execute(self, context):
        del pose_list.active(context)['RootFaceJoint']
        return {'FINISHED'}


# =========================================================
# Remove FACS Poses
# =========================================================

class OBJECT_OT_remove_facs_poses(bpy.types.Operator):

    bl_idname = "object.remove_facs_poses"
    bl_label = "Remove FACS Poses"

    bl_description = (
        "Remove FACS Frame properties and RootFaceJoint "
        "from selected objects"
    )

    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj=pose_list.active(context)
        return bool(obj and obj.is_editable and any(re.fullmatch(r'Frame\d+',key) for key in obj.keys()))

    def execute(self, context):

        selected_objects = [pose_list.active(context)] if pose_list.active(context) else []

        if not selected_objects:

            self.report(
                {'WARNING'},
                "No objects selected"
            )

            return {'CANCELLED'}

        for obj in selected_objects:

            from .pose_data import DISABLED_KEY, preference_owner
            owner = preference_owner(obj)
            if DISABLED_KEY in owner:
                del owner[DISABLED_KEY]
            synchronize_object_poses(obj, context.scene, [])
            remove_all_facs_properties(
                obj
            )

        self.report(
            {'INFO'},
            f"Removed FACS poses from "
            f"{len(selected_objects)} object(s)"
        )

        return {'FINISHED'}


# =========================================================
# UI Panel
# =========================================================

class VIEW3D_PT_roblox_facs(bpy.types.Panel):

    bl_label = "FACS Reference"

    bl_idname = "VIEW3D_PT_roblox_facs"
    bl_order = 2

    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Roblox Avatar Bundle Tool"

    def draw(self, context):

        layout = self.layout

        settings = (
            context.scene.roblox_facs_settings
        )


        # =================================================
        # Current Pose
        # =================================================

        preview.draw_reference(layout,context)

        layout.separator()


        # =================================================
        # FACS Poses
        # =================================================

        marker_row = layout.row()
        marker_row.enabled = bool(object_pose_entries(pose_list.active(context)))
        from .pose_data import current_action
        action=current_action(context.scene)
        marker_row.operator('rbx_suite.toggle_pose_markers',depress=bool(action and action.get('_rbx_owned_pose_markers')))


def root_button_label(obj):
    value = obj.get('RootFaceJoint') if obj else None
    return 'Update' if isinstance(value, str) and value.strip() else 'Set'


class VIEW3D_PT_roblox_facs_poses(bpy.types.Panel):
    bl_label = ""
    bl_idname = "VIEW3D_PT_roblox_facs_poses"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Roblox Avatar Bundle Tool"
    bl_order = 3

    def draw_header(self, context):
        obj = pose_list.active(context)
        self.layout.label(text=f"{obj.name if obj else 'Object'} - FACS Poses", icon='OBJECT_DATA')

    def draw(self, context):
        layout = self.layout
        pose_list.draw(layout, context)
        obj = pose_list.active(context)
        if obj is None:
            return
        settings = context.scene.roblox_facs_settings



# =========================================================
# Registration
# =========================================================

classes = (
    RobloxFACSProperties,

    OBJECT_OT_select_core_facs,
    OBJECT_OT_select_all_facs,
    OBJECT_OT_select_custom_facs,

    OBJECT_OT_toggle_alphabetical,

    OBJECT_OT_set_facs_poses,

    OBJECT_OT_find_root_face_joint,
    OBJECT_OT_update_root_face_joint,
    OBJECT_OT_clear_root_face_joint,

    OBJECT_OT_remove_facs_poses,

    preview.ROBLOXFACS_OT_retry_preview,
    descriptions.ROBLOXFACS_OT_pose_info,
    VIEW3D_PT_roblox_facs,
    VIEW3D_PT_roblox_facs_poses,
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




