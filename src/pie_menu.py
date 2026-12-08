"""One pie menu, Shift+Alt+R, for the add-on's tools that live outside its panels."""
import bpy

KEY = ('R', {'shift': True, 'alt': True})
# Shift+Alt+R is free in these editors in Blender's default keymap.
KEYMAPS = (('Pose', 'EMPTY', 'WINDOW'), ('Object Mode', 'EMPTY', 'WINDOW'),
           ('Dopesheet', 'DOPESHEET_EDITOR', 'WINDOW'), ('Graph Editor', 'GRAPH_EDITOR', 'WINDOW'))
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
        pie.operator('roblox_facs.sort_poses', icon='SORTSIZE')
        pie.operator('rbx_suite.flip_all_poses', text=FLIP_ALL_LABEL, icon='POSE_HLT')
        pie.operator('rbx_suite.use_avatar_rig', icon='ARMATURE_DATA')
        toggles = pie.box().column()
        toggles.prop(context.scene, 'rbx_auto_flip_poses')
        action = facs_marker_action(context)
        markers = toggles.row()
        if action is None:
            markers.enabled = False
            markers.label(text='Show Roblox FACS Markers', icon='CHECKBOX_DEHLT')
        else:
            markers.prop(action, 'rbx_show_facs_markers')


def register():
    bpy.utils.register_class(RBXSUITE_MT_pie)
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
    bpy.utils.unregister_class(RBXSUITE_MT_pie)
