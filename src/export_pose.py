"""Bake a body rest pose on private export copies, retaining facial motion."""
import bpy
from mathutils import Matrix


def facial_region(source_rig, scene):
    from .facs_workflow import reference_tree, root_joint
    bones, parents, ancestry = reference_tree(source_rig)
    head = 'HeadBase' if 'HeadBase' in bones else 'Head'
    if head not in bones or not any(p == head for p in parents.values()):
        return set(), parents
    root = root_joint(scene)
    return {name for name in bones if root in ancestry(name)}, parents


def bake(context, rig, objects, face_names, reference_parents, owned, animate=False,
         unbound_markers=None, current_pose=None, facial_samples=None, rig_world=None, preserve_shapes=False):
    """The caller owns every object and datablock passed here; never use sources."""
    if not bpy.app.background:
        raise RuntimeError('Rest-pose conversion must run in the background export worker')
    scene = context.scene
    frame, subframe = scene.frame_current, scene.frame_subframe
    rig.data.pose_position = 'POSE'
    context.view_layer.update()
    graph = context.evaluated_depsgraph_get()
    evaluated = rig.evaluated_get(graph)
    pose = {p.name: p.matrix.copy() for p in evaluated.pose.bones}
    if current_pose:
        pose.update(current_pose)
    rest = {b.name: b.matrix_local.copy() for b in rig.data.bones}
    lengths = {b.name: b.length for b in rig.data.bones}
    world = rig_world.copy() if rig_world is not None else evaluated.matrix_world.copy()
    face_names = set(face_names)
    reference_names = set(reference_parents)
    # Edit bones cannot represent arbitrary transverse scale or shear.
    for name in reference_names - face_names:
        delta = pose[name] @ rest[name].inverted_safe()
        basis = delta.to_3x3()
        if (any(abs(basis.col[i].length - 1.) > .001 for i in range(3)) or
                any(abs(basis.col[i].dot(basis.col[j])) > .001
                    for i in range(3) for j in range(i)) or basis.determinant() < 0):
            raise RuntimeError('Rest-pose conversion supports body rotation and movement; '
                               'reset pose-bone scale or stretch on ' + name)

    new_rest = {name: matrix.copy() for name, matrix in pose.items() if name not in face_names}
    def face_rest(name):
        if name in new_rest:
            return new_rest[name]
        parent = reference_parents.get(name)
        new_rest[name] = ((face_rest(parent) @ rest[parent].inverted_safe() @ rest[name])
                          if parent else rest[name].copy())
        return new_rest[name]
    for name in face_names:
        face_rest(name)

    # Capture evaluated facial motion, including driven follow constraints, before
    # removing controls. Work relative to reference parents, not mechanism bones.
    samples = [] if facial_samples is None else facial_samples
    if facial_samples is None and animate and face_names:
        for number in range(scene.frame_start, scene.frame_end + 1):
            scene.frame_set(number)
            graph = context.evaluated_depsgraph_get()
            current = rig.evaluated_get(graph)
            local = {}
            for name in face_names:
                parent = reference_parents.get(name)
                matrix = current.pose.bones[name].matrix
                local[name] = (current.pose.bones[parent].matrix.inverted_safe() @ matrix
                               if parent else matrix.copy())
            samples.append((number, local))
    scene.frame_set(frame, subframe=subframe)

    rig.animation_data_clear()
    rig.data.animation_data_clear()
    rig.constraints.clear()
    rig.parent = None
    rig.matrix_world = world
    for bone in rig.pose.bones:
        for constraint in list(bone.constraints):
            bone.constraints.remove(constraint)
        bone.matrix_basis = Matrix.Identity(4)
    context.view_layer.update()

    # Pose the old bind skeleton with body motion only. Facial expressions are
    # deliberately excluded from the mesh's new bind shape.
    for bone in rig.pose.bones:
        parent = bone.parent
        bone.matrix_basis = bone.bone.convert_local_to_pose(
            new_rest[bone.name], rest[bone.name], invert=True,
            **({'parent_matrix': new_rest[parent.name],
                'parent_matrix_local': rest[parent.name]} if parent else {}))
    context.view_layer.update()
    graph = context.evaluated_depsgraph_get()

    mesh_copies = []
    marker_world = {}
    for obj in objects:
        if obj == rig:
            continue
        if obj.parent == rig and obj.parent_type == 'BONE':
            marker_world[obj] = obj.matrix_world.copy()
        if obj.type != 'MESH':
            continue
        modifiers = [m for m in obj.modifiers if m.type == 'ARMATURE' and m.object == rig]
        if not modifiers:
            continue
        if any(m.type == 'ARMATURE' and m.object != rig for m in obj.modifiers):
            raise RuntimeError('Use Current Body Pose needs one deforming rig per mesh: ' + obj.name)
        for modifier in modifiers:
            modifier.show_viewport = True
        context.view_layer.update()
        if preserve_shapes and obj.data.shape_keys:
            from .rest_shapes import bake_keys
            bake_keys(context, obj, rig)
            continue
        other_modifiers = [(m, m.show_viewport) for m in obj.modifiers if m.type != 'ARMATURE'] if preserve_shapes else []
        try:
            for modifier, visible in other_modifiers:modifier.show_viewport = False
            context.view_layer.update()
            mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(graph),
                                                 preserve_all_data_layers=True, depsgraph=graph)
        finally:
            for modifier, visible in other_modifiers:modifier.show_viewport = visible

        owned.append(mesh)
        if (len(mesh.vertices), len(mesh.polygons), len(mesh.loops)) != (
                len(obj.data.vertices), len(obj.data.polygons), len(obj.data.loops)):
            raise RuntimeError('Body pose baking changed mesh topology: ' + obj.name)
        mesh_copies.append((obj, mesh, modifiers))
    for obj, mesh, modifiers in mesh_copies:
        if obj.data not in owned:
            owned.append(obj.data)
        obj.data = mesh
        preserve_volume = modifiers[0].use_deform_preserve_volume
        for modifier in modifiers:
            obj.modifiers.remove(modifier)
        modifier = obj.modifiers.new('Export Skin', 'ARMATURE')
        modifier.object = rig
        modifier.use_deform_preserve_volume = preserve_volume
    # Newly authored, unbound markers are in rest-body space. Move them with the
    # intended parent bone rather than keeping their old A-pose world position.
    for obj, name in (unbound_markers or {}).items():
        marker_world[obj] = (world @ new_rest[name] @ rest[name].inverted_safe() @
                             world.inverted_safe() @ obj.matrix_world)

    context.view_layer.objects.active = rig
    rig.select_set(True)
    with context.temp_override(object=rig, active_object=rig, selected_objects=[rig],
                               selected_editable_objects=[rig]):
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            for bone in rig.data.edit_bones:
                bone.use_connect = False
                bone.matrix = new_rest[bone.name]
                bone.length = lengths[bone.name]
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
    for bone in rig.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    context.view_layer.update()
    for obj, matrix in marker_world.items():
        obj.matrix_world = matrix

    for number, local in samples:
        scene.frame_set(number)
        matrices = {name: new_rest[name] for name in new_rest if name not in face_names}
        def facial_matrix(name):
            if name in matrices:
                return matrices[name]
            parent = reference_parents.get(name)
            matrices[name] = facial_matrix(parent) @ local[name] if parent else local[name]
            return matrices[name]
        for name in face_names:
            facial_matrix(name)
        # Set parents before children even for rigs with mechanism parents.
        for bone in rig.pose.bones:
            if bone.name in face_names:
                bone.rotation_mode = 'QUATERNION'
                parent = bone.parent
                bone.matrix_basis = bone.bone.convert_local_to_pose(
                    matrices[bone.name], new_rest[bone.name], invert=True,
                    **({'parent_matrix': matrices[parent.name],
                        'parent_matrix_local': new_rest[parent.name]} if parent else {}))
                for channel in ('location', 'rotation_quaternion', 'scale'):
                    bone.keyframe_insert(channel, frame=number, group=bone.name)
        if rig.animation_data and rig.animation_data.action not in owned:
            owned.append(rig.animation_data.action)
    scene.frame_set(frame, subframe=subframe)
    context.view_layer.update()


def export_in_worker(context, rig, objects, face_names, parents, settings,
                     unbound_markers, current_pose=None, preparation=None, result_path=None):
    """Keep all rest-armature editing outside the interactive Blender process."""
    import json
    import os
    import subprocess
    import tempfile
    from pathlib import Path

    def matrix_data(matrix):
        return [list(row) for row in matrix]

    scene = context.scene
    frame, subframe = scene.frame_current, scene.frame_subframe
    scene_name = scene.name
    rig.data.pose_position = 'POSE'
    context.view_layer.update()
    graph = context.evaluated_depsgraph_get()
    evaluated = rig.evaluated_get(graph)
    pose = {bone.name: matrix_data(bone.matrix) for bone in evaluated.pose.bones}
    if current_pose:
        pose.update({name: matrix_data(matrix) for name, matrix in current_pose.items()})
    world = matrix_data(evaluated.matrix_world)
    samples = []
    try:
        if settings.get('bake_anim', False) and face_names:
            for number in range(scene.frame_start, scene.frame_end + 1):
                scene.frame_set(number)
                evaluated = rig.evaluated_get(context.evaluated_depsgraph_get())
                local = {}
                for name in face_names:
                    parent = parents.get(name)
                    matrix = evaluated.pose.bones[name].matrix
                    local[name] = matrix_data(
                        evaluated.pose.bones[parent].matrix.inverted_safe() @ matrix
                        if parent else matrix)
                samples.append((number, local))
    finally:
        scene.frame_set(frame, subframe=subframe)

    options = dict(settings)
    options['global_matrix'] = matrix_data(options['global_matrix'])
    for key, value in list(options.items()):
        if isinstance(value, set):
            options[key] = sorted(value)
    with tempfile.TemporaryDirectory(prefix='rbx_pose_export_') as directory:
        folder = Path(directory)
        blend = folder / 'avatar.blend'
        request = folder / 'request.json'
        response = folder / 'result.json'
        # Absolute path remapping is serialized, without changing working images.
        bpy.data.libraries.write(str(blend), {scene}, path_remap='ABSOLUTE')
        request.write_text(json.dumps({
            'scene': scene_name, 'rig': rig.name, 'objects': [o.name for o in objects],
            'face_names': sorted(face_names), 'parents': parents,
            'pose': pose, 'world': world, 'samples': samples, 'options': options,
            'unbound': {obj.name: name for obj, name in unbound_markers.items()},
            'response': str(response), 'preparation': preparation, 'result_path': result_path,
        }), encoding='utf8')
        command = [bpy.app.binary_path, '--background', '--factory-startup',
                   '--disable-autoexec', str(blend), '--python-exit-code', '1',
                   '--python', str(Path(__file__).with_name('export_pose_worker.py')),
                   '--', str(request)]
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        with (folder / 'worker.log').open('wb') as log:
            try:
                result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                        creationflags=flags, timeout=300)
            except subprocess.TimeoutExpired:
                raise RuntimeError('Body-pose export timed out; the working avatar is unchanged')
        if result.returncode or not response.exists():
            detail = (folder / 'worker.log').read_text(encoding='utf8', errors='replace')[-3000:]
            raise RuntimeError('Body-pose export failed in the background process. ' + detail)
        status = json.loads(response.read_text(encoding='utf8'))
        if status != ['FINISHED']:
            raise RuntimeError('Body-pose export did not finish')
    return {'FINISHED'}
