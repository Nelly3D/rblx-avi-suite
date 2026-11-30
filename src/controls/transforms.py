"""Undoable, non-compounding adjustments of selected facial control transforms."""
import bpy,json,math
from mathutils import Quaternion,Vector
from bpy.props import FloatProperty,StringProperty

class RBC_OT_transform_base:
    baseline:StringProperty(options={'HIDDEN','SKIP_SAVE'})
    rig_name:StringProperty(options={'HIDDEN','SKIP_SAVE'})
    @classmethod
    def poll(cls,context):
        obj=context.object
        return bool(obj and obj.type=='ARMATURE' and obj.mode=='POSE' and obj.get('rbc_manifest'))
    def capture(self,context):
        from .v3 import selected_names
        obj=context.object;allowed=set(json.loads(obj['rbc_manifest'])['facial_controls'])
        names=allowed & set(selected_names(obj))
        if not names:raise ValueError('Select one or more facial control bones.')
        self.rig_name=obj.name
        self.baseline=json.dumps({n:{'location':list(obj.pose.bones[n].location),'scale':list(obj.pose.bones[n].scale),'mode':obj.pose.bones[n].rotation_mode,'rotation':list(obj.pose.bones[n].rotation_quaternion if obj.pose.bones[n].rotation_mode=='QUATERNION' else obj.pose.bones[n].rotation_axis_angle if obj.pose.bones[n].rotation_mode=='AXIS_ANGLE' else obj.pose.bones[n].rotation_euler)} for n in names})
    def apply(self,context,factor):
        obj=bpy.data.objects.get(self.rig_name)
        if not obj:return
        for n,data in json.loads(self.baseline).items():
            p=obj.pose.bones.get(n)
            if not p:continue
            p.location=Vector(data['location'])*factor
            p.scale=Vector((1,1,1))+(Vector(data['scale'])-Vector((1,1,1)))*factor
            mode=data['mode'];rot=data['rotation']
            if mode=='QUATERNION':
                q=Quaternion(rot).normalized()
                if q.w<0:q.negate()
                axis,angle=q.to_axis_angle();p.rotation_quaternion=Quaternion(axis,angle*factor)
            elif mode=='AXIS_ANGLE':p.rotation_axis_angle=(rot[0]*factor,*rot[1:])
            else:p.rotation_euler=tuple(v*factor for v in rot)
        obj.update_tag();context.view_layer.update()
    def invoke(self,context,event):
        try:self.capture(context)
        except ValueError as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self,width=300)
    def check(self,context):
        if self.baseline:self.apply(context,self.factor())
        return True
    def execute(self,context):
        if not self.baseline:
            try:self.capture(context)
            except ValueError as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.apply(context,self.factor());return {'FINISHED'}
    def cancel(self,context):
        if self.baseline:self.apply(context,1)
    def draw(self,context):
        self.layout.prop(self,'amount',slider=True)
        self.layout.label(text='Live preview on selected facial controls.')
        self.layout.label(text='Apply, then key the pose when ready.')

class RBC_OT_blend_default(RBC_OT_transform_base,bpy.types.Operator):
    bl_idname='rbc.blend_default';bl_label='Blend to Default';bl_options={'REGISTER','UNDO'}
    bl_description='Blend selected facial control transforms toward zero location/rotation and unit scale'
    amount:FloatProperty(name='Reset Amount',default=0,min=0,max=100,subtype='PERCENTAGE')
    def factor(self):return 1-self.amount/100

class RBC_OT_amplify_transforms(RBC_OT_transform_base,bpy.types.Operator):
    bl_idname='rbc.amplify_transforms';bl_label='Amplify Transforms';bl_options={'REGISTER','UNDO'}
    bl_description='Amplify selected facial control offsets from neutral without compounding while dragging'
    amount:FloatProperty(name='Strength',default=100,min=0,max=300,subtype='PERCENTAGE')
    def factor(self):return self.amount/100

CLASSES=(RBC_OT_blend_default,RBC_OT_amplify_transforms)
def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
def unregister():
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
