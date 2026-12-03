"""Custom-shape editing without changing bones, weights, or animation."""
import bpy,json,math
from mathutils import Vector
from bpy.props import EnumProperty,FloatProperty
_busy=False

def geometry(mesh):return {'vertices':[list(v.co) for v in mesh.vertices],'edges':[list(e.vertices) for e in mesh.edges],'faces':[list(p.vertices) for p in mesh.polygons]}
def capture_defaults(rig,force=False):
    for p in rig.pose.bones:
        if p.custom_shape and (force or 'rbc_shape_default' not in p):p['rbc_shape_default']=json.dumps(geometry(p.custom_shape.data))

def begin(rig,p,context):
    global _busy
    if 'rbc_shape_default' not in p:p['rbc_shape_default']=json.dumps(geometry(p.custom_shape.data))
    shape=p.custom_shape
    if shape.get('rbc_shape_owner')!=rig.name or shape.users>2:
        shape=shape.copy();shape.data=shape.data.copy();shape['rbc_shape_owner']=rig.name;shape.use_fake_user=True;p.custom_shape=shape
    shape['rbc_shape_slide']=0.
    _busy=True
    try:context.scene.rbx_custom_slide=0.;context.scene.rbx_custom_preset='CIRCLE'
    finally:_busy=False

def replace(shape,data,context):
    edit=shape.mode=='EDIT'
    if edit:bpy.ops.object.mode_set(mode='OBJECT')
    shape.data.clear_geometry();shape.data.from_pydata(data['vertices'],data.get('edges',[]),data.get('faces',[]));shape.data.update()
    if edit:bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
    shape['rbc_customized']=True

def slide(self,context):
    if _busy:return
    shape=self.rbc_edit_shape;rig=self.rbc_edit_rig
    if not shape or not rig or self.rbc_edit_bone not in rig.pose.bones:return
    p=rig.pose.bones[self.rbc_edit_bone];old=shape.get('rbc_shape_slide',0.)
    vector=shape.matrix_world.to_3x3().inverted_safe()@(rig.matrix_world.to_3x3()@p.matrix.to_3x3()@Vector((0,p.length*(self.rbx_custom_slide-old),0)))
    if shape.mode=='EDIT':
        import bmesh
        bm=bmesh.from_edit_mesh(shape.data)
        for v in bm.verts:v.co+=vector
        bmesh.update_edit_mesh(shape.data)
    else:
        for v in shape.data.vertices:v.co+=vector
        shape.data.update()
    shape['rbc_shape_slide']=self.rbx_custom_slide;shape['rbc_customized']=True

def preset(kind,r):
    if kind=='CIRCLE':verts=[(r*math.cos(i*math.tau/32),0,r*math.sin(i*math.tau/32)) for i in range(32)]
    elif kind=='SQUARE':verts=[(-r,0,-r),(r,0,-r),(r,0,r),(-r,0,r)]
    elif kind=='DIAMOND':verts=[(0,0,-r),(r,0,0),(0,0,r),(-r,0,0)]
    elif kind=='ARROW':verts=[(-r*.3,0,-r),(r*.3,0,-r),(r*.3,0,r*.2),(r,0,r*.2),(0,0,r*1.4),(-r,0,r*.2),(-r*.3,0,r*.2)]
    elif kind=='CUBE':
        verts=[(x*r,y*r,z*r) for x,y,z in [(-1,-1,-1),(-1,-1,1),(-1,1,-1),(-1,1,1),(1,-1,-1),(1,-1,1),(1,1,-1),(1,1,1)]]
        return {'vertices':verts,'edges':[(i,j) for i in range(8) for j in range(i+1,8) if sum(verts[i][k]!=verts[j][k] for k in range(3))==1]}
    else:
        verts=[];edges=[]
        for plane in range(3):
            start=len(verts)
            for i in range(24):
                a=r*math.cos(i*math.tau/24);b=r*math.sin(i*math.tau/24);v=[a,b,0];v=v[plane:]+v[:plane];verts.append(v)
            edges.extend((start+i,start+(i+1)%24) for i in range(24))
        return {'vertices':verts,'edges':edges}
    return {'vertices':verts,'edges':[(i,(i+1)%len(verts)) for i in range(len(verts))]}

class RBXSUITE_OT_shape_reset(bpy.types.Operator):
    bl_idname='rbx_suite.shape_reset';bl_label='Reset Custom Shape';bl_options={'REGISTER','UNDO'}
    bl_description='Restore the generated default, or the first-edit snapshot for an older rig'
    def execute(self,context):
        global _busy
        s=context.scene;p=s.rbc_edit_rig.pose.bones.get(s.rbc_edit_bone) if s.rbc_edit_rig else None
        if not p or not s.rbc_edit_shape:return {'CANCELLED'}
        replace(s.rbc_edit_shape,json.loads(p['rbc_shape_default']),context)
        _busy=True
        try:s.rbx_custom_slide=0.;s.rbc_edit_shape['rbc_shape_slide']=0.
        finally:_busy=False
        return {'FINISHED'}

class RBXSUITE_OT_shape_preset(bpy.types.Operator):
    bl_idname='rbx_suite.shape_preset';bl_label='Use Shape';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        global _busy
        s=context.scene;shape=s.rbc_edit_shape
        if not shape:return {'CANCELLED'}
        p=s.rbc_edit_rig.pose.bones[s.rbc_edit_bone];base=json.loads(p['rbc_shape_default'])
        r=max((Vector(v).length for v in base['vertices']),default=.1);r=max(r,.001)
        replace(shape,preset(s.rbx_custom_preset,r),context)
        shape['rbc_shape_slide']=0.;old=s.rbx_custom_slide
        _busy=True
        try:s.rbx_custom_slide=0.
        finally:_busy=False
        s.rbx_custom_slide=old
        return {'FINISHED'}

def draw(layout,context):
    box=layout.column();box.operator('rbc.finish_shape',icon='CHECKMARK')
    box.operator('rbx_suite.shape_reset',icon='LOOP_BACK')
    box.prop(context.scene,'rbx_custom_slide',text='Head ↔ Tail',slider=True)
    row=box.row(align=True);row.prop(context.scene,'rbx_custom_preset',text='');row.operator('rbx_suite.shape_preset')
    layout.label(text='Edit mesh vertices for further adjustments.')

CLASSES=(RBXSUITE_OT_shape_reset,RBXSUITE_OT_shape_preset)
def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Scene.rbx_custom_slide=FloatProperty(name='Head to Tail',description='Slide the custom-shape mesh along the bone; 1 moves one bone length toward its tail',default=0,min=-1,max=1,update=slide)
    bpy.types.Scene.rbx_custom_preset=EnumProperty(items=[(x,x.title(),'') for x in ('CIRCLE','SQUARE','DIAMOND','CUBE','SPHERE','ARROW')],default='CIRCLE')
def unregister():
    for name in ('rbx_custom_slide','rbx_custom_preset'):
        if hasattr(bpy.types.Scene,name):delattr(bpy.types.Scene,name)
    for cls in reversed(CLASSES):
        if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)
