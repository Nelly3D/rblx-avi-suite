"""Shape-key-aware rest-pose preparation, committed only after worker success."""
import bpy
import json
import tempfile
from pathlib import Path
from mathutils import Matrix


def retarget(objects, mapping):
    for obj in objects:
        if obj.parent in mapping:obj.parent = mapping[obj.parent]
        for modifier in obj.modifiers:
            for prop in ('object', 'target'):
                target = getattr(modifier, prop, None)
                if target in mapping:setattr(modifier, prop, mapping[target])
        groups = [obj.constraints]
        if obj.type == 'ARMATURE':groups.extend(bone.constraints for bone in obj.pose.bones)
        for constraints in groups:
            for constraint in constraints:
                if getattr(constraint, 'target', None) in mapping:
                    constraint.target = mapping[constraint.target]
        for block in (obj, obj.data, getattr(obj.data, 'shape_keys', None)):
            ad = getattr(block, 'animation_data', None)
            if ad:
                for curve in ad.drivers:
                    for variable in curve.driver.variables:
                        for target in variable.targets:
                            if target.id in mapping:target.id = mapping[target.id]
        for key in obj.keys():
            try:
                if isinstance(obj[key], bpy.types.ID) and obj[key] in mapping:obj[key] = mapping[obj[key]]
            except TypeError:
                pass


def copy_node_targets(objects, mapping, owned):
    groups = {}
    def duplicate(group):
        if group in groups:return groups[group]
        result = group.copy()
        groups[group] = result
        owned.append(result)
        for node in result.nodes:
            nested = getattr(node, 'node_tree', None)
            if nested:node.node_tree = duplicate(nested)
            for socket in node.inputs:
                value = getattr(socket, 'default_value', None)
                if isinstance(value, bpy.types.ID) and value in mapping:socket.default_value = mapping[value]
        return result
    for obj in objects:
        for modifier in obj.modifiers:
            if modifier.type != 'NODES' or not modifier.node_group:continue
            modifier.node_group = duplicate(modifier.node_group)
            try:keys = list(modifier.keys())
            except TypeError:keys = []
            for key in keys:
                value = modifier[key]
                if isinstance(value, bpy.types.ID) and value in mapping:modifier[key] = mapping[value]


def repair_manifest(rig):
    if not rig.get('rbc_manifest'):return
    data = json.loads(rig['rbc_manifest'])
    shapes = {p.custom_shape for p in rig.pose.bones if p.custom_shape}
    data['shape_objects'] = [shape.name for shape in shapes]
    for shape in shapes:
        if shape.get('rbc_shape_owner'):shape['rbc_shape_owner'] = rig.name
    source = rig.get('_rbx_preparation_source_action')
    if source and data.get('source_state'):data['source_state']['action'] = source.name
    rig['rbc_manifest'] = json.dumps(data)


def prepare(context, body, rig, mode='COPY', hide_originals=True):
    from . import avatar_parts
    from .controls.maintenance import live_controls, view_flags
    from .export_pose import export_in_worker, facial_region

    from . import prepared_avatar
    if prepared_avatar.collection_for(body):
        raise RuntimeError('Use the original avatar for Set Rest Pose; the prepared avatar already has an exported bind pose')
    if not body or body.type != 'MESH' or not rig or rig.type != 'ARMATURE':
        raise RuntimeError('Choose the Body in the Body panel and the Rig in Export Avatar')
    if mode == 'UPDATE' and (rig.library or body.library or rig.data.library or body.data.library):
        raise RuntimeError('Make the avatar local first, or choose Create Copy')
    if getattr(context.scene, 'rbx_attachment_setup_active', False) or rig.get('rbc_editing_original') or getattr(context.scene, 'rbc_edit_shape', False):
        raise RuntimeError('Finish the active attachment or rig editing session first')
    if context.mode not in {'OBJECT', 'POSE'}:
        raise RuntimeError('Leave Edit Mode before setting a rest pose')
    if any(c.type == 'ARMATURE' and c.object != rig for c in body.modifiers):
        raise RuntimeError('The body is linked to a different rig')
    suite_controls = live_controls(rig)
    if not suite_controls and (any(p.constraints for p in rig.pose.bones) or
                               (rig.animation_data and rig.animation_data.drivers)):
        raise RuntimeError('This custom controller rig needs its own rest-pose rebuild. '
                           'The tool supports suite controllers and plain deform rigs; nothing was changed')
    names, parents = facial_region(rig, context.scene)
    from . import attachments
    assets = {rig, body}
    pieces = avatar_parts.members(body, context.scene)
    assets.update(pieces)
    assets.update(item for item in avatar_parts.export_assets(context, body) if item.type in {'MESH', 'EMPTY'})
    unbound = {}
    for marker in assets:
        name = attachments.canonical(marker)
        if name in attachments.marker_names() and not (marker.parent == rig and marker.parent_type == 'BONE'):
            unbound[marker] = attachments.parent_bone(rig, name)
    for obj in context.scene.objects:
        if obj.get('_rbx_preparation_backup') or obj.get('_rbx_accessory_preview'):continue
        if obj.type in {'MESH', 'EMPTY'} and rig in avatar_parts._related_rigs(obj):assets.add(obj)
    mapping = {}
    owned = []
    private = bpy.data.scenes.new('_RBX Rest Pose Preparation')
    scene = context.scene
    private.frame_start, private.frame_end = scene.frame_start, scene.frame_end
    private.render.fps, private.render.fps_base = scene.render.fps, scene.render.fps_base
    original_names = {obj: obj.name for obj in assets}
    try:
        for original in assets:
            clone = original.copy()
            if original.data:
                clone.data = original.data.copy()
                owned.append(clone.data)
            private.collection.objects.link(clone)
            label = attachments.canonical(original)
            if label in attachments.marker_names():clone['rbx_attachment_name'] = label
            if avatar_parts.is_body_cage_name(original.get('rbx_cage_name') or original.name):
                clone['rbx_cage_name'] = original.get('rbx_cage_name') or original.name
            clone['_rbx_preparation_source'] = original.name
            clone['_rbx_preparation_hidden'] = original.hide_get() if original.name in context.view_layer.objects else True
            clone['_rbx_preparation_disabled'] = original.hide_viewport
            clone.hide_viewport = False
            mapping[original] = clone
        mapping[body]['_rbx_preparation_body'] = True
        retarget(mapping.values(), mapping)
        copy_node_targets(mapping.values(), mapping, owned)
        pose = {bone.name: bone.matrix.copy() for bone in rig.evaluated_get(
            context.evaluated_depsgraph_get()).pose.bones} if rig.data.pose_position == 'POSE' else None
        with tempfile.TemporaryDirectory(prefix='rbx_rest_result_') as directory:
            result = Path(directory) / 'prepared.blend'
            with context.temp_override(scene=private, view_layer=private.view_layers[0]):
                private.frame_set(scene.frame_current, subframe=scene.frame_subframe)
                for marker, bone in unbound.items():
                    attachments.parent_keep_world(mapping[marker], mapping[rig], bone, mapping[marker].matrix_world.copy())
                export_in_worker(bpy.context, mapping[rig], list(mapping.values()), names, parents,
                    {'global_matrix': Matrix.Identity(4), 'bake_anim': True}, {mapping[m]: bone for m, bone in unbound.items()}, pose,
                    preparation={'suite_controls': suite_controls, 'visibility': list(view_flags(rig))},
                    result_path=str(result))
            if context.mode == 'POSE':
                bpy.ops.object.mode_set(mode='OBJECT')
            with bpy.data.libraries.load(str(result), link=False) as (data_from, data_to):
                data_to.collections = ['Rest Pose Result']
            collection = data_to.collections[0]
        scene.collection.children.link(collection)
        collection.name = 'Avatar Rest Pose'
        incoming = {obj['_rbx_preparation_source']: obj for obj in collection.objects
                    if obj.get('_rbx_preparation_source')}
        replacement = {old: incoming[name] for old, name in original_names.items()}
        new_body, new_rig = replacement[body], replacement[rig]
        if mode == 'UPDATE':
            # Keep a complete archived original, and remap external references
            # to the validated result. No armature Edit Mode in the UI process.
            backup = bpy.data.collections.new('Before Rest Pose')
            scene.collection.children.link(backup)
            backup.hide_viewport = True
            backup.hide_render = True
            for old, new in replacement.items():old.user_remap(new)
            for old in assets:
                backup.objects.link(old)
                old['_rbx_preparation_backup'] = True
                old.name = original_names[old] + ' Before Rest Pose'
            reverse = {new: old for old, new in replacement.items()}
            for old in assets:
                if old.data and old.data.users > 1:old.data = old.data.copy()
            retarget(assets, reverse)
            copy_node_targets(assets, reverse, owned)
            for old, new in replacement.items():new.name = original_names[old]
        else:
            for old, new in replacement.items():
                name = original_names[old]
                suffix = next((ending for ending in ('_OuterCage', '_InnerCage', '_Rig', '_Att', '_Geo') if name.lower().endswith(ending.lower())), '')
                new.name = name[:-len(suffix)] + ' Rest Pose' + name[-len(suffix):] if suffix else name + ' Rest Pose'
                if hide_originals and old.name in context.view_layer.objects:old.hide_set(True)
        for obj in replacement.values():
            obj.hide_viewport = bool(obj.get('_rbx_preparation_disabled', False))
            obj.hide_set(bool(obj.get('_rbx_preparation_hidden', False)))
            for key in ('_rbx_preparation_source', '_rbx_preparation_body', '_rbx_preparation_hidden', '_rbx_preparation_disabled'):
                if key in obj:del obj[key]
        markers = [obj for obj in replacement.values() if attachments.canonical(obj) in attachments.marker_names()]
        if markers:
            previous_set = scene.rbx_attachment_set
            attachment_set = previous_set if mode == 'UPDATE' and previous_set else bpy.data.collections.new('Rest Pose Attachments')
            if attachment_set != previous_set and previous_set:
                for key in previous_set.keys():attachment_set[key] = previous_set[key]
            attachment_set.use_fake_user = True
            for marker in markers:
                for owner in list(marker.users_collection):
                    if owner != attachment_set:owner.objects.unlink(marker)
                if marker.name not in attachment_set.objects:attachment_set.objects.link(marker)
            scene.rbx_attachment_set = attachment_set
            from .attachment_setup import show_attachment_collection
            show_attachment_collection(scene, scene.rbx_attachment_markers)
        repair_manifest(new_rig)
        if len(pieces) > 1 and mode != 'UPDATE':
            # Keep the copied body pieces together as the new Body collection.
            old_collection = scene.rbx_avatar_collection
            body_set = bpy.data.collections.new((old_collection.name if old_collection else 'Body') + ' Rest Pose')
            collection.children.link(body_set)
            for old in pieces:
                new = replacement[old]
                body_set.objects.link(new)
                if new.name in collection.objects:collection.objects.unlink(new)
            scene.rbx_avatar_collection = body_set
        scene.rbx_avatar_source = new_body
        scene.rbc_armature = new_rig
        for obj in context.selected_objects:obj.select_set(False)
        new_rig.hide_set(False)
        new_rig.select_set(True)
        context.view_layer.objects.active = new_rig
        context.view_layer.update()
        return new_body, new_rig
    finally:
        for clone in mapping.values():bpy.data.objects.remove(clone, do_unlink=True)
        bpy.data.scenes.remove(private)
        for data in owned:
            if data.users == 0:
                if isinstance(data, bpy.types.Mesh):bpy.data.meshes.remove(data)
                elif isinstance(data, bpy.types.Armature):bpy.data.armatures.remove(data)
                elif isinstance(data, bpy.types.NodeTree):bpy.data.node_groups.remove(data)


class RBXSUITE_OT_rest_pose(bpy.types.Operator):
    bl_idname = 'rbx_suite.set_rest_pose'
    bl_label = 'Set Rest Pose'
    bl_description = 'Set the current body pose as rest pose, preserving every shape key and facial animation within the scene frame range'
    bl_options = {'REGISTER', 'UNDO'}
    mode: bpy.props.EnumProperty(name='Result', items=[
        ('COPY', 'Create Copy', 'Create a separate editable avatar; keep the original'),
        ('UPDATE', 'Update Current', 'Replace the current avatar and keep an archived original')], default='COPY')
    hide_originals: bpy.props.BoolProperty(name='Hide Originals', default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=390)

    def draw(self, context):
        self.layout.prop(self, 'mode', expand=True)
        if self.mode == 'COPY':self.layout.prop(self, 'hide_originals')
        self.layout.label(text='Body animation is held at the chosen pose.')
        self.layout.label(text='Facial animation is kept within the scene frame range.')

    def execute(self, context):
        try:
            from . import pose_preview
            pose_preview.stop()
            prepare(context, context.scene.rbx_avatar_source, context.scene.rbc_armature,
                    self.mode, self.hide_originals)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, 'Rest pose prepared; original retained')
        return {'FINISHED'}
