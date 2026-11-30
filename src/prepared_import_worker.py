"""Read the exported FBX in an isolated process; no UI-session Edit Mode."""
import bpy,sys
from pathlib import Path
args=sys.argv[sys.argv.index('--')+1:]
source,result=args
bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
status=bpy.ops.import_scene.fbx(filepath=source,use_anim=True,anim_offset=0.,
    use_custom_props=True,use_custom_normals=True)
if status!={'FINISHED'}:raise RuntimeError('FBX import did not finish')
collection=bpy.data.collections.new('Prepared Export Import')
for obj in list(bpy.context.scene.objects):
    obj['_rbx_prepared_name']=obj.name
    collection.objects.link(obj)
    for owner in list(obj.users_collection):
        if owner!=collection:owner.objects.unlink(obj)
for image in bpy.data.images:
    if image.source=='FILE' and Path(bpy.path.abspath(image.filepath)).is_file():image.pack()
bpy.data.libraries.write(result,{collection},path_remap='ABSOLUTE')
