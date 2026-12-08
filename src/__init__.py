# SPDX-License-Identifier: GPL-3.0-or-later
"""Native FBX options with optional shape-mix and active-UV preprocessing."""
import bpy
from . import avatar_parts
from types import FunctionType
from contextlib import contextmanager
from uuid import uuid4
from bpy.props import BoolProperty
from bpy_extras.io_utils import ExportHelper, axis_conversion
from mathutils import Matrix

try:
    import io_scene_fbx as native_fbx
    from io_scene_fbx import export_fbx_bin
except ImportError:
    native_fbx = None


class _GeometryLayout:
    """Let the native geometry drawer populate its original panel unchanged."""
    def __init__(self, layout):
        self.layout = layout
        self.body = None

    def __getattr__(self, name):
        return getattr(self.layout, name)

    def panel(self, *args, **kwargs):
        header, self.body = self.layout.panel(*args, **kwargs)
        return header, self.body


def _body_export_name(obj):
    if obj.get('_rbx_temporary_export') and obj.get('rbx_export_name'):
        return obj['rbx_export_name']
    region = obj.get('rbx_body_region')
    if obj.type == 'MESH' and obj.get(avatar_parts.OWNER) and region in avatar_parts.PARTS:
        return region + '_Geo'
    return None


@contextmanager
def _body_export_names(objects):
    renamed = []
    targets = [(obj, _body_export_name(obj)) for obj in objects if _body_export_name(obj)]
    names = [name for obj, name in targets]
    if len(names) != len(set(names)):
        raise RuntimeError('Export one generated avatar at a time: multiple bodies request the same _Geo names')
    try:
        # Blender names are global even when conflicting objects are not exported.
        # Reserve their names only during the synchronous native FBX write.
        for obj, name in targets:
            if obj.name != name:
                conflict = bpy.data.objects.get(name)
                if conflict is not None and conflict != obj:
                    renamed.append((conflict, conflict.name))
                    conflict.name = '__rbx_export_' + uuid4().hex
                renamed.append((obj, obj.name))
                obj.name = name
                if obj.name != name:
                    raise RuntimeError('Could not reserve FBX name: ' + name)
        yield
    finally:
        # Release all temporary reservations first, then restore exact names.
        for obj, name in renamed:
            obj.name = '__rbx_restore_' + uuid4().hex
        for obj, name in renamed:
            obj.name = name


def _export_meshes(operator, scene, depsgraph, filepath, **options):
    """Preprocess one native export group, restoring original data on all paths."""
    if depsgraph is None:
        # An inactive scene may not have a dependency graph yet in batch mode.
        with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
            return _export_meshes(operator, scene,
                                  bpy.context.evaluated_depsgraph_get(), filepath,
                                  **options)
    originals = []
    temporary_meshes = []
    evaluation_objects = []
    candidates = tuple(options.get('context_objects', scene.objects))
    generated_names = {_body_export_name(obj) for obj in candidates if _body_export_name(obj)}
    # If both revisions are selected, export the newly generated part only.
    candidates = tuple(obj for obj in candidates if _body_export_name(obj)
                       or obj.name not in generated_names)
    # Accessory geometry must not leak into avatar body exports.
    allowed={name.lower()+'_geo' for name in avatar_parts.PARTS}
    candidates=tuple(obj for obj in candidates if obj.type!='MESH' or obj.name.lower() in allowed or obj.name.endswith('_Att') or avatar_parts.is_body_cage_name(obj.name) or _body_export_name(obj) in {name+'_Geo' for name in avatar_parts.PARTS})
    # Snapshot candidates before adding an evaluation object to the scene.
    options['context_objects'] = candidates
    try:
        prepared = []
        for obj in candidates:
            if obj.type != 'MESH' or 'MESH' not in options.get('object_types', {'MESH'}):
                continue
            bake_shapes = operator.apply_shape_keys and obj.data.shape_keys is not None
            active_uv = obj.data.uv_layers.active
            uv_name = active_uv.name if active_uv else None
            trim_uvs = operator.export_active_uv_only and uv_name is not None
            if not bake_shapes and not trim_uvs:
                continue
            if bake_shapes:
                # Use a brief evaluation copy only to obtain the shape-key mix;
                # the original object and modifier stack are exported afterwards.
                evaluation = obj.copy()
                evaluation_objects.append(evaluation)
                scene.collection.objects.link(evaluation)
                evaluation.hide_viewport = False
                for modifier in evaluation.modifiers:
                    modifier.show_viewport = False
                depsgraph.update()
                mesh = bpy.data.meshes.new_from_object(
                    evaluation.evaluated_get(depsgraph),
                    preserve_all_data_layers=True, depsgraph=depsgraph,
                )
                if mesh is None:
                    raise RuntimeError('Could not evaluate mesh: ' + obj.name)
            else:
                mesh = obj.data.copy()
            temporary_meshes.append(mesh)
            if trim_uvs:
                if mesh.uv_layers.get(uv_name) is None:
                    raise RuntimeError('Active UV map was lost while evaluating ' + obj.name)
                for layer in list(mesh.uv_layers):
                    if layer.name != uv_name:
                        mesh.uv_layers.remove(layer)
                mesh.uv_layers.active_index = 0
                mesh.uv_layers[0].active_render = True
            prepared.append((obj, mesh))
        # Remove evaluation copies before export so all native names, hierarchy,
        # animation, collection membership and object references stay intact.
        for evaluation in evaluation_objects:
            bpy.data.objects.remove(evaluation, do_unlink=True)
        evaluation_objects.clear()
        for obj, mesh in prepared:
            originals.append((obj, obj.data))
            obj.data = mesh
        depsgraph.update()
        with _body_export_names(candidates):
            return export_fbx_bin.save_single(operator, scene, depsgraph, filepath, **options)
    finally:
        for obj, original_mesh in reversed(originals):
            obj.data = original_mesh
        for evaluation in evaluation_objects:
            bpy.data.objects.remove(evaluation, do_unlink=True)
        for mesh in temporary_meshes:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        depsgraph.update()


if native_fbx is not None:
    class EXPORT_SCENE_OT_fbx_applied_shapes(bpy.types.Operator, ExportHelper):
        # An independent operator: never register a subclass of the registered
        # native FBX operator and never replace any native function or menu item.
        bl_idname = 'export_scene.fbx_applied_shapes'
        bl_label = 'Export FBX (Shape Keys / Active UV)'
        bl_description = 'Export FBX with optional shape-key baking and active UV selection'
        bl_options = {'UNDO', 'PRESET'}
        filename_ext = '.fbx'
        __annotations__ = dict(native_fbx.ExportFBX.__annotations__)

        apply_shape_keys: BoolProperty(
            name='Apply Shape Keys',
            description='Bake the current shape-key mix into export meshes; retain original editable shape keys',
            default=True,
        )
        export_active_uv_only: BoolProperty(
            name='Export Active UV Only',
            description='Export only the highlighted UV map of each mesh and make it the rendering default; retain all original maps',
            default=False,
        )

        @property
        def check_extension(self):
            return self.batch_mode == 'OFF'

        def draw(self, context):
            layout = self.layout
            layout.use_property_split = True
            layout.use_property_decorate = False
            is_file_browser = context.space_data.type == 'FILE_BROWSER'
            native_fbx.export_main(layout, self, is_file_browser)
            native_fbx.export_panel_include(layout, self, is_file_browser)
            native_fbx.export_panel_transform(layout, self)
            geometry = _GeometryLayout(layout)
            native_fbx.export_panel_geometry(geometry, self)
            if geometry.body is not None:
                geometry.body.separator()
                geometry.body.prop(self, 'apply_shape_keys')
                geometry.body.prop(self, 'export_active_uv_only')
            native_fbx.export_panel_armature(layout, self)
            native_fbx.export_panel_animation(layout, self)

        def execute(self, context):
            if not self.filepath:
                self.report({'ERROR'}, 'Choose an FBX output file')
                return {'CANCELLED'}
            options = self.as_keywords(ignore=(
                'check_existing', 'filter_glob', 'ui_tab',
                'apply_shape_keys', 'export_active_uv_only',
            ))
            options['global_matrix'] = (
                axis_conversion(to_forward=self.axis_forward, to_up=self.axis_up).to_4x4()
                if self.use_space_transform else Matrix()
            )
            active = context.view_layer.objects.active
            previous_mode = active.mode if active else None
            try:
                # Give a private copy of the native batch dispatcher our per-group
                # preprocessor. No global native exporter function is patched.
                native_save = export_fbx_bin.save
                private_globals = dict(native_save.__globals__)
                private_globals['save_single'] = _export_meshes
                save = FunctionType(native_save.__code__, private_globals,
                                    native_save.__name__, native_save.__defaults__,
                                    native_save.__closure__)
                save.__kwdefaults__ = native_save.__kwdefaults__
                return save(self, context, **options)
            except Exception as exc:
                self.report({'ERROR'}, 'FBX export failed: ' + str(exc))
                return {'CANCELLED'}
            finally:
                if active is not None and active.mode != previous_mode:
                    context.view_layer.objects.active = active
                    if bpy.ops.object.mode_set.poll():
                        bpy.ops.object.mode_set(mode=previous_mode)


def export_menu(self, context):
    self.layout.operator('export_scene.fbx_applied_shapes', text='FBX (Shape Keys / Active UV) (.fbx)')


def _register_export():
    if native_fbx is None:
        raise RuntimeError("Blender's bundled FBX Python exporter is unavailable")
    _cleanup_registration(remove_stale=True)
    try:
        bpy.utils.register_class(EXPORT_SCENE_OT_fbx_applied_shapes)
        bpy.types.TOPBAR_MT_file_export.append(export_menu)
        avatar_parts.register()
    except Exception:
        _unregister_export()
        raise


def _cleanup_registration(remove_stale=False):
    old = bpy.types.Operator.bl_rna_get_subclass_py('EXPORT_SCENE_OT_fbx_applied_shapes', None)
    if old is not None and not remove_stale and old.__module__ != __name__:
        old = None
    modules = {__name__}
    if old is not None:
        modules.add(old.__module__)
    avatar_parts._cleanup_registration(remove_stale)
    menu = bpy.types.TOPBAR_MT_file_export
    callbacks = list(getattr(menu.draw, '_draw_funcs', ()))
    for callback in callbacks:
        if (getattr(callback, '__name__', '') == 'export_menu'
                and getattr(callback, '__module__', '') in modules):
            menu.remove(callback)
    if old is not None:
        bpy.utils.unregister_class(old)


def _unregister_export():
    _cleanup_registration()


from . import controls,suite_ui,avatar_rig,pie_menu

def register():
    suite_ui.check_conflicts()
    try:
        suite_ui.register()
        _register_export()
        controls.register()
        avatar_rig.register()
        pie_menu.register()
    except Exception:
        unregister()
        raise

def unregister():
    for fn in (pie_menu.unregister,avatar_rig.unregister,controls.unregister,_unregister_export,suite_ui.unregister):
        try:fn()
        except (RuntimeError,AttributeError):pass
    suite_ui.cleanup_owned_registration()
