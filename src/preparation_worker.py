"""Finish and verify an editable rest-pose result before the UI session adopts it."""
import bpy
import json


def finish(payload, scene, rig, objects, package):
    preparation = payload['preparation']
    if preparation['suite_controls']:
        # The generic bake already stored evaluated facial motion on reference
        # bones. Remove helpers without restoring the old manifest's rest data.
        parents = payload['parents']
        shapes = {}
        for bone in rig.pose.bones:
            if bone.name.startswith('RBC_C_') and bone.custom_shape:
                shapes[bone.name] = (bone.custom_shape, bone.custom_shape_transform.name if bone.custom_shape_transform else None,
                    tuple(bone.custom_shape_translation), tuple(bone.custom_shape_rotation_euler), tuple(bone.custom_shape_scale_xyz),
                    bone.use_custom_shape_bone_size, bone.get('shape_size'))
        bpy.context.view_layer.objects.active = rig
        rig.select_set(True)
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            matrices = {bone.name: bone.matrix.copy() for bone in rig.data.edit_bones}
            for name, parent in parents.items():
                bone = rig.data.edit_bones[name]
                bone.parent = rig.data.edit_bones.get(parent) if parent else None
                bone.use_connect = False
                bone.matrix = matrices[name]
            for bone in list(rig.data.edit_bones):
                if bone.name not in parents:rig.data.edit_bones.remove(bone)
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
        for key in ('rbc_manifest', 'rbc_editing_original', 'rbc_busy', 'rbc_mapping_dirty'):
            if key in rig:del rig[key]
        package.register()
        scene.rbc_armature = rig
        scene.rbx_avatar_source = next(obj for obj in objects if obj.get('_rbx_preparation_body'))
        rig.rbc_settings.transfer_body = True
        rig.rbc_settings.transfer_face = True
        from .controls.v3 import generate_with_animation
        from .controls.maintenance import live_controls, apply_visibility
        if rig.animation_data and rig.animation_data.action:
            rig['_rbx_preparation_source_action'] = rig.animation_data.action
        disabled = {obj: obj.hide_viewport for obj in objects if obj.type == 'MESH'}
        try:
            for obj in disabled:obj.hide_viewport = True
            bpy.context.view_layer.update()
            generate_with_animation(rig, bpy.context)
        finally:
            for obj, value in disabled.items():obj.hide_viewport = value
            bpy.context.view_layer.update()
        for name, values in shapes.items():
            bone = rig.pose.bones.get(name)
            if not bone:continue
            shape, transform, translation, rotation, scale, use_size, size = values
            bone.custom_shape = shape
            bone.custom_shape_transform = rig.pose.bones.get(transform) if transform else None
            bone.custom_shape_translation = translation
            bone.custom_shape_rotation_euler = rotation
            bone.custom_shape_scale_xyz = scale
            bone.use_custom_shape_bone_size = use_size
            if size is not None:bone['shape_size'] = size
        if not live_controls(rig):
            raise RuntimeError('Could not restore editable controller bones')
        apply_visibility(rig, *preparation['visibility'])
        # Generation has its own per-frame deformation-matrix verification.
    collection = bpy.data.collections.new('Rest Pose Result')
    scene.collection.children.link(collection)
    for obj in objects:
        if obj.name not in collection.objects:collection.objects.link(obj)
    # Include custom shapes referenced by the rebuilt controls as dependencies.
    bpy.data.libraries.write(payload['result_path'], {collection}, path_remap='ABSOLUTE')
