"""Non-destructive cut-edge assignment and optional loose facial shell collection."""
import bpy,bmesh,re,json
from mathutils import Vector
CUT='rbx_split_edge'

def editable(context):
 from . import avatar_parts as a
 obj=a.source(context)
 if obj.mode!='EDIT' or context.edit_object!=obj:raise ValueError('Edit the body mesh first.')
 return obj,bmesh.from_edit_mesh(obj.data)

def component(seed,barrier=None):
 faces={seed};todo=[seed]
 while todo:
  face=todo.pop()
  for edge in face.edges:
   if barrier and edge[barrier]:continue
   for neighbour in edge.link_faces:
    if neighbour not in faces:faces.add(neighbour);todo.append(neighbour)
 return faces

class RBXSUITE_OT_cut_edges(bpy.types.Operator):
 bl_idname='rbx_suite.cut_edges';bl_label='Mark Split Edges';bl_options={'REGISTER','UNDO'}
 bl_description='Use selected edges as assignment boundaries without cutting geometry or changing UV seams'
 clear:bpy.props.BoolProperty(default=False)
 def execute(self,context):
  from . import avatar_parts as a
  try:
   obj,bm=editable(context);layer=bm.edges.layers.int.get(CUT) or bm.edges.layers.int.new(CUT)
   edges=[e for e in bm.edges if e.select]
   if not edges:raise ValueError('Select the edges that should divide the body parts.')
   for edge in edges:edge[layer]=0 if self.clear else 1
   bmesh.update_edit_mesh(obj.data,loop_triangles=False,destructive=False);a._redraw()
   self.report({'INFO'},str(len(edges))+' split edges '+('cleared' if self.clear else 'marked'))
   return {'FINISHED'}
  except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}

class RBXSUITE_OT_pick_section(bpy.types.Operator):
 bl_idname='rbx_suite.pick_section';bl_label='Pick a Section';bl_options={'REGISTER','UNDO'}
 bl_description='Switch to face selection; click one face, then Shift-click its body-part button'
 def execute(self,context):
  obj,bm=editable(context)
  for face in bm.faces:face.select_set(False)
  for edge in bm.edges:edge.select=False
  for vertex in bm.verts:vertex.select=False
  context.tool_settings.mesh_select_mode=(False,False,True)
  bmesh.update_edit_mesh(obj.data,loop_triangles=False,destructive=False)
  return {'FINISHED'}

class RBXSUITE_OT_assign_section(bpy.types.Operator):
 bl_idname='rbx_suite.assign_section';bl_label='Assign Body Part';bl_options={'REGISTER','UNDO'}
 clear:bpy.props.BoolProperty(default=False)
 def execute(self,context):
  try:
   obj,bm=editable(context)
   if context.scene.rbx_assignment_mode=='CUTS':
    barrier=bm.edges.layers.int.get(CUT)
    if not barrier or not any(e[barrier] for e in bm.edges):raise ValueError('Mark split edges first, then pick a face inside a section.')
    seeds=[f for f in bm.faces if f.select]
    if not seeds:raise ValueError('Pick one face inside the section to assign.')
    faces=component(seeds[0],barrier)
    if any(f not in faces for f in seeds):raise ValueError('Pick one section at a time.')
    for face in bm.faces:face.select_set(face in faces)
    bm.select_flush_mode();bmesh.update_edit_mesh(obj.data,destructive=False)
   return bpy.ops.rbx_avatar.assign(clear=self.clear)
  except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}

class RBXSUITE_OT_choose_part(bpy.types.Operator):
 bl_idname='rbx_suite.choose_part';bl_label='Choose Body Part';bl_options={'REGISTER','UNDO'}
 index:bpy.props.IntProperty(min=0,max=14)
 assign:bpy.props.BoolProperty(default=False,options={'HIDDEN'})
 @classmethod
 def description(cls,context,properties):
  from . import avatar_parts as a
  obj=getattr(context.scene,'rbx_avatar_source',None)
  n=a.counts(obj)[properties.index+1] if obj else 0
  return a.PARTS[properties.index]+f': {n} faces. Click to choose; Shift-click to assign the selected faces/section.'
 def invoke(self,context,event):self.assign=event.shift;return self.execute(context)
 def execute(self,context):
  context.scene.rbx_region_index=self.index
  return bpy.ops.rbx_suite.assign_section() if self.assign else {'FINISHED'}

class RBXSUITE_OT_head_shells(bpy.types.Operator):
 bl_idname='rbx_suite.head_shells';bl_label='Include Loose Face Meshes';bl_options={'REGISTER','UNDO'}
 bl_description='Within the Body mesh, assign unassigned loose shells inside the head or weighted to head bones; keep other assigned parts unchanged'
 def execute(self,context):
  from . import avatar_parts as a
  try:
   obj,bm=editable(context);layer=bm.faces.layers.int.get(a.REGION)
   head=[f for f in bm.faces if layer and f[layer]==1]
   if not head:raise ValueError('Assign the main head surface first.')
   points={v for f in head for v in f.verts};lo=Vector(tuple(min(v.co[i] for v in points) for i in range(3)));hi=Vector(tuple(max(v.co[i] for v in points) for i in range(3)));margin=(hi-lo)*.1
   rig=next((m.object for m in obj.modifiers if m.type=='ARMATURE' and m.object),None)
   names=set()
   if rig:
    for n in ('Head','HeadBase','DynamicHead'):
     bone=rig.data.bones.get(n)
     if bone:names.add(n);names.update(b.name for b in bone.children_recursive if not b.get('rbc_generated'))
   group_ids={g.index for g in obj.vertex_groups if g.name in names}
   deform=bm.verts.layers.deform.active
   seen=set();added=0;shells=0
   for face in bm.faces:
    if face in seen:continue
    shell=component(face);seen.update(shell)
    if any(f[layer] for f in shell):continue
    verts={v for f in shell for v in f.verts}
    inside=all(all(lo[i]-margin[i]<=v.co[i]<=hi[i]+margin[i] for i in range(3)) for v in verts)
    total=weight=0
    if deform and group_ids:
     for v in verts:
      for group,value in v[deform].items():
       name=obj.vertex_groups[group].name
       if name.startswith(a.PREFIX):continue
       total+=value
       if group in group_ids:weight+=value
    if inside or total and weight/total>=.65:
     for f in shell:f[layer]=1
     added+=len(shell);shells+=1
   a._sync_groups(obj,bm,layer);bmesh.update_edit_mesh(obj.data,destructive=False);a._redraw()
   from . import panel_preview
   panel_preview.invalidate()
   self.report({'INFO'},f'{shells} loose shells / {added} faces included in Head; Undo is available')
   return {'FINISHED'}
  except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}

def draw_parts(layout,context,counts):
 from .avatar_parts import PARTS
 rows=[(0,),(1,2),(3,6),(4,7),(5,8),(9,12),(10,13),(11,14)]
 for indices in rows:
  row=layout.row(align=True)
  for index in indices:
   name=PARTS[index].replace('Left','L ').replace('Right','R ')
   name=re.sub(r'(?<=[a-z])(?=[A-Z])',' ',name)
   cell=row.row(align=True)
   from .avatar_parts import colour
   cell.template_node_socket(color=colour(index+1))
   cell.operator('rbx_suite.choose_part',text=name,icon='CHECKMARK' if counts[index+1] else 'RADIOBUT_OFF',depress=context.scene.rbx_region_index==index).index=index

CLASSES=(RBXSUITE_OT_cut_edges,RBXSUITE_OT_pick_section,RBXSUITE_OT_assign_section,RBXSUITE_OT_choose_part,RBXSUITE_OT_head_shells)
def mode_changed(self,context):
 if context and context.edit_object==getattr(self,'rbx_avatar_source',None):context.tool_settings.mesh_select_mode=(False,True,False) if self.rbx_assignment_mode=='CUTS' else (False,False,True)

def register():
 bpy.types.Scene.rbx_assignment_mode=bpy.props.EnumProperty(name='Assign By',items=[('FACES','Faces','Assign selected faces'),('CUTS','Split Edges','Pick faces between marked edges; no destructive separation')],update=mode_changed)
 for cls in CLASSES:bpy.utils.register_class(cls)
def unregister():
 for cls in reversed(CLASSES):
  if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)
 if hasattr(bpy.types.Scene,'rbx_assignment_mode'):del bpy.types.Scene.rbx_assignment_mode
