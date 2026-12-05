"""Persistent in-scene preparation through the same pipeline as FBX export."""
import bpy,re,tempfile,subprocess,os
from pathlib import Path
from bpy.props import EnumProperty,BoolProperty

RESULT='_rbx_export_result'
PART='_rbx_prepared_region'


def collection_for(obj):
    value=obj.get(RESULT) if obj and obj.type=='MESH' else None
    return value if isinstance(value,bpy.types.Collection) else None


def body_parts(collection):
    from .avatar_parts import PARTS
    return {obj[PART]:obj for obj in collection.objects if obj.type=='MESH' and obj.get(PART) in PARTS}


def export_assets(collection):
    parts=set(body_parts(collection).values())
    from .avatar_parts import is_export_asset
    result={obj for obj in collection.objects if obj not in parts and is_export_asset(obj)}
    markers=collection.get('_rbx_attachment_set')
    if markers:result.update(obj for obj in markers.objects if is_export_asset(obj))
    return result


def copy_parts(context,body):
    from . import avatar_parts as a
    collection=collection_for(body);parts=body_parts(collection)
    missing=[name for name in a.PARTS if name not in parts]
    if missing:raise RuntimeError('Missing prepared body parts: '+', '.join(missing))
    temporary=bpy.data.collections.new('_RBX Temporary Export')
    context.scene.collection.children.link(temporary)
    temporary.hide_viewport=True;temporary.hide_render=True
    copies=[]
    try:
        for name in a.PARTS:
            original=parts[name];clone=original.copy();clone.data=original.data.copy()
            temporary.objects.link(clone);copies.append(clone)
            clone[a.OWNER]=body;clone['rbx_body_region']=name;clone['rbx_export_name']=name+'_Geo'
            clone['_rbx_part_source']=original;clone.hide_viewport=False
        return temporary,copies
    except Exception:
        for clone in copies:
            mesh=clone.data;bpy.data.objects.remove(clone,do_unlink=True)
            if mesh.users==0:bpy.data.meshes.remove(mesh)
        bpy.data.collections.remove(temporary)
        raise


def restore_attachment_scope(scene,body):
    collection=collection_for(body)
    if collection:
        scene.rbx_attachment_set=collection.get('_rbx_attachment_set')
        scene.rbx_export_caps=bool(collection.get('_rbx_caps',True))
        scene.rbx_suite_uv=collection.get('_rbx_uv_mode','KEEP')
        return
    for candidate in bpy.data.collections:
        if candidate.get('_rbx_source_body')==body:
            scene.rbx_attachment_set=candidate.get('_rbx_source_attachment_set')
            return


def prepare(context,mode='COPY',hide_originals=True):
    from . import avatar_parts as a,attachments,pose_preview
    from .suite_ui import export_facs
    pose_preview.stop()
    scene=context.scene;body=a.source(context);rig=scene.rbc_armature
    if not rig or rig.type!='ARMATURE':raise RuntimeError('Choose the Body and Rig first')
    if mode=='UPDATE' and (body.library or body.data.library or rig.library or rig.data.library):
        raise RuntimeError('Make the avatar local first, or choose Create Copy')
    if context.mode not in {'OBJECT','POSE'}:raise RuntimeError('Finish editing the mesh or bones first')
    missing=[a.PARTS[i-1] for i,n in enumerate(a.counts(body)) if i and not n]
    if missing:raise RuntimeError('Missing body regions: '+', '.join(missing))
    assets=set(a.export_assets(context,body))|set(a.members(body,scene))
    old_kind=scene.rbx_avatar_kind
    if rig not in assets:raise RuntimeError('The body is linked to a different rig; choose its rig in Export Avatar')
    previous=collection_for(body)
    if previous:assets.update(body_parts(previous).values())
    if mode=='UPDATE' and any(obj.library or any(owner.library for owner in obj.users_collection) for obj in assets):
        raise RuntimeError('Make the avatar assets local first, or choose Create Copy')
    names={obj:obj.name for obj in assets}
    owners={obj:tuple(obj.users_collection) for obj in assets}
    visibility={obj:obj.hide_get() for obj in assets if obj.name in context.view_layer.objects}
    original_flags={obj:obj.get('_rbx_preparation_backup') for obj in assets}
    old_set=scene.rbx_attachment_set
    old_set_linked=bool(old_set and old_set.name in scene.collection.children)
    old_root=scene.rbx_face_root_override
    old_mode=scene.rbx_suite_uv;old_caps=scene.rbx_export_caps;old_pose=scene.rbx_export_current_body_pose
    if context.mode=='POSE':bpy.ops.object.mode_set(mode='OBJECT')
    options=dict(bake_anim=any(re.fullmatch(r'Frame[1-9]\d*',key) for key in export_facs(body,scene)),
        bake_anim_use_all_actions=False,bake_anim_use_nla_strips=False,bake_anim_simplify_factor=0.,
        bake_anim_step=1.,bake_anim_force_startend_keying=scene.rbx_export_force_keys,
        use_mesh_modifiers=True,add_leaf_bones=False,use_armature_deform_only=True,
        apply_scale_options='FBX_SCALE_UNITS',axis_forward='-Z',axis_up='Y',
        path_mode='COPY',embed_textures=True)
    private=None;incoming=[];result=None;backup=None;marker_set=None;committed=False
    before=set(bpy.data.objects)
    data_before={name:set(getattr(bpy.data,name)) for name in ('meshes','armatures','materials','actions','images','collections')}
    try:
        with tempfile.TemporaryDirectory(prefix='rbx_prepare_export_') as folder:
            path=Path(folder)/'avatar.fbx'
            if a.export_bundle(context,body,str(path),options,scene.rbx_export_active_uv)!={'FINISHED'}:
                raise RuntimeError('Could not prepare the exported avatar')
            imported=Path(folder)/'prepared.blend'
            command=[bpy.app.binary_path,'--background','--factory-startup','--disable-autoexec',
                '--python-exit-code','1','--python',str(Path(__file__).with_name('prepared_import_worker.py')),
                '--',str(path),str(imported)]
            with (Path(folder)/'import.log').open('wb') as log:
                run=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,timeout=180)
            if run.returncode or not imported.is_file():
                detail=(Path(folder)/'import.log').read_text(encoding='utf-8',errors='replace')[-1800:]
                raise RuntimeError('Could not prepare the imported result. '+detail)
            with bpy.data.libraries.load(str(imported),link=False) as (available,loaded):
                loaded.collections=['Prepared Export Import']
            private=loaded.collections[0]
            incoming=list(private.objects)
            if not incoming:raise RuntimeError('The prepared avatar is empty')
            parts={};canonical={}
            for obj in incoming:
                name=obj.get('_rbx_prepared_name') or re.sub(r'\.\d+$','',obj.name);canonical[obj]=name
                if obj.type=='MESH' and name.endswith('_Geo') and name[:-4] in a.PARTS:parts[name[:-4]]=obj
            if set(parts)!=set(a.PARTS):raise RuntimeError('The prepared avatar does not contain all 15 body parts')
            rigs=[obj for obj in incoming if obj.type=='ARMATURE']
            if len(rigs)!=1:raise RuntimeError('The prepared avatar must contain exactly one rig')
            newrig=rigs[0];newbody=parts['Head']
            result=bpy.data.collections.new('Avatar Export Result')
            result['_rbx_source_body']=body
            if old_set:result['_rbx_source_attachment_set']=old_set
            result['_rbx_prepared_rig']=newrig;result['_rbx_uv_mode']=old_mode;result['_rbx_caps']=old_caps
            for obj in incoming:
                result.objects.link(obj)
                for owner in list(obj.users_collection):
                    if owner!=result:owner.objects.unlink(obj)
            for name,obj in parts.items():
                obj[RESULT]=result;obj[PART]=name;obj[a.OWNER]=newbody
                obj['rbx_body_region']=name;obj['rbx_export_name']=name+'_Geo'
            markers=[obj for obj in incoming if canonical[obj] in attachments.marker_names()]
            if markers:
                marker_set=bpy.data.collections.new('Prepared Avatar Attachments');marker_set.use_fake_user=True
                result['_rbx_attachment_set']=marker_set
                for obj in markers:
                    obj['rbx_attachment_name']=canonical[obj]
                    marker_set.objects.link(obj);result.objects.unlink(obj)
            for obj in incoming:
                if a.is_body_cage_name(canonical[obj]):obj['rbx_cage_name']=canonical[obj]
            scene.collection.children.link(result)
            if mode=='UPDATE':
                backup=bpy.data.collections.new('Before Export Setup');scene.collection.children.link(backup)
                backup.hide_viewport=True;backup.hide_render=True
                for obj in assets:
                    backup.objects.link(obj)
                    for owner in list(obj.users_collection):
                        if owner!=backup and owner!=previous and owner!=old_set:owner.objects.unlink(obj)
                    obj['_rbx_preparation_backup']=True;obj.name=names[obj]+' Before Export Setup'
                if previous:
                    if previous.name in scene.collection.children:scene.collection.children.unlink(previous)
                    backup.children.link(previous)
                if old_set and old_set.name in scene.collection.children:
                    scene.collection.children.unlink(old_set)
                newbody.name=names[body];newrig.name=names[rig]
            elif hide_originals:
                for obj in assets:
                    if obj.name in context.view_layer.objects:obj.hide_set(True)
            # The result is one set of separated parts, chosen as an object.
            scene.rbx_avatar_kind='OBJECT'
            scene.rbx_avatar_source=newbody;scene.rbc_armature=newrig
            scene.rbx_export_current_body_pose=False
            from .attachment_setup import show_attachment_collection
            show_attachment_collection(scene,scene.rbx_attachment_markers)
            context.view_layer.update()
            for obj in context.selected_objects:obj.select_set(False)
            newrig.select_set(True);context.view_layer.objects.active=newrig
            committed=True
            return newbody,newrig,result
    finally:
        if private:bpy.data.collections.remove(private)
        if not committed:
            for obj in list(bpy.data.objects):
                if obj not in before:bpy.data.objects.remove(obj,do_unlink=True)
            if result:bpy.data.collections.remove(result,do_unlink=True)
            if marker_set:bpy.data.collections.remove(marker_set,do_unlink=True)
            for obj in assets:
                for owner in owners[obj]:
                    if obj.name not in owner.objects:owner.objects.link(obj)
                if backup and obj.name in backup.objects:backup.objects.unlink(obj)
                obj.name=names[obj]
                if original_flags[obj] is None:
                    if '_rbx_preparation_backup' in obj:del obj['_rbx_preparation_backup']
                else:obj['_rbx_preparation_backup']=original_flags[obj]
            if previous and previous.name not in scene.collection.children:scene.collection.children.link(previous)
            if backup:bpy.data.collections.remove(backup,do_unlink=True)
            scene.rbx_avatar_kind=old_kind
            scene.rbx_avatar_source=body;scene.rbc_armature=rig;scene.rbx_attachment_set=old_set
            scene.rbx_suite_uv=old_mode;scene.rbx_export_caps=old_caps;scene.rbx_export_current_body_pose=old_pose
            scene.rbx_face_root_override=old_root
            if old_set and old_set_linked and old_set.name not in scene.collection.children:
                scene.collection.children.link(old_set)
            context.view_layer.update()
            for obj,hidden in visibility.items():
                if obj.name in context.view_layer.objects:obj.hide_set(hidden)
            for name in ('meshes','armatures','materials','actions','images','collections'):
                blocks=getattr(bpy.data,name)
                for block in list(blocks):
                    if block not in data_before[name] and block.users<=int(block.use_fake_user):blocks.remove(block)



class RBXSUITE_OT_prepare_export(bpy.types.Operator):
    bl_idname='rbx_suite.prepare_export';bl_label='Separate Body Parts'
    bl_description='Apply the export setup in Blender: split body parts, caps, UVs, materials, deform rig, cages and attachments'
    bl_options={'REGISTER','UNDO'}
    mode:EnumProperty(name='Result',items=[
        ('COPY','Add Avatar Copy','Keep the original avatar and create the exported result separately'),
        ('UPDATE','Convert Current Avatar','Replace the working avatar and retain an archived original')],default='COPY')
    hide_originals:BoolProperty(name='Hide Current Bundle',description='Hide the original objects without changing their data',default=True)
    def invoke(self,context,event):return context.window_manager.invoke_props_dialog(self,width=420)
    def draw(self,context):
        self.layout.prop(self,'mode',expand=True)
        if self.mode=='COPY':self.layout.prop(self,'hide_originals')
        self.layout.label(text='Body parts, UVs and caps become applied geometry.')
        self.layout.label(text='Shape keys and controller constraints are baked.')
        if self.mode=='UPDATE':self.layout.label(text='The original is kept in Before Export Setup.')
    def execute(self,context):
        try:prepare(context,self.mode,self.hide_originals)
        except Exception as error:self.report({'ERROR'},str(error));return {'CANCELLED'}
        self.report({'INFO'},'Export setup prepared in the scene')
        return {'FINISHED'}
