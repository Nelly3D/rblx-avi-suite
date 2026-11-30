"""One compact sidebar, shared inputs, and export-only metadata policy."""
import bpy,re,sys
from bpy.props import EnumProperty

TAB_ITEMS=[('MODEL','Model','Body regions and object groups'),('RIG','Rig','Controls and bone mapping'),('FACE','Face','FACS poses and reference'),('EXPORT','Export','FBX and texture conversion')]

def body_updated(self,context):
    body=self.rbx_avatar_source
    if body and hasattr(self,'rbx_attachment_set'):
        from . import prepared_avatar
        prepared_avatar.restore_attachment_scope(self,body)
    if body:
        rigs=[m.object for m in body.modifiers if m.type=='ARMATURE' and m.object]
        if not rigs and body.parent and body.parent.type=='ARMATURE':rigs=[body.parent]
        if len(set(rigs))==1 and hasattr(self,'rbc_armature'):
            self.rbc_armature=rigs[0]
            if hasattr(self,'roblox_facs_settings'):self.roblox_facs_settings.root_armature=rigs[0]

def rig_updated(self,context):
    rig=getattr(self,'rbc_armature',None)
    if rig and rig.mode!='EDIT':
        from .controls.maintenance import live_controls,view_flags,apply_visibility
        if live_controls(rig):apply_visibility(rig,*view_flags(rig))
    if hasattr(self,'roblox_facs_settings') and self.rbc_armature:
        self.roblox_facs_settings.root_armature=self.rbc_armature
    if hasattr(self,'rbx_face_root_override'):detect_face_root(self)

def detect_face_root(scene):
    from .facs_workflow import root_joint
    try:root=root_joint(scene,ignore_override=True)
    except RuntimeError:root=''
    scene.rbx_face_root_override=root
    return root


class RBXSUITE_OT_find_face_root(bpy.types.Operator):
    bl_idname='rbx_suite.find_face_root';bl_label='Find Face Root'
    bl_description='Find the reference face-root bone on the selected rig again'
    @classmethod
    def poll(cls,context):return bool(context.scene.rbc_armature)
    def execute(self,context):
        root=detect_face_root(context.scene)
        if not root:
            self.report({'WARNING'},'Could not identify one face root; choose the facial root bone manually')
            return {'CANCELLED'}
        return {'FINISHED'}



def is_facs(key):return key=='RootFaceJoint' or bool(re.fullmatch(r'Frame\d+',key))

def legacy_facs(body,scene):
    """Use explicit body definitions first, then a same-rig legacy head."""
    def props(obj):return {k:obj[k] for k in obj.keys() if is_facs(k)} if obj else {}
    def frames(values):return any(re.fullmatch(r'Frame\d+',k) for k in values)
    def rig_of(obj):
        rigs={m.object for m in obj.modifiers if m.type=='ARMATURE' and m.object} if obj and obj.type=='MESH' else set()
        parent=obj.parent if obj else None
        while parent:
            if parent.type=='ARMATURE':rigs.add(parent)
            parent=parent.parent
        return rigs
    own=props(body);result=dict(own)
    rigs=rig_of(body)
    if not frames(result):
        # Mesh-data properties are also supported, without treating UI presets
        # as actual saved Frame mappings.
        mesh=props(body.data)
        if frames(mesh):result=mesh|own
        else:
            candidates=[o for o in scene.objects if o!=body and o.type=='MESH' and not o.get('_rbx_temporary_export') and frames(props(o)) and bool(rig_of(o)&rigs)]
            remembered={getattr(r,'rbc_facs_body',None) for r in rigs}
            preferred=[o for o in candidates if o in remembered]
            if not preferred:preferred=[o for o in candidates if o.name=='Head_Geo']
            if not preferred:preferred=candidates
            if preferred:
                sets=[props(o) for o in preferred]
                if any(values!=sets[0] for values in sets[1:]):
                    raise RuntimeError('Conflicting FACS mappings on this rig. Set the intended Frame properties on Body before exporting.')
                result=sets[0]|own
    if frames(result):
        result.setdefault('Frame0','Neutral')
        if not result.get('RootFaceJoint'):
            settings=getattr(scene,'roblox_facs_settings',None)
            name=settings.root_face_joint.strip() if settings else ''
            if name and any(name in rig.data.bones for rig in rigs):result['RootFaceJoint']=name
    return result

def export_facs(body,scene):
    from . import facs_workflow
    from .controls.facs.pose_data import enabled_definitions
    values=enabled_definitions(body,scene)
    if values:
        values['RootFaceJoint']=facs_workflow.root_joint(scene,values.get('RootFaceJoint',''))
    return values

def prepare_export_metadata(body,parts,clones):
    facs=export_facs(body,bpy.context.scene)
    for obj in parts+clones:
        if obj.get('rbx_export_name','').endswith('_Att'):
            continue
        for block in [obj,obj.data]+(list(obj.data.bones)+list(obj.pose.bones) if obj.type=='ARMATURE' else []):
            if block is None:continue
            for key in list(block.keys()):
                if key.startswith(('rbc_','rbx_facs_','sbs_')) or is_facs(key):del block[key]
        if obj in parts and obj.get('rbx_export_name')=='Head_Geo':
            for key,value in facs.items():obj[key]=value

_counts={}

def pretty(name):return re.sub(r'(?<!^)(?=[A-Z])',' ',name)

def choose_region(self,context):
    if hasattr(self,'rbx_avatar_part'):self.rbx_avatar_part=str(self.rbx_region_index+1)

class RBXSUITE_PG_region(bpy.types.PropertyGroup):
    number:bpy.props.IntProperty()

class RBXSUITE_UL_regions(bpy.types.UIList):
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):
        from . import avatar_parts as a
        body=context.scene.rbx_avatar_source;values=_counts.get(body.as_pointer() if body else 0,[0]*16)
        n=values[item.number];row=layout.row(align=True)
        row.template_node_socket(color=a.colour(item.number))
        row.label(text=pretty(a.PARTS[item.number-1]),icon='CHECKMARK' if n else 'RADIOBUT_OFF')
        row.label(text=(str(n)+' faces') if n else 'Empty')

class RBXSUITE_OT_active(bpy.types.Operator):
    bl_idname='rbx_suite.use_active';bl_label='Use Active Object';bl_options={'REGISTER','UNDO'}
    bl_description='Use the active selected mesh or armature for this input'
    target:bpy.props.EnumProperty(items=[('BODY','Body',''),('RIG','Rig','')])
    def execute(self,context):
        obj=context.view_layer.objects.active;kind='MESH' if self.target=='BODY' else 'ARMATURE'
        if not obj or not obj.select_get() or obj.type!=kind:
            self.report({'ERROR'},'Select an active '+('body mesh' if kind=='MESH' else 'armature')+' first');return {'CANCELLED'}
        if self.target=='BODY':context.scene.rbx_avatar_source=obj
        else:context.scene.rbc_armature=obj
        return {'FINISHED'}


class RBXSUITE_OT_edit_body(bpy.types.Operator):
    bl_idname='rbx_suite.edit_body';bl_label='Edit Body Faces';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from . import avatar_parts as a
        body=a.source(context)
        if context.edit_object==body:bpy.ops.object.mode_set(mode='OBJECT')
        else:
            if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
            for obj in context.selected_objects:obj.select_set(False)
            body.hide_set(False);body.select_set(True);context.view_layer.objects.active=body
            bpy.ops.object.mode_set(mode='EDIT');context.tool_settings.mesh_select_mode=(False,True,False) if context.scene.rbx_assignment_mode=='CUTS' else (False,False,True)
        return {'FINISHED'}

class RBXSUITE_OT_assign_next(bpy.types.Operator):
    bl_idname='rbx_suite.assign_next';bl_label='Assign and Next';bl_options={'REGISTER','UNDO'}
    bl_description='Assign selected faces, then move to the next empty body part'
    def execute(self,context):
        result=bpy.ops.rbx_suite.assign_section()
        if result=={'FINISHED'}:bpy.ops.rbx_suite.next_region()
        return result

class RBXSUITE_OT_rig_view(bpy.types.Operator):
    bl_idname='rbx_suite.rig_view';bl_label='Rig Visibility';bl_options={'REGISTER','UNDO'}
    original:bpy.props.BoolProperty(default=False)
    def execute(self,context):
        from .controls import selected_rig,maintenance
        rig=selected_rig(context)
        if not rig:return {'CANCELLED'}
        controllers,reference=maintenance.view_flags(rig)
        if self.original:reference=not reference
        else:controllers=not controllers
        maintenance.apply_visibility(rig,controllers,reference)
        return {'FINISHED'}

class RBXSUITE_OT_next(bpy.types.Operator):
    bl_idname='rbx_suite.next_region';bl_label='Next Empty Part'
    bl_description='Move to the next body part with no assigned faces'
    def execute(self,context):
        from . import avatar_parts as a
        body=a.source(context);values=a.counts(body);current=context.scene.rbx_region_index
        for offset in range(1,16):
            index=(current+offset)%15
            if not values[index+1]:context.scene.rbx_region_index=index;return {'FINISHED'}
        self.report({'INFO'},'Every body part has assigned faces');return {'FINISHED'}

def input_row(layout,label,enabled=True):
    row=layout.row(align=True);row.enabled=enabled;row.use_property_split=False
    split=row.split(factor=.37,align=True)
    split.label(text=label+':')
    return split.row(align=True)


def object_input(layout,scene,name,label,target):
    row=input_row(layout,label);row.prop(scene,name,text='')
    button=row.row(align=True);button.operator('rbx_suite.use_active',text='',icon='RESTRICT_SELECT_OFF').target=target

def draw_assignments(l,context):
    from . import avatar_parts as a
    s=context.scene;body=s.rbx_avatar_source
    if not body:
        l.label(text="Choose Body in Export Avatar first.",icon="INFO");return
    values=a.counts(body);_counts[body.as_pointer()]=values
    header,section=l.panel('suite_assignments',default_closed=True)
    header.label(text='Body Parts');header.label(text=f'{sum(bool(v) for v in values[1:])} / 15')
    if section:
        from . import prepared_avatar
        prepared=prepared_avatar.collection_for(body)
        if prepared:
            for name,obj in prepared_avatar.body_parts(prepared).items():
                row=section.row();row.label(text=name,icon='OUTLINER_OB_MESH');row.label(text=f'{len(obj.data.polygons)} faces')
            return
        editing = context.edit_object == body and context.mode == 'EDIT_MESH'
        section.operator('rbx_suite.edit_body', text='Exit Edit Mode' if editing else 'Enter Edit Mode', icon='EDITMODE_HLT')
        display = section
        section = section.column()
        section.enabled = editing
        from . import region_tools
        section.prop(s,'rbx_assignment_mode',expand=True)
        if s.rbx_assignment_mode=='CUTS':
            row=section.row(align=True);row.enabled=context.edit_object==body;row.operator('rbx_suite.cut_edges',text='Mark Edges');row.operator('rbx_suite.cut_edges',text='Clear Edges').clear=True
            section.operator('rbx_suite.pick_section',text='Pick a Section',icon='FACESEL')
        region_tools.draw_parts(section,context,values)
        section.label(text='Shift-click a part to assign selection')
        row=section.row(align=True);row.enabled=context.edit_object==body
        row.operator('rbx_suite.assign_section',text='Assign Selection');row.operator('rbx_suite.assign_next',text='Assign & Next')
        row=section.row(align=True);row.enabled=context.edit_object==body
        row.operator('rbx_avatar.select',text='Select Faces');row.operator('rbx_suite.assign_section',text='Clear').clear=True
        row.operator('rbx_suite.next_region',text='',icon='TRIA_DOWN')
        if values[0]:section.operator('rbx_avatar.select',text=f'{values[0]} Unassigned Faces',icon='ERROR').unassigned=True
        row=section.row();row.enabled=context.edit_object==body
        row.operator('rbx_suite.head_shells',text='Include Loose Head Pieces',icon='MESH_UVSPHERE')
        row=display.row(align=True);row.prop(s,'rbx_avatar_colours',text='Region Colours')
        if s.rbx_avatar_colours:row.prop(s,'rbx_avatar_opacity',text='Opacity',slider=True)

from .preparation import RBXSUITE_OT_rest_pose

class RBXSUITE_PT_main(bpy.types.Panel):
    bl_label='Export Avatar';bl_idname='RBXSUITE_PT_main'
    bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Roblox';bl_order=5
    def draw(self,context):
        l=self.layout;s=context.scene
        l.use_property_split=True;l.use_property_decorate=False
        if not hasattr(s,'rbx_avatar_source'):return
        object_input(l,s,'rbx_avatar_source','Body','BODY')
        object_input(l,s,'rbc_armature','Rig','RIG')
        root=input_row(l,'Face Root Joint',enabled=bool(s.rbc_armature))
        if s.rbc_armature:
            root.prop_search(s,'rbx_face_root_override',s.rbc_armature.data,'bones',text='')
        else:root.prop(s,'rbx_face_root_override',text='')
        root.operator('rbx_suite.find_face_root',text='',icon='VIEWZOOM')
        if s.rbx_avatar_source:draw_assignments(l,context)
        l.separator()
        from . import prepared_avatar
        prepared=prepared_avatar.collection_for(s.rbx_avatar_source)
        options=l.column();options.use_property_split=False
        caps=options.row();caps.enabled=not bool(prepared);caps.prop(s,'rbx_export_caps',text='Generate Caps')
        uv=options.row();uv.enabled=not bool(prepared);uv.use_property_split=False
        uv.prop(s,'rbx_export_udim',text='UDIM Workflow')
        if prepared:options.label(text='UVs and caps are already applied',icon='INFO')
        options.prop(s,'rbx_export_current_body_pose',text='Use Current Pose')
        prepare=l.row();prepare.enabled=bool(s.rbx_avatar_source and s.rbc_armature)
        prepare.operator('rbx_suite.prepare_export',text='Separate Body Parts',icon='MESH_DATA')
        l.separator()
        export=l.row();export.scale_y=1.3
        export.enabled=bool(s.rbx_avatar_source and s.rbc_armature)
        export.operator('rbx_avatar.export',text='Export FBX',icon='EXPORT')


class RBXSUITE_PT_rig(bpy.types.Panel):
    bl_label='Rigging';bl_idname='RBXSUITE_PT_rig';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Roblox';bl_order=0
    bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        from .controls.v4 import draw_panel
        self.layout.use_property_split=True;self.layout.use_property_decorate=False
        draw_panel(self.layout,context)
        from . import prepared_avatar
        row=self.layout.row();row.enabled=bool(context.scene.rbx_avatar_source and context.scene.rbc_armature and not prepared_avatar.collection_for(context.scene.rbx_avatar_source))
        row.operator('rbx_suite.set_rest_pose',text='Set Rest Pose...',icon='ARMATURE_DATA')

class RBXSUITE_PT_face(bpy.types.Panel):
    bl_label='FACS';bl_idname='RBXSUITE_PT_face';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Roblox';bl_order=1
    bl_options={'DEFAULT_CLOSED'}
    def draw(self,context):
        from .controls import facs
        from . import pose_preview
        l=self.layout;l.use_property_split=True;l.use_property_decorate=False
        reference=l.column()
        reference.enabled=not pose_preview.running()
        facs.preview.draw_reference(reference,context)
        header,poses=l.panel('suite_facs_poses',default_closed=False)
        header.label(text='Poses')
        if poses:
            poses.enabled=not pose_preview.running()
            poses.use_property_split=False
            facs.pose_list.draw(poses,context)
            tools=poses.column(align=True)
            generate=tools.row()
            generate.operator_context='INVOKE_DEFAULT'
            from .controls.facs.pose_data import enabled_entries
            generate.enabled=bool(enabled_entries(facs.pose_list.active(context)))
            generate.operator('rbc.generate_facs',icon='ACTION')
            poses.operator('rbc.select_excess_weights',icon='VERTEXSEL')
        pose_preview.draw(l,context)
        from . import lip_sync
        lip_sync.draw(l,context)

def _marker_menu_action(context):
    """The rig Action the FACS marker toggle applies to, or None to hide it."""
    from .controls.facs import pose_data, pose_list

    space = context.space_data
    if not space or getattr(space, 'mode', None) != 'ACTION':
        return None
    scene = context.scene
    settings = getattr(scene, 'roblox_facs_settings', None)
    rig = getattr(scene, 'rbc_armature', None) or (settings.root_armature if settings else None)
    if not rig or context.object != rig:
        return None
    action = pose_data.current_action(scene)
    if not action or not pose_data.entries(pose_list.active(context)):
        return None
    return action


def _facs_markers_get(action):
    return bool(action.get('_rbx_owned_pose_markers'))


def set_facs_markers(context, enabled):
    """Add or remove the FACS pose markers on the rig's current Action.

    Returns an error message, or None on success."""
    from .controls.facs import pose_data, pose_list
    scene = context.scene
    action = pose_data.current_action(scene)
    if not action or not action.is_editable:
        return 'The rig has no editable Action'
    obj = pose_list.active(context) if enabled else None
    if enabled and not pose_data.enabled_entries(obj):
        return 'Add FACS poses before creating markers'
    pose_data.sync_markers(scene, obj, enabled=enabled)
    if enabled:
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'DOPESHEET_EDITOR' and area.spaces.active.mode in {'ACTION', 'SHAPEKEY'}:
                    area.spaces.active.show_markers = True
                    area.spaces.active.show_pose_markers = True
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type in {'DOPESHEET_EDITOR', 'NLA_EDITOR', 'VIEW_3D', 'GRAPH_EDITOR'}:
                area.tag_redraw()
    return None


def _facs_markers_set(action, value):
    # The menu row is greyed out whenever this cannot run.
    if bool(value) != _facs_markers_get(action):
        set_facs_markers(bpy.context, bool(value))


def draw_marker_menu_facs(self, context):
    from . import pose_preview
    from .controls.facs import pose_data, pose_list

    action = _marker_menu_action(context)
    if action is None:
        return
    selected = _facs_markers_get(action)
    row = self.layout.row()
    row.enabled = action.is_editable and not pose_preview.running() and (
        selected or bool(pose_data.enabled_entries(pose_list.active(context))))
    row.prop(action, 'rbx_show_facs_markers')


def register_marker_menu():
    bpy.types.Action.rbx_show_facs_markers = bpy.props.BoolProperty(
        name='Show Roblox FACS Markers',
        description="Show FACS pose labels as pose markers on the rig's current Action",
        get=_facs_markers_get, set=_facs_markers_set, options={'SKIP_SAVE'})
    menu = getattr(bpy.types, 'DOPESHEET_MT_marker', None)
    if menu is not None:
        menu.remove(draw_marker_menu_facs)
        menu.append(draw_marker_menu_facs)


def unregister_marker_menu():
    menu = getattr(bpy.types, 'DOPESHEET_MT_marker', None)
    if menu is not None:
        menu.remove(draw_marker_menu_facs)
    if hasattr(bpy.types.Action, 'rbx_show_facs_markers'):
        del bpy.types.Action.rbx_show_facs_markers


class RBXSUITE_OT_toggle_pose_markers(bpy.types.Operator):
    bl_idname='rbx_suite.toggle_pose_markers'
    bl_label='Show Roblox FACS Markers'
    bl_description="Add or remove FACS labels on the rig's current Action"
    bl_options={'INTERNAL'}

    def execute(self,context):
        from .controls.facs import pose_data
        action=pose_data.current_action(context.scene)
        error=set_facs_markers(context,not bool(action and action.get('_rbx_owned_pose_markers')))
        if error:
            self.report({'WARNING'},error)
            return {'CANCELLED'}
        return {'FINISHED'}


from .prepared_avatar import RBXSUITE_OT_prepare_export

CLASSES=(RBXSUITE_OT_toggle_pose_markers,RBXSUITE_OT_prepare_export,RBXSUITE_OT_find_face_root,RBXSUITE_OT_rest_pose,RBXSUITE_PG_region,RBXSUITE_UL_regions,RBXSUITE_OT_active,RBXSUITE_OT_edit_body,RBXSUITE_OT_assign_next,RBXSUITE_OT_rig_view,RBXSUITE_OT_next,RBXSUITE_PT_main,RBXSUITE_PT_rig,RBXSUITE_PT_face)

def configure_panels():
    from . import avatar_parts,selection,controls
    from .controls import facs_generate,facs
    hidden=[avatar_parts.RBXAVATAR_PT_tools,controls.RBC_PT_main,facs_generate.RBC_PT_facs_generate,facs.VIEW3D_PT_roblox_facs,facs.VIEW3D_PT_roblox_facs_poses]
    for cls in hidden:
        cls.bl_category='Roblox';cls.bl_parent_id='';cls.poll=classmethod(lambda cls,context:False)
    cls=selection.SBS_PT_panel;cls.bl_category='Roblox';cls.bl_parent_id='';cls.bl_label='Object Groups';cls.bl_order=4;cls.bl_options=set();cls.draw_header=lambda self,context:self.layout.label(text='',icon='OUTLINER_COLLECTION');cls.poll=classmethod(lambda cls,context:False)

def regions_ready():
    if not hasattr(bpy.data,'scenes'):return .1
    for scene in bpy.data.scenes:
        if not hasattr(scene,'rbx_regions'):return None
        from .controls.facs.pose_data import migrate
        if hasattr(scene,'roblox_facs_settings'):
            migrate(scene)
        if scene.rbx_suite_uv not in {'KEEP','SINGLE'}:
            scene.rbx_suite_uv='KEEP'
        if len(scene.rbx_regions)!=15:
            scene.rbx_regions.clear()
            for index in range(1,16):scene.rbx_regions.add().number=index
        if scene.rbc_armature and not scene.rbx_face_root_override:detect_face_root(scene)
        scene.rbx_region_index=max(0,min(14,int(getattr(scene,'rbx_avatar_part','1'))-1))
    return None

@bpy.app.handlers.persistent
def regions_loaded(*args):
    from . import panel_preview
    panel_preview.clear()
    regions_ready()

def check_conflicts():
    conflicts=[]
    for rna in ('RBC_OT_generate','SBS_OT_select_objects','OBJECT_OT_set_facs_poses','RBX_AVATAR_OT_export','EXPORT_SCENE_OT_fbx_applied_shapes'):
        cls=bpy.types.Operator.bl_rna_get_subclass_py(rna,None)
        if cls:conflicts.append(cls.__module__.split('.')[0])
    if conflicts:raise RuntimeError('Disable the separate Rig Controls, FACS, Select by Suffix and Avatar Export add-ons, restart Blender, then enable Roblox Avatar Suite. Existing scene data is retained.')

def header_icon(icon):
    def draw_header(self,context):self.layout.label(text='',icon=icon)
    return draw_header

def register():
    configure_panels()
    for cls,icon in ((RBXSUITE_PT_main,'EXPORT'),(RBXSUITE_PT_rig,'ARMATURE_DATA'),(RBXSUITE_PT_face,'ACTION')):
        cls.draw_header=header_icon(icon)
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Scene.rbx_export_active_uv=bpy.props.BoolProperty(name='Export Active UV',default=False,description='Export only the active body UV map; preserve cage UVs')
    bpy.types.Scene.rbx_export_current_body_pose=bpy.props.BoolProperty(name='Use Current Pose',default=False,description='Use the current frame body pose as the exported rest pose; preserve the facial rest pose and facial animation without changing the working avatar')
    bpy.types.Scene.rbx_export_force_keys=bpy.props.BoolProperty(name='Force Start / End Keys',default=False)
    bpy.types.Scene.rbx_regions=bpy.props.CollectionProperty(type=RBXSUITE_PG_region)
    bpy.types.Scene.rbx_region_index=bpy.props.IntProperty(default=0,min=0,max=14,update=choose_region)
    bpy.types.Scene.rbx_suite_uv=EnumProperty(name='Body UVs',items=[
        ('KEEP','Keep UVs','Preserve UV maps and the original materials assigned to each body part',0,0),
        ('SINGLE','UDIM Workflow','Extract one image per body type, matching Single Image per Body Type',0,3)],default='KEEP')
    bpy.types.Scene.rbx_export_udim=bpy.props.BoolProperty(name='UDIM Workflow',
        description='Checked: convert UDIMs to one image per body type. Unchecked: keep UVs and assigned materials',
        get=lambda scene:scene.rbx_suite_uv=='SINGLE',
        set=lambda scene,value:setattr(scene,'rbx_suite_uv','SINGLE' if value else 'KEEP'))
    bpy.types.Scene.rbx_export_caps=bpy.props.BoolProperty(name='Generate Caps',default=True,
        description='Close body-part cuts using classic-clothing cap UVs; disable to export without generated caps')
    from . import region_tools,rigging_tools,pose_preview,lip_sync,custom_shapes,attachments,caging
    region_tools.register();rigging_tools.register();pose_preview.register();lip_sync.register();custom_shapes.register();attachments.register();caging.register()
    bpy.types.Scene.rbx_face_root_override=bpy.props.StringProperty(name='Face Root Joint',description='Optional reference bone from the Export rig; leave empty for automatic detection')
    from . import pose_mirror
    pose_mirror.register()
    register_marker_menu()
    bpy.app.timers.register(regions_ready,first_interval=0.)
    if regions_loaded not in bpy.app.handlers.load_post:bpy.app.handlers.load_post.append(regions_loaded)

def unregister():
    unregister_marker_menu()
    from . import pose_mirror
    pose_mirror.unregister()
    from . import panel_preview,rigging_tools,pose_preview,lip_sync,custom_shapes,attachments,caging
    caging.unregister();attachments.unregister();custom_shapes.unregister();lip_sync.unregister();pose_preview.unregister();rigging_tools.unregister()
    if hasattr(bpy.types.Scene,'rbx_face_root_override'):del bpy.types.Scene.rbx_face_root_override
    from . import region_tools
    region_tools.unregister()
    if regions_loaded in bpy.app.handlers.load_post:bpy.app.handlers.load_post.remove(regions_loaded)
    if bpy.app.timers.is_registered(regions_ready):bpy.app.timers.unregister(regions_ready)
    for name in ('rbx_regions','rbx_region_index','rbx_suite_uv','rbx_export_udim','rbx_cap_uv','rbx_export_caps','rbx_export_active_uv','rbx_export_force_keys','rbx_export_current_body_pose'):
        if hasattr(bpy.types.Scene,name):delattr(bpy.types.Scene,name)
    for cls in reversed(CLASSES):
        if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)

def cleanup_owned_registration():
    # Finish rollback even if a submodule failed halfway through registration.
    owned=[m for name,m in list(sys.modules.items()) if name==__package__ or name.startswith(__package__+'.')]
    for module in owned:
        for value in list(vars(module).values()):
            if callable(value) and getattr(value,'__module__',None)==module.__name__:
                try:
                    if bpy.app.timers.is_registered(value):bpy.app.timers.unregister(value)
                except (TypeError,ValueError):pass
    for name in ('depsgraph_update_post','load_pre','load_post'):
        handlers=getattr(bpy.app.handlers,name)
        for fn in list(handlers):
            if getattr(fn,'__module__','').startswith(__package__+'.'):handlers.remove(fn)
    for owner,names in [(bpy.types.Scene,('rbc_armature','rbc_edit_shape','rbc_edit_rig','rbc_edit_bone','roblox_facs_settings','sbs_suffixes','sbs_suffix_index','rbx_suite_tab','rbx_suite_uv','rbx_regions','rbx_region_index','rbx_preview_part','rbx_preview_mode','rbx_preview_yaw','rbx_preview_pitch','rbx_preview_auto','rbx_assignment_mode','rbx_export_udim','rbx_cap_uv','rbx_export_caps')),(bpy.types.Object,('rbc_settings','rbc_facs_body')),(bpy.types.WindowManager,('roblox_facs_rows','roblox_facs_row_index'))]:
        for name in names:
            if hasattr(owner,name):delattr(owner,name)
    for _ in range(2):
        for module in reversed(owned):
            for cls in reversed(list(vars(module).values())):
                if isinstance(cls,type) and cls.__module__==module.__name__ and getattr(cls,'is_registered',False):
                    try:bpy.utils.unregister_class(cls)
                    except RuntimeError:pass
