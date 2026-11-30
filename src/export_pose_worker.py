"""Background-only entry point. Never invoked in the user's interactive process."""
import importlib.util
import json
import sys
import types
from pathlib import Path

import bpy
from mathutils import Matrix


def main():
    request = Path(sys.argv[sys.argv.index('--') + 1])
    payload = json.loads(request.read_text(encoding='utf8'))
    package = types.ModuleType('_rbx_pose_worker')
    package.__path__ = [str(Path(__file__).parent)]
    sys.modules[package.__name__] = package
    from _rbx_pose_worker import export_pose

    scene = bpy.data.scenes[payload['scene']]
    bpy.context.window.scene = scene
    rig = scene.objects[payload['rig']]
    objects = [scene.objects[name] for name in payload['objects']]
    samples = [(frame, {name: Matrix(value) for name, value in local.items()})
               for frame, local in payload['samples']]
    options = payload['options']
    options['global_matrix'] = Matrix(options['global_matrix'])
    if 'object_types' in options:
        options['object_types'] = set(options['object_types'])
    bpy.context.view_layer.update()
    export_pose.bake(
        bpy.context, rig, objects, set(payload['face_names']), payload['parents'], [],
        options.get('bake_anim', False),
        {scene.objects[name]: bone for name, bone in payload['unbound'].items()},
        {name: Matrix(value) for name, value in payload['pose'].items()},
        facial_samples=samples, rig_world=Matrix(payload['world']),
        preserve_shapes=bool(payload.get('preparation')))
    # Import the normal writer's naming and metadata helpers without registering
    # UI panels, timers, credentials, or any other add-ons in this process.
    spec = importlib.util.spec_from_file_location(
        '_rbx_pose_worker', Path(__file__).with_name('__init__.py'),
        submodule_search_locations=[str(Path(__file__).parent)])
    spec.loader.exec_module(package)
    if payload.get('preparation'):
        from _rbx_pose_worker.preparation_worker import finish
        finish(payload, scene, rig, objects, package)
        Path(payload['response']).write_text(json.dumps(['FINISHED']), encoding='utf8')
        return
    from _rbx_pose_worker.avatar_parts import _write_bundle
    from _rbx_pose_worker.rest_shapes import transfer_body_normals
    objects = transfer_body_normals(objects)
    result = _write_bundle(bpy.context, objects, {obj: obj for obj in objects}, options)
    Path(payload['response']).write_text(json.dumps(sorted(result)), encoding='utf8')


if __name__ == '__main__':
    main()
