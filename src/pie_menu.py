"""One pie menu, Backslash (changeable in the add-on preferences), for the add-on's tools that live outside its panels."""
import bpy

KEY = ('BACK_SLASH', {})
# The Window keymap answers wherever the mouse is (viewport, sidebar, Outliner,
# timeline...). Backslash is free there and in every editor's default keymap (Blender 5.3).
KEYMAPS = (('Window', 'EMPTY', 'WINDOW'),)
_keymap_items = []


class RBXSUITE_MT_pie(bpy.types.Menu):
    bl_idname = 'RBXSUITE_MT_pie'
    bl_label = 'Roblox Avatar Suite'

    def draw(self, context):
        from .pose_mirror import FLIP_ALL_LABEL
        from .suite_ui import facs_marker_action
        pie = self.layout.menu_pie()
        # Pie order: left, right, bottom, top, top-left, top-right, bottom-left, bottom-right.
        pie.operator('rbx_suite.flip_current_pose', icon='ARROW_LEFTRIGHT')
        pie.operator('rbx_suite.go_to_counterpart', icon='FRAME_NEXT')
        pie.operator('roblox_facs.jump_to_pose', icon='VIEWZOOM')
        pie.operator('rbx_suite.flip_all_poses', text=FLIP_ALL_LABEL, icon='POSE_HLT')
        pie.prop(context.scene, 'rbx_auto_flip_poses')
        action = facs_marker_action(context)
        if action is None:
            markers = pie.row()
            markers.enabled = False
            markers.operator('wm.call_menu_pie', text='Show Roblox FACS Markers', icon='CHECKBOX_DEHLT')
        else:
            pie.prop(action, 'rbx_show_facs_markers')

class RBXSUITE_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    def draw(self, context):
        import rna_keymap_ui
        layout = self.layout
        layout.label(text='Pie Menu Shortcut')
        keyconfig = context.window_manager.keyconfigs.user
        for name, _, _ in KEYMAPS:
            keymap = keyconfig.keymaps.get(name)
            if keymap is None:
                continue
            for item in keymap.keymap_items:
                if item.idname == 'wm.call_menu_pie' and item.properties.name == RBXSUITE_MT_pie.bl_idname:
                    rna_keymap_ui.draw_kmi([], keyconfig, keymap, item, layout, 0)


CLASSES = (RBXSUITE_MT_pie, RBXSUITE_AP_preferences)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is None:
        return
    key, modifiers = KEY
    for name, space, region in KEYMAPS:
        keymap = keyconfig.keymaps.new(name=name, space_type=space, region_type=region)
        item = keymap.keymap_items.new('wm.call_menu_pie', key, 'PRESS', **modifiers)
        item.properties.name = RBXSUITE_MT_pie.bl_idname
        _keymap_items.append((keymap, item))


def unregister():
    for keymap, item in _keymap_items:
        try:
            keymap.keymap_items.remove(item)
        except (ReferenceError, RuntimeError):
            pass
    _keymap_items.clear()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
