"""Roblox-specific controls, shape editing, and selected-bone UI."""
import bpy
import json
import math
from mathutils import Matrix, Vector
from bpy.props import StringProperty, PointerProperty

def api():
    from . import ctl,mch,constraint,driver,prop,LIMBS
    return ctl,mch,constraint,driver,prop,LIMBS

def validate_body(obj):
    bones=obj.data.bones
    required={'Root':None,'HumanoidRootNode':'Root','LowerTorso':'HumanoidRootNode','UpperTorso':'LowerTorso'}
    torso=['UpperTorso']+[n for n in ('Spine','Chest') if n in bones]
    for i,n in enumerate(torso[1:],1):required[n]=torso[i-1]
    required['Head']=torso[-1]
    if 'HeadBase' in bones:required['HeadBase']='Head'
    for side in ('Left','Right'):
        clav=side+'Clavicle'
        if clav in bones:required[clav]=torso[-1]
        previous=clav if clav in bones else torso[-1]
        for part in ('UpperArm','LowerArm','Hand'):
            required[side+part]=previous;previous=side+part
        previous='LowerTorso'
        for part in ('UpperLeg','LowerLeg','Foot'):
            required[side+part]=previous;previous=side+part
        if side+'ToeBase' in bones:required[side+'ToeBase']=side+'Foot'
        for digit in ('Thumb','Index','Middle','Ring','Pinky'):
            previous=side+'Hand'
            for i in range(1,4):
                name=side+'Hand'+digit+str(i)
                if name in bones:required[name]=previous
                previous=name
    for name,parent in required.items():
        if name not in bones:raise ValueError('Missing required Roblox body bone: '+name+'. Check its spelling, or create the bone if it does not exist.')
        actual=bones[name].parent.name if bones[name].parent else None
        if actual!=parent:raise ValueError(f'{name} must be parented to {parent or "the armature root"}; found {actual}. Original bones were not changed.')
    for row in obj.rbc_settings.rows:
        if row.bone in required and row.role!='BODY':raise ValueError(row.bone+' is a Roblox body bone; clear its facial assignment.')

def finish_rig(obj,context,data,roles,scale):
    ctl,mch,constraint,driver,prop,LIMBS=api()
    data['collections']=[c.name for c in obj.data.collections_all if c.name not in data['visibility']]
    for c in obj.data.collections_all:c.is_solo=False
    mechanism=obj.data.collections_all['RBC Mechanism']
    extra=[]
    # Drivers are copied to property-only helpers, leaving visible pivot transforms free.
    for limb,info in data['limbs'].items():
        for name in info['pivots']:
            pb=obj.pose.bones[name]
            pb.driver_remove('rotation_euler',0)
    bpy.ops.object.mode_set(mode='EDIT')
    eb=obj.data.edit_bones
    def add(name,source,parent,collection='RBC Mechanism'):
        ref=eb[source]
        b=eb.new(name);b.head=ref.head.copy();b.tail=ref.tail.copy();b.roll=ref.roll
        b.use_deform=False;b.use_connect=False;b.parent=eb[parent] if parent else None
        obj.data.collections_all[collection].assign(b)
        extra.append(name)
        return b
    legroot=ctl('LegRoot')
    pelvis=add(legroot,'LowerTorso','HumanoidRootNode','RBC Body')
    # ARP's reverse pelvis control pivots at the upper end of LowerTorso.
    pelvis.head=eb['LowerTorso'].tail.copy()
    pelvis.tail=eb['LowerTorso'].head.copy()
    if pelvis.length<1e-6:pelvis.tail=pelvis.head+Vector((0,0,-scale*.025))
    eb[ctl('LowerTorso')].parent=eb[legroot]
    eb[ctl('UpperTorso')].parent=eb['HumanoidRootNode']
    for name in (ctl('Root'),ctl('LowerTorso')):
        for collection in list(eb[name].collections):collection.unassign(eb[name])
        mechanism.assign(eb[name])
    for limb,info in data['limbs'].items():
        if limb.startswith('leg'):
            eb[info['fk'][0]].parent=eb['LowerTorso']
            eb[info['ik'][0]].parent=eb['LowerTorso']
            eb[info['pole']].parent=eb[info['goal']]
        info['pivot_helpers']=[]
        for name in info['pivots']:
            helper=mch('Property.'+name)
            add(helper,name,eb[name].parent.name)
            eb[name].parent=eb[helper]
            info['pivot_helpers'].append(helper)
        if info['pivots']:
            roll=ctl('Roll.'+limb)
            add(roll,info['pivots'][0],info['goal'],'RBC '+limb+' IK')
            info['roll_control']=roll
    # Blend between head space and the corresponding eye's motion about its pivot.
    eye_roles={role:n for n,role in roles.items() if role in ('EYE_L','EYE_R')}
    data['eyelids']={}
    for n,role in roles.items():
        if role not in ('LID','LID_L','LID_R'):continue
        eye=eye_roles.get('EYE_L' if role=='LID_L' else 'EYE_R')
        if role=='LID':eye=min(eye_roles.values(),key=lambda x:(eb[x].head-eb[n].head).length)
        neutral=mch('EyeFollow.'+n);target=mch('EyeTarget.'+n)
        add(neutral,n,obj.rbc_settings.head)
        add(target,n,eye)
        eb[ctl(n)].parent=eb[neutral]
        data['eyelids'][n]={'eye':eye,'helper':neutral,'target':target}
    data['fingers']={}
    for side in ('Left','Right'):
        hand=side+'Hand'
        for digit in ('Thumb','Index','Middle','Ring','Pinky'):
            chain=[hand+digit+str(i) for i in range(1,4) if hand+digit+str(i) in data['original']]
            if not chain:continue
            curl=ctl('Curl.'+hand+digit)
            add(curl,chain[0],ctl(chain[0]),'RBC Body')
            eb[curl].inherit_scale='NONE'
            helpers=[]
            for n in chain:
                helper=mch('Curl.'+n)
                add(helper,n,eb[ctl(n)].parent.name)
                eb[ctl(n)].parent=eb[helper]
                helpers.append(helper)
            # Palm inward is inferred from the hand's spread and longitudinal directions.
            middle=hand+'Middle1';index=hand+'Index1';pinky=hand+'Pinky1'
            if all(x in eb for x in (middle,index,pinky)):
                palm=(eb[middle].head-eb[hand].head).cross(eb[index].head-eb[pinky].head)
                if side=='Right':palm=-palm
            else:palm=eb[hand].matrix.to_3x3().col[2].copy()
            if palm.length<1e-7:palm=Vector((0,0,1))
            palm.normalize()
            # One anatomical hinge axis per finger, transformed into each joint's
            # local rest frame. This avoids twisting as segment rolls/directions vary.
            base=eb[chain[0]]
            direction=(base.tail-base.head).normalized()
            inward=palm.copy()
            if digit=='Thumb' and all(x in eb for x in (middle,index,pinky)):
                center=(eb[middle].head+eb[index].head+eb[pinky].head)/3
                inward=center-base.head+palm*eb[hand].length*.4
            axis=direction.cross(inward)
            if axis.length<1e-6:axis=base.matrix.to_3x3().col[0].copy()
            axis.normalize()
            axes=[list(eb[n].matrix.to_3x3().inverted()@axis) for n in chain]
            data['fingers'][curl]={'chain':chain,'helpers':helpers,'axes':axes,'limb':'arm_'+side[0]}
    bpy.ops.object.mode_set(mode='POSE')
    data['generated'].extend(extra)
    for n in extra:
        p=obj.pose.bones[n];p.bone['rbc_generated']=True;p.rotation_mode='XYZ'
        p.bone.hide_select=n.startswith('RBC_M_')
        p.lock_scale=(True,True,True)
    for limb,info in data['limbs'].items():
        if not info['pivots']:continue
        roll=info['roll_control']
        obj.pose.bones[roll].lock_location=(True,True,True)
        obj.pose.bones[roll].lock_rotation=(False,True,True)
        for name,key,expr in zip(info['pivot_helpers'],('heel_lift','toe_lift','ball_lift'),
                                 ('min(total,0)','max(total-45,0)','min(max(total,0),45)')):
            expression=expr.replace('total','(v+r*180/pi)')
            fc=driver(obj.pose.bones[name],'rotation_euler',obj,info['goal'],'foot_roll',f'({expression}+extra)*pi/180',0)
            for variable,bone,path in (('extra',info['goal'],f'["{key}"]'),('r',roll,'.rotation_euler[0]')):
                v=fc.driver.variables.new();v.name=variable;v.type='SINGLE_PROP'
                v.targets[0].id=obj;v.targets[0].data_path=f'pose.bones[{json.dumps(bone)}]'+path
    for n,info in data['eyelids'].items():
        prop(obj.pose.bones[ctl(n)],'eye_follow',0.25,description='Head space at 0; full eyeball movement at 1; individual eyelid offsets remain available')
        c=constraint(obj,info['helper'],info['target'])
        driver(c,'influence',obj,ctl(n),'eye_follow')
    for curl,info in data['fingers'].items():
        p=obj.pose.bones[curl];p.lock_scale=(True,False,True)
        p.lock_location=(True,True,True);p.lock_rotation=(True,True,True)
        for helper,axis in zip(info['helpers'],info['axes']):
            hp=obj.pose.bones[helper];hp.rotation_mode='AXIS_ANGLE';hp.rotation_axis_angle=(0,*axis)
            fc=hp.driver_add('rotation_axis_angle',0);d=fc.driver;d.type='SCRIPTED'
            v=d.variables.new();v.name='s';v.type='SINGLE_PROP';v.targets[0].id=obj
            v.targets[0].data_path=f'pose.bones[{json.dumps(curl)}].scale[1]'
            d.expression='(1-s)*pi/2'
    # Resolve selection context once; facial bones never display limb switches.
    data['limb_bones']={}
    for limb,info in data['limbs'].items():
        names=info['chain']+info['fk']+info['ik']+[info['goal'],info['pole'],info['target']]+info['pivots']+info['pivot_helpers']
        if info.get('roll_control'):names.append(info['roll_control'])
        if len(info['chain'])>3:names.append(ctl('Toe.'+limb))
        for n in names:data['limb_bones'][n]=limb
    for curl,info in data['fingers'].items():
        for n in [curl]+info['chain']+[ctl(x) for x in info['chain']]+info['helpers']:data['limb_bones'][n]=info['limb']
    for side in ('Left','Right'):
        if side+'Clavicle' in obj.data.bones:
            for n in (side+'Clavicle',ctl(side+'Clavicle')):data['limb_bones'][n]='arm_'+side[0]
    data['facial_controls']=[p.name for p in obj.pose.bones if p.name.startswith('RBC_C_') and any(c.name in ('RBC Face','RBC Face Details') for c in p.bone.collections)]
    for name in (ctl('Root'),ctl('LowerTorso')):
        obj.pose.bones[name].bone.hide_select=True
        obj.pose.bones[name].custom_shape=None
    customize_shapes(obj,data,roles,scale)
    obj['rbc_controls_hidden']=False
    obj['rbc_controls_isolated']=False
    mechanism.is_visible=False
    for b in mechanism.bones:b.hide=True
    context.view_layer.update()

def mesh_shape(obj,p,vertices,edges):
    mesh=bpy.data.meshes.new('RBC Shape '+p.name)
    mesh.from_pydata(vertices,edges,[]);mesh.update()
    shape=bpy.data.objects.new('RBC Shape '+obj.name+' '+p.name,mesh)
    shape['rbc_shape_owner']=obj.name
    shape.use_fake_user=True;shape.hide_render=True;shape.display_type='WIRE'
    p.custom_shape=shape;p.use_custom_shape_bone_size=False
    p.custom_shape_scale_xyz=(1,1,1);p.custom_shape_translation=(0,0,0);p.custom_shape_rotation_euler=(0,0,0)
    return shape

def customize_shapes(obj,data,roles,scale):
    ctl,mch,constraint,driver,prop,LIMBS=api()
    from . import make_shapes
    templates=make_shapes()
    def outline(pb,coords,world=False):
        vertices=[pb.bone.matrix_local.inverted()@Vector(v) for v in coords] if world else coords
        return mesh_shape(obj,pb,vertices,[(i,(i+1)%len(vertices)) for i in range(len(vertices))])
    data['shape_objects']=[]
    for n in data['generated']:
        if not n.startswith('RBC_C_'):continue
        p=obj.pose.bones[n]
        source=next((src for src in data['original'] if ctl(src)==n),None)
        if not p.custom_shape:
            p.custom_shape=templates['ring'];p.custom_shape_scale_xyz=(scale*0.022,)*3
        if n in [inf['goal'] for key,inf in data['limbs'].items() if key.startswith('arm')]:
            p.custom_shape=templates['ring']
        if roles.get(source) in ('LID','LID_L','LID_R','TONGUE'):
            p.custom_shape_scale_xyz=(scale*.0028,)*3
            p.custom_shape_translation=(0,p.bone.length,0)
        transform=Matrix.Translation(p.custom_shape_translation)@p.custom_shape_rotation_euler.to_matrix().to_4x4()@Matrix.Diagonal((*p.custom_shape_scale_xyz,1))
        verts=[transform@v.co for v in p.custom_shape.data.vertices]
        edges=[list(e.vertices) for e in p.custom_shape.data.edges]
        shape=mesh_shape(obj,p,verts,edges)
        # Reference-like clavicle capsule, oriented along the shoulder bone.
        if source in ('LeftClavicle','RightClavicle'):
            b=obj.data.bones[source];a=b.head_local.copy();end=b.tail_local.copy()
            delta=end-a;a+=delta*.12;end-=delta*.12
            u=(end-a).normalized();v=Vector((0,-1,0)).cross(u).normalized();rad=scale*0.008
            coords=[]
            for center,start in ((end,-math.pi/2),(a,math.pi/2)):
                for i in range(17):
                    t=start+i*math.pi/16;coords.append(center+u*math.cos(t)*rad+v*math.sin(t)*rad)
            shape=replace_outline(obj,p,coords,True)
        elif n in (ctl('Brow.L'),ctl('Brow.R')):
            coords=[]
            for radius,angles in ((1,[math.pi*i/24 for i in range(25)]),(.78,[math.pi*i/24 for i in reversed(range(25))])):
                coords.extend([(math.cos(t)*scale*.019*radius,0,scale*.034+math.sin(t)*scale*.009*radius) for t in angles])
            shape=replace_outline(obj,p,coords)
        elif n==ctl('Eyes'):
            eyes=[obj.data.bones[k] for k,v in roles.items() if v in ('EYE_L','EYE_R')]
            width=(max(b.head_local.x for b in eyes)-min(b.head_local.x for b in eyes))/2+scale*.035
            coords=[(math.cos(t)*width,0,math.sin(t)*scale*.033*(1+1.2*math.cos(t)**2)) for t in [i*math.tau/64 for i in range(64)]]
            shape=replace_outline(obj,p,coords)
        elif n==ctl('LegRoot'):
            coords=[(math.cos(i*math.tau/48)*scale*.14,math.sin(i*math.tau/48)*scale*.07,-scale*.035) for i in range(48)]
            # Put a horizontal pelvis loop into the lower torso's bone-local coordinates.
            coords=[p.bone.head_local+Vector(v) for v in coords]
            shape=replace_outline(obj,p,coords,True)
        elif n in data['fingers']:
            length=sum(obj.data.bones[x].length for x in data['fingers'][n]['chain'])
            coords=[(math.cos(i*math.tau/24)*scale*.011,length,math.sin(i*math.tau/24)*scale*.011) for i in range(24)]
            shape=replace_outline(obj,p,coords)
        elif any(n==inf.get('roll_control') for inf in data['limbs'].values()):
            coords=[(-scale*.025,0,scale*.06),(0,0,scale*.085),(scale*.025,0,scale*.06),(0,0,scale*.035)]
            shape=replace_outline(obj,p,coords)
        p.bone.color.palette='THEME04' if ('Left' in n or n.endswith('.L') or n.endswith('_L') or n.endswith('- L')) else 'THEME03' if ('Right' in n or n.endswith('.R') or n.endswith('_R') or n.endswith('- R')) else 'THEME09'
        if n==ctl('Eyes'):p.bone.color.palette='THEME04'
        if n in (ctl('Brow.L'),ctl('Brow.R'),ctl('LegRoot')):p.bone.color.palette='THEME09'
        prop(p,'shape_size',1,0.05,5,'Display size only; does not scale the rig')
        mode=None;limb=None
        for key,info in data['limbs'].items():
            if any(c.name=='RBC '+key+' FK' for c in p.bone.collections):mode='FK';limb=key
            if any(c.name=='RBC '+key+' IK' for c in p.bone.collections):mode='IK';limb=key
        for i in range(3):
            fc=driver(p,'custom_shape_scale_xyz',obj,n,'shape_size','v',i)
            if mode:
                d=fc.driver;v=d.variables.new();v.name='blend';v.type='SINGLE_PROP'
                v.targets[0].id=obj;v.targets[0].data_path=f'pose.bones[{json.dumps(ctl("Master"))}]["{limb}"]'
                d.expression='v*'+('(1-blend)' if mode=='FK' else 'blend')
        data['shape_objects'].append(shape.name)

def replace_outline(obj,p,coords,world=False):
    old=p.custom_shape
    if world:coords=[p.bone.matrix_local.inverted()@Vector(v) for v in coords]
    result=mesh_shape(obj,p,coords,[(i,(i+1)%len(coords)) for i in range(len(coords))])
    if old and old.get('rbc_shape_owner')==obj.name:
        mesh=old.data;bpy.data.objects.remove(old,do_unlink=True)
        if mesh.users==0:bpy.data.meshes.remove(mesh)
    return result

def limb_for(obj,bone):
    if not obj or not obj.get('rbc_manifest') or not bone:return None
    return json.loads(obj['rbc_manifest']).get('limb_bones',{}).get(bone.name)

def key_limb(obj,limb,frame):
    from . import ctl
    data=json.loads(obj['rbc_manifest']);info=data['limbs'][limb]
    names=set(info['fk']+info['ik'][:2]+[info['goal'],info['pole']]+info['pivots'])
    if info.get('roll_control'):names.add(info['roll_control'])
    if len(info['chain'])>3:names.add(ctl('Toe.'+limb))
    for n in names:
        p=obj.pose.bones[n]
        for path in ('location','rotation_euler','scale'):p.keyframe_insert(path,frame=frame,group=n)
        for k in ('foot_roll','heel_lift','toe_lift','ball_lift','pole_angle'):
            if k in p:p.keyframe_insert('['+json.dumps(k)+']',frame=frame,group=n)
    obj.pose.bones[ctl('Master')].keyframe_insert('['+json.dumps(limb)+']',frame=frame,group='IK-FK')

class RBC_OT_toggle(bpy.types.Operator):
    bl_idname='rbc.toggle';bl_label='Snap IK-FK';bl_options={'REGISTER','UNDO'}
    limb:StringProperty()
    def execute(self,context):
        from . import selected_rig,ctl
        o=selected_rig(context)
        if not o or not o.get('rbc_manifest'):return {'CANCELLED'}
        limb=self.limb or limb_for(o,context.active_pose_bone)
        if not limb:return {'CANCELLED'}
        info=json.loads(o['rbc_manifest'])['limbs'][limb]
        mode='FK' if o.pose.bones[ctl('Master')][limb]>=.5 else 'IK'
        if mode=='IK' and info.get('roll_control'):o.pose.bones[info['roll_control']].rotation_euler=(0,0,0)
        result=bpy.ops.rbc.snap(limb=limb,mode=mode)
        if 'FINISHED' in result:
            target=info['goal'] if mode=='IK' else info['fk'][2]
            bpy.ops.pose.select_all(action='DESELECT')
            o.data.bones.active=o.data.bones[target]
            p=o.pose.bones[target]
            if hasattr(p,'select'):p.select=True
            else:p.bone.select=True
        return result

class RBC_OT_assign(bpy.types.Operator):
    bl_idname='rbc.assign';bl_label='Assign Selected Bones';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from .v4 import assign_selected
        return assign_selected(self,context)
class RBC_OT_visibility(bpy.types.Operator):
    bl_idname='rbc.visibility';bl_label='Toggle Control Visibility';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        from .maintenance import show_original,show_controls
        o=selected_rig(context)
        if not o or not o.get('rbc_manifest'):return {'CANCELLED'}
        if o.get('rbc_controls_hidden'):show_controls(o)
        else:show_original(o)
        return {'FINISHED'}

class RBC_OT_isolate(bpy.types.Operator):
    bl_idname='rbc.isolate';bl_label='Isolate Control Bones';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        o=selected_rig(context)
        if not o or not o.get('rbc_manifest'):return {'CANCELLED'}
        data=json.loads(o['rbc_manifest'])
        active=bool(o.get('rbc_controls_isolated',False))
        if not active:
            if o.get('rbc_controls_hidden'):
                bpy.ops.rbc.visibility()
            o['rbc_solo_restore']=json.dumps({c.name:c.is_solo for c in o.data.collections_all})
            from .v4 import isolate_controls
            isolate_controls(o)
        else:
            states=json.loads(o.get('rbc_solo_restore','{}'))
            for c in o.data.collections_all:c.is_solo=states.get(c.name,False)
        o['rbc_controls_isolated']=not active
        return {'FINISHED'}

def remove_rig(obj,context):
    data=json.loads(obj['rbc_manifest']);names=set(data['generated'])|{b.name for b in obj.data.bones if b.get('rbc_generated')}
    shape_names=set(data.get('shape_objects',[]))|{p.custom_shape.name for p in obj.pose.bones if p.name in names and p.custom_shape and p.custom_shape.get('rbc_shape_owner')}
    if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    context.view_layer.objects.active=obj;obj.select_set(True)
    for p in obj.pose.bones:
        if p.name in names:continue
        for c in list(p.constraints):
            if c.name.startswith('RBC_') and getattr(c,'target',None)==obj and getattr(c,'subtarget',None) in names:p.constraints.remove(c)
    for datablock in (obj,obj.data):
        if datablock.animation_data:
            for fc in list(datablock.animation_data.drivers):
                if any('bones['+json.dumps(n)+']' in fc.data_path for n in names) or any(json.dumps(n) in fc.data_path for n in data.get('collections',[])):
                    datablock.animation_data.drivers.remove(fc)
    bpy.ops.object.mode_set(mode='EDIT')
    for n in names:
        b=obj.data.edit_bones.get(n)
        if b:obj.data.edit_bones.remove(b)
    bpy.ops.object.mode_set(mode='OBJECT')
    collection_names=data.get('collections',[c.name for c in obj.data.collections_all if c.name.startswith('RBC ')])
    for n in reversed(collection_names):
        c=obj.data.collections_all.get(n)
        if c:obj.data.collections.remove(c)
    for n,visible in data.get('visibility',{}).items():
        c=obj.data.collections_all.get(n)
        if c:c.is_visible=visible;c.is_solo=data.get('solo',{}).get(n,False)
    for n,hidden in data.get('hidden',{}).items():
        if n in obj.data.bones:obj.data.bones[n].hide=hidden
    for n,hidden in data.get('pose_hidden',data.get('hidden',{})).items():
        if n in obj.pose.bones:obj.pose.bones[n].hide=hidden
    # Preserve generated animation as an action datablock; restore the original assigned action.
    if obj.animation_data and obj.animation_data.action:
        obj.animation_data.action.use_fake_user=True
        obj.animation_data.action=None
    old=bpy.data.actions.get(data.get('archived_action') or '')
    if old:
        obj.animation_data_create();obj.animation_data.action=old
        if len(old.slots):obj.animation_data.action_slot=old.slots[0]
    for n,mat in data.get('original_pose',{}).items():
        if n in obj.pose.bones:obj.pose.bones[n].matrix_basis=Matrix(mat)
    if data.get('source_state'):
        from .v3 import restore_source
        restore_source(obj,data['source_state'])
    referenced_shapes={p.custom_shape for o in bpy.data.objects if o.type=='ARMATURE' for p in o.pose.bones if p.custom_shape}
    for n in shape_names:
        shape=bpy.data.objects.get(n)
        if shape and shape.get('rbc_shape_owner'):
            shared=shape in referenced_shapes
            if not shared:
                mesh=shape.data;bpy.data.objects.remove(shape,do_unlink=True)
                if mesh.users==0:bpy.data.meshes.remove(mesh)
    obj.show_in_front=data.get('in_front',obj.show_in_front)
    obj.data.display_type=data.get('display_type',obj.data.display_type)
    for key in ('rbc_manifest','rbc_show_controllers','rbc_show_reference','rbc_controls_hidden','rbc_controls_isolated','rbc_solo_restore','rbc_hide_restore','rbc_editing_original','rbc_sync_error','rbc_failed_rest'):
        if key in obj:del obj[key]
    context.view_layer.update()

class RBC_OT_remove(bpy.types.Operator):
    bl_idname='rbc.remove';bl_label='Delete Controls';bl_options={'REGISTER','UNDO'}
    bl_description='Remove generated bones, constraints and shapes; restore original pose and collection visibility. Undo is available'
    def execute(self,context):
        from . import selected_rig
        obj=selected_rig(context)
        if not obj or not obj.get('rbc_manifest'):return {'CANCELLED'}
        remove_rig(obj,context)
        self.report({'INFO'},'Generated rig removed; original bones retained')
        return {'FINISHED'}

class RBC_OT_edit_shape(bpy.types.Operator):
    bl_idname='rbc.edit_shape';bl_label='Edit Custom Shapes';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        o=selected_rig(context);p=context.active_pose_bone
        if not o or context.object!=o or not p or not p.custom_shape:return {'CANCELLED'}
        from .. import custom_shapes
        custom_shapes.begin(o,p,context)
        shape=p.custom_shape
        context.scene.rbc_edit_rig=o;context.scene.rbc_edit_bone=p.name;context.scene.rbc_edit_shape=shape
        mat=o.matrix_world@p.matrix@Matrix.Translation(p.custom_shape_translation)@p.custom_shape_rotation_euler.to_matrix().to_4x4()@Matrix.Diagonal((*p.custom_shape_scale_xyz,1))
        bpy.ops.object.mode_set(mode='OBJECT');bpy.ops.object.select_all(action='DESELECT')
        if not shape.users_collection:context.scene.collection.objects.link(shape)
        shape.matrix_world=mat;shape.hide_set(False);shape.show_in_front=True;shape.select_set(True)
        context.view_layer.objects.active=shape
        bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
        return {'FINISHED'}

class RBC_OT_finish_shape(bpy.types.Operator):
    bl_idname='rbc.finish_shape';bl_label='Finish Shape Editing';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        scene=context.scene;o=scene.rbc_edit_rig;shape=scene.rbc_edit_shape;name=scene.rbc_edit_bone
        if not o or not shape:return {'CANCELLED'}
        shape['rbc_customized']=True
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        for col in list(shape.users_collection):col.objects.unlink(shape)
        bpy.ops.object.select_all(action='DESELECT');o.select_set(True);context.view_layer.objects.active=o
        bpy.ops.object.mode_set(mode='POSE')
        if name in o.data.bones:
            o.data.bones.active=o.data.bones[name]
            p=o.pose.bones[name]
            if hasattr(p,'select'):p.select=True
            else:p.bone.select=True
        scene.rbc_edit_rig=None;scene.rbc_edit_shape=None;scene.rbc_edit_bone=''
        return {'FINISHED'}

def draw_panel(layout,context):
    from .v3 import draw_panel_v3
    return draw_panel_v3(layout,context)

CLASSES=(RBC_OT_toggle,RBC_OT_assign,RBC_OT_visibility,RBC_OT_isolate,RBC_OT_remove,RBC_OT_edit_shape,RBC_OT_finish_shape)
def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Scene.rbc_edit_rig=PointerProperty(type=bpy.types.Object)
    bpy.types.Scene.rbc_edit_shape=PointerProperty(type=bpy.types.Object)
    bpy.types.Scene.rbc_edit_bone=StringProperty()

def unregister():
    del bpy.types.Scene.rbc_edit_bone
    del bpy.types.Scene.rbc_edit_shape
    del bpy.types.Scene.rbc_edit_rig
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)


