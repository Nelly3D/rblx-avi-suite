bl_info = {
    'name': 'Roblox Avatar Bundle Tool', 'author': 'OpenAI; FACS tools by M3D', 'version': (4, 3, 0),
    'blender': (5, 2, 1), 'location': 'View3D > Sidebar > Roblox Avatar Bundle Tool',
    'description': 'Mapped IK/FK and facial controls inside an existing deformation armature',
    'category': 'Rigging',
}

import bpy
import json
import math
from mathutils import Vector, Matrix
from bpy.props import StringProperty, PointerProperty, CollectionProperty, EnumProperty, FloatProperty, BoolProperty, IntProperty

PREFIX = 'RBC_'
LIMBS = {'arm_L': ('LeftUpperArm', 'LeftLowerArm', 'LeftHand'),
         'arm_R': ('RightUpperArm', 'RightLowerArm', 'RightHand'),
         'leg_L': ('LeftUpperLeg', 'LeftLowerLeg', 'LeftFoot', 'LeftToeBase'),
         'leg_R': ('RightUpperLeg', 'RightLowerLeg', 'RightFoot', 'RightToeBase')}
ROLES = [('BODY', 'Body / finger', ''), ('BROW_L', 'Left eyebrow point', ''),
         ('BROW_R', 'Right eyebrow point', ''), ('EYE_L', 'Left eyeball', ''),
         ('EYE_R', 'Right eyeball', ''), ('LID', 'Eyelid point', ''),
         ('LOWER', 'Lower lip', ''), ('UPPER', 'Upper lip', ''),
         ('CORNER', 'Lip corner', ''), ('CHEEK', 'Cheek', ''),
         ('LID_L', 'Left eyelid point', ''), ('LID_R', 'Right eyelid point', ''),
         ('POINT', 'General control bone', ''), ('TONGUE', 'Tongue', ''), ('UNASSIGNED','Unassigned','No generated control')]

def ctl(name):
    if name in ('LowerTorso','UpperTorso','Spine','Chest'):
        name='spine.%03d' % (('LowerTorso','UpperTorso','Spine','Chest').index(name)+1)
    from .v4 import mirror_name
    return PREFIX + 'C_' + mirror_name(name)

def mch(name):
    return PREFIX + 'M_' + name

def selected_rig(context):
    o = context.view_layer.objects.active
    chosen=getattr(context.scene,'rbc_armature',None)
    return chosen or (o if o and o.type=='ARMATURE' and o.select_get() else None)

def snapshot(obj):
    return {b.name: {'parent': b.parent.name if b.parent else None,
                     'matrix': [list(r) for r in b.matrix_local],
                     'head': list(b.head_local), 'tail': list(b.tail_local),
                     'connect': b.use_connect, 'deform': b.use_deform}
            for b in obj.data.bones if not __import__(__package__+'.maintenance',fromlist=['is_generated']).is_generated(obj,b)}

def prop(pb, key, value, lo=0.0, hi=1.0, description=''):
    pb[key] = float(value)
    pb.id_properties_ui(key).update(min=lo, max=hi, soft_min=lo, soft_max=hi, description=description)

def driver(owner, path, obj, bone, key, expression='v', index=None):
    fc = owner.driver_add(path) if index is None else owner.driver_add(path, index)
    d = fc.driver
    d.type = 'SCRIPTED'
    v = d.variables.new()
    v.name = 'v'
    v.type = 'SINGLE_PROP'
    v.targets[0].id = obj
    v.targets[0].data_path = f'pose.bones[{json.dumps(bone)}][{json.dumps(key)}]'
    d.expression = expression
    return fc

def constraint(obj, bone, target, kind='COPY_TRANSFORMS'):
    c = obj.pose.bones[bone].constraints.new(kind)
    c.name = PREFIX + kind
    c.target = obj
    c.subtarget = target
    if hasattr(c, 'owner_space'):
        c.owner_space = 'POSE'
        c.target_space = 'POSE'
    return c

def auto_map(obj):
    from .v4 import ensure_mapping
    return ensure_mapping(obj)

def validate(obj, allow_generated=False):
    if obj.get('rbc_manifest') and not allow_generated:
        raise ValueError('Controls already exist. Use the existing controls or Undo generation before remapping.')
    if obj.library or obj.data.library or obj.data.users > 1:
        raise ValueError('Use a local, single-user armature before generating controls.')
    if not allow_generated and any(b.name.startswith(PREFIX) for b in obj.data.bones):
        raise ValueError('The RBC_ bone prefix is reserved; rename existing RBC_ bones before generation.')
    s = obj.rbc_settings
    names = set(obj.data.bones.keys())
    from .v2 import validate_body
    validate_body(obj)
    used = set()
    for limb, defaults in LIMBS.items():
        chain = [getattr(s, limb+'_'+str(i)) for i in range(len(defaults))]
        for i, n in enumerate(chain):
            if not n and i == 3:
                continue
            if n not in names:
                raise ValueError(f'Missing required Roblox bone: {defaults[i]}')
            if n in used:
                raise ValueError(f'{n} is mapped more than once.')
            used.add(n)
            if i and obj.data.bones[n].parent != obj.data.bones[chain[i-1]]:
                raise ValueError(f'{n} must be a direct child of {chain[i-1]}.')
            if i in (1, 2) and (obj.data.bones[n].head_local-obj.data.bones[chain[i-1]].tail_local).length > 0.002:
                raise ValueError(f'{chain[i-1]} tail must meet {n} head for two-bone IK (rest bones will not be edited).')
    face = [r for r in s.rows if r.role not in ('BODY','UNASSIGNED')]
    if len({r.bone for r in s.rows}) != len(s.rows):
        raise ValueError('Each bone must appear once in the mapping list.')
    for r in s.rows:
        if r.bone not in names:
            raise ValueError(f'Mapping references missing bone: {r.bone}')
        if r.role not in ('BODY','UNASSIGNED') and (r.bone in used or r.bone in (s.head, s.jaw)):
            raise ValueError(f'{r.bone} has conflicting body/facial roles.')
    if face and s.head not in names:
        raise ValueError('Map the facial parent / head bone.')
    if any(r.role in ('LOWER', 'UPPER', 'CORNER', 'CHEEK') for r in face) and s.jaw not in names:
        raise ValueError('Map the jaw bone to enable lip and cheek follow.')
    for role in ('EYE_L', 'EYE_R'):
        if sum(r.role == role for r in face) > 1:
            raise ValueError('Map one eyeball per side; classify the other eye bones as eyelid points.')
    if s.head and s.jaw and s.head == s.jaw:
        raise ValueError('Head and jaw must be different bones.')
    # Face groups are intentionally driven from a common parent, never from their own descendants.
    for r in face:
        if obj.data.bones[s.head] in obj.data.bones[r.bone].children_recursive or r.bone == s.head:
            raise ValueError('The facial parent cannot be a mapped facial point or its descendant.')
        if r.role in ('LOWER', 'UPPER', 'CORNER', 'CHEEK') and obj.data.bones[s.jaw] in obj.data.bones[r.bone].children_recursive:
            raise ValueError('The jaw cannot be a descendant of a jaw-follow point.')
        if r.role in ('LID','LID_L','LID_R'):
            side='EYE_L' if r.role=='LID_L' else 'EYE_R' if r.role=='LID_R' else None
            candidates=[x.bone for x in face if x.role==side or side is None and x.role in ('EYE_L','EYE_R')]
            if not candidates:raise ValueError('Define the corresponding eyeball before assigning eyelid follow: '+r.bone)
            if any(obj.data.bones[x] in obj.data.bones[r.bone].children_recursive for x in candidates):
                raise ValueError('An eyeball cannot be a descendant of its eyelid point.')

def make_shapes():
    shapes = {}
    for kind in ('ring', 'box', 'diamond'):
        name = PREFIX+'Shape_'+kind
        o = bpy.data.objects.get(name)
        if not o:
            if kind == 'ring':
                verts = [(math.cos(i*math.tau/32), 0, math.sin(i*math.tau/32)) for i in range(32)]
                edges = [(i, (i+1)%32) for i in range(32)]
            elif kind == 'box':
                verts = [(x,y,z) for x in (-1,1) for y in (-1,1) for z in (-1,1)]
                edges = [(i,j) for i in range(8) for j in range(i+1,8) if sum(verts[i][k]!=verts[j][k] for k in range(3))==1]
            else:
                verts = [(1,0,0), (0,0,1), (-1,0,0), (0,0,-1)]
                edges = [(i,(i+1)%4) for i in range(4)]
            mesh = bpy.data.meshes.new(name)
            mesh.from_pydata(verts,edges,[])
            o = bpy.data.objects.new(name,mesh)
            o.use_fake_user = True
            o.hide_render = True
            # Unlinked shape objects remain available to pose bones, never exported as scene meshes.
        shapes[kind] = o
    return shapes

def generate(obj, context):
    from .v3 import generate_with_animation
    return generate_with_animation(obj,context)

def _generate_core(obj, context):
    if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    auto_map(obj)
    validate(obj)
    archived_action = None
    original_pose = {p.name:[list(row) for row in p.matrix_basis] for p in obj.pose.bones}
    if obj.animation_data and obj.animation_data.action:
        action=obj.animation_data.action
        archived_action=action.name
        action.use_fake_user=True
        obj.animation_data.action=None
    for p in obj.pose.bones:p.matrix_basis=Matrix.Identity(4)
    context.view_layer.update()
    original = snapshot(obj)
    s = obj.rbc_settings
    from .v4 import body_names
    roles = {n:('BODY' if n in body_names(obj) else 'UNASSIGNED') for n in original}
    roles.update({r.bone:r.role for r in s.rows})
    follow = {r.bone:r.follow for r in s.rows}
    old_visibility = {c.name:c.is_visible for c in obj.data.collections_all}
    old_hidden = {b.name:b.hide for b in obj.data.bones}
    manifest = {'original':original, 'limbs':{}, 'visibility':old_visibility, 'hidden':old_hidden, 'pose_hidden':{p.name:p.hide for p in obj.pose.bones}, 'version':4, 'archived_action':archived_action,'original_pose':original_pose,
                'display_type':obj.data.display_type,'in_front':obj.show_in_front,'solo':{c.name:c.is_solo for c in obj.data.collections_all}}
    if context.object and context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    obj.hide_set(False)
    context.view_layer.objects.active = obj
    obj.select_set(True)
    groups = {}
    root = obj.data.collections.new('RBC Controls')
    for name in ('Body', 'Face', 'Face Details', 'Mechanism'):
        groups[name] = obj.data.collections.new('RBC '+name, parent=root) if name!='Mechanism' else obj.data.collections.new('RBC '+name)
    for limb in LIMBS:
        for mode in ('FK', 'IK'):
            groups[limb+' '+mode] = obj.data.collections.new('RBC '+limb+' '+mode, parent=root)
    generated = []
    styles = {}
    bpy.ops.object.mode_set(mode='EDIT')
    eb = obj.data.edit_bones
    scale = max((Vector(d['head']).z for d in original.values())) - min(Vector(d['tail']).z for d in original.values())
    scale = max(scale, 0.1)
    def add(name, source=None, parent=None, position=None, group='Body', style='ring', size=None):
        b = eb.new(name)
        if source:
            b.head = original[source]['head']
            b.tail = original[source]['tail']
            b.matrix = Matrix(original[source]['matrix'])
            b.length = (Vector(original[source]['tail'])-Vector(original[source]['head'])).length
        else:
            b.head = position if position is not None else (0,0,0)
            b.tail = b.head + Vector((0,scale*0.025,0))
        b.use_deform = False
        b.use_connect = False
        if parent:
            b.parent = eb[parent]
        groups[group].assign(b)
        generated.append(name)
        styles[name] = (style, size or (scale*0.016 if group.startswith('Face') else scale*0.045))
        return b
    master = ctl('Master')
    add(master, position=(0,0,0), size=scale*0.3)
    # Every original gets a pose-space control; original parenting stays untouched.
    for n,d in original.items():
        role = roles.get(n,'BODY')
        if role=='UNASSIGNED':continue
        group = 'Face Details' if role in ('LID','LID_L','LID_R','TONGUE') else ('Face' if role != 'BODY' or n == s.jaw else 'Body')
        add(ctl(n), source=n, parent=d['parent'] or master, group=group,
            size=scale*(0.011 if role=='LID' else 0.016) if group.startswith('Face') else min(scale*0.08,max(scale*0.018,(Vector(d['tail'])-Vector(d['head'])).length*0.4)))
    # Whole eyebrows plus independently movable points.
    for side in ('L','R'):
        points = [n for n in original if roles.get(n) == 'BROW_'+side]
        if points:
            pos = sum((Vector(original[n]['head']) for n in points),Vector())/len(points)
            b = add(ctl('Brow.'+side), parent=s.head, position=pos, group='Face', style='box', size=scale*0.025)
            for n in points:
                eb[ctl(n)].parent = b
    eyes = [n for n in original if roles.get(n) in ('EYE_L','EYE_R')]
    if eyes:
        positions = {n:Vector(original[n]['head']) + Matrix(original[n]['matrix']).to_3x3().col[1].normalized()*scale*0.22 for n in eyes}
        pos = sum(positions.values(),Vector())/len(eyes)
        add(ctl('Eyes'),parent=s.head,position=pos,group='Face',style='box',size=scale*0.08)
        for n in eyes:
            add(ctl('Aim.'+n),parent=ctl('Eyes'),position=positions[n],group='Face',style='ring',size=scale*0.025)
            # A tracked helper allows direct eyeball control to remain an additive local offset.
            add(mch('Aim.'+n),source=n,parent=s.head,group='Mechanism')
            eb[ctl(n)].parent = eb[mch('Aim.'+n)]
    face_follow = [n for n in original if roles.get(n) in ('LOWER','UPPER','CORNER','CHEEK')]
    for n in face_follow:
        add(mch('JawTarget.'+n),source=n,parent=s.jaw,group='Mechanism')
        add(mch('Follow.'+n),source=n,parent=s.head,group='Mechanism')
        eb[ctl(n)].parent = eb[mch('Follow.'+n)]
    lowers = [n for n in face_follow if roles.get(n)=='LOWER']
    for limb,defaults in LIMBS.items():
        chain = [getattr(s,limb+'_'+str(i)) for i in range(len(defaults))]
        chain = [n for n in chain if n]
        fk = [ctl(n) for n in chain]
        for i,n in enumerate(chain):
            b = eb[fk[i]]
            for c in list(b.collections): c.unassign(b)
            groups[limb+' FK'].assign(b)
            if i: b.parent=eb[fk[i-1]]
        ik=[]
        for i,n in enumerate(chain):
            name=mch('IK.'+n)
            add(name,source=n,parent=ik[-1] if i else original[n]['parent'] or master,group='Mechanism')
            if i in (1,2): eb[name].use_connect = True
            ik.append(name)
        a,b,c = [Vector(original[n]['head']) for n in chain[:3]]
        axis=(c-a).normalized()
        bend=b-(a+axis*(b-a).dot(axis))
        if bend.length < scale*0.0001:
            bend=Matrix(original[chain[0]]['matrix']).to_3x3().col[2]
            bend=bend-axis*bend.dot(axis)
        pole_pos=b+(Vector((0,1,0)) if limb.startswith('arm') else bend.normalized())*((b-a).length+(c-b).length)*0.75
        pole=ctl('Pole.'+limb)
        add(pole,parent=master,position=pole_pos,group=limb+' IK',style='diamond',size=scale*0.035)
        pole_target=mch('PoleTarget.'+limb)
        add(pole_target,parent=pole,position=b+bend.normalized()*((b-a).length+(c-b).length)*0.75,group='Mechanism')
        goal=ctl('IK.'+limb)
        add(goal,source=chain[2],parent=master,group=limb+' IK',style='box',size=scale*0.055)
        target=goal
        pivots=[]
        if limb.startswith('leg'):
            ankle=Vector(original[chain[2]]['head'])
            ball=Vector(original[chain[3]]['head']) if len(chain)>3 else Vector(original[chain[2]]['tail'])
            tip=Vector(original[chain[3]]['tail']) if len(chain)>3 else ball+(ball-ankle)*0.5
            forward=ball-ankle
            forward.z=0
            forward.normalize()
            heel=ankle-forward*(ball-ankle).length*0.4
            heel.z=tip.z
            # Local +X is the horizontal foot roll axis; supports rotated feet.
            rot=Matrix((Vector((0,0,1)).cross(forward), -forward, Vector((0,0,1)))).transposed().to_4x4()
            previous=goal
            for label,pos in (('Heel',heel),('Tip',tip),('Ball',ball)):
                name=ctl(label+'.'+limb)
                pb=add(name,parent=previous,position=pos,group=limb+' IK',style='ring',size=scale*0.032)
                mat=rot.copy(); mat.translation=pos; pb.matrix=mat
                previous=name; pivots.append(name)
            target=mch('AnkleTarget.'+limb)
            add(target,source=chain[2],parent=previous,group='Mechanism')
            if len(chain)>3:
                toe=ctl('Toe.'+limb)
                add(toe,source=chain[3],parent=pivots[1],group=limb+' IK',size=scale*0.032)
        manifest['limbs'][limb]={'chain':chain,'fk':fk,'ik':ik,'goal':goal,'target':target,'pole':pole,'pivots':pivots}
    bpy.ops.object.mode_set(mode='POSE')
    shapes=make_shapes()
    for n in generated:
        p=obj.pose.bones[n]
        p.bone['rbc_generated']=True
        p.rotation_mode='XYZ'
        p.lock_scale=(True,True,True)
        if n.startswith(PREFIX+'C_'):
            kind,size=styles[n]
            p.custom_shape=shapes[kind]
            p.use_custom_shape_bone_size=False
            p.custom_shape_scale_xyz=(size,size,size)
            p.bone.color.palette='THEME04' if (n.endswith('.L') or 'Left' in n or n.endswith('_L') or n.endswith('- L')) else ('THEME03' if (n.endswith('.R') or 'Right' in n or n.endswith('_R') or n.endswith('- R')) else 'THEME09')
            source=next((key for key in original if ctl(key)==n),n[len(PREFIX+'C_'):])
            if roles.get(source) in ('LID','LID_L','LID_R'):p.custom_shape_translation=(0,p.bone.length,0)
            role=roles.get(source)
            if role=='TONGUE':p.lock_scale=(False,False,False)
            if role in ('LOWER','UPPER','CORNER','CHEEK'):
                p.custom_shape_scale_xyz=(scale*0.006,)*3
            if role in ('BROW_L','BROW_R'):
                p.custom_shape_scale_xyz=(scale*0.008,)*3
            if n==ctl('Master'):
                p.custom_shape_rotation_euler=(math.pi/2,0,0)
            if n==ctl('Eyes'):
                width=max((Vector(original[e]['head']).x for e in eyes))-min((Vector(original[e]['head']).x for e in eyes))
                p.custom_shape_scale_xyz=(width/2+scale*0.035,scale*0.012,scale*0.018)
            if n in (ctl('Brow.L'),ctl('Brow.R')):
                p.custom_shape_scale_xyz=(scale*0.042,scale*0.012,scale*0.013)
                p.custom_shape_translation=(0,0,scale*0.036)
            if n==ctl('LowerLipCenter'):
                p.custom_shape_scale_xyz=(scale*0.007,)*3
                p.custom_shape_translation=(0,0,-scale*0.028)
            if source==s.jaw:
                desired=Vector(original[source]['head'])+Vector((0,-scale*0.09,-scale*0.06))
                p.custom_shape_translation=p.bone.matrix_local.inverted()@desired
                p.custom_shape_scale_xyz=(scale*0.03,)*3
            if source.lower().startswith('tongue') or role in ('EYE_L','EYE_R'):
                for col in list(p.bone.collections):col.unassign(p.bone)
                groups['Face Details'].assign(p.bone)
            if source in ('HumanoidRootNode',) or source==s.head and source not in ('Head','HeadBase'):
                for col in list(p.bone.collections):col.unassign(p.bone)
                groups['Mechanism'].assign(p.bone)
        else:
            p.bone.hide_select=True
    for n in original:
        if roles.get(n)=='UNASSIGNED':continue
        target=ctl(n)
        constraint(obj,n,target)
    for n in eyes:
        c=constraint(obj,mch('Aim.'+n),ctl('Aim.'+n),'DAMPED_TRACK')
        c.track_axis='TRACK_Y'
    for n in face_follow:
        p=obj.pose.bones[ctl(n)]
        prop(p,'jaw_follow',follow.get(n,0),description='0 = head space, 1 = full jaw motion; individual offsets remain additive')
        c=constraint(obj,mch('Follow.'+n),mch('JawTarget.'+n))
        driver(c,'influence',obj,ctl(n),'jaw_follow')
    settings=obj.pose.bones[master]
    for limb,info in manifest['limbs'].items():
        prop(settings,limb,0,description='0 = FK, 1 = IK; both control sets visible during a blend')
        for mode,expression in (('FK','v < 0.9999'),('IK','v > 0.0001')):
            driver(groups[limb+' '+mode],'is_visible',obj,master,limb,expression)
        for n,ik in zip(info['chain'],info['ik']):
            c=constraint(obj,n,ik)
            driver(c,'influence',obj,master,limb)
        c=constraint(obj,info['ik'][1],info['target'],'IK')
        c.chain_count=2
        c.use_stretch=False
        c.pole_target=obj; c.pole_subtarget=mch('PoleTarget.'+limb)
        for n in info['ik'][:2]: obj.pose.bones[n].ik_stretch=0.0
        constraint(obj,info['ik'][2],info['target'],'COPY_ROTATION')
        if info['pivots']:
            p=obj.pose.bones[info['goal']]
            for key in ('foot_roll','heel_lift','toe_lift','ball_lift'):
                prop(p,key,0,-120,120,'Degrees; positive roll lifts the heel, negative roll lifts the toes')
            # Add drivers to dedicated helpers? Drivers use delta additive custom properties on pivots;
            # pivots remain directly rotatable on Y/Z, while their X uses these degree controls.
            for name,key,expr in zip(info['pivots'],('heel_lift','toe_lift','ball_lift'),
                                     ('min(v,0)','max(v-45,0)','min(max(v,0),45)')):
                fc=driver(obj.pose.bones[name],'rotation_euler',obj,info['goal'],'foot_roll',f'({expr}+extra)*pi/180',0)
                v=fc.driver.variables.new();v.name='extra';v.type='SINGLE_PROP'
                v.targets[0].id=obj;v.targets[0].data_path=f'pose.bones[{json.dumps(info["goal"])}]["{key}"]'
            if len(info['chain'])>3: constraint(obj,info['ik'][3],ctl('Toe.'+limb))
        # Calibrate each pole against its own rest matrices, accounting for arbitrary bone roll.
        context.view_layer.update()
        def error(angle):
            c.pole_angle=angle
            context.view_layer.update()
            return sum(sum((obj.pose.bones[n].matrix.col[j].to_3d()-Matrix(original[src]['matrix']).col[j].to_3d()).length_squared for j in range(3)) for n,src in zip(info['ik'][:2],info['chain'][:2]))
        # The rotational error is sinusoidal in the pole angle. Four samples
        # locate its minimum; retain the conservative search as a fallback.
        cache=json.loads(obj.get('rbc_pole_cache','{}'))
        signature=json.dumps([scale,[original[n] for n in info['chain']]],sort_keys=True)
        previous=cache.get(limb,{})
        candidate=previous.get('angle',0.0)
        if previous.get('signature')!=signature or error(candidate)>1e-8:
            e0,e1,e2,e3=[error(a) for a in (0,math.pi/2,math.pi,3*math.pi/2)]
            candidate=math.atan2(-(e1-e3)/2,-(e0-e2)/2)
            if error(candidate)>1e-8:
                step=math.tau/24
                best=min(((-math.pi+i*step) for i in range(24)),key=error)
                lo,hi=best-step,best+step
                for _ in range(22):
                    x=lo+(hi-lo)/3;y=hi-(hi-lo)/3
                    if error(x)<error(y):hi=y
                    else:lo=x
                candidate=(lo+hi)/2
        c.pole_angle=candidate
        cache[limb]={'signature':signature,'angle':candidate}
        obj['rbc_pole_cache']=json.dumps(cache)
        prop(obj.pose.bones[info['goal']],'pole_angle',math.degrees(c.pole_angle),-360,360,'Calibrated pole roll; adjust only when changing the bend plane')
        driver(c,'pole_angle',obj,info['goal'],'pole_angle','v*pi/180')
    for b in obj.data.bones:
        if b.name in original:b.hide=True
    groups['Mechanism'].is_visible=False
    groups['Face Details'].is_visible=True
    obj.show_in_front=True
    obj.data.display_type=manifest['display_type']
    manifest['generated']=generated
    from .v2 import finish_rig
    finish_rig(obj,context,manifest,roles,scale)
    from .v3 import finish_v3
    finish_v3(obj,context,manifest,scale)
    from .. import custom_shapes
    custom_shapes.capture_defaults(obj,force=True)
    manifest['roles']=roles
    context.view_layer.update()
    neutral_errors={n:max(abs(obj.pose.bones[n].matrix[i][j]-Matrix(d['matrix'])[i][j]) for i in range(4) for j in range(4)) for n,d in original.items()}
    manifest['neutral_max_error']=max(neutral_errors.values(),default=0)
    obj['rbc_manifest']=json.dumps(manifest)
    from .maintenance import show_controls
    show_controls(obj)
    limb_errors={n:neutral_errors[n] for info in manifest['limbs'].values() for n in info['chain'][:3]}
    if max(limb_errors.values(),default=0)>0.001:
        worst=max(limb_errors,key=limb_errors.get)
        raise ValueError('Control generation could not preserve the neutral pose of '+worst+'. Original rig restored; check the limb rest alignment.')
    bpy.ops.pose.select_all(action='DESELECT')
    if hasattr(obj.data.bones[master],'select'):
        obj.data.bones[master].select=True
    elif hasattr(obj.pose.bones[master],'select'):
        obj.pose.bones[master].select=True
    obj.data.bones.active=obj.data.bones[master]
    context.view_layer.update()
    return manifest

def update_visibility(*args):
    # Native visibility drivers also work when this add-on is not installed.
    bpy.context.view_layer.update()

def audit(obj):
    data=json.loads(obj['rbc_manifest'])
    now=snapshot(obj)
    problems=[]
    for n,d in data['original'].items():
        if n not in now:
            problems.append('Missing original '+n);continue
        x=now[n]
        if any(x[k]!=d[k] for k in ('parent','connect','deform')):problems.append('Original structure changed: '+n)
        if max(abs(x['matrix'][i][j]-d['matrix'][i][j]) for i in range(4) for j in range(4))>2e-5 or max(abs(x[k][i]-d[k][i]) for k in ('head','tail') for i in range(3))>2e-5:
            problems.append('Rest transform changed: '+n)
    included=set()
    for b in obj.data.bones:
        if b.use_deform:
            included.add(b.name);included.update(p.name for p in b.parent_recursive)
    generated=set(data['generated'])
    if included & generated:problems.append('Generated bones would be exported: '+', '.join(sorted(included & generated)))
    if any(obj.data.bones.get(n) is None or obj.data.bones[n].use_deform for n in generated):problems.append('Generated bones missing or marked Deform')
    if included-set(data['original']):problems.append('Unexpected bones would be exported')
    ancestors=sorted(n for n in included if not data['original'].get(n,{}).get('deform',True))
    return {'ok':not problems,'problems':problems,'original_bones':len(data['original']), 'export_bones':len(included), 'required_nondeform_ancestors':ancestors,'generated_bones':len(generated)}

class RBC_MapRow(bpy.types.PropertyGroup):
    bone:StringProperty(name='Bone')
    role:EnumProperty(name='Role',items=ROLES,default='BODY')
    follow:FloatProperty(name='Jaw follow',min=0,max=1,default=0)
    status:EnumProperty(name='Status',items=[('AUTO','Auto',''),('CONFIRMED','Confirmed',''),('UNASSIGNED','Unassigned','')],default='AUTO')
    position:StringProperty(name='Position')
    picked:BoolProperty(default=False,options={'SKIP_SAVE'})

class RBC_Settings(bpy.types.PropertyGroup):
    map_initialized:BoolProperty(default=False)
    transfer_body:BoolProperty(name='Transfer Body',default=False)
    transfer_face:BoolProperty(name='Transfer Face',default=False)
    transfer:EnumProperty(name='Animation',items=[('BOTH','Transfer body and face','Bake evaluated motion to new controls'),('BODY','Transfer body only','Facial motion remains on original bones in the baked action'),('FACE','Transfer face only','Body motion remains on original bones in the baked action'),('NONE','No transfer — preserve original','Keep original animation archived and generate neutral controls')],default='BOTH')
    head:StringProperty(name='Facial parent')
    jaw:StringProperty(name='Jaw')
    rows:CollectionProperty(type=RBC_MapRow)
    assign_role:EnumProperty(name='Define as',items=[x for x in ROLES if x[0] not in ('BODY','LID','CORNER')]+[('CORNER_L','Left mouth corner',''),('CORNER_R','Right mouth corner',''),('HEAD_ROOT','Facial root',''),('JAW','Jaw',''),('CLEAR','Unassigned','')],default='POINT')
    map_filter:EnumProperty(name='Group',items=[(k,v,'') for k,v in __import__(__package__+'.v4',fromlist=['REGIONS']).REGIONS],default='ALL',update=lambda self,context: __import__(__package__+'.v4',fromlist=['group_changed']).group_changed(self))
    active_row:IntProperty(default=0,update=lambda self,context: __import__(__package__+'.v4',fromlist=['active_mapping_row']).active_mapping_row(self,context))

for _limb,_defaults in LIMBS.items():
    for _i in range(len(_defaults)):
        RBC_Settings.__annotations__[_limb+'_'+str(_i)]=StringProperty(name=('Upper','Lower','Hand / foot','Toe (optional)')[_i])

class RBC_OT_map(bpy.types.Operator):
    bl_idname='rbc.auto_map';bl_label='Detect and Map Bones';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        o=selected_rig(context)
        if not o:self.report({'ERROR'},'Select an armature first');return {'CANCELLED'}
        from .maintenance import activate_rig
        activate_rig(o,context)
        from .v4 import detect_mapping
        detect_mapping(o);context.scene.rbc_armature=o
        if o.get('rbc_manifest'):o['rbc_mapping_dirty']=True
        return {'FINISHED'}

class RBC_OT_generate(bpy.types.Operator):
    bl_idname='rbc.generate';bl_label='Generate Controls';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        o=selected_rig(context)
        if not o:self.report({'ERROR'},'Select an armature first');return {'CANCELLED'}
        if not o.rbc_settings.rows:auto_map(o)
        try:
            generate(o,context)
        except ValueError as e:
            self.report({'ERROR'},str(e));return {'CANCELLED'}
        except Exception as e:
            # FINISHED retains the undo step for unexpected runtime failures.
            self.report({'ERROR'},'Generation interrupted; Undo to restore: '+str(e));return {'FINISHED'}
        self.report({'INFO'},'Controls generated in the selected armature')
        return {'FINISHED'}

class RBC_OT_audit(bpy.types.Operator):
    bl_idname='rbc.audit';bl_label='Verify Export Skeleton'
    def execute(self,context):
        o=selected_rig(context)
        if not o or not o.get('rbc_manifest'):return {'CANCELLED'}
        result=audit(o)
        self.report({'INFO'} if result['ok'] else {'ERROR'},
                    f"{result['export_bones']} original bones; no generated export bones. Required ancestors: {', '.join(result['required_nondeform_ancestors']) or 'none'}" if result['ok'] else '; '.join(result['problems']))
        return {'FINISHED'}

class RBC_OT_snap(bpy.types.Operator):
    bl_idname='rbc.snap';bl_label='Match and Switch';bl_options={'REGISTER','UNDO'}
    limb:StringProperty()
    mode:EnumProperty(items=[('FK','FK',''),('IK','IK','')])
    def execute(self,context):
        o=selected_rig(context)
        if not o or not o.get('rbc_manifest'):return {'CANCELLED'}
        info=json.loads(o['rbc_manifest'])['limbs'][self.limb]
        context.view_layer.update()
        matrices=[o.pose.bones[n].matrix.copy() for n in info['chain']]
        if self.mode=='FK':
            for n,mat in zip(info['fk'],matrices):
                o.pose.bones[n].matrix=mat;context.view_layer.update()
        else:
            solver=next(c for c in o.pose.bones[info['ik'][1]].constraints if c.type=='IK')
            solver.mute=True
            context.view_layer.update()
            for n,mat in zip(info['ik'][:2],matrices[:2]):
                o.pose.bones[n].matrix=mat;context.view_layer.update()
            goal=o.pose.bones[info['goal']]
            for key in ('foot_roll','heel_lift','toe_lift','ball_lift'):
                if key in goal:goal[key]=0.0
            if info.get('roll_control'):
                o.pose.bones[info['roll_control']].rotation_euler=(0,0,0)
                o.pose.bones[info['roll_control']].location=(0,0,0)
            for n in info['pivots']:o.pose.bones[n].rotation_euler=(0,0,0)
            o.update_tag();context.view_layer.update()
            goal.matrix=matrices[2];context.view_layer.update()
            a,b,c=[m.translation for m in matrices[:3]]
            axis=(c-a).normalized();bend=b-(a+axis*(b-a).dot(axis))
            if bend.length>1e-5:
                p=o.pose.bones[info['pole']];mat=p.matrix.copy()
                mat.translation=b+bend.normalized()*((b-a).length+(c-b).length)*0.75
                target=o.pose.bones.get(solver.pole_subtarget)
                if target and target!=p:mat.translation-=target.matrix.translation-p.matrix.translation
                p.matrix=mat
            if len(info['chain'])>3:
                context.view_layer.update();o.pose.bones[ctl('Toe.'+self.limb)].matrix=matrices[3]
            solver.mute=False
            # Match the pole roll to the requested pose, including the source's arbitrary arm rolls.
            solver.driver_remove('pole_angle')
            def error(angle):
                solver.pole_angle=angle;context.view_layer.update()
                return sum(sum((o.pose.bones[n].matrix.col[j].to_3d()-mat.col[j].to_3d()).length_squared for j in range(3)) for n,mat in zip(info['ik'][:2],matrices[:2]))
            step=math.tau/24
            best=min((-math.pi+i*step for i in range(24)),key=error)
            lo,hi=best-step,best+step
            for _ in range(22):
                x=lo+(hi-lo)/3;y=hi-(hi-lo)/3
                if error(x)<error(y):hi=y
                else:lo=x
            goal['pole_angle']=math.degrees((lo+hi)/2)
            driver(solver,'pole_angle',o,info['goal'],'pole_angle','v*pi/180')
        o.pose.bones[ctl('Master')][self.limb]=1.0 if self.mode=='IK' else 0.0
        o.update_tag();context.view_layer.update();update_visibility()
        if context.scene.tool_settings.use_keyframe_insert_auto:
            from .v2 import key_limb
            key_limb(o,self.limb,context.scene.frame_current)
        self.report({'INFO'},'Matched and switched the selected limb')
        return {'FINISHED'}

def key_pose(obj,frame,facial_only=True):
    data=json.loads(obj['rbc_manifest'])
    for n in data['generated']:
        if facial_only and n not in data.get('facial_controls',[]):continue
        p=obj.pose.bones.get(n)
        if not p:continue
        if n.startswith(PREFIX+'C_') or any(n in info['ik'][:2] for info in data['limbs'].values()):
            for path in ('location','rotation_euler','scale'):
                if data.get('version',1)<2 and path=='rotation_euler' and any(n in info['pivots'] for info in data['limbs'].values()):
                    for index in (1,2):p.keyframe_insert(path,index=index,frame=frame,group=n)
                else:p.keyframe_insert(path,frame=frame,group=n)
            for k in p.keys():
                if isinstance(p[k],(float,int)) and k not in ('shape_size',):
                    p.keyframe_insert('['+json.dumps(k)+']',frame=frame,group=n)

class RBC_OT_key(bpy.types.Operator):
    bl_idname='rbc.key_pose';bl_label='Key Facial Pose';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from .. import pose_preview
        pose_preview.stop()
        o=selected_rig(context)
        if not o or not o.get('rbc_manifest'):return {'CANCELLED'}
        key_pose(o,context.scene.frame_current)
        self.report({'INFO'},'Facial controls and follow influences keyed; body unchanged')
        return {'FINISHED'}

class RBC_PT_main(bpy.types.Panel):
    bl_label='Rig Controls';bl_idname='RBC_PT_main';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Roblox Avatar Bundle Tool'
    def draw(self,context):
        from .v2 import draw_panel
        draw_panel(self.layout,context)

CLASSES=(RBC_MapRow,RBC_Settings,RBC_OT_map,RBC_OT_generate,RBC_OT_audit,RBC_OT_snap,RBC_OT_key,RBC_PT_main)
def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Object.rbc_settings=PointerProperty(type=RBC_Settings)
    bpy.types.Scene.rbc_armature=PointerProperty(type=bpy.types.Object,poll=lambda self,o:o.type=='ARMATURE',update=lambda self,context: __import__(__package__.rsplit('.',1)[0]+'.suite_ui',fromlist=['rig_updated']).rig_updated(self,context))
    from . import v2
    v2.register()
    from . import v3
    v3.register()
    from . import v4
    v4.register()
    from . import maintenance
    maintenance.register()

def unregister():
    from . import maintenance
    maintenance.unregister()
    from . import v4
    v4.unregister()
    from . import v3
    v3.unregister()
    from . import v2
    v2.unregister()
    del bpy.types.Scene.rbc_armature
    del bpy.types.Object.rbc_settings
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)

if __name__=='__main__':register()




