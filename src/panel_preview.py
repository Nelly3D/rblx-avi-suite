"""Panel image previews. All geometry lives only for the duration of refresh."""
import bpy,math,tempfile,shutil,subprocess,os,time,uuid
from pathlib import Path
from mathutils import Vector
import bpy.utils.previews
import numpy as np
_cache={};_icons=None;_folder=None
_paths={}
_job=None;_building=False;_data_revision=0;_seen=None;_changed_at=0.;_failed=None;_visible_until=0.;_error=''

def clear():
 global _icons,_folder,_job,_seen,_failed,_error
 if _job:
  _job['process'].terminate() if _job['process'].poll() is None else None
  try:_job['process'].wait(timeout=1)
  except subprocess.TimeoutExpired:_job['process'].kill();_job['process'].wait()
  _job['log'].close();_job=None
 _seen=None;_failed=None;_error=''
 if _icons is not None:bpy.utils.previews.remove(_icons);_icons=None
 if _folder:shutil.rmtree(_folder,ignore_errors=True);_folder=None
 _cache.clear();_paths.clear()

def signature(s):
 body=getattr(s,'rbx_avatar_source',None)
 return (s.rbx_preview_part,s.rbx_preview_mode,s.rbx_preview_yaw,s.rbx_preview_pitch,s.rbx_avatar_part if s.rbx_preview_part=='ACTIVE' else None,body.as_pointer() if body else 0,s.frame_current,s.frame_subframe,s.rbx_suite_uv,getattr(s,'rbx_cap_uv','PLANAR'),body.mode if body else '',_data_revision)

def draw(layout,context):
 global _visible_until
 _visible_until=time.monotonic()+2
 s=context.scene
 row=layout.row(align=True);row.prop(s,'rbx_preview_part',text='Part')
 row=layout.row(align=True);row.prop(s,'rbx_preview_mode',text='View')
 from . import pose_preview
 row.enabled=not pose_preview.running()
 if pose_preview.running():layout.label(text='Paused during FACS pose playback',icon='PAUSE')
 row.prop(s,'rbx_preview_auto',text='Auto Refresh');row.operator('rbx_suite.preview',text='',icon='FILE_REFRESH')
 if s.rbx_preview_mode!='UV':
  row=layout.row(align=True);row.prop(s,'rbx_preview_yaw',text='Turn');row.prop(s,'rbx_preview_pitch',text='Tilt')
 item=_cache.get(s.as_pointer())
 if _job:layout.label(text='Updating preview...',icon='TIME')
 if _error:layout.label(text=_error,icon='ERROR')
 if item:
  if item[1]!=signature(s) and not s.rbx_preview_auto:layout.label(text='Refresh to apply view changes',icon='INFO')
  row=layout.row();row.alignment='CENTER'
  width=context.region.width if context.region else 320
  row.template_icon(icon_value=item[0],scale=max(4,min(25,(width-42)/20)))
 else:layout.label(text='Refresh to see the export preview',icon='IMAGE_DATA')

def invalidate():
    global _data_revision
    if not _building:_data_revision+=1
    _redraw_panels()

def _redraw_panels():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=='VIEW_3D':area.tag_redraw()

@bpy.app.handlers.persistent
def source_changed(scene,depsgraph):
    global _data_revision
    from . import pose_preview
    if _building or pose_preview.running():return
    obj=getattr(scene,'rbx_avatar_source',None)
    if not obj:return
    rig=next((m.object for m in obj.modifiers if m.type=='ARMATURE' and m.object),None)
    materials={slot.material for slot in obj.material_slots if slot.material}
    trees={m.node_tree for m in materials if m.use_nodes and m.node_tree};pending=list(trees)
    while pending:
        tree=pending.pop()
        for node in tree.nodes:
            child=getattr(node,'node_tree',None)
            if child and child not in trees:trees.add(child);pending.append(child)
    images={node.image for tree in trees for node in tree.nodes if getattr(node,'image',None)}
    for update in depsgraph.updates:
        original=getattr(update.id,'original',update.id)
        if original in (obj,obj.data,rig) or original in materials or original in images or original in trees:
            if update.is_updated_geometry or update.is_updated_shading or update.is_updated_transform:
                _data_revision+=1
                if getattr(scene,'rbx_preview_auto',False):_redraw_panels()
                return

def publish(scene,path,sig):
    global _icons,_error
    if _icons is None:_icons=bpy.utils.previews.new()
    key=str(scene.as_pointer())
    if key in _icons:del _icons[key]
    icon=_icons.load(key,str(path),'IMAGE',force_reload=True)
    old=_paths.get(scene.as_pointer())
    if old and old!=path:old.unlink(missing_ok=True)
    _paths[scene.as_pointer()]=path
    _cache[scene.as_pointer()]=(icon.icon_id,sig);_error=''

def tick():
    global _job,_seen,_changed_at,_failed,_error
    if not hasattr(bpy.types.Scene,'rbx_preview_auto'):return None
    scene=getattr(bpy.context,'scene',None)
    if _job and time.monotonic()-_job['started']>120 and _job['process'].poll() is None:
        _job['process'].kill();_job['process'].wait()
    if _job and _job['process'].poll() is not None:
        job=_job;_job=None;job['log'].close()
        try:
            target=bpy.data.scenes.get(job['scene'])
            if job['process'].returncode==0 and job['path'].is_file():
                if target and signature(target)==job['signature']:publish(target,job['path'],job['signature'])
            else:
                print('Roblox preview worker:',job['logpath'].read_text(encoding='utf8',errors='replace')[-4000:])
                _error='Preview failed; see Blender console';_failed=job['signature']
        finally:
            job['snapshot'].unlink(missing_ok=True)
            for path in job['files']:path.unlink(missing_ok=True)
            for folder in {path.parent for path in job['files']}:
                try:folder.rmdir()
                except OSError:pass
            if job['path'] not in _paths.values():job['path'].unlink(missing_ok=True)
            job['logpath'].unlink(missing_ok=True)
            _redraw_panels()
    from . import pose_preview
    if pose_preview.running():return .25
    if not scene or not getattr(scene,'rbx_preview_auto',False) or time.monotonic()>_visible_until:return .25
    sig=signature(scene)
    if sig!=_seen:_seen=sig;_changed_at=time.monotonic();_failed=None
    body=getattr(scene,'rbx_avatar_source',None)
    if not body or _job:return .25
    cached=_cache.get(scene.as_pointer())
    if cached and cached[1]==sig or _failed==sig:return .25
    if time.monotonic()-_changed_at<.65:return .15
    try:
        result=bpy.ops.rbx_suite.preview(background=True)
        if result!={'FINISHED'}:_failed=sig
    except Exception as exc:_error=str(exc)[:100];_failed=sig
    _redraw_panels()
    return .25

def emission(name,color):
 mat=bpy.data.materials.new(name);mat.diffuse_color=color;mat.use_nodes=True
 bsdf=mat.node_tree.nodes.get('Principled BSDF');bsdf.inputs['Base Color'].default_value=color;bsdf.inputs['Roughness'].default_value=.75
 return mat

def uv_image(objects,path,colours):
 size=512;pixels=np.empty((size,size,4),dtype=np.float32);pixels[:]=(.055,.06,.07,1)
 # A unit tile/grid makes out-of-tile UVs explicit; fit the entire raw UV layout.
 coords=[tuple(x.uv) for o in objects for x in o.data.uv_layers.active.data] if all(o.data.uv_layers.active for o in objects) else []
 if not coords:raise ValueError('The body has no active UV map.')
 lo=np.minimum(np.min(coords,axis=0),(0,0));hi=np.maximum(np.max(coords,axis=0),(1,1));extent=max(hi-lo);pad=.04*extent;lo-=pad;extent+=2*pad
 def point(p):return tuple(np.clip(((np.array(p)-lo)/extent*(size-1)).astype(int),0,size-1))
 def line(a,b,color):
  x,y=point(a);u,v=point(b);steps=max(abs(x-u),abs(y-v),1)+1
  xs=np.linspace(x,u,steps).astype(int);ys=np.linspace(y,v,steps).astype(int);pixels[ys,xs]=color
 for v in range(math.floor(lo[1]),math.ceil(lo[1]+extent)+1):line((lo[0],v),(lo[0]+extent,v),(.18,.19,.21,1))
 for u in range(math.floor(lo[0]),math.ceil(lo[0]+extent)+1):line((u,lo[1]),(u,lo[1]+extent),(.18,.19,.21,1))
 for obj,color in zip(objects,colours):
  mesh=obj.data;uv=mesh.uv_layers.active;caps=mesh.attributes.get('rbx_generated_cap')
  for poly in mesh.polygons:
   points=[tuple(uv.data[i].uv) for i in poly.loop_indices];c=(1,.55,.08,1) if caps and caps.data[poly.index].value else color
   for a,b in zip(points,points[1:]+points[:1]):line(a,b,c)
 image=bpy.data.images.new('_RBX UV Preview',width=size,height=size,alpha=True)
 try:image.pixels.foreach_set(pixels.ravel());image.filepath_raw=str(path);image.file_format='PNG';image.save()
 finally:bpy.data.images.remove(image)

class RBXSUITE_OT_preview(bpy.types.Operator):
 bl_idname='rbx_suite.preview';bl_label='Refresh Export Preview'
 bl_description='Render a panel image of export parts; keep the body and working scene unchanged'
 background:bpy.props.BoolProperty(default=False,options={'HIDDEN'})
 def execute(self,context):
  global _icons,_folder,_job,_building,_failed,_error
  from . import avatar_parts as a
  source=a.source(context);scene=context.scene
  if _job:
   self.report({'INFO'},'A preview is already rendering');return {'CANCELLED'}
  collection=None;parts=[];private=None;objects=[];meshes=[];materials=[];owned=[];snapshot=None;started=False;proxy=None;proxy_mesh=None
  from .udim import AtlasResources,convert
  atlas_resources=AtlasResources()
  if _folder is None:_folder=tempfile.mkdtemp(prefix='roblox-avatar-preview-')
  path=Path(_folder)/(str(scene.as_pointer())+'_'+uuid.uuid4().hex+'.png')
  _building=True;requested_signature=signature(scene)
  context.window_manager.progress_begin(0,3)
  try:
   context.window_manager.progress_update(0)
   preview_source=source
   if source.mode!='OBJECT':
    if source.mode=='EDIT':source.update_from_editmode()
    proxy=source.copy();proxy_mesh=source.data.copy();proxy.data=proxy_mesh;proxy.hide_viewport=False;scene.collection.objects.link(proxy);preview_source=proxy
   collection,parts=a.build_parts(context,preview_source,True,True,False,transient=True,allow_unassigned=True)
   chosen_name=a.PARTS[int(scene.rbx_avatar_part)-1] if scene.rbx_preview_part=='ACTIVE' else scene.rbx_preview_part
   chosen=[p for p in parts if chosen_name=='ALL' or p['rbx_body_region']==chosen_name]
   if not chosen:raise ValueError('Assign faces to that body part first.')
   private=bpy.data.scenes.new('_RBX Panel Preview')
   colours=[]
   for part in chosen:
    # Evaluate on a temporary visible link in the source scene, where the rig exists.
    scene.collection.objects.link(part)
    try:
     context.view_layer.update();evaluated=part.evaluated_get(context.evaluated_depsgraph_get())
     mesh=bpy.data.meshes.new_from_object(evaluated,preserve_all_data_layers=True,depsgraph=context.evaluated_depsgraph_get());meshes.append(mesh)
    finally:scene.collection.objects.unlink(part)
    obj=bpy.data.objects.new('_RBX Preview Part',mesh);objects.append(obj);private.collection.objects.link(obj);obj.matrix_world=part.matrix_world.copy();obj['rbx_body_region']=part['rbx_body_region']
    colour=a.colour(a.PARTS.index(part['rbx_body_region'])+1);colours.append(colour)
    if scene.rbx_preview_mode!='TEXTURE':
     region=emission('_RBX Preview Region',colour if scene.rbx_preview_mode=='REGIONS' else (.3,.36,.42,1));materials.append(region)
     cap=emission('_RBX Preview Caps',(1,.42,.045,1));materials.append(cap)
     cap.node_tree.nodes.get('Principled BSDF').inputs['Emission Color'].default_value=(1,.18,.01,1)
     cap.node_tree.nodes.get('Principled BSDF').inputs['Emission Strength'].default_value=.5
     mesh.materials.clear();mesh.materials.append(region);mesh.materials.append(cap)
     caps=mesh.attributes.get('rbx_generated_cap')
     for poly in mesh.polygons:poly.material_index=1 if caps and caps.data[poly.index].value else 0
   context.window_manager.progress_update(1)
   convert(objects,scene.rbx_suite_uv,str(path.with_suffix('.fbx')),atlas_resources)
   if scene.rbx_preview_mode=='UV':uv_image(objects,path,colours)
   else:
    private.render.engine='CYCLES';private.cycles.device='CPU';private.cycles.samples=16;private.cycles.use_denoising=True
    private.render.resolution_x=512;private.render.resolution_y=512;private.render.resolution_percentage=100
    private.render.image_settings.file_format='PNG';private.render.filepath=str(path);private.render.film_transparent=False
    private.world=bpy.data.worlds.new('_RBX Preview World');owned.append(private.world);private.world.color=(.18,.18,.18)
    bounds=[obj.matrix_world@Vector(corner) for obj in objects for corner in obj.bound_box]
    lo=Vector(tuple(min(v[i] for v in bounds) for i in range(3)));hi=Vector(tuple(max(v[i] for v in bounds) for i in range(3)));center=(lo+hi)/2;radius=max((hi-lo).length,.01)
    yaw=math.radians(scene.rbx_preview_yaw);pitch=math.radians(scene.rbx_preview_pitch)
    direction=Vector((math.sin(yaw)*math.cos(pitch),-math.cos(yaw)*math.cos(pitch),math.sin(pitch)))
    data=bpy.data.cameras.new('_RBX Preview Camera');owned.append(data);cam=bpy.data.objects.new('_RBX Preview Camera',data);objects.append(cam);private.collection.objects.link(cam);private.camera=cam
    cam.location=center+direction*radius*2;cam.rotation_euler=(center-cam.location).to_track_quat('-Z','Y').to_euler();data.type='ORTHO';data.ortho_scale=radius*1.12;data.clip_end=radius*10
    for offset,power in [((1,-2,3),80),((-2,-1,1),40)]:
     data=bpy.data.lights.new('_RBX Preview Light','AREA');owned.append(data);data.energy=power*radius*radius;data.shape='DISK';data.size=radius*2
     lamp=bpy.data.objects.new('_RBX Preview Light',data);objects.append(lamp);private.collection.objects.link(lamp);lamp.location=center+Vector(offset)*radius;lamp.rotation_euler=(center-lamp.location).to_track_quat('-Z','Y').to_euler()
    private.frame_set(scene.frame_current,subframe=scene.frame_subframe)
    # Render in a hidden worker: preserve the user's Render Result as well as
    # their scene. Writing a library does not save or replace their blend file.
    snapshot=path.with_suffix('.blend')
    bpy.data.libraries.write(str(snapshot),{private},path_remap='ABSOLUTE')
    worker=Path(__file__).with_name('preview_worker.py')
    options={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
    context.window_manager.progress_update(2)
    command=[bpy.app.binary_path,'--background','--factory-startup','--disable-autoexec',str(snapshot),'--python-exit-code','1','--python',str(worker)]
    if self.background:
     logpath=path.with_suffix('.log');log=logpath.open('wb')
     try:process=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,**options)
     except Exception:log.close();raise
     _job={'process':process,'scene':scene.name,'path':path,'signature':requested_signature,'snapshot':snapshot,'log':log,'logpath':logpath,'files':list(atlas_resources.files),'started':time.monotonic()}
     started=True;_failed=None;_error='';return {'FINISHED'}
    result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=120,**options)
    snapshot.unlink(missing_ok=True)
    if result.returncode or not path.is_file():
     print(result.stdout.decode('utf8',errors='replace'))
     raise RuntimeError('Preview rendering failed. Details are in the Blender console.')
   publish(scene,path,requested_signature)
   return {'FINISHED'}
  except subprocess.TimeoutExpired:
   self.report({'ERROR'},'Preview took too long. Try one part or UV Layout.');return {'CANCELLED'}
  except Exception as exc:
   _error=str(exc)[:100]
   if self.background:print('Roblox preview:',exc)
   else:self.report({'ERROR'},str(exc))
   return {'CANCELLED'}
  finally:
   context.window_manager.progress_end()
   if snapshot is not None and not started:snapshot.unlink(missing_ok=True)
   for obj in objects:bpy.data.objects.remove(obj,do_unlink=True)
   a._remove_generated(collection,parts)
   if proxy:bpy.data.objects.remove(proxy,do_unlink=True)
   if proxy_mesh and proxy_mesh.users==0:bpy.data.meshes.remove(proxy_mesh)
   if private:bpy.data.scenes.remove(private)
   for mesh in meshes:
    if mesh.users==0:bpy.data.meshes.remove(mesh)
   for mat in materials:
    if mat.users==0:bpy.data.materials.remove(mat)
   for data in owned:
    if data.users==0:
     store=bpy.data.worlds if isinstance(data,bpy.types.World) else bpy.data.cameras if isinstance(data,bpy.types.Camera) else bpy.data.lights
     store.remove(data)
   atlas_resources.close(failed=not started)
   if not started:
    for folder in {p.parent for p in atlas_resources.files}:
     try:folder.rmdir()
     except OSError:pass
   context.view_layer.update()
   _building=False

def register():
 from .avatar_parts import PARTS
 bpy.types.Scene.rbx_preview_part=bpy.props.EnumProperty(name='Preview Part',items=[('ALL','All Body Parts',''),('ACTIVE','Selected Body Part','Use the highlighted assignment row')]+[(n,n,'') for n in PARTS])
 bpy.types.Scene.rbx_preview_mode=bpy.props.EnumProperty(name='Preview View',items=[('REGIONS','Regions + Caps','Part colours; generated caps are orange'),('CAPS','Caps','Grey surfaces; generated caps are orange'),('TEXTURE','Texture','Original material appearance'),('UV','UV Layout','Active UVs, coloured by region; cap edges are orange')])
 bpy.types.Scene.rbx_preview_yaw=bpy.props.FloatProperty(name='Turn',default=25,min=-180,max=180)
 bpy.types.Scene.rbx_preview_pitch=bpy.props.FloatProperty(name='Tilt',default=12,min=-89,max=89)
 bpy.types.Scene.rbx_preview_auto=bpy.props.BoolProperty(name='Auto Refresh',default=True,description='Update the panel in a hidden background worker after edits settle, including face and weight editing')
 bpy.utils.register_class(RBXSUITE_OT_preview)
 if source_changed not in bpy.app.handlers.depsgraph_update_post:bpy.app.handlers.depsgraph_update_post.append(source_changed)
 if not bpy.app.background:bpy.app.timers.register(tick,first_interval=.25,persistent=True)
def unregister():
 clear()
 if bpy.app.timers.is_registered(tick):bpy.app.timers.unregister(tick)
 if source_changed in bpy.app.handlers.depsgraph_update_post:bpy.app.handlers.depsgraph_update_post.remove(source_changed)
 if getattr(RBXSUITE_OT_preview,'is_registered',False):bpy.utils.unregister_class(RBXSUITE_OT_preview)
 for n in ('part','mode','yaw','pitch','auto'):
  if hasattr(bpy.types.Scene,'rbx_preview_'+n):delattr(bpy.types.Scene,'rbx_preview_'+n)
