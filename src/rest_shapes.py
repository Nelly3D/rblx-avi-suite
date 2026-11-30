"""Transform every shape-key coordinate through a frozen body-only armature."""
import bpy


def bake_keys(context, obj, rig):
    keys = obj.data.shape_keys
    if keys is None:
        return None
    # Keep the original key datablock, relative-key relationships, values,
    # vertex-group masks, actions and drivers. Evaluate absolute stored key
    # coordinates on a separate keyless probe, not blended key slider values.
    probe = obj.copy()
    probe.data = obj.data.copy()
    probe.animation_data_clear()
    probe.parent = None
    probe.matrix_world = obj.matrix_world.copy()
    probe.hide_viewport = False
    context.scene.collection.objects.link(probe)
    probe.shape_key_clear()
    for modifier in list(probe.modifiers):
        if modifier.type != 'ARMATURE':probe.modifiers.remove(modifier)
    graph = context.evaluated_depsgraph_get()
    coordinates = {}
    normal_mesh = None
    try:
        for key in keys.key_blocks:
            flat = [0.] * (len(key.data) * 3)
            key.data.foreach_get('co', flat)
            probe.data.vertices.foreach_set('co', flat)
            probe.data.update()
            context.view_layer.update()
            evaluated = probe.evaluated_get(graph)
            mesh = bpy.data.meshes.new_from_object(evaluated,
                preserve_all_data_layers=True, depsgraph=graph)
            if len(mesh.vertices) != len(key.data):
                bpy.data.meshes.remove(mesh)
                raise RuntimeError('Rest pose conversion changed shape-key topology: ' + obj.name)
            flat = [0.] * (len(mesh.vertices) * 3)
            mesh.vertices.foreach_get('co', flat)
            coordinates[key.name] = flat
            if normal_mesh is None:
                normal_mesh = mesh
            else:
                bpy.data.meshes.remove(mesh)
        for key in keys.key_blocks:
            key.data.foreach_set('co', coordinates[key.name])
        obj.data.vertices.foreach_set('co', coordinates[keys.reference_key.name])
        obj.data.update()
        obj.data.normals_split_custom_set([tuple(n.vector) for n in normal_mesh.corner_normals])
        return True
    finally:
        mesh = probe.data
        bpy.data.objects.remove(probe, do_unlink=True)
        if mesh.users == 0:bpy.data.meshes.remove(mesh)
        if normal_mesh is not None:bpy.data.meshes.remove(normal_mesh)


def transfer_body_normals(objects):
    donors = [obj for obj in objects if obj.get('_rbx_normal_donor')]
    if not donors:
        return objects
    donor = donors[0]
    normals = [tuple(normal.vector) for normal in donor.data.corner_normals]
    for obj in objects:
        if obj.type != 'MESH' or obj == donor:
            continue
        ids = obj.data.attributes.get('_rbx_source_loop')
        caps = obj.data.attributes.get('rbx_generated_cap')
        if not ids or not caps:
            continue
        result = [tuple(normal.vector) for normal in obj.data.corner_normals]
        for polygon in obj.data.polygons:
            if caps.data[polygon.index].value:
                continue
            for index in polygon.loop_indices:
                source = ids.data[index].value
                if not 0 <= source < len(normals):
                    raise RuntimeError('Lost source normal identity on ' + obj.name)
                result[index] = normals[source]
        obj.data.normals_split_custom_set(result)
        obj.data.update()
    result = [obj for obj in objects if obj not in donors]
    for obj in donors:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh.users == 0:bpy.data.meshes.remove(mesh)
    return result
