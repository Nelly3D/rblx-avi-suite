import bpy,os
os.chdir(os.path.dirname(bpy.data.filepath))
bpy.context.scene.render.filepath='//'+os.path.basename(bpy.context.scene.render.filepath)
bpy.ops.render.render(write_still=True)
