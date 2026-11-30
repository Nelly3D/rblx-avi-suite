"""Export-only UV conversion and disk-backed UDIM image atlases."""
import bpy,math,re
from pathlib import Path
import numpy as np

class AtlasResources:
    def __init__(self):self.materials=[];self.images=[];self.files=[]
    def close(self,failed=False):
        for material in self.materials:
            if material.users<=int(material.use_fake_user):bpy.data.materials.remove(material)
        for image in self.images:
            if image.users==0:bpy.data.images.remove(image)
        if failed:
            for p in self.files:
                if p.exists():p.unlink()

def face_tile(mesh,poly,uv):
    values=[uv.data[i].uv for i in poly.loop_indices]
    u=math.floor(sum(p.x for p in values)/len(values)+1e-7)
    v=math.floor(sum(p.y for p in values)/len(values)+1e-7)
    if any(p.x<u-1e-5 or p.x>u+1+1e-5 or p.y<v-1e-5 or p.y>v+1+1e-5 for p in values):
        raise ValueError('A face crosses UDIM tile boundaries. Split its UVs at tile borders first.')
    if u<0 or u>9 or v<0:raise ValueError('UDIM UVs must use positive tiles, with U between 0 and 10.')
    return (u,v)

def tile_path(image,tile):
    path=bpy.path.abspath(image.filepath,library=image.library)
    if '<UDIM>' in path:return Path(path.replace('<UDIM>',str(tile)))
    u=(tile-1001)%10+1;v=(tile-1001)//10+1
    if '<UVTILE>' in path:return Path(path.replace('<UVTILE>',f'u{u}_v{v}'))
    base=Path(path)
    return base.with_name(re.sub(r'(?<!\d)1\d{3}(?!\d)',str(tile),base.name,count=1))

def image_pixels(image,tile,resources,max_cell=2048):
    if image.source=='TILED':
        path=tile_path(image,1001+tile[0]+10*tile[1])
        if not path.is_file():raise ValueError('Save/unpack the UDIM tiles to disk first. Missing: '+str(path))
        if image.is_dirty:raise ValueError('Save painted UDIM changes before exporting: '+image.name)
        loaded=bpy.data.images.load(str(path),check_existing=False);resources.images.append(loaded)
        loaded.colorspace_settings.name=image.colorspace_settings.name
    else:loaded=image
    w,h=loaded.size
    if not w or not h:raise ValueError('Image is unavailable: '+image.name)
    if max(w,h)>max_cell:
        if loaded==image:
            loaded=image.copy();resources.images.append(loaded)
        factor=max_cell/max(w,h);loaded.scale(max(1,int(w*factor)),max(1,int(h*factor)));w,h=loaded.size
    pixels=np.empty(w*h*4,dtype=np.float32);loaded.pixels.foreach_get(pixels)
    return pixels.reshape(h,w,4),w,h

def used_nodes(material):
    """Only inspect the graph feeding the active material output."""
    if not material.use_nodes:return set()
    roots=[n for n in material.node_tree.nodes if n.type=='OUTPUT_MATERIAL' and n.is_active_output]
    result=set();pending=list(roots)
    while pending:
        node=pending.pop()
        if node in result:continue
        result.add(node)
        pending.extend(link.from_node for socket in node.inputs for link in socket.links)
    return result

def upstream(socket,material,allow_mapping=True):
    """Resolve transparent coordinate wiring, rejecting actual transforms."""
    seen=set()
    while socket.is_linked:
        link=socket.links[0];node=link.from_node;output=link.from_socket
        if node in seen:raise ValueError('Cyclic texture coordinates: '+material.name)
        seen.add(node)
        if node.type=='REROUTE':socket=node.inputs[0];continue
        if allow_mapping and node.type=='MAPPING':
            identity=node.vector_type in {'POINT','VECTOR','TEXTURE'}
            for name,expected in [('Location',(0,0,0)),('Rotation',(0,0,0)),('Scale',(1,1,1))]:
                value=node.inputs[name]
                identity=identity and not value.is_linked and all(abs(a-b)<1e-8 for a,b in zip(value.default_value,expected))
            animation=material.node_tree.animation_data
            if animation and (animation.action or animation.drivers or animation.nla_tracks):identity=False
            if not identity:
                raise ValueError('Atlas cannot preserve transformed/animated Mapping node "'+node.name+'" in '+material.name+'. Bake its textures first.')
            socket=node.inputs['Vector'];continue
        return output
    return None

def prepare_material(material,parts,original):
    nodes=used_nodes(material)
    for node in nodes:
        if node.type in {'GROUP','TEX_NOISE','TEX_VORONOI','TEX_WAVE','TEX_BRICK','TEX_GRADIENT','TEX_CHECKER','TEX_ENVIRONMENT'}:
            raise ValueError('Atlas requires baked image textures for node "'+node.name+'" in '+original.name)
        if node.type!='TEX_IMAGE' or not node.image:continue
        if node.projection!='FLAT':raise ValueError('Atlas requires flat UV image projection: '+original.name)
        vector=node.inputs['Vector']
        if vector.is_linked:
            resolved=upstream(vector,material)
            if resolved is None or not (resolved.node.type=='UVMAP' or resolved.node.type=='TEX_COORD' and resolved.name=='UV'):
                raise ValueError('Atlas requires UV coordinates for image "'+node.name+'" in '+original.name)
            if resolved.node.type=='UVMAP' and any(resolved.node.uv_map not in ('',o.data.uv_layers.active.name) for o in parts if original in o.data.materials[:]):
                raise ValueError('Image uses a different UV map: '+original.name)
            material.node_tree.links.new(resolved,vector)
    # Native FBX shader discovery also needs direct links on colour/normal routes.
    for link in list(material.node_tree.links):
        if link.from_node.type=='REROUTE' and link.to_node in nodes:
            resolved=upstream(link.to_socket,material,allow_mapping=False)
            if resolved is not None:material.node_tree.links.new(resolved,link.to_socket)
    return used_nodes(material)

def body_type(obj):
    name=obj.get('rbx_body_region') or obj.get('rbx_export_name','').removesuffix('_Geo')
    if name=='Head':return 'Head'
    if name in ('UpperTorso','LowerTorso'):return 'Torso'
    for side in ('Left','Right'):
        if name.startswith(side):return side+('Arm' if any(token in name for token in ('Arm','Hand')) else 'Leg')
    raise ValueError('Cannot identify the body type of '+obj.name)

def single_images(parts,filepath,resources):
    import shutil
    groups={}
    for obj in parts:groups.setdefault(body_type(obj),[]).append(obj)
    folder=Path(filepath).with_suffix('.fbm')
    for kind,objects in groups.items():
        tiles=set()
        for obj in objects:
            uv=obj.data.uv_layers.active
            if not uv:raise ValueError('No active UV map on '+obj.name)
            caps=obj.data.attributes.get('rbx_generated_cap')
            for poly in obj.data.polygons:
                if not caps or not caps.data[poly.index].value:tiles.add(face_tile(obj.data,poly,uv))
        if len(tiles)!=1:
            raise ValueError(kind+' uses multiple UV tiles. Single Image per Body Type needs one tile for each head/torso/limb; use Atlas for multi-tile parts.')
        tile=next(iter(tiles));materials={m for obj in objects for m in obj.data.materials if m};copies={};images={}
        for original in materials:
            clone=original.copy();resources.materials.append(clone);copies[original]=clone
            clone.name=kind+'_Material' if len(materials)==1 else kind+'_'+original.name
            if not clone.use_nodes:continue
            for node in prepare_material(clone,objects,original):
                if node.type!='TEX_IMAGE' or not node.image or node.image.source!='TILED':continue
                image=node.image
                if image.is_dirty:raise ValueError('Save painted UDIM changes before exporting: '+image.name)
                if image not in images:
                    source=tile_path(image,1001+tile[0]+10*tile[1])
                    if not source.is_file():raise ValueError('Save/unpack the UDIM tiles first. Missing: '+str(source))
                    folder.mkdir(parents=True,exist_ok=True)
                    raw=re.sub(r'\.\d{3}$','',image.name).replace('<UDIM>','').replace('<UVTILE>','')
                    safe=re.sub(r'[^A-Za-z0-9_.-]+','_',Path(raw).stem.rstrip('._- ')) or 'Texture'
                    destination=folder/(kind+'_'+safe+source.suffix);number=1
                    while destination.exists() and destination.read_bytes()!=source.read_bytes():
                        destination=folder/(kind+'_'+safe+f'_{number}'+source.suffix);number+=1
                    if not destination.exists():shutil.copyfile(source,destination);resources.files.append(destination)
                    loaded=bpy.data.images.load(str(destination),check_existing=False);resources.images.append(loaded)
                    loaded.colorspace_settings.name=image.colorspace_settings.name;images[image]=loaded
                node.image=images[image]
        for obj in objects:
            for slot in obj.material_slots:
                if slot.material in copies:slot.material=copies[slot.material]
            uv=obj.data.uv_layers.active
            for layer in list(obj.data.uv_layers):
                if layer!=uv:obj.data.uv_layers.remove(layer)
            uv.active_render=True;obj.data.uv_layers.active_index=0
            for value in uv.data:value.uv=(value.uv.x-tile[0],value.uv.y-tile[1])
            if any(c< -1e-5 or c>1+1e-5 for value in uv.data for c in value.uv):
                raise ValueError('A cap or surface UV lies outside the '+kind+' tile.')

def colour_only_materials(parts,resources):
    """Private per-body materials: body/limbs export only base colour."""
    copies={}
    for obj in parts:
        if body_type(obj)=='Head':continue
        for slot in obj.material_slots:
            original=slot.material
            if not original:continue
            if original not in copies:
                clone=original.copy();clone.name=original.name+' Body Color';resources.materials.append(clone);copies[original]=clone
                if clone.use_nodes:
                    tree=clone.node_tree
                    shaders=[n for n in tree.nodes if n.type=='BSDF_PRINCIPLED']
                    active=used_nodes(clone)
                    for node in shaders:
                        for socket in node.inputs:
                            if socket.name=='Base Color':continue
                            for link in list(socket.links):tree.links.remove(link)
                        for name,value in [('Metallic',0.),('Roughness',.5),('Alpha',1.)]:
                            if name in node.inputs:node.inputs[name].default_value=value
                    used=used_nodes(clone)
                    for node in list(tree.nodes):
                        if node not in used and node.type not in ('OUTPUT_MATERIAL',):tree.nodes.remove(node)
            slot.material=copies[original]

def retain_assigned_materials(parts):
    """Keep only each part's used slots, without changing material data or UVs."""
    for obj in parts:
        mesh=obj.data
        slots=[slot.material for slot in obj.material_slots]
        indices=[poly.material_index for poly in mesh.polygons]
        used=sorted({index for index in indices if index<len(slots)})
        mapping={old:new for new,old in enumerate(used)}
        mesh.materials.clear()
        for old in used:mesh.materials.append(slots[old])
        for slot in obj.material_slots:slot.link='DATA'
        for poly,old in zip(mesh.polygons,indices):poly.material_index=mapping.get(old,0)


def convert(parts,mode,filepath,resources):
    if mode=='KEEP':
        retain_assigned_materials(parts)
        return
    colour_only_materials(parts,resources)
    if mode=='SINGLE':return single_images(parts,filepath,resources)
    tiles=set();faces=[]
    for obj in parts:
        mesh=obj.data;uv=mesh.uv_layers.active
        if not uv:raise ValueError(obj.name+' has no active UV map.')
        # Only the exported active map is converted; cages are never passed here.
        for layer in list(mesh.uv_layers):
            if layer!=uv:mesh.uv_layers.remove(layer)
        mesh.uv_layers.active_index=0;uv.active_render=True
        for poly in mesh.polygons:
            tile=face_tile(mesh,poly,uv);tiles.add(tile);faces.append((mesh,poly.index,tile))
    tiles=sorted(tiles,key=lambda t:(t[1],t[0]));side=math.ceil(math.sqrt(len(tiles)))
    cells={t:(i%side,i//side) for i,t in enumerate(tiles)}
    if mode=='ATLAS':
        folder=Path(filepath).with_suffix('.fbm')
        mats={m for obj in parts for m in obj.data.materials if m}
        mat_tiles={m:set() for m in mats}
        for mesh,index,tile in faces:
            poly=mesh.polygons[index]
            if poly.material_index<len(mesh.materials) and mesh.materials[poly.material_index]:mat_tiles[mesh.materials[poly.material_index]].add(tile)
        image_tiles={}
        for mat in mats:
            if mat.use_nodes:
                for node in used_nodes(mat):
                    if node.type=='TEX_IMAGE' and node.image:image_tiles.setdefault(node.image,set()).update(mat_tiles[mat])
        copies={};images={}
        for mat in mats:
            clone=mat.copy();resources.materials.append(clone);copies[mat]=clone
            if not clone.use_nodes:continue
            for node in prepare_material(clone,parts,mat):
                if node.type!='TEX_IMAGE' or not node.image:continue
                image=node.image
                if image not in images:
                    used=sorted(image_tiles[image],key=lambda t:(t[1],t[0]))
                    if not used:continue
                    loaded=[]
                    for tile in used:loaded.append(image_pixels(image,tile,resources,max_cell=max(1,2048//side)))
                    w,h=loaded[0][1:]
                    if any((iw,ih)!=(w,h) for _,iw,ih in loaded):raise ValueError('Atlas tiles must have equal dimensions: '+image.name)
                    if max(w*side,h*side)>16384:raise ValueError('Atlas would exceed 16384 pixels. Reduce tile resolution before exporting.')
                    out=np.zeros((h*side,w*side,4),dtype=np.float32)
                    for tile,(pixels,_,_) in zip(used,loaded):
                        x,y=cells[tile];out[y*h:(y+1)*h,x*w:(x+1)*w]=pixels
                    atlas=bpy.data.images.new('_RBX Atlas '+image.name,width=w*side,height=h*side,alpha=True)
                    resources.images.append(atlas);atlas.colorspace_settings.name=image.colorspace_settings.name
                    atlas.pixels.foreach_set(out.ravel());atlas.update()
                    folder.mkdir(parents=True,exist_ok=True)
                    safe=re.sub(r'[^A-Za-z0-9_.-]+','_',image.name)
                    path=folder/(safe+'_atlas.png');index=1
                    while path.exists():path=folder/(safe+f'_atlas_{index}.png');index+=1
                    atlas.filepath_raw=str(path);atlas.file_format='PNG';atlas.save()
                    resources.files.append(path);images[image]=atlas
                if image in images:node.image=images[image];node.extension='EXTEND'
        for obj in parts:
            for slot in obj.material_slots:
                if slot.material in copies:slot.material=copies[slot.material]
    for mesh,index,tile in faces:
        uv=mesh.uv_layers.active
        x,y=cells[tile] if mode=='ATLAS' else (0,0)
        for i in mesh.polygons[index].loop_indices:
            p=uv.data[i].uv.copy();uv.data[i].uv=((p.x-tile[0]+x)/side,(p.y-tile[1]+y)/side) if mode=='ATLAS' else (p.x-tile[0],p.y-tile[1])
