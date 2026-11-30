"""Explicit facial mapping and the combined Avatar Bundle Tool sidebar."""
import bpy
import json
import re
import math
from bpy.props import StringProperty,IntProperty,BoolProperty
from mathutils import Vector

REGIONS=[('ALL','All'),('UNASSIGNED','Unassigned'),('BROW','Brows'),('EYE','Eyes'),('LID','Eyelids'),('LIP','Lips'),('JAW','Jaw'),('CHEEK','Cheeks'),('TONGUE','Tongue'),('POINT','General Controls')]
ROLE_BUTTONS={
    'BROW':[('BROW_L','Left Brow'),('BROW_R','Right Brow')],
    'EYE':[('EYE_L','Left Eye'),('EYE_R','Right Eye')],
    'LID':[('LID_L','Left Eyelid'),('LID_R','Right Eyelid')],
    'LIP':[('UPPER','Upper Lip'),('LOWER','Lower Lip'),('CORNER_L','Left Corner'),('CORNER_R','Right Corner')],
    'JAW':[('JAW','Jaw')],'CHEEK':[('CHEEK','Cheek')],
    'TONGUE':[('TONGUE','Tongue')],'POINT':[('POINT','General Control')],
}

def mirror_name(name):
    # Move side markers to the suffix Blender recognizes without changing source names.
    side=None
    for token,letter in (('Left','L'),('Right','R')):
        if token in name:
            name=name.replace(token,'',1).strip();side=letter;break
    match=re.search(r'(?:[._ -])([LR])$',name)
    if match:
        side=match.group(1);name=name[:match.start()].rstrip(' ._-')
    return name+'.'+side if side else name


def body_names(obj):
    fixed={'Root','HumanoidRootNode','LowerTorso','UpperTorso','Spine','Chest','Head','HeadBase','DynamicHead'}
    return fixed|{n for n in obj.data.bones.keys() if re.fullmatch(r'(Left|Right)(Clavicle|UpperArm|LowerArm|Hand|UpperLeg|LowerLeg|Foot|ToeBase|Hand(Thumb|Index|Middle|Ring|Pinky)[123])',n)}

def sync_rows(obj):
    """Read saved assignments only. Never infer facial roles here."""
    from . import LIMBS
    from .v3 import lip_positions,color_map
    mode=obj.mode
    if mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
    s=obj.rbc_settings;old={r.bone:r.picked for r in s.rows}
    saved_jaw=s.jaw
    if saved_jaw not in obj.data.bones:
        jaw_rows=[r.bone for r in s.rows if r.position=='Jaw' and r.bone in obj.data.bones]
        if len(jaw_rows)==1:saved_jaw=jaw_rows[0]
    if saved_jaw not in obj.data.bones and obj.get('rbc_manifest'):
        # Recover older saved rigs whose BODY jaw row lost its settings link.
        explicit=[b.name for b in obj.data.bones if b.get('rbc_face_role')=='JAW']
        if len(explicit)==1:saved_jaw=explicit[0]
        else:
            exact=[b.name for b in obj.data.bones if re.sub(r'[^a-z]','',b.name.lower())=='jaw' and b.get('rbc_face_role')!='UNASSIGNED']
            if len(exact)==1:saved_jaw=exact[0]
    if saved_jaw in obj.data.bones and not obj.data.bones[saved_jaw].name.startswith('RBC_'):
        obj.data.bones[saved_jaw]['rbc_face_role']='JAW'
    for row in s.rows:
        bone=obj.data.bones.get(row.bone)
        if bone and not bone.name.startswith('RBC_') and not bone.get('rbc_generated') and 'rbc_face_role' not in bone:
            bone['rbc_face_role']='JAW' if bone.name==s.jaw else row.role
            if row.status=='CONFIRMED':bone['rbc_face_manual']=True
    protected=body_names(obj);names=set(obj.data.bones.keys())
    for limb,chain in LIMBS.items():
        for i,name in enumerate(chain):setattr(s,limb+'_'+str(i),name if name in names else '')
    if s.head not in names:s.head=next((n for n in ('DynamicHead','HeadBase','Head') if n in names),'')
    s.jaw='';s.rows.clear()
    for b in obj.data.bones:
        from .maintenance import is_generated
        if is_generated(obj,b):continue
        role=b.get('rbc_face_role','BODY' if b.name in protected else 'UNASSIGNED')
        if role=='CLEAR':role='UNASSIGNED'
        row=s.rows.add();row.bone=b.name;row.picked=old.get(b.name,False)
        row.role='BODY' if role in ('JAW','HEAD_ROOT') else 'CORNER' if role.startswith('CORNER_') else role
        row.status='UNASSIGNED' if role=='UNASSIGNED' else 'CONFIRMED' if b.get('rbc_face_manual') else 'AUTO'
        row.follow=.2 if role=='CHEEK' else 0
        if role=='JAW':s.jaw=b.name;row.position='Jaw'
        if role=='HEAD_ROOT':s.head=b.name
    lip_positions(obj);color_map(obj)
    if mode=='EDIT':bpy.ops.object.mode_set(mode='EDIT')

def detect_mapping(obj):
    """An explicit reset to name-based suggestions, including cleared bones."""
    from .v3 import detect_face
    mode=obj.mode
    if mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
    for b in obj.data.bones:
        for key in ('rbc_face_manual','rbc_face_role'):
            if key in b:del b[key]
    s=obj.rbc_settings;s.rows.clear();s.jaw=''
    detect_face(obj)
    protected=body_names(obj)
    for row in s.rows:
        role='JAW' if row.bone==s.jaw else row.role
        if row.status=='UNASSIGNED' or role=='BODY' and row.bone not in protected:role='UNASSIGNED'
        obj.data.bones[row.bone]['rbc_face_role']=role
    s.map_initialized=True;sync_rows(obj)
    if mode=='EDIT':bpy.ops.object.mode_set(mode='EDIT')

def ensure_mapping(obj):
    if obj.rbc_settings.map_initialized:sync_rows(obj)
    else:
        # Body mapping stays automatic; facial rows are created only by Detect.
        from . import LIMBS
        settings=obj.rbc_settings
        for limb,chain in LIMBS.items():
            for i,name in enumerate(chain):setattr(settings,limb+'_'+str(i),name if name in obj.data.bones else '')
        if not settings.head:settings.head=next((n for n in ('DynamicHead','HeadBase','Head') if n in obj.data.bones),'')

def group_changed(settings):
    roles=ROLE_BUTTONS.get(settings.map_filter,[])
    if roles and settings.assign_role not in [r for r,_ in roles]:settings.assign_role=roles[0][0]

def matches(row,region):
    if region=='UNASSIGNED':return row.role=='UNASSIGNED'
    if region=='ALL':return row.role!='BODY' or row.position=='Jaw'
    if region=='JAW':return row.position=='Jaw'
    if region=='LIP':return row.role in ('UPPER','LOWER','CORNER')
    return row.role!='UNASSIGNED' and row.role.startswith(region)

def select_names(obj,names):
    from .maintenance import activate_rig
    activate_rig(obj,bpy.context)
    if obj.mode=='OBJECT':bpy.ops.object.mode_set(mode='POSE')
    if obj.mode=='EDIT':
        for b in obj.data.edit_bones:b.select=b.select_head=b.select_tail=b.name in names
    else:
        for p in obj.pose.bones:
            if hasattr(p,'select'):p.select=p.name in names
            else:p.bone.select=p.name in names
    for r in obj.rbc_settings.rows:r.picked=r.bone in names

def assign_selected(operator,context):
    from . import selected_rig
    from .v3 import selected_names,side_of
    obj=selected_rig(context)
    if not obj:return {'CANCELLED'}
    from .maintenance import activate_rig
    activate_rig(obj,context)
    mode=obj.mode;s=obj.rbc_settings
    names=set(selected_names(obj))|{r.bone for r in s.rows if r.picked}
    role=s.assign_role
    if not names:operator.report({'ERROR'},'Select bones in the list or viewport');return {'CANCELLED'}
    if role in ('JAW','EYE_L','EYE_R','CORNER_L','CORNER_R') and len(names)!=1:
        operator.report({'ERROR'},'Select one bone for this role');return {'CANCELLED'}
    if role not in {r for r,_ in ROLE_BUTTONS.get(s.map_filter,[])}:
        operator.report({'ERROR'},'Choose the facial group and a role first');return {'CANCELLED'}
    if names & body_names(obj):operator.report({'ERROR'},'Body bones are mapped automatically');return {'CANCELLED'}
    if mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
    if role in ('JAW','EYE_L','EYE_R','CORNER_L','CORNER_R'):
        for b in obj.data.bones:
            previous=b.get('rbc_face_role')
            same=previous==role or previous=='CORNER' and role.startswith('CORNER_') and side_of(b.name,b)==role[-1]
            if same and b.name not in names:b['rbc_face_role']='UNASSIGNED';b['rbc_face_manual']=True
    for n in names:obj.data.bones[n]['rbc_face_role']=role;obj.data.bones[n]['rbc_face_manual']=True
    sync_rows(obj)
    if obj.get('rbc_manifest'):obj['rbc_mapping_dirty']=True
    if mode=='EDIT':bpy.ops.object.mode_set(mode='EDIT')
    return {'FINISHED'}

class RBC_OT_tab(bpy.types.Operator):
    bl_idname='rbc.map_tab';bl_label='Facial Group'
    region:StringProperty()
    select:BoolProperty(default=False)
    def execute(self,context):
        from . import selected_rig
        obj=selected_rig(context)
        if not obj:return {'CANCELLED'}
        s=obj.rbc_settings;s.map_filter=self.region
        roles=ROLE_BUTTONS.get(self.region,[])
        if roles and s.assign_role not in [r for r,_ in roles]:s.assign_role=roles[0][0]
        if self.select:select_names(obj,{r.bone for r in s.rows if matches(r,self.region)})
        return {'FINISHED'}

class RBC_OT_pick(bpy.types.Operator):
    bl_idname='rbc.map_pick';bl_label='Select Mapping Row'
    bl_description='Click to select; Ctrl-click toggles a point; Shift-click selects a range'
    index:IntProperty()
    extend:BoolProperty(default=False)
    range_select:BoolProperty(default=False)
    def invoke(self,context,event):
        self.extend=event.ctrl or event.oskey;self.range_select=event.shift
        return self.execute(context)
    def execute(self,context):
        from . import selected_rig
        obj=selected_rig(context);s=obj.rbc_settings
        if not 0<=self.index<len(s.rows):return {'CANCELLED'}
        names={r.bone for r in s.rows if r.picked} if self.extend or self.range_select else set()
        target=s.rows[self.index].bone
        if self.range_select:
            for i in range(min(self.index,s.get('map_anchor',s.active_row)),max(self.index,s.get('map_anchor',s.active_row))+1):
                if matches(s.rows[i],s.map_filter):names.add(s.rows[i].bone)
        elif self.extend and target in names:names.remove(target)
        else:names.add(target)
        select_names(obj,names)
        s['map_picking']=True
        try:s.active_row=self.index
        finally:s['map_picking']=False
        if not self.range_select:s['map_anchor']=self.index
        return {'FINISHED'}

def active_mapping_row(settings,context):
    if settings.get('map_picking') or not context or not context.object:return
    if not len(settings.rows):return
    # Native list selection supplies Blender's current mouse/key event to invoke.
    try:bpy.ops.rbc.map_pick('INVOKE_DEFAULT',index=settings.active_row)
    except RuntimeError:bpy.ops.rbc.map_pick(index=settings.active_row)


class RBC_OT_role(bpy.types.Operator):
    bl_idname='rbc.map_role';bl_label='Choose Facial Role'
    role:StringProperty()
    def execute(self,context):
        from . import selected_rig
        selected_rig(context).rbc_settings.assign_role=self.role;return {'FINISHED'}

class RBC_OT_unassign(bpy.types.Operator):
    bl_idname='rbc.map_unassign';bl_label='Unassign Selected';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import selected_rig
        from .v3 import selected_names
        obj=selected_rig(context)
        if not obj:return {'CANCELLED'}
        names=set(selected_names(obj))|{r.bone for r in obj.rbc_settings.rows if r.picked}
        names-=body_names(obj);mode=obj.mode
        if mode=='EDIT':bpy.ops.object.mode_set(mode='OBJECT')
        for n in names:obj.data.bones[n]['rbc_face_role']='UNASSIGNED';obj.data.bones[n]['rbc_face_manual']=True
        sync_rows(obj)
        if obj.get('rbc_manifest'):obj['rbc_mapping_dirty']=True
        if mode=='EDIT':bpy.ops.object.mode_set(mode='EDIT')
        return {'FINISHED'}

class RBC_UL_map(bpy.types.UIList):
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):
        row=layout.row(align=True)
        row.label(text=item.bone,icon='CHECKMARK' if item.picked else 'BLANK1')
        row.label(text=item.position or ('General' if item.role=='POINT' else item.role.replace('_',' ').title()))
        row.label(text='Assigned' if item.status=='CONFIRMED' else item.status.title())
    def filter_items(self,context,data,propname):
        return [self.bitflag_filter_item if matches(r,data.map_filter) and self.filter_name.casefold() in r.bone.casefold() else 0 for r in data.rows],[]

def tab_button(layout,s,key,label):
    row=layout.row(align=True)
    op=row.operator('rbc.map_tab',text=label,depress=s.map_filter==key);op.region=key
    op=row.operator('rbc.map_tab',text='',icon='RESTRICT_SELECT_OFF');op.region=key;op.select=True

def draw_panel(layout,context):
    from . import selected_rig
    from .v3 import draw_generated
    if context.scene.rbc_edit_shape:return draw_generated(layout,context)
    obj=selected_rig(context)
    if not obj:layout.label(text='Choose the rig in Export Avatar.');return
    from .maintenance import live_controls
    if obj.get('rbc_manifest') and not live_controls(obj):
        layout.label(text='Imported rig: controls are not active',icon='INFO')
        layout.operator('rbc.clear_imported')
        return
    if obj.get('rbc_manifest') and not obj.get('rbc_mapping_open'):return draw_generated(layout,context)
    if obj.get('rbc_editing_original'):
        layout.label(text='Editing Reference Bones',icon='EDITMODE_HLT')
        layout.operator('rbc.finish_original',icon='CHECKMARK')
    s=obj.rbc_settings
    box=layout.column(align=True);box.label(text='Bone Mapping')
    box.operator('rbc.refresh_mapping',text='Refresh Bone List',icon='FILE_REFRESH')
    box.operator('rbc.auto_map',text='Detect Mapping by Name',icon='VIEWZOOM')
    row=box.row(align=True);row.prop(s,'map_filter',text='Group')
    op=row.operator('rbc.map_tab',text='',icon='RESTRICT_SELECT_OFF');op.region=s.map_filter;op.select=True
    box.template_list('RBC_UL_map','',s,'rows',s,'active_row',rows=5)
    box.label(text='Ctrl-click: add/remove · Shift-click: range')
    buttons=ROLE_BUTTONS.get(s.map_filter,[])
    grid=box.grid_flow(row_major=True,columns=2,even_columns=True)
    for role,label in buttons:
        op=grid.operator('rbc.map_role',text=label,depress=s.assign_role==role);op.role=role
    row=box.row(align=True)
    part=row.row(align=True);part.enabled=bool(buttons);part.operator('rbc.assign',text='Assign Selected',icon='ADD')
    row.operator('rbc.map_unassign',icon='REMOVE')
    if not buttons:box.label(text='Choose a facial group to assign selected bones.')
    if not obj.get('rbc_manifest'):
        header,transfer=layout.panel('suite_transfer',default_closed=True);header.label(text='Transfer Existing Animation')
        if transfer:
            row=transfer.row(align=True);row.prop(s,'transfer_body',toggle=True);row.prop(s,'transfer_face',toggle=True)
    if obj.get('rbc_manifest'):
        if not obj.get('rbc_editing_original'):layout.operator('rbc.apply_mapping',text='Update Controls',icon='FILE_REFRESH')
        layout.operator('rbc.mapping',text='Back to Controls',icon='BACK')
    else:layout.operator('rbc.generate',icon='ARMATURE_DATA')

def isolate_controls(obj):
    # Each leaf must be soloed explicitly in Blender, including FK/IK collections.
    for col in obj.data.collections_all:
        controls=[b for b in col.bones if b.name.startswith('RBC_C_') and b.get('rbc_generated') and not b.hide_select]
        col.is_solo=bool(controls) and col.name!='RBC Mechanism'
        if col.name=='RBC Mechanism':col.is_solo=False;col.is_visible=False
    for b in obj.data.bones:
        if b.get('rbc_generated'):
            b.hide=not(b.name.startswith('RBC_C_') and any(c.is_solo for c in b.collections))

def finish_shapes(obj,data,scale):
    from . import ctl,driver
    from .v2 import replace_outline
    for name,info in data['fingers'].items():
        length=sum(obj.data.bones[n].length for n in info['chain']);r=scale*.009
        # A squared double-chevron handle, distinct from round joint controls.
        points=[(-r,length-r,0),(0,length,0),(r,length-r,0),(r,length+r,0),(0,length+2*r,0),(-r,length+r,0)]
        replace_outline(obj,obj.pose.bones[name],points)
    data['shape_objects']=[p.custom_shape.name for p in obj.pose.bones if p.bone.get('rbc_generated') and p.custom_shape]
    for limb,info in data['limbs'].items():
        for mode in ('IK','FK'):
            collection=obj.data.collections_all.get('RBC '+limb+' '+mode)
            if collection:
                for bone in collection.bones:
                    driver(obj.pose.bones[bone.name],'hide',obj,ctl('Master'),limb,'v < 0.0001' if mode=='IK' else 'v > 0.9999')

def initial_mapping():
    if not hasattr(bpy.types.Object,'rbc_settings'):return None
    obj=bpy.context.view_layer.objects.active
    if obj and obj.type=='ARMATURE' and not obj.get('rbc_manifest') and not obj.rbc_settings.map_initialized:
        try:ensure_mapping(obj)
        except Exception as exc:print('Avatar mapping:',exc)
    return .4

CLASSES=(RBC_OT_tab,RBC_OT_pick,RBC_OT_role,RBC_OT_unassign,RBC_UL_map)
_facs_owned=False
_borrowed=[]
_panels=[]

def register():
    global _facs_owned
    for cls in CLASSES:bpy.utils.register_class(cls)
    from . import facs,facs_generate
    facs.register();_facs_owned=True
    facs_generate.register()

def unregister():
    global _facs_owned
    from . import facs,facs_generate
    facs_generate.unregister()
    if _facs_owned:facs.unregister();_facs_owned=False
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
