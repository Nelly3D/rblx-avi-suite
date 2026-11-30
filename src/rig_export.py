"""Private native-FBX call chain that emits animation only for bones."""
from types import FunctionType

ROOT_BONES = {'Root', 'HumanoidRootNode'}

def clone_function(function,**overrides):
 namespace=dict(function.__globals__);namespace.update(overrides)
 result=FunctionType(function.__code__,namespace,function.__name__,function.__defaults__,function.__closure__)
 result.__kwdefaults__=function.__kwdefaults__
 return result

def save_rig_animation_only(operator,context,**options):
 from io_scene_fbx import export_fbx_bin as native
 original=native.fbx_animations_do
 def bake(scene_data,ref_id,f_start,f_end,start_zero,objects=None,force_keep=False):
  selected={obj for obj in (scene_data.objects if objects is None else objects) if obj.is_bone or (obj.is_object and obj.type == 'ARMATURE')}
  if not selected:return None
  result=original(scene_data,ref_id,f_start,f_end,start_zero,objects=selected,force_keep=force_keep)
  if result is None:return None
  allowed={obj.key for obj in scene_data.objects if obj.is_bone}
  curves={key:value for key,value in result[1].items() if key in allowed}
  stack, _, layer, _, first_frame, last_frame = result
  # Axis conversion belongs to the model transform. Writing it again as an
  # armature-object track can rotate the whole model in Studio's clip preview.
  return (stack, curves, layer, b'Animation', first_frame, last_frame) if curves else None
 animations=clone_function(native.fbx_animations,fbx_animations_do=bake)
 data=clone_function(native.fbx_data_from_scene,fbx_animations=animations)
 single=clone_function(native.save_single,fbx_data_from_scene=data)
 save=clone_function(native.save,save_single=single)
 # Change the armature container's coordinate basis while keeping its
 # descendants in the same world space, including FBX skin bind matrices.
 from io_scene_fbx.fbx_utils import ObjectWrapper
 matrix_method = ObjectWrapper.fbx_object_matrix
 basis = options['global_matrix'].to_quaternion().to_matrix().to_4x4()
 inverse = basis.inverted()

 def export_matrix(obj, scene_data, rest=False, local_space=False, global_space=False):
  matrix = matrix_method(obj, scene_data, rest=rest, local_space=local_space, global_space=global_space)
  if obj.is_object and obj.type == 'ARMATURE':
   return matrix @ inverse
  parent = obj.parent
  if (parent and parent.is_object and parent.type == 'ARMATURE'
      and not obj.parented_to_armature
      and (local_space or not global_space)
      and (obj.is_bone or local_space or obj.has_valid_parent(scene_data.objects))):
   return basis @ matrix
  return matrix

 # Roblox reads Root and HumanoidRootNode as the HumanoidRootPart frame, so
 # their FBX world rotation must be identity (upright, facing forward). Rigs
 # whose root bones lie flat in Blender would otherwise make Studio's
 # animation preview show the character face-down. Rotate only these bones'
 # own axes; every child, skin bind matrix and mesh keeps its world transform.
 corrections = {}

 def correction(obj, scene_data):
  if not obj.is_bone or obj.bdata.name not in ROOT_BONES:
   return None
  key = obj.key
  if key not in corrections:
   corrections[key] = None
   world = export_matrix(obj, scene_data, rest=True, global_space=True)
   corrections[key] = world.to_quaternion().to_matrix().to_4x4().inverted()
  return corrections[key]

 def upright_matrix(obj, scene_data, rest=False, local_space=False, global_space=False):
  matrix = export_matrix(obj, scene_data, rest=rest, local_space=local_space, global_space=global_space)
  is_global = (not local_space and (global_space or not (obj._tag in {'DP', 'BO'} or obj.has_valid_parent(scene_data.objects))))
  is_global = is_global or obj.parented_to_armature
  parent = obj.parent
  if not is_global and parent is not None:
   parent_fix = correction(parent, scene_data)
   if parent_fix is not None:
    matrix = parent_fix.inverted() @ matrix
  own_fix = correction(obj, scene_data)
  if own_fix is not None:
   matrix = matrix @ own_fix
  return matrix

 ObjectWrapper.fbx_object_matrix = upright_matrix
 try:
  return save(operator,context,**options)
 finally:
  ObjectWrapper.fbx_object_matrix = matrix_method
