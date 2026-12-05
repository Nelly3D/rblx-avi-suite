"""Export-only UV conversion: keep UVs, or one UDIM tile image per body type."""
import bpy,math,re
from collections import Counter
from pathlib import Path

class ExportResources:
    def __init__(self):self.materials=[];self.images=[];self.files=[];self.warnings=[]
    def close(self,failed=False):
        for material in self.materials:
            if material.users<=int(material.use_fake_user):bpy.data.materials.remove(material)
        for image in self.images:
            if image.users==0:bpy.data.images.remove(image)
        if failed:
            for p in self.files:
                if p.exists():p.unlink()

def face_tile(mesh,poly,uv):
    """The tile holding the face's centre, and whether the face leaves it."""
    values=[uv.data[i].uv for i in poly.loop_indices]
    u=math.floor(sum(p.x for p in values)/len(values)+1e-7)
    v=math.floor(sum(p.y for p in values)/len(values)+1e-7)
    crosses=any(p.x<u-1e-5 or p.x>u+1+1e-5 or p.y<v-1e-5 or p.y>v+1+1e-5 for p in values)
    return (u,v),crosses

def tile_path(image,tile):
    path=bpy.path.abspath(image.filepath,library=image.library)
    if '<UDIM>' in path:return Path(path.replace('<UDIM>',str(tile)))
    u=(tile-1001)%10+1;v=(tile-1001)//10+1
    if '<UVTILE>' in path:return Path(path.replace('<UVTILE>',f'u{u}_v{v}'))
    base=Path(path)
    return base.with_name(re.sub(r'(?<!\d)1\d{3}(?!\d)',str(tile),base.name,count=1))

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
                raise ValueError('UDIM Workflow cannot preserve transformed/animated Mapping node "'+node.name+'" in '+material.name+'. Bake its textures first.')
            socket=node.inputs['Vector'];continue
        return output
    return None

def prepare_material(material,parts,original,warnings=None):
    # Texture wiring the FBX can't carry is reported and left as it is; it
    # never stops the geometry from exporting.
    warn=(warnings.append if warnings is not None else print)
    nodes=used_nodes(material)
    for node in nodes:
        if node.type!='TEX_IMAGE' or not node.image:continue
        if node.projection!='FLAT':warn('Image "%s" in %s uses %s projection; the FBX keeps only plain UV mapping'%(node.name,original.name,node.projection.title()));continue
        vector=node.inputs['Vector']
        if vector.is_linked:
            try:resolved=upstream(vector,material)
            except ValueError as exc:warn(str(exc).replace(' Bake its textures first.',' The FBX keeps the untransformed texture.'));continue
            if resolved is None or not (resolved.node.type=='UVMAP' or resolved.node.type=='TEX_COORD' and resolved.name=='UV'):
                warn('Image "%s" in %s is not driven by UV coordinates; the FBX uses the main UV map'%(node.name,original.name));continue
            if resolved.node.type=='UVMAP' and any(resolved.node.uv_map not in ('',o.data.uv_layers.active.name) for o in parts if original in o.data.materials[:]):
                warn('Image "%s" in %s uses UV map "%s"; the FBX uses the main UV map'%(node.name,original.name,resolved.node.uv_map));continue
            material.node_tree.links.new(resolved,vector)
    # Native FBX shader discovery also needs direct links on colour/normal routes.
    for link in list(material.node_tree.links):
        if link.from_node.type=='REROUTE' and link.to_node in nodes:
            try:resolved=upstream(link.to_socket,material,allow_mapping=False)
            except ValueError:continue
            if resolved is not None:material.node_tree.links.new(resolved,link.to_socket)
    return used_nodes(material)

def tile_dependent(material):
    """True when moving a face by whole UV tiles would change its pixels."""
    if not material or not material.use_nodes:return False
    pending=[material.node_tree];seen=set()
    while pending:
        tree=pending.pop()
        if tree in seen:continue
        seen.add(tree)
        for node in tree.nodes:
            if node.type=='GROUP' and node.node_tree:pending.append(node.node_tree)
            elif node.type=='TEX_IMAGE' and node.image and (node.image.source=='TILED' or node.extension!='REPEAT'):return True
    return False

def body_type(obj):
    name=obj.get('rbx_body_region') or obj.get('rbx_export_name','').removesuffix('_Geo')
    if name=='Head':return 'Head'
    if name in ('UpperTorso','LowerTorso'):return 'Torso'
    for side in ('Left','Right'):
        if name.startswith(side):return side+('Arm' if any(token in name for token in ('Arm','Hand')) else 'Leg')
    raise ValueError('Cannot identify the body type of '+obj.name)

def single_images(parts,filepath,resources):
    groups={}
    for obj in parts:groups.setdefault(body_type(obj),[]).append(obj)
    for kind,objects in groups.items():
        tiles=Counter();face_tiles={};cap_faces={};memo={}
        def dependent(obj,poly):
            material=obj.data.materials[poly.material_index] if poly.material_index<len(obj.data.materials) else None
            if material not in memo:memo[material]=tile_dependent(material)
            return memo[material]
        for obj in objects:
            uv=obj.data.uv_layers.active
            if not uv:face_tiles[obj]=None;resources.warnings.append(obj.name+' has no UV map');continue
            caps=obj.data.attributes.get('rbx_generated_cap')
            own=face_tiles[obj]=[];cap=cap_faces[obj]=[]
            for poly in obj.data.polygons:
                own.append(face_tile(obj.data,poly,uv));cap.append(bool(caps and caps.data[poly.index].value))
                if not cap[-1]:tiles[own[-1][0]]+=1
        tile=tiles.most_common(1)[0][0] if tiles else (0,0);number=1001+tile[0]+10*tile[1]
        # Where a face sits only matters when its material picks an image by
        # tile (UDIM) or doesn't repeat. Otherwise it shows the same pixels one
        # whole tile over, so it is moved next to the rest of its body part.
        for obj in objects:
            if face_tiles[obj] is None:continue
            for poly,(own,crosses),cap in zip(obj.data.polygons,face_tiles[obj],cap_faces[obj]):
                # Caps sit hidden inside the joints and keep their own tile.
                if cap or (own==tile and not crosses) or not dependent(obj,poly):continue
                material=obj.data.materials[poly.material_index]
                if crosses:
                    raise ValueError('A face of %s crosses a UV tile border, and material "%s" uses a UDIM or non-repeating image. Split its UVs at the tile border.'%(obj.name,material.name))
                raise ValueError('%s has faces in UV tile %d and %d, and material "%s" changes with the tile. UDIM Workflow needs one tile for each head/torso/limb.'%(kind,number,1001+own[0]+10*own[1],material.name))
        materials={m for obj in objects for m in obj.data.materials if m};copies={};images={}
        for original in materials:
            clone=original.copy();resources.materials.append(clone);copies[original]=clone
            clone.name=kind+'_Material' if len(materials)==1 else kind+'_'+original.name
            if not clone.use_nodes:continue
            for node in prepare_material(clone,objects,original,resources.warnings):
                if node.type!='TEX_IMAGE' or not node.image or node.image.source!='TILED':continue
                image=node.image
                if image not in images:
                    if image.is_dirty:resources.warnings.append('UDIM image "%s" has unsaved paint; the export uses its saved tile files'%image.name)
                    source=tile_path(image,number)
                    if tile[0]<0 or tile[0]>9 or tile[1]<0 or not source.is_file():
                        resources.warnings.append('UDIM tile %d of "%s" is not on disk, so %s exports without it'%(number,image.name,kind));images[image]=None;continue
                    # Point the FBX at the original tile file, never a copy.
                    loaded=bpy.data.images.load(str(source.resolve()),check_existing=False);resources.images.append(loaded)
                    loaded.colorspace_settings.name=image.colorspace_settings.name;images[image]=loaded
                if images[image] is not None:node.image=images[image]
        for obj in objects:
            for slot in obj.material_slots:
                if slot.material in copies:slot.material=copies[slot.material]
            uv=obj.data.uv_layers.active
            if not uv:continue
            for layer in list(obj.data.uv_layers):
                if layer!=uv:obj.data.uv_layers.remove(layer)
            uv.active_render=True;obj.data.uv_layers.active_index=0
            for poly,(own,crosses),cap in zip(obj.data.polygons,face_tiles[obj],cap_faces[obj]):
                u,v=tile if dependent(obj,poly) and not cap else own
                for index in poly.loop_indices:
                    value=uv.data[index];value.uv=(value.uv.x-u,value.uv.y-v)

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
    single_images(parts,filepath,resources)
