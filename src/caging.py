"""Guide-driven cage fitting that keeps the Roblox template's topology and UVs.

You place guides (cage_guides.py) on the body by region; Fit Cage pins them and
fills in the rest of the cage. Works without a rig or body part assignment.
"""
import bpy,json
from mathutils import Vector,Matrix
from mathutils.bvhtree import BVHTree
from bpy.props import PointerProperty,CollectionProperty,StringProperty,FloatProperty,BoolProperty
from . import avatar_parts as a
from . import cage_guides as cg
from .attachments import templates


def cage_body(scene):
    body = scene.rbx_cage_body or scene.rbx_avatar_source
    return body if body and body.name in scene.objects else None


def fitted_wire(scene):
    return next((obj for obj in scene.objects if obj.get('_rbx_cage_fitted_wire')), None)


def applied_wire(scene):
    return next((obj for obj in scene.objects if obj.get('_rbx_cage_applied_wire')), None)


def previews(scene):
    return [o for o in scene.objects if o.get('_rbx_cage_preview') and o.get('rbx_cage_part')]


def delete_mesh_object(obj):
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if not mesh.users:
        bpy.data.meshes.remove(mesh)


def shared_wire_data(parts):
    from mathutils.kdtree import KDTree

    source = templates()['cages']
    entries = [(part, vertex) for part in parts for vertex in part.data.vertices]
    tree = KDTree(len(entries))
    positions = [source[part['rbx_cage_name']]['vertices'][vertex.index] for part, vertex in entries]
    for i, position in enumerate(positions):
        tree.insert(position, i)
    tree.balance()

    coords, groups, mapping, members = [], {}, {}, {}
    for i, (part, vertex) in enumerate(entries):
        if i in members:
            continue
        matches = [j for _, j, _ in tree.find_range(positions[i], 1e-5)
                   if entries[j][0] != part and j not in members]
        indices = [i]+matches
        index = len(coords)
        coords.append(sum((entries[j][1].co for j in indices), Vector())/len(indices))
        influences = {}
        for j in indices:
            obj, point = entries[j]
            members[j] = index
            for weight in point.groups:
                name = obj.vertex_groups[weight.group].name
                influences[name] = influences.get(name,0)+weight.weight
        strongest = sorted(influences.items(),key=lambda pair:pair[1],reverse=True)[:4]
        total = sum(weight for _,weight in strongest)
        for name, weight in strongest:
            if total>0:
                groups.setdefault(name, []).append((index,weight/total))
    for i, (part, _) in enumerate(entries):
        mapping.setdefault(part['rbx_cage_part'], []).append(members[i])
    faces = [tuple(mapping[part['rbx_cage_part']][i] for i in face.vertices)
             for part in parts for face in part.data.polygons]
    return coords, faces, groups, mapping



def guide_points_on_wire(context, wire, mapping):
    """Wire vertex index -> guide position, for every guide point."""
    guides = cg.guide_object(context.scene, cage_body(context.scene))
    if not guides:
        return {}
    pins = cg.read_points(guides)
    welded = cg.template()[3]
    targets = {}
    for part, indices in mapping.items():
        for k, index in enumerate(indices):
            point = pins.get(welded[part][k])
            if point is not None:
                targets[index] = point
    return targets


def pin_guides(context, wire, mapping):
    """Put guide points exactly on their guides in the displayed pose."""
    rig = wire.parent
    for index, point in guide_points_on_wire(context, wire, mapping).items():
        vertex = wire.data.vertices[index]
        matrix = wire.matrix_world.copy()
        if rig and rig.data.pose_position!='REST' and vertex.groups:
            matrix = matrix @ skin_matrix({wire.vertex_groups[g.group].name:g.weight for g in vertex.groups}, rig)
        vertex.co = matrix.inverted_safe() @ point
    wire.data.update()


def join_preview(context, parts):
    scene = context.scene
    coords, faces, groups, mapping = shared_wire_data(parts)
    mesh = bpy.data.meshes.new('Avatar Cage')
    mesh.from_pydata(coords, [], faces)
    mesh.shade_smooth()
    obj = bpy.data.objects.new('Avatar Cage', mesh)
    scene.collection.objects.link(obj)
    obj['_rbx_cage_preview'] = True
    obj['_rbx_cage_fitted_wire'] = json.dumps(mapping)
    obj.parent = parts[0].parent
    obj.display_type = 'SOLID'
    obj.show_in_front = False
    obj.hide_render = True
    obj.lock_location = obj.lock_rotation = obj.lock_scale = (True, True, True)
    for name, weights in groups.items():
        group = obj.vertex_groups.new(name=name)
        for index, weight in weights:
            group.add([index], weight, 'REPLACE')
    if obj.parent:
        mod = obj.modifiers.new('Armature','ARMATURE')
        mod.object = obj.parent
    context.view_layer.update()
    pin_guides(context, obj, mapping)
    for part in parts:
        part.hide_set(True)
    return obj


def sync_wire(scene, parts):
    wire = fitted_wire(scene)
    if not wire:
        return
    mapping = json.loads(wire['_rbx_cage_fitted_wire'])
    # Older previews stored a contiguous slice for each part.
    if isinstance(mapping, list):
        mapping = {part: list(range(offset, offset+count)) for part,offset,count in mapping}
    by_part = {o['rbx_cage_part']: o for o in parts}
    expected = [tuple(indices[i] for i in face.vertices) for part,indices in mapping.items()
                for face in by_part[part].data.polygons]
    count = len({i for indices in mapping.values() for i in indices})
    if len(wire.data.vertices)!=count or [tuple(f.vertices) for f in wire.data.polygons]!=expected:
        raise ValueError('Avatar cage topology changed. Undo added or deleted geometry before applying')
    for part, indices in mapping.items():
        obj = by_part[part]
        obj.vertex_groups.clear()
        for vertex, index in zip(obj.data.vertices, indices):
            point = wire.data.vertices[index]
            vertex.co = point.co
            for weight in point.groups:
                name = wire.vertex_groups[weight.group].name
                group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
                group.add([vertex.index],weight.weight,'REPLACE')
        obj.data.update()


def cage_name(obj):return obj.get('rbx_cage_name') or (obj.name if obj.name.endswith('_OuterCage') else '')
def actual_cages(scene,rig):return [o for o in scene.objects if cage_name(o) and not o.get('_rbx_cage_preview') and (not a._related_rigs(o) or rig in a._related_rigs(o))]
def discard(scene):
    wire=fitted_wire(scene)
    if wire:delete_mesh_object(wire)
    for obj in previews(scene):delete_mesh_object(obj)
    result=applied_wire(scene)
    if result:result.hide_set(False)
    saved=json.loads(scene.get('_rbx_cage_hidden','{}'))
    for name,hidden in saved.items():
        obj=bpy.data.objects.get(name)
        if obj:obj.hide_set(hidden)
    if '_rbx_cage_hidden' in scene:del scene['_rbx_cage_hidden']

def weights(mesh,body,rig,tri,point,coords,part):
    ia,ib,ic=tri;va,vb,vc=(coords[i] for i in tri);v0=vb-va;v1=vc-va;v2=point-va
    d00=v0.dot(v0);d01=v0.dot(v1);d11=v1.dot(v1);d20=v2.dot(v0);d21=v2.dot(v1);den=d00*d11-d01*d01
    vbary=(d11*d20-d01*d21)/den if abs(den)>1e-20 else 0;wc=(d00*d21-d01*d20)/den if abs(den)>1e-20 else 0
    values=[max(0,1-vbary-wc),max(0,vbary),max(0,wc)];total=sum(values);values=[v/total for v in values];result={}
    for index,amount in zip(tri,values):
        for g in mesh.vertices[index].groups:
            name=body.vertex_groups[g.group].name
            if name in rig.data.bones and rig.data.bones[name].use_deform and not name.startswith('RBC_'):result[name]=result.get(name,0)+g.weight*amount
    if not result:
        name=('HeadBase' if 'HeadBase' in rig.data.bones else 'Head') if part=='Head' else part
        if name not in rig.data.bones:raise ValueError('No skin weights or matching reference bone for '+part)
        result={name:1.}
    top=sorted(result.items(),key=lambda item:item[1],reverse=True)[:4];total=sum(v for _,v in top)
    return {n:v/total for n,v in top}

def skin_matrix(groups,rig):
    skin=Matrix(((0,0,0,0),)*4)
    for name,weight in groups.items():
        transform=rig.pose.bones[name].matrix@rig.data.bones[name].matrix_local.inverted_safe()
        for i in range(4):
            for j in range(4):skin[i][j]+=transform[i][j]*weight
    return skin

def skin_to_rest(point,groups,rig):
    local = rig.matrix_world.inverted_safe()@point
    if rig.data.pose_position=='REST':
        return local
    return skin_matrix(groups,rig).inverted_safe()@local


def build_preview(context):
    """Fit the cage from the guides and make one preview object per body part."""
    scene=context.scene;body=cage_body(scene);rig=scene.rbc_armature
    rig=rig if rig and rig.type=='ARMATURE' else None
    if not body:raise ValueError('Choose the body mesh in Caging')
    guides=cg.guide_object(scene,body)
    if not guides or not cg.read_points(guides):raise ValueError('Add guides first')
    if bpy.context.object and bpy.context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    context.view_layer.update()
    points,surface=cg.fit(context,body,guides,hug=scene.rbx_cage_hug)
    built=[]
    try:
        welded=cg.template()[3];source=templates()['cages']
        for part in a.PARTS:
            cage=source[part+'_OuterCage']
            vertices=[];groups=[]
            for i in welded[part]:
                point=points[i]
                if rig:
                    _,_,index=surface.nearest(point)
                    skin=weights(surface.mesh,body,rig,surface.triangles[index],point,surface.coords,part)
                    vertices.append(skin_to_rest(point,skin,rig));groups.append(skin)
                else:
                    vertices.append(point)
            cage_mesh=bpy.data.meshes.new('_RBX Fitted '+part);cage_mesh.from_pydata(vertices,[],cage['faces']);cage_mesh.shade_smooth();cage_mesh.update()
            for name,values in cage['uv_layers'].items():
                layer=cage_mesh.uv_layers.new(name=name)
                if len(layer.data)!=len(values):raise ValueError('Template cage UV loop count changed')
                for item,value in zip(layer.data,values):item.uv=value
            obj=bpy.data.objects.new('_RBX Cage Preview '+part,cage_mesh);scene.collection.objects.link(obj);built.append(obj)
            obj['_rbx_cage_preview']=True;obj['rbx_cage_name']=part+'_OuterCage';obj['rbx_cage_part']=part
            obj.parent=rig;obj.matrix_parent_inverse=Matrix.Identity(4);obj.matrix_basis=Matrix.Identity(4)
            for name in sorted({name for values in groups for name in values}):obj.vertex_groups.new(name=name)
            for i,values in enumerate(groups):
                for name,weight in values.items():obj.vertex_groups[name].add([i],weight,'REPLACE')
            if rig:
                mod=obj.modifiers.new('Armature','ARMATURE');mod.object=rig
            obj.display_type='WIRE';obj.show_in_front=True;obj.hide_render=True;obj.color=(.2,.75,1,1)
        # Swap in the new preview only after every part succeeded.
        previous_wire=fitted_wire(scene)
        if previous_wire:delete_mesh_object(previous_wire)
        for obj in [o for o in previews(scene) if o not in built]:delete_mesh_object(obj)
        saved=json.loads(scene.get('_rbx_cage_hidden','{}'))
        for obj in actual_cages(scene,rig):saved.setdefault(obj.name,obj.hide_get());obj.hide_set(True)
        scene['_rbx_cage_hidden']=json.dumps(saved)
        return built
    except Exception:
        for obj in built:delete_mesh_object(obj)
        raise
    finally:
        surface.free()
        context.view_layer.update()


class RBXSUITE_PG_cage_backup(bpy.types.PropertyGroup):
    target:PointerProperty(type=bpy.types.Object);mesh:PointerProperty(type=bpy.types.Mesh);parent:PointerProperty(type=bpy.types.Object);state:StringProperty();created:BoolProperty()

class RBXSUITE_OT_cage_body(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_body'
    bl_label = 'Use Selected Mesh'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.object and context.object.type == 'MESH' and not context.object.get('_rbx_cage_preview')

    def execute(self, context):
        context.scene.rbx_cage_body = context.object
        return {'FINISHED'}



class RBXSUITE_OT_edit_cage_edges(bpy.types.Operator):
    bl_idname = 'rbx_suite.edit_cage_edges'
    bl_label = 'Edit Cage'
    bl_description = 'Edit the fitted cage directly. Guide lines show as seams'
    bl_options = {'REGISTER','UNDO'}

    def execute(self, context):
        scene = context.scene
        wire = fitted_wire(scene)
        if wire and context.edit_object == wire:
            bpy.ops.object.mode_set(mode='OBJECT')
            return {'FINISHED'}
        if not wire:
            return {'CANCELLED'}
        activate_wire(context)
        wire.show_in_front = False
        wire.display_type = 'SOLID'
        if context.space_data and context.space_data.type=='VIEW_3D':
            context.space_data.shading.show_xray = False
            if context.space_data.shading.type=='WIREFRAME':
                context.space_data.shading.type='SOLID'
        mapping = json.loads(wire['_rbx_cage_fitted_wire'])
        welded = cg.template()[3]
        to_wire = {}
        for part, indices in mapping.items():
            for k, index in enumerate(indices):
                to_wire[welded[part][k]] = index
        guide_edges = {tuple(sorted((to_wire[p], to_wire[q]))) for g in cg.guides() for p, q in g['edges']
                       if p in to_wire and q in to_wire}
        for edge in wire.data.edges:
            edge.use_seam = tuple(sorted(edge.vertices)) in guide_edges
        wire.data.use_mirror_x = True
        for modifier in wire.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.show_in_editmode = True
                modifier.show_on_cage = True
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='DESELECT')
        return {'FINISHED'}


class RBXSUITE_OT_cage_fit(bpy.types.Operator):
    bl_idname='rbx_suite.cage_fit';bl_label='Fit Cage';bl_options={'REGISTER','UNDO'}
    bl_description='Build the cage from your guides: guide points stay exactly where you put them and the rest of the cage follows the body'
    def execute(self,context):
        try:
            parts=build_preview(context)
            wire=join_preview(context,parts)
            wire['_rbx_fit_body'] = cage_body(context.scene)
            result=applied_wire(context.scene)
            if result:result.hide_set(True)
            bpy.ops.object.select_all(action='DESELECT')
            wire.select_set(True)
            context.view_layer.objects.active=wire
        except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}
def activate_wire(context):
    wire = fitted_wire(context.scene)
    if context.object and context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    wire.select_set(True)
    context.view_layer.objects.active = wire
    return wire


class RBXSUITE_OT_cage_sculpt(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_sculpt'
    bl_label = 'Sculpt Cage'
    bl_options = {'REGISTER','UNDO'}

    def execute(self, context):
        finishing = context.mode == 'SCULPT' and context.object == fitted_wire(context.scene)
        wire = activate_wire(context)
        wire.display_type = 'SOLID'
        wire.show_in_front = False
        if not finishing:
            bpy.ops.object.mode_set(mode='SCULPT')
        return {'FINISHED'}


class RBXSUITE_OT_cage_displace(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_displace'
    bl_label = 'Displace Cage'
    bl_options = {'REGISTER','UNDO'}
    distance: FloatProperty(name='Distance', subtype='DISTANCE', precision=4)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        wire = activate_wire(context)
        mesh = wire.data
        inverse = wire.matrix_world.to_3x3().inverted_safe()
        normals = [(inverse.transposed() @ v.normal).normalized() for v in mesh.vertices]
        for v, normal in zip(mesh.vertices,normals):
            v.co += inverse @ (normal * self.distance)
        mesh.update()
        return {'FINISHED'}


def intersecting_faces(context, wire):
    graph = context.evaluated_depsgraph_get()
    def surface(obj):
        evaluated = obj.evaluated_get(graph)
        mesh = evaluated.data
        return BVHTree.FromPolygons([evaluated.matrix_world @ v.co for v in mesh.vertices],
                                    [tuple(p.vertices) for p in mesh.polygons])
    return {face for face,_ in surface(wire).overlap(surface(cage_body(context.scene)))}


class RBXSUITE_OT_cage_discard(bpy.types.Operator):
    bl_idname='rbx_suite.cage_discard';bl_label='Discard Preview';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        discard(context.scene);return {'FINISHED'}

def capture_backup(scene,obj,created):
    backup=next((b for b in scene.rbx_cage_backups if b.target==obj),None)
    if backup:return backup
    backup=scene.rbx_cage_backups.add();backup.target=obj;backup.created=created;backup.parent=obj.parent
    previous=next((b for b in scene.rbx_cage_backups if b!=backup and b.mesh==obj.data and b.state),None)
    fake=json.loads(previous.state)['fake'] if previous else obj.data.use_fake_user
    if not created:backup.mesh=obj.data;obj.data.use_fake_user=True
    backup.state=json.dumps({'matrix':[list(row) for row in obj.matrix_world],'parent_inverse':[list(row) for row in obj.matrix_parent_inverse],'parent_type':obj.parent_type,'parent_bone':obj.parent_bone,'groups':[g.name for g in obj.vertex_groups],'modifiers':{m.name:[m.show_viewport,m.show_render] for m in obj.modifiers},'fake':fake,'hidden':json.loads(scene.get('_rbx_cage_hidden','{}')).get(obj.name,obj.hide_get()),'display_type':obj.display_type,'arm_objects':{m.name:m.object.name if m.object else '' for m in obj.modifiers if m.type=='ARMATURE'}})
    return backup

class RBXSUITE_OT_cage_apply(bpy.types.Operator):
    bl_idname='rbx_suite.cage_apply';bl_label='Apply Fitted Cages';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        s=context.scene;rig=s.rbc_armature;items=previews(s)
        rig=rig if rig and rig.type=='ARMATURE' else None
        if not items:return {'CANCELLED'}
        if any(obj.parent != rig for obj in items):
            self.report({'ERROR'},'The export rig changed since fitting. Fit Cage again before applying')
            return {'CANCELLED'}
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        for preview in items:
            name=preview['rbx_cage_name'];source=templates()['cages'][name]
            if len(preview.data.vertices)!=len(source['vertices']) or [list(p.vertices) for p in preview.data.polygons]!=source['faces']:
                self.report({'ERROR'},'Preview topology changed. Refit without adding/deleting vertices or faces.');return {'CANCELLED'}
        for preview in items:
            source=templates()['cages'][preview['rbx_cage_name']]
            for name,values in source['uv_layers'].items():
                layer=preview.data.uv_layers.get(name)
                if not layer or len(layer.data)!=len(values) or any(abs(item.uv[j]-value[j])>1e-6 for item,value in zip(layer.data,values) for j in range(2)):
                    self.report({'ERROR'},'Preview cage UVs changed. Refit to restore the original template UVs.');return {'CANCELLED'}
        wire = fitted_wire(s)
        if wire:
            context.view_layer.update()
            hits = intersecting_faces(context, wire)
            if hits:
                for face in wire.data.polygons:
                    face.select = face.index in hits
                self.report({'ERROR'}, f'{len(hits)} cage faces intersect the body. Push them outward before applying.')
                return {'CANCELLED'}
        try:sync_wire(s,items)
        except ValueError as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        applied=[]
        for preview in items:
            name=preview['rbx_cage_name'];obj=next((o for o in actual_cages(s,rig) if cage_name(o)==name),None);created=obj is None
            if created:obj=bpy.data.objects.new(name,preview.data.copy());s.collection.objects.link(obj)
            capture_backup(s,obj,created)
            old=obj.data;obj.data=preview.data.copy();obj.vertex_groups.clear()
            for group in preview.vertex_groups:obj.vertex_groups.new(name=group.name)
            obj.parent=rig;obj.parent_type='OBJECT';obj.matrix_parent_inverse=Matrix.Identity(4);obj.matrix_basis=Matrix.Identity(4)
            for modifier in obj.modifiers:
                if modifier.type!='ARMATURE':modifier.show_viewport=False;modifier.show_render=False
            if rig:
                arm=next((m for m in obj.modifiers if m.type=='ARMATURE'),None) or obj.modifiers.new('Armature','ARMATURE');arm.object=rig;arm.show_viewport=True;arm.show_render=True
            obj['rbx_cage_name']=name;obj.display_type='WIRE';obj.hide_set(False);applied.append(obj)
            if old.users==0:bpy.data.meshes.remove(old)
        wire=fitted_wire(s)
        if wire:
            previous=applied_wire(s)
            if previous:delete_mesh_object(previous)
            del wire['_rbx_cage_fitted_wire']
            wire['_rbx_cage_applied_wire']=True
            wire.name='Avatar Cage'
            wire.hide_select=True
        discard(s)
        for obj in applied:obj.hide_set(bool(wire))
        return {'FINISHED'}
class RBXSUITE_OT_cage_restore(bpy.types.Operator):
    bl_idname='rbx_suite.cage_restore';bl_label='Restore Previous Cages';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        s=context.scene
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        discard(s)
        for backup in s.rbx_cage_backups:
            obj=backup.target
            if not obj:continue
            data=obj.data
            if backup.created:
                bpy.data.objects.remove(obj,do_unlink=True)
            else:
                state=json.loads(backup.state);obj.data=backup.mesh;obj.vertex_groups.clear()
                for name in state['groups']:obj.vertex_groups.new(name=name)
                obj.parent=backup.parent;obj.parent_type=state['parent_type'];obj.parent_bone=state['parent_bone'];obj.matrix_parent_inverse=Matrix(state['parent_inverse']);context.view_layer.update();obj.matrix_world=Matrix(state['matrix'])
                for modifier in list(obj.modifiers):
                    if modifier.name not in state['modifiers']:obj.modifiers.remove(modifier)
                    else:
                        modifier.show_viewport,modifier.show_render=state['modifiers'][modifier.name]
                        if modifier.type=='ARMATURE':modifier.object=bpy.data.objects.get(state['arm_objects'].get(modifier.name,''))
                obj.data.use_fake_user=state['fake'];obj.display_type=state['display_type'];obj.hide_set(state['hidden'])
            if data.users==0:bpy.data.meshes.remove(data)
        wire=applied_wire(s)
        if wire:delete_mesh_object(wire)
        s.rbx_cage_backups.clear();return {'FINISHED'}


def guide_object(context):
    body = cage_body(context.scene)
    return cg.guide_object(context.scene, body) if body else None


class RBXSUITE_OT_cage_guides(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_guides'
    bl_label = 'Guides'
    bl_options = {'REGISTER', 'UNDO'}
    region: StringProperty()

    @classmethod
    def description(cls, context, properties):
        name = dict(cg.REGIONS).get(properties.region, properties.region)
        added = properties.region in cg.active_regions(guide_object(context))
        return (f'Remove the {name.lower()} guides' if added else
                f'Add the {name.lower()} guides, placed from the body\'s shape. Move them onto the right spots, then Fit Cage')

    def execute(self, context):
        body = cage_body(context.scene)
        if not body:
            self.report({'ERROR'}, 'Choose the body mesh first')
            return {'CANCELLED'}
        if context.object and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        try:
            cg.toggle_region(context, body, self.region)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class RBXSUITE_OT_cage_remove_guides(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_remove_guides'
    bl_label = 'Remove Guides'
    bl_description = 'Delete all of this body\'s cage guides'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if context.object and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        cg.remove(context.scene, cage_body(context.scene))
        return {'FINISHED'}


class RBXSUITE_OT_cage_edit_guides(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_edit_guides'
    bl_label = 'Edit Guides'
    bl_description = 'Move guide points in Edit Mode. X Mirror is on, and Alt+click selects a whole ring'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj = guide_object(context)
        if not obj:
            return {'CANCELLED'}
        if context.edit_object == obj:
            bpy.ops.object.mode_set(mode='OBJECT')
            return {'FINISHED'}
        if context.object and context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        obj.hide_set(False)
        bpy.ops.object.select_all(action='DESELECT')
        obj.select_set(True)
        context.view_layer.objects.active = obj
        obj.data.use_mirror_x = True
        context.scene.tool_settings.mesh_select_mode = (True, False, False)
        bpy.ops.object.mode_set(mode='EDIT')
        return {'FINISHED'}


class RBXSUITE_OT_cage_snap_guides(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_snap_guides'
    bl_label = 'Snap to Body'
    bl_description = 'Put the selected guide points on the body surface, at the Offset distance'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = guide_object(context)
        return obj is not None and context.edit_object == obj

    def execute(self, context):
        moved = cg.snap_selected(context, guide_object(context), cage_body(context.scene))
        if not moved:
            self.report({'INFO'}, 'Select guide points first')
        return {'FINISHED'}



class RBXSUITE_PT_caging(bpy.types.Panel):
    bl_label='Caging';bl_idname='RBXSUITE_PT_caging';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Roblox';bl_order=3;bl_options={'DEFAULT_CLOSED'}
    def draw_header(self,context):self.layout.label(text='',icon='MOD_MESHDEFORM')
    def draw(self,context):
        layout=self.layout
        scene=context.scene
        row=layout.row(align=True)
        row.prop(scene,'rbx_cage_body',text='Body')
        row.operator('rbx_suite.cage_body',text='',icon='EYEDROPPER')
        body=cage_body(scene)
        guides=cg.guide_object(scene,body) if body else None
        regions=cg.active_regions(guides)
        wire=fitted_wire(scene)
        col=layout.column(align=True)
        col.enabled=bool(body)
        row=col.row(align=True)
        for key,name in cg.REGIONS:
            row.operator('rbx_suite.cage_guides',text=name,depress=key in regions).region=key
        if guides:
            editing_guides=context.edit_object==guides
            row=col.row(align=True)
            row.operator('rbx_suite.cage_edit_guides',text='Finish Guides' if editing_guides else 'Edit Guides',icon='EDITMODE_HLT')
            if editing_guides:row.operator('rbx_suite.cage_snap_guides',text='Snap to Body',icon='SNAP_ON')
            row.operator('rbx_suite.cage_remove_guides',text='',icon='X')
        col=layout.column(align=True)
        col.enabled=bool(body)
        col.prop(scene,'rbx_cage_hug',slider=True)
        col.prop(scene,'rbx_cage_clearance',text='Offset',slider=True)
        editing=wire is not None and context.edit_object==wire
        row=layout.row(align=True)
        row.enabled=bool(guides)
        row.operator('rbx_suite.cage_fit',text='Refit Cage' if wire else 'Fit Cage',icon='MOD_SHRINKWRAP')
        if wire:row.operator('rbx_suite.edit_cage_edges',text='Finish Editing' if editing else 'Edit Cage',icon='EDITMODE_HLT')
        parts=previews(scene)
        if parts:
            if wire:
                tools = layout.row(align=True)
                sculpting = context.mode == 'SCULPT' and context.object == wire
                tools.operator('rbx_suite.cage_sculpt', text='Finish Sculpting' if sculpting else 'Sculpt Cage')
                tools.operator('rbx_suite.cage_displace')
            row=layout.row(align=True)
            row.operator('rbx_suite.cage_apply',text='Apply Cage',icon='CHECKMARK')
            row.operator('rbx_suite.cage_discard',text='',icon='X')
        elif scene.rbx_cage_backups:
            layout.operator('rbx_suite.cage_restore',icon='LOOP_BACK')


CLASSES=(RBXSUITE_OT_cage_guides,RBXSUITE_OT_cage_remove_guides,RBXSUITE_OT_cage_edit_guides,RBXSUITE_OT_cage_snap_guides,RBXSUITE_OT_edit_cage_edges,RBXSUITE_OT_cage_sculpt,RBXSUITE_OT_cage_displace,RBXSUITE_PG_cage_backup,RBXSUITE_OT_cage_body,RBXSUITE_OT_cage_fit,RBXSUITE_OT_cage_discard,RBXSUITE_OT_cage_apply,RBXSUITE_OT_cage_restore,RBXSUITE_PT_caging)
def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Scene.rbx_cage_backups=CollectionProperty(type=RBXSUITE_PG_cage_backup)
    bpy.types.Scene.rbx_cage_body=PointerProperty(type=bpy.types.Object,poll=lambda self,obj:obj.type=='MESH' and not obj.get(cg.TAG))
    bpy.types.Scene.rbx_cage_hug=FloatProperty(name='Hug Surface',description='How closely the cage follows the body between guides. Lower floats smoothly over small dents such as eye sockets; 1 follows every dent',default=.5,min=0,max=1)
    bpy.types.Scene.rbx_cage_clearance=FloatProperty(name='Clearance',description='Surface offset as a fraction of body height',default=.002,min=0,max=.02,precision=4)
def unregister():
    if hasattr(bpy.data,'scenes'):
        for scene in bpy.data.scenes:discard(scene)
    for name in ('rbx_cage_body','rbx_cage_backups','rbx_cage_clearance','rbx_cage_hug'):
        if hasattr(bpy.types.Scene,name):delattr(bpy.types.Scene,name)
    for cls in reversed(CLASSES):
        if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)
