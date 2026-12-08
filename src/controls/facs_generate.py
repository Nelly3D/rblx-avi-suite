"""Geometry-scaled facial poses following the Roblox FACS reference.

Reference: https://create.roblox.com/docs/avatar/dynamic-heads/facs-poses-reference
Pose names describe the intended motion; skin weights still determine the surface.
"""
import bpy,bmesh,json,math
from mathutils import Matrix,Vector,Quaternion
from bpy.props import FloatProperty,PointerProperty


def selected_pair(context):
    from . import selected_rig
    rig=selected_rig(context)
    mesh=getattr(context.scene,'rbx_avatar_source',None) or (rig.rbc_facs_body if rig else None)
    if not rig or not rig.get('rbc_manifest'):raise ValueError('Choose a rig with generated controls.')
    if not mesh:raise ValueError('Choose the body mesh in the Body panel.')
    if not any(m.type=='ARMATURE' and m.object==rig for m in mesh.modifiers):raise ValueError('The body must use the chosen rig.')
    return rig,mesh


class FacePose:
    def __init__(self,obj,settings):
        from . import ctl
        self.obj=obj;self.settings=settings;self.ctl=ctl
        self.data=json.loads(obj['rbc_manifest'])
        self.roles=self.data.get('roles') or {r.bone:r.role for r in obj.rbc_settings.rows}
        self.names=[n for n in self.data['facial_controls'] if n in obj.pose.bones]
        self.jaw=obj.rbc_settings.jaw
        self.head=obj.rbc_settings.head
        self.props={n:{k:obj.pose.bones[n][k] for k in ('jaw_follow','eye_follow') if k in obj.pose.bones[n]} for n in self.names}
        self.reset()
        self.frame=obj.pose.bones[self.head].matrix@obj.data.bones[self.head].matrix_local.inverted()
        self.frame_inv=self.frame.inverted()
        self.rest={n:obj.pose.bones[n].matrix.copy() for n in self.names}
        lips=self.group('LOWER','UPPER','CORNER')
        eyes=self.group('EYE_L','EYE_R')
        points=[obj.data.bones[n].head_local for n in lips]
        self.center=sum(points,Vector())/len(points) if points else obj.data.bones[self.head].head_local.copy()
        self.width=max((max(p.x for p in points)-min(p.x for p in points)) if points else 0,.01)
        if not points and len(eyes)>1:self.width=(obj.data.bones[eyes[0]].head_local-obj.data.bones[eyes[1]].head_local).length*.85
        self.amount=settings.facs_strength

    def group(self,*roles):return [n for n,role in self.roles.items() if role in roles and self.ctl(n) in self.obj.pose.bones]
    def update(self):self.obj.update_tag();bpy.context.view_layer.update()
    def reset(self):
        for n in self.names:
            p=self.obj.pose.bones[n];p.matrix_basis=Matrix.Identity(4)
            for k,v in self.props.get(n,{}).items():p[k]=v
        self.update()
    def move(self,n,delta):
        p=self.obj.pose.bones[self.ctl(n)];mat=p.matrix.copy()
        mat.translation+=self.frame.to_3x3()@Vector(delta)*self.amount;p.matrix=mat;self.update()
    def rotate(self,n,axis,angle):
        p=self.obj.pose.bones[self.ctl(n)];mat=p.matrix.copy()
        rotation=Quaternion((self.frame.to_3x3()@Vector(axis)).normalized(),angle*self.amount).to_matrix().to_4x4()
        pos=mat.translation.copy();p.matrix=Matrix.Translation(pos)@rotation@Matrix.Translation(-pos)@mat;self.update()
    def side(self,n,side):
        from .v3 import side_of
        return side is None or side_of(n,self.obj.data.bones[n])==side
    def lip(self,roles,side,delta):
        for n in self.group(*roles):
            x=(self.obj.data.bones[n].head_local.x-self.center.x)/(self.width/2)
            weight=1 if side is None else max(0,min(1,.5+x*(1 if side=='L' else -1)))
            self.move(n,Vector(delta(n,x))*weight)
    def require(self,*roles):
        for role in roles:
            if role=='JAW':present=self.jaw and self.ctl(self.jaw) in self.obj.pose.bones
            else:present=bool(self.group(role))
            if not present:raise ValueError('Map '+role.replace('_',' ').lower()+' controls')

    def blink(self,side,upper=1.,lower=1.,raise_upper=False):
        self.require('LID_'+side)
        eye=self.group('EYE_'+side)
        if not eye:raise ValueError('Map the '+side+' eyeball')
        origin=self.obj.data.bones[eye[0]].head_local
        bones=[self.obj.data.bones[n] for n in self.group('LID_'+side)]
        endpoints={b.name:(b.tail_local.copy() if (b.head_local-origin).length<b.length*.3 else b.head_local.copy()) for b in bones}
        ordered=sorted(endpoints.values(),key=lambda p:p.x)
        count=max(1,len(ordered)//5)
        a=sum(ordered[:count],Vector())/count;b=sum(ordered[-count:],Vector())/count
        span=max(b.x-a.x,.001)
        for bone in bones:
            tip=endpoints[bone.name];u=max(0,min(1,(tip.x-a.x)/span))
            seam=a.z*(1-u)+b.z*u
            above=tip.z>seam
            influence=(upper if above else lower)*self.amount
            if raise_upper and not above:continue
            target=tip.copy()
            target.z=tip.z+(max(.015,self.width*.13)*math.sin(math.pi*u) if raise_upper else seam-tip.z)*influence
            if not raise_upper:target.z+=(-1 if above else 1)*self.width*.012*influence
            clearance=Vector((0,-self.width*.12*math.sin(math.pi*u)*influence,0)) if not raise_upper else Vector()
            p=self.obj.pose.bones[self.ctl(bone.name)]
            if (bone.head_local-origin).length<bone.length*.3:
                direction=target-bone.head_local;radius=bone.length
                direction.y=-math.sqrt(max(.000001,radius*radius-direction.x**2-direction.z**2))
                rotation=(bone.tail_local-bone.head_local).rotation_difference(direction.normalized()*radius)
                mat=rotation.to_matrix().to_4x4()@bone.matrix_local
                mat.translation=bone.head_local+clearance;p.matrix=self.frame@mat
            else:
                mat=self.rest[p.name].copy();mat.translation+=self.frame.to_3x3()@(target-tip+clearance);p.matrix=mat
        self.update()

    def apply(self,name):
        from .facs import ALL_FACS_POSES
        alias={'EyeLookLeft':'EyesLookLeft','EyeLookRight':'EyesLookRight','EyeLookUp':'EyesLookUp','EyeLookDown':'EyesLookDown'}
        name=alias.get(name,name)
        if name=='Neutral':return
        if '_' in name:
            for part in name.split('_'):self.apply(part)
            return
        if name not in ALL_FACS_POSES:raise ValueError('No pose rule for '+name)
        side='L' if name.startswith('Left') else 'R' if name.startswith('Right') else None
        core=name[4:] if side=='L' else name[5:] if side=='R' else name
        w=self.width;sgn=1 if side=='L' else -1
        if core=='EyeClosed':self.blink(side);return
        if core=='EyeUpperLidRaiser':self.blink(side,raise_upper=True);return
        if name.startswith('EyesLook'):
            self.require('EYE_L','EYE_R')
            angle=math.radians(self.settings.facs_eye_angle)
            direction=name.removeprefix('EyesLook')
            axis=(0,0,1) if direction in ('Left','Right') else (1,0,0)
            sign=1 if direction in ('Left','Down') else -1
            for n in self.group('EYE_L','EYE_R'):self.rotate(n,axis,sign*angle)
            return
        if name in ('JawDrop','JawLeft','JawRight'):
            self.require('JAW')
            if name=='JawDrop':self.rotate(self.jaw,(1,0,0),math.radians(self.settings.facs_jaw_angle))
            else:self.move(self.jaw,(w*.20*(1 if name=='JawLeft' else -1),0,0))
            return
        if name.startswith('Tongue'):
            self.require('TONGUE');chain=sorted(self.group('TONGUE'),key=lambda n:len(self.obj.data.bones[n].parent_recursive))
            if name=='TongueOut':self.move(chain[0],(0,-w*.48,0))
            else:
                for n in chain:self.rotate(n,(1,0,0),(.16 if name=='TongueDown' else -.16))
            return
        if 'Brow' in core or name=='Corrugator':
            targets=('BROW_'+side,) if side else ('BROW_L','BROW_R')
            self.require(*targets)
            for role in targets:
                names=self.group(role);xs=[abs(self.obj.data.bones[n].head_local.x) for n in names];lo=min(xs);span=max(max(xs)-lo,.001)
                for n in names:
                    t=(abs(self.obj.data.bones[n].head_local.x)-lo)/span
                    influence=1-t if core=='InnerBrowRaiser' else t if core=='OuterBrowRaiser' else 1
                    if name=='Corrugator':delta=(-math.copysign(w*.10,self.obj.data.bones[n].head_local.x)*(1-t),0,0)
                    else:delta=(0,0,w*.22*influence*(-.7 if core=='BrowLowerer' else 1))
                    self.move(n,delta)
            return
        if core in ('CheekRaiser','CheekPuff'):
            self.require('CHEEK')
            points=[n for n in self.group('CHEEK') if self.side(n,side)]
            if not points:raise ValueError('Map the '+side+' cheek')
            for n in points:self.move(n,(0,-w*(.10 if core=='CheekPuff' else .025),w*.13 if core=='CheekRaiser' else 0))
            if core=='CheekRaiser':self.blink(side,upper=.15,lower=.65)
            return
        if core=='NoseWrinkler':
            points=[n for n in self.group('POINT') if self.side(n,side) and any(k in n.lower() for k in ('nose','nostril'))]
            if not points:raise ValueError('Map a named nose/nostril bone as General Control for '+side)
            for n in points:self.move(n,(0,0,w*.09))
            return
        self.require('UPPER','LOWER','CORNER')
        all_lips=('UPPER','LOWER','CORNER')
        if name in ('MouthLeft','MouthRight'):
            self.lip(all_lips,None,lambda n,x:(w*.2*(1 if name=='MouthLeft' else -1),0,0))
        elif core in ('LipCornerPuller','LipCornerDown','LipStretcher','Dimpler'):
            self.lip(all_lips,side,lambda n,x:(sgn*w*(.14 if core=='LipStretcher' else .055 if core=='LipCornerPuller' else 0)*abs(x),w*.12*abs(x) if core=='Dimpler' else 0,w*(.18 if core=='LipCornerPuller' else -.17 if core=='LipCornerDown' else 0)*abs(x)))
        elif core in ('LowerLipDepressor','UpperLipRaiser'):
            self.lip(('LOWER',) if core=='LowerLipDepressor' else ('UPPER',),side,lambda n,x:(0,0,w*(-.18 if core=='LowerLipDepressor' else .18)*(1-.4*abs(x))))
        elif name in ('ChinRaiser','ChinRaiserUpperLip'):
            self.lip(('LOWER',) if name=='ChinRaiser' else ('UPPER',),None,lambda n,x:(0,0,w*.13))
        elif name in ('Pucker','FlatPucker','Funneler'):
            def delta(n,x):
                pos=self.obj.data.bones[n].head_local;role=self.roles[n]
                z=pos.z-self.center.z
                if name=='Funneler':dz=(1 if role=='UPPER' else -1 if role=='LOWER' else 0)*w*.14*(1-.5*abs(x))
                else:dz=-z*(.15 if name=='Pucker' else .2)
                return (-x*w*(.12 if name=='Pucker' else .10),w*(-.10 if name=='Pucker' else -.07 if name=='Funneler' else .06),dz)
            self.lip(all_lips,None,delta)
        elif name=='LipPresser':
            self.lip(('UPPER','LOWER'),None,lambda n,x:(0,0,w*.065*(1 if self.roles[n]=='LOWER' else -1)))
        elif name in ('LowerLipSuck','UpperLipSuck'):
            role='LOWER' if name.startswith('Lower') else 'UPPER'
            self.lip((role,),None,lambda n,x:(0,w*.13,w*.09*(1 if role=='LOWER' else -1)))
            for n in self.group(role):self.rotate(n,(1,0,0),.20 if role=='LOWER' else -.20)
        elif name=='LipsTogether':
            self.require('JAW')
            # Compute a lower-lip corrective at full jaw opening, in each control's
            # own parent space. This also respects its individual jaw-follow value.
            jaw=self.obj.pose.bones[self.ctl(self.jaw)];saved=jaw.matrix_basis.copy()
            self.rotate(self.jaw,(1,0,0),math.radians(self.settings.facs_jaw_angle))
            locations={}
            for n in self.group('LOWER'):
                p=self.obj.pose.bones[self.ctl(n)];p.matrix=self.rest[p.name];self.update();locations[p.name]=p.location.copy()
            jaw.matrix_basis=saved;self.update()
            for n,location in locations.items():self.obj.pose.bones[n].location=location
            self.update()

def face_controls(rig):
    """Facial control bones the generator keys, from the rig's Generate Controls manifest."""
    return [n for n in json.loads(rig.get('rbc_manifest','{}')).get('facial_controls',()) if n in rig.pose.bones]


def face_curves(rig):
    """The current action's curves (transforms and follow values) on the facial controls."""
    from ..facs_keys import _curves
    animation=rig.animation_data
    action=animation.action if animation else None
    if action is None:return []
    prefixes=tuple('pose.bones['+json.dumps(n)+']' for n in face_controls(rig))
    return [c for c in _curves(action,animation.action_slot) if c.data_path.startswith(prefixes)]


def keyed_frames(rig):
    """Whole frames that have a key on any facial control."""
    frames=set()
    for curve in face_curves(rig):
        frames.update(round(k.co.x) for k in curve.keyframe_points if abs(k.co.x-round(k.co.x))<1e-4)
    return frames


def generate_problem(context):
    """Why poses can't be generated for the avatar rig, or ''."""
    try:rig,_=selected_pair(context)
    except ValueError:return 'Needs a rig made with Generate Controls and the body that uses it'
    if json.loads(rig['rbc_manifest']).get('transfer_mode')=='BODY':return 'This rig kept its face animation on the original bones'
    if not face_controls(rig):return 'Map the face controls in Rigging first'
    action=rig.animation_data.action if rig.animation_data else None
    if action and not action.is_editable:return "The rig's Action is linked and can't be keyed"
    return ''


def selected_poses(context):
    """(frame, pose) for every enabled pose in the list."""
    from .facs.pose_data import enabled_entries
    from .facs.pose_list import active
    return [(frame,name) for frame,key,name in enabled_entries(active(context))]


def clear_frames(rig,frames):
    """Delete the facial-control keys on these frames; other bones keep theirs."""
    for curve in face_curves(rig):
        points=curve.keyframe_points
        for index in reversed(range(len(points))):
            x=points[index].co.x
            if abs(x-round(x))<1e-4 and round(x) in frames:points.remove(points[index],fast=True)
        curve.update()
    # Drop curves left with no keys.
    from bpy_extras import anim_utils
    bag=anim_utils.action_get_channelbag_for_slot(rig.animation_data.action,rig.animation_data.action_slot)
    for curve in face_curves(rig):
        if bag and not len(curve.keyframe_points):bag.fcurves.remove(curve)


def generate_poses(rig,mesh,context,poses,replace=()):
    """Key the given (frame, pose) pairs into the rig's current action.

    Only those frames get keys. Frames in ``replace`` first lose their facial
    keys, but only when their pose can be generated. Any facial control that has no key on Neutral
    (frame 0) gets one at rest, so a pose never spreads to the whole timeline.
    Returns (generated pose names, [(pose, reason)] skipped).
    """
    from .v3 import key_transform
    from .facs.pose_data import sync_markers
    from .facs.pose_list import active
    from .facs.pose_data import entries
    animation=rig.animation_data_create()
    action=animation.action;slot=animation.action_slot
    frame=context.scene.frame_current;subframe=context.scene.frame_subframe
    old_pose={p.name:p.matrix_basis.copy() for p in rig.pose.bones}
    old_props={p.name:{k:p[k] for k in ('jaw_follow','eye_follow') if k in p} for p in rig.pose.bones}
    auto=context.scene.tool_settings.use_keyframe_insert_auto;context.scene.tool_settings.use_keyframe_insert_auto=False
    rig['rbc_busy']=True
    try:
        # Without an action the poses can be built from rest without the
        # current keys pulling the bones back on every update.
        animation.action=None
        builder=FacePose(rig,rig.rbc_settings)
        cached=[];skipped=[]
        for number,name in poses:
            builder.reset()
            try:builder.apply(name)
            except ValueError as exc:skipped.append((name,str(exc)));continue
            cached.append((number,name,{n:(rig.pose.bones[n].matrix_basis.copy(),{k:rig.pose.bones[n][k] for k in ('jaw_follow','eye_follow') if k in rig.pose.bones[n]}) for n in builder.names}))
        builder.reset()
        if action is None:
            action=bpy.data.actions.new(rig.name+' FACS Poses')
        animation.action=action
        if slot is not None and animation.action_slot is None and hasattr(action,'slots'):
            match=next((s for s in action.slots if s.identifier==slot.identifier),None)
            if match:animation.action_slot=match
        cleared={number for number,_,_ in cached}&set(replace)
        if cleared:clear_frames(rig,cleared)
        if cached:
            # Give Neutral (frame 0) a rest key on every channel that has none,
            # so a new key never spreads one pose over the whole timeline.
            existing={(c.data_path,c.array_index) for c in face_curves(rig)}
            neutral={(c.data_path,c.array_index) for c in face_curves(rig) if any(abs(k.co.x)<1e-4 for k in c.keyframe_points)}
            for n in builder.names:
                p=rig.pose.bones[n];p.matrix_basis=Matrix.Identity(4)
                rotation='rotation_euler' if p.rotation_mode not in ('QUATERNION','AXIS_ANGLE') else p.rotation_mode.lower().replace('quaternion','rotation_quaternion').replace('axis_angle','rotation_axis_angle')
                for path in ('location',rotation,'scale'):
                    full='pose.bones['+json.dumps(n)+'].'+path
                    for index in range(len(getattr(p,path))):
                        if (full,index) not in neutral:p.keyframe_insert(path,index=index,frame=0,group=n)
                for k,value in builder.props.get(n,{}).items():
                    p[k]=value
                    if ('pose.bones['+json.dumps(n)+']['+json.dumps(k)+']',0) not in neutral:p.keyframe_insert('['+json.dumps(k)+']',frame=0,group=n)
            for number,name,values in cached:
                for n,(mat,props) in values.items():
                    p=rig.pose.bones[n];p.matrix_basis=mat;key_transform(p,number)
                    for k,value in props.items():p[k]=value;p.keyframe_insert('['+json.dumps(k)+']',frame=number,group=n)
            frames={number for number,_,_ in cached}|{0}
            # A channel keyed for the first time stays at rest on the other poses.
            others=sorted({number for number,_,_ in entries(active(context))}-frames)
            for curve in face_curves(rig):
                if (curve.data_path,curve.array_index) in existing:continue
                rest=curve.evaluate(0)
                for number in others:curve.keyframe_points.insert(number,rest,options={'FAST'})
            for curve in face_curves(rig):
                for key in curve.keyframe_points:
                    if round(key.co.x) in frames and abs(key.co.x-round(key.co.x))<1e-4:key.interpolation='LINEAR'
                curve.update()
            context.scene.frame_start=min(context.scene.frame_start,0)
            context.scene.frame_end=max(context.scene.frame_end,max(frames))
            rig.rbc_facs_body=mesh
            sync_markers(context.scene,active(context))
        return [name for _,name,_ in cached],skipped
    except Exception:
        animation.action=action
        raise
    finally:
        for n,mat in old_pose.items():rig.pose.bones[n].matrix_basis=mat
        for n,props in old_props.items():
            for key,value in props.items():rig.pose.bones[n][key]=value
        context.scene.frame_set(frame,subframe=subframe)
        rig['rbc_busy']=False;context.scene.tool_settings.use_keyframe_insert_auto=auto


def _counts(context):
    """(empty, keyed) pose lists among the enabled poses, plus Neutral when it is empty."""
    rig,_=selected_pair(context)
    keyed=keyed_frames(rig)
    poses=[(0,'Neutral')]+selected_poses(context)
    empty=[pose for pose in poses if pose[0] not in keyed]
    filled=[pose for pose in poses if pose[0] in keyed and pose[0]]
    return empty,filled


class RBC_OT_facs_generate(bpy.types.Operator):
    bl_idname='rbc.generate_facs';bl_label='Generate Poses'
    bl_description='Key the chosen FACS poses that have no keys yet, or replace the keyed ones'
    bl_options={'REGISTER','UNDO','INTERNAL'}

    generate:bpy.props.BoolProperty(name='Generate Empty Poses',description='Create keys on the chosen pose frames that have none',default=True,options={'SKIP_SAVE'})
    replace:bpy.props.BoolProperty(name='Clear Keyed Poses',description="Delete the face keys on the chosen poses that are already keyed and generate new ones. Neutral and body keys aren't touched",default=False,options={'SKIP_SAVE'})

    def invoke(self,context,event):
        self.problem=generate_problem(context)
        self.empty,self.filled=([],[]) if self.problem else _counts(context)
        self.generate=bool(self.empty)
        return context.window_manager.invoke_props_dialog(self,width=300,title='Generate Poses',confirm_text='OK')

    def draw(self,context):
        layout=self.layout
        problem=getattr(self,'problem',None)
        if problem is None:
            problem=generate_problem(context)
            self.empty,self.filled=([],[]) if problem else _counts(context)
        if problem:
            layout.label(text=problem,icon='INFO')
            return
        empty=len(self.empty);filled=len(self.filled)
        column=layout.column(align=True)
        row=column.row();row.enabled=bool(empty)
        row.prop(self,'generate',text=f'Generate {empty} Empty Pose'+('s' if empty!=1 else '') if empty else 'No Empty Poses to Generate')
        row=column.row();row.enabled=bool(filled)
        row.prop(self,'replace',text=f'Clear {filled} Keyed Pose'+('s' if filled!=1 else '')+' and Generate')
        rig,_=selected_pair(context)
        header,body=layout.panel('rbx_generate_settings',default_closed=True)
        header.label(text='Pose Settings')
        if body:
            body.use_property_split=True;body.use_property_decorate=False
            body.prop(rig.rbc_settings,'facs_strength',text='Strength')
            body.prop(rig.rbc_settings,'facs_jaw_angle',text='Jaw Angle')
            body.prop(rig.rbc_settings,'facs_eye_angle',text='Eye Angle')

    def execute(self,context):
        if generate_problem(context):return {'CANCELLED'}
        empty,filled=_counts(context)
        poses=(empty if self.generate else [])+(filled if self.replace else [])
        if not poses:return {'CANCELLED'}
        rig,mesh=selected_pair(context)
        if rig.mode=='EDIT':self.report({'ERROR'},'Leave Edit Mode to generate poses');return {'CANCELLED'}
        replace={frame for frame,_ in filled} if self.replace else set()
        try:done,skipped=generate_poses(rig,mesh,context,sorted(poses),replace)
        except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        count=len([name for name in done if name!='Neutral'])
        if skipped:
            self.report({'WARNING'},f'Generated {count} poses. Not generated: '+'; '.join(f'{name} ({reason})' for name,reason in skipped[:4])+(' ...' if len(skipped)>4 else ''))
        else:self.report({'INFO'},f'Generated {count} poses')
        return {'FINISHED'}


def weighted_vertices(mesh,rig):
    names={bone.name for bone in rig.data.bones if bone.use_deform}
    groups={group.index for group in mesh.vertex_groups if group.name in names}
    return {vertex.index for vertex in mesh.data.vertices
            if sum(weight.group in groups and weight.weight>1e-7 for weight in vertex.groups)>4}


class RBC_OT_select_excess_weights(bpy.types.Operator):
    bl_idname='rbc.select_excess_weights'
    bl_label='Select Vertices with More Than 4 Weights'
    bl_description='Select full-body vertices influenced by more than four deform bones'
    bl_options={'REGISTER','UNDO'}

    def execute(self,context):
        from . import selected_rig
        rig=selected_rig(context)
        mesh=context.scene.rbx_avatar_source
        if not mesh or mesh.type!='MESH' or not rig:
            self.report({'ERROR'},'Choose the Body in the Body panel and the Rig in Export Avatar')
            return {'CANCELLED'}
        if not any(mod.type=='ARMATURE' and mod.object==rig for mod in mesh.modifiers):
            self.report({'ERROR'},'The body must use the chosen rig')
            return {'CANCELLED'}
        if mesh.name not in context.view_layer.objects:
            self.report({'ERROR'},'The body is excluded from the current view layer')
            return {'CANCELLED'}
        if context.object and context.object.mode!='OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        from ..avatar_parts import members
        # Every piece of a body collection that uses this rig is checked.
        pieces=[piece for piece in members(mesh,context.scene) if piece==mesh or (
            piece.name in context.view_layer.objects and not piece.hide_viewport and
            any(mod.type=='ARMATURE' and mod.object==rig for mod in piece.modifiers))]
        found={piece:weighted_vertices(piece,rig) for piece in pieces}
        bpy.ops.object.select_all(action='DESELECT')
        for piece in pieces:
            piece.hide_set(False)
            piece.select_set(True)
        context.view_layer.objects.active=mesh
        context.scene.tool_settings.mesh_select_mode=(True,False,False)
        bpy.ops.object.mode_set(mode='EDIT')
        for piece,indices in found.items():
            edit=bmesh.from_edit_mesh(piece.data)
            for face in edit.faces:face.select_set(False)
            for edge in edit.edges:edge.select_set(False)
            edit.verts.ensure_lookup_table()
            for vertex in edit.verts:vertex.select_set(vertex.index in indices)
            edit.select_history.clear()
            edit.select_flush_mode()
            bmesh.update_edit_mesh(piece.data,loop_triangles=False,destructive=False)
        total=sum(len(indices) for indices in found.values())
        self.report({'INFO'},f'Selected {total} vertices on {mesh.name}' if len(pieces)==1 else f'Selected {total} vertices on {len(pieces)} body pieces')
        return {'FINISHED'}


CLASSES=(RBC_OT_facs_generate,RBC_OT_select_excess_weights)
def register():
    from . import RBC_Settings
    RBC_Settings.facs_strength=FloatProperty(name='Pose Strength',description='Scale all generated facial movements and rotations; affects newly generated pose keys',default=1,min=.1,max=2)
    RBC_Settings.facs_jaw_angle=FloatProperty(name='Jaw Angle',description='JawDrop rotation in degrees before Pose Strength is applied',default=25,min=0,max=60)
    RBC_Settings.facs_eye_angle=FloatProperty(name='Eye Angle',description='Eye look rotation in degrees before Pose Strength is applied',default=22,min=0,max=45)
    bpy.types.Object.rbc_facs_body=PointerProperty(type=bpy.types.Object,poll=lambda self,o:o.type=='MESH')
    for cls in CLASSES:bpy.utils.register_class(cls)
def unregister():
    from . import RBC_Settings
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
    del bpy.types.Object.rbc_facs_body
    for name in ('facs_strength','facs_jaw_angle','facs_eye_angle'):delattr(RBC_Settings,name)
