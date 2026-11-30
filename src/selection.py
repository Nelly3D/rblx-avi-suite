bl_info = {
    "name": "Select by Suffix",
    "author": "M3D",
    "version": (1, 3, 0),
    "blender": (4, 0, 0),
    "location": "3D Viewport > Sidebar > Select",
    "description": "Select objects using customizable suffix groups",
    "category": "Object",
}

import bpy

from bpy.types import (
    Operator,
    Panel,
    PropertyGroup,
)

from bpy.props import (
    StringProperty,
    BoolProperty,
    CollectionProperty,
    IntProperty,
)


# =========================================================
# SUFFIX ITEM
# =========================================================

class SBS_PG_suffix_item(PropertyGroup):

    display_name: StringProperty(
        name="Display Name",
        description="Friendly name shown in the panel",
        default="New Group"
    )

    suffix: StringProperty(
        name="Suffix",
        description="Object name suffix used for matching",
        default="_Suffix"
    )

    selected: BoolProperty(
        name="Selected",
        description="Whether this suffix group is selected",
        default=False
    )


# =========================================================
# TOGGLE SUFFIX
# =========================================================

class SBS_OT_toggle_suffix(Operator):

    bl_idname = "sbs.toggle_suffix"
    bl_label = "Toggle Suffix"
    bl_description = (
        "Select this suffix group. "
        "Hold Shift to add or remove it from the selection"
    )

    index: IntProperty()

    shift_pressed: BoolProperty(
        default=False,
        options={'HIDDEN'}
    )

    def invoke(self, context, event):

        self.shift_pressed = event.shift

        return self.execute(context)

    def execute(self, context):

        scene = context.scene

        if self.index < 0 or self.index >= len(scene.sbs_suffixes):
            return {'CANCELLED'}

        clicked_item = scene.sbs_suffixes[self.index]

        # Last-clicked item becomes active for
        # Edit / Remove / Move.
        scene.sbs_suffix_index = self.index

        # -------------------------------------------------
        # SHIFT CLICK
        # -------------------------------------------------

        if self.shift_pressed:

            clicked_item.selected = not clicked_item.selected

        # -------------------------------------------------
        # NORMAL CLICK
        # -------------------------------------------------

        else:

            for item in scene.sbs_suffixes:
                item.selected = False

            clicked_item.selected = True

        return {'FINISHED'}


# =========================================================
# ADD SUFFIX
# =========================================================

class SBS_OT_add_suffix(Operator):

    bl_idname = "sbs.add_suffix"
    bl_label = "Add Suffix"
    bl_description = "Create a new suffix group"

    bl_options = {
        'REGISTER',
        'UNDO'
    }

    display_name: StringProperty(
        name="Display Name",
        default=""
    )

    suffix: StringProperty(
        name="Suffix",
        default=""
    )

    def invoke(self, context, event):

        self.display_name = ""
        self.suffix = ""

        return context.window_manager.invoke_props_dialog(
            self,
            width=320
        )

    def draw(self, context):

        layout = self.layout

        layout.prop(
            self,
            "display_name",
            text="Display Name"
        )

        layout.prop(
            self,
            "suffix",
            text="Suffix"
        )

    def execute(self, context):

        scene = context.scene

        display_name = self.display_name.strip()
        suffix = self.suffix.strip()

        # -------------------------------------------------
        # VALIDATION
        # -------------------------------------------------

        if not display_name:

            self.report(
                {'WARNING'},
                "Enter a display name"
            )

            return {'CANCELLED'}

        if not suffix:

            self.report(
                {'WARNING'},
                "Enter a suffix"
            )

            return {'CANCELLED'}

        # Prevent duplicate suffixes.
        for item in scene.sbs_suffixes:

            if item.suffix == suffix:

                self.report(
                    {'WARNING'},
                    f'Suffix "{suffix}" already exists'
                )

                return {'CANCELLED'}

        # -------------------------------------------------
        # CREATE
        # -------------------------------------------------

        item = scene.sbs_suffixes.add()

        item.display_name = display_name
        item.suffix = suffix
        item.selected = False

        scene.sbs_suffix_index = (
            len(scene.sbs_suffixes) - 1
        )

        return {'FINISHED'}


# =========================================================
# EDIT SUFFIX
# =========================================================

class SBS_OT_edit_suffix(Operator):

    bl_idname = "sbs.edit_suffix"
    bl_label = "Edit Suffix"
    bl_description = "Edit the last-clicked suffix group"

    bl_options = {
        'REGISTER',
        'UNDO'
    }

    display_name: StringProperty(
        name="Display Name"
    )

    suffix: StringProperty(
        name="Suffix"
    )

    original_index: IntProperty(
        options={'HIDDEN'}
    )

    @classmethod
    def poll(cls, context):

        return len(context.scene.sbs_suffixes) > 0

    def invoke(self, context, event):

        scene = context.scene
        index = scene.sbs_suffix_index

        if index < 0 or index >= len(scene.sbs_suffixes):
            return {'CANCELLED'}

        item = scene.sbs_suffixes[index]

        self.original_index = index
        self.display_name = item.display_name
        self.suffix = item.suffix

        return context.window_manager.invoke_props_dialog(
            self,
            width=320
        )

    def draw(self, context):

        layout = self.layout

        layout.prop(
            self,
            "display_name",
            text="Display Name"
        )

        layout.prop(
            self,
            "suffix",
            text="Suffix"
        )

    def execute(self, context):

        scene = context.scene

        if (
            self.original_index < 0
            or
            self.original_index >= len(scene.sbs_suffixes)
        ):
            return {'CANCELLED'}

        display_name = self.display_name.strip()
        suffix = self.suffix.strip()

        # -------------------------------------------------
        # VALIDATION
        # -------------------------------------------------

        if not display_name:

            self.report(
                {'WARNING'},
                "Enter a display name"
            )

            return {'CANCELLED'}

        if not suffix:

            self.report(
                {'WARNING'},
                "Enter a suffix"
            )

            return {'CANCELLED'}

        # Prevent duplicate suffixes.
        for i, item in enumerate(scene.sbs_suffixes):

            if (
                i != self.original_index
                and
                item.suffix == suffix
            ):

                self.report(
                    {'WARNING'},
                    f'Suffix "{suffix}" already exists'
                )

                return {'CANCELLED'}

        # -------------------------------------------------
        # UPDATE
        # -------------------------------------------------

        item = scene.sbs_suffixes[
            self.original_index
        ]

        item.display_name = display_name
        item.suffix = suffix

        return {'FINISHED'}


# =========================================================
# REMOVE SUFFIX
# =========================================================

class SBS_OT_remove_suffix(Operator):

    bl_idname = "sbs.remove_suffix"
    bl_label = "Remove Suffix"
    bl_description = "Remove the last-clicked suffix group"

    bl_options = {
        'REGISTER',
        'UNDO'
    }

    @classmethod
    def poll(cls, context):

        return len(context.scene.sbs_suffixes) > 0

    def execute(self, context):

        scene = context.scene
        index = scene.sbs_suffix_index

        if index < 0 or index >= len(scene.sbs_suffixes):
            return {'CANCELLED'}

        scene.sbs_suffixes.remove(index)

        if len(scene.sbs_suffixes) == 0:

            scene.sbs_suffix_index = 0

        else:

            scene.sbs_suffix_index = min(
                index,
                len(scene.sbs_suffixes) - 1
            )

        return {'FINISHED'}


# =========================================================
# MOVE SUFFIX
# =========================================================

class SBS_OT_move_suffix(Operator):

    bl_idname = "sbs.move_suffix"
    bl_label = "Move Suffix"
    bl_description = "Reorder the last-clicked suffix group"

    bl_options = {
        'REGISTER',
        'UNDO'
    }

    direction: StringProperty()

    @classmethod
    def poll(cls, context):

        return len(context.scene.sbs_suffixes) > 0

    def execute(self, context):

        scene = context.scene
        index = scene.sbs_suffix_index

        if self.direction == 'UP':

            new_index = index - 1

        else:

            new_index = index + 1

        if not (
            0 <= new_index < len(scene.sbs_suffixes)
        ):
            return {'CANCELLED'}

        scene.sbs_suffixes.move(
            index,
            new_index
        )

        scene.sbs_suffix_index = new_index

        return {'FINISHED'}


# =========================================================
# SELECT OBJECTS
# =========================================================

class SBS_OT_select_objects(Operator):

    bl_idname = "sbs.select_objects"
    bl_label = "Select"

    bl_description = (
        "Select visible objects matching "
        "the selected suffix groups"
    )

    bl_options = {
        'REGISTER',
        'UNDO'
    }

    def execute(self, context):

        scene = context.scene
        view_layer = context.view_layer

        # -------------------------------------------------
        # GET SELECTED SUFFIXES
        # -------------------------------------------------

        suffixes = [
            item.suffix
            for item in scene.sbs_suffixes
            if item.selected and item.suffix
        ]

        if not suffixes:

            self.report(
                {'WARNING'},
                "No suffix groups selected"
            )

            return {'CANCELLED'}

        # -------------------------------------------------
        # DESELECT CURRENT OBJECTS
        # -------------------------------------------------

        for obj in view_layer.objects:

            try:

                obj.select_set(False)

            except RuntimeError:

                pass

        # -------------------------------------------------
        # SELECT MATCHING OBJECTS
        # -------------------------------------------------

        selected_objects = []

        for obj in view_layer.objects:

            if not any(
                obj.name.casefold().endswith(suffix.casefold())
                for suffix in suffixes
            ):
                continue

            if not obj.visible_get() or obj.hide_select:continue

            try:

                obj.select_set(True)

                if obj.select_get():

                    selected_objects.append(obj)

            except RuntimeError:

                # Hidden/unselectable objects are simply
                # ignored. Their visibility is untouched.
                pass

        # -------------------------------------------------
        # ACTIVE OBJECT
        # -------------------------------------------------

        if selected_objects:

            try:

                view_layer.objects.active = (
                    selected_objects[0]
                )

            except RuntimeError:

                pass

        # -------------------------------------------------
        # REPORT
        # -------------------------------------------------

        self.report(
            {'INFO'},
            f"Selected {len(selected_objects)} object(s)"
        )

        return {'FINISHED'}


# =========================================================
# PANEL
# =========================================================

class SBS_OT_visibility(Operator):
    bl_idname='sbs.visibility';bl_label='Show / Hide Group';bl_options={'REGISTER','UNDO'}
    index:IntProperty()
    def execute(self,context):
        if not 0<=self.index<len(context.scene.sbs_suffixes):return {'CANCELLED'}
        suffix=context.scene.sbs_suffixes[self.index].suffix
        objects=[o for o in context.view_layer.objects if suffix and o.name.casefold().endswith(suffix.casefold())]
        hidden=bool(objects) and all(o.hide_get() for o in objects)
        for obj in objects:obj.hide_set(not hidden)
        return {'FINISHED'}

class SBS_PT_panel(Panel):

    bl_label = "Select by Suffix"
    bl_idname = "SBS_PT_select_by_suffix"

    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'

    bl_category = "Select"

    def draw(self, context):

        layout = self.layout
        scene = context.scene

        # =================================================
        # MAIN AREA
        # =================================================

        row = layout.row()

        # -------------------------------------------------
        # SUFFIX BUTTONS
        # -------------------------------------------------

        button_column = row.column(
            align=True
        )

        if len(scene.sbs_suffixes) == 0:

            button_column.label(
                text="No suffix groups"
            )

        else:

            for index, item in enumerate(
                scene.sbs_suffixes
            ):

                button_row = button_column.row(
                    align=True
                )

                operator = button_row.operator(
                    "sbs.toggle_suffix",
                    text=item.display_name,
                    depress=item.selected
                )

                operator.index = index
                matches=[o for o in context.view_layer.objects if item.suffix and o.name.casefold().endswith(item.suffix.casefold())]
                hidden=bool(matches) and all(o.hide_get() for o in matches)
                eye=button_row.operator('sbs.visibility',text='',icon='HIDE_ON' if hidden else 'HIDE_OFF')
                eye.index=index

        # -------------------------------------------------
        # MANAGEMENT CONTROLS
        # -------------------------------------------------

        controls = row.column(
            align=True
        )

        # Add
        controls.operator(
            "sbs.add_suffix",
            text="",
            icon='ADD'
        )

        # Remove
        controls.operator(
            "sbs.remove_suffix",
            text="",
            icon='REMOVE'
        )

        controls.separator()

        # Move Up
        operator = controls.operator(
            "sbs.move_suffix",
            text="",
            icon='TRIA_UP'
        )

        operator.direction = 'UP'

        # Move Down
        operator = controls.operator(
            "sbs.move_suffix",
            text="",
            icon='TRIA_DOWN'
        )

        operator.direction = 'DOWN'

        controls.separator()

        # Edit
        controls.operator(
            "sbs.edit_suffix",
            text="",
            icon='GREASEPENCIL'
        )

        # =================================================
        # SELECT BUTTON
        # =================================================

        layout.separator()

        row = layout.row()

        row.scale_y = 1.5

        row.operator(
            "sbs.select_objects",
            text="Select",
            icon='RESTRICT_SELECT_OFF'
        )


# =========================================================
# DEFAULT SUFFIXES
# =========================================================

def create_default_suffixes(scene):

    # Don't recreate defaults if the scene already
    # contains suffix groups.
    if len(scene.sbs_suffixes) > 0:

        return

    defaults = [
        ("Geometry", "_Geo"),
        ("Attachments", "_Att"),
        ("Outer Cage", "_OuterCage"),
        ("Rig", "_Rig"),
    ]

    for display_name, suffix in defaults:

        item = scene.sbs_suffixes.add()

        item.display_name = display_name
        item.suffix = suffix
        item.selected = False


# =========================================================
# REGISTRATION
# =========================================================

classes = (

    SBS_PG_suffix_item,

    SBS_OT_toggle_suffix,

    SBS_OT_add_suffix,
    SBS_OT_edit_suffix,
    SBS_OT_remove_suffix,
    SBS_OT_move_suffix,

    SBS_OT_select_objects,

    SBS_OT_visibility,
    SBS_PT_panel,
)


def register():

    # -----------------------------------------------------
    # REGISTER CLASSES
    # -----------------------------------------------------

    for cls in classes:

        bpy.utils.register_class(cls)

    # -----------------------------------------------------
    # SCENE PROPERTIES
    # -----------------------------------------------------

    bpy.types.Scene.sbs_suffixes = CollectionProperty(
        type=SBS_PG_suffix_item
    )

    bpy.types.Scene.sbs_suffix_index = IntProperty(
        default=0
    )

    # -----------------------------------------------------
    # CREATE DEFAULT SUFFIXES
    # -----------------------------------------------------

    if not bpy.app.timers.is_registered(_defaults_ready):
        bpy.app.timers.register(_defaults_ready,first_interval=0.)



def _defaults_ready():
    if not hasattr(bpy.data,'scenes'):return .1
    for scene in bpy.data.scenes:create_default_suffixes(scene)
    return None

def unregister():
    if bpy.app.timers.is_registered(_defaults_ready):bpy.app.timers.unregister(_defaults_ready)


    # -----------------------------------------------------
    # REMOVE PROPERTIES
    # -----------------------------------------------------

    del bpy.types.Scene.sbs_suffix_index
    del bpy.types.Scene.sbs_suffixes

    # -----------------------------------------------------
    # UNREGISTER CLASSES
    # -----------------------------------------------------

    for cls in reversed(classes):

        bpy.utils.unregister_class(cls)


# =========================================================
# RUN FROM SCRIPT EDITOR
# =========================================================

if __name__ == "__main__":

    register()