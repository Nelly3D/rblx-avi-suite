# SPDX-License-Identifier: GPL-3.0-or-later
"""Non-destructive R15 body-region authoring and capped output generation."""
import bpy
import bmesh
import colorsys
import re
from bpy_extras.io_utils import ExportHelper, axis_conversion
from mathutils import Matrix
import io_scene_fbx as native_fbx
from bpy.props import BoolProperty, EnumProperty, PointerProperty, FloatProperty
from mathutils import Vector

PARTS = ('Head', 'UpperTorso', 'LowerTorso', 'LeftUpperArm', 'LeftLowerArm',
         'LeftHand', 'RightUpperArm', 'RightLowerArm', 'RightHand',
         'LeftUpperLeg', 'LeftLowerLeg', 'LeftFoot', 'RightUpperLeg',
         'RightLowerLeg', 'RightFoot')
REGION = 'rbx_body_part'
PREFIX = 'RBX_PART_'
OWNER = 'rbx_avatar_source'
NORMAL = '_rbx_source_normal'
VERTEX = '_rbx_source_vertex'
CAP = 'rbx_generated_cap'
ORIGINAL_BOUNDARY = '_rbx_original_boundary'
_handle = None


def colour(region):
    return (*colorsys.hsv_to_rgb((.08 + (region - 1) * .61803398875) % 1, .72, .95), 1.) if region else (.95, .08, .08, 1.)


def source(context):
    _ensure_scene_properties()
    obj = context.scene.rbx_avatar_source or _detect_source(context.scene) or context.active_object
    if obj is None or obj.type != 'MESH':
        raise RuntimeError('Choose your body mesh in the Body field')
    if obj.library or obj.data.library:
        raise RuntimeError('Make the source object and mesh local before assigning regions')
    return obj


def _groups(obj):
    return {i + 1: (obj.vertex_groups.get(PREFIX + name) or obj.vertex_groups.new(name=PREFIX + name)).index
            for i, name in enumerate(PARTS)}


def _sync_groups(obj, bm, layer):
    # Region groups overlap on joint-rim vertices by design; faces carry the
    # authoritative single assignment. No bone-weight groups are changed.
    groups = _groups(obj)
    deform = bm.verts.layers.deform.verify()
    for vertex in bm.verts:
        weights = vertex[deform]
        for index in groups.values():
            if index in weights:
                del weights[index]
        regions = {face[layer] for face in vertex.link_faces}
        for region in regions:
            if region in groups:
                weights[groups[region]] = 1.


def assign_faces(obj, region, selected_only=True):
    edit = obj.mode == 'EDIT'
    bm = bmesh.from_edit_mesh(obj.data) if edit else bmesh.new()
    if not edit:
        bm.from_mesh(obj.data)
    try:
        layer = bm.faces.layers.int.get(REGION) or bm.faces.layers.int.new(REGION)
        faces = [face for face in bm.faces if face.select or not selected_only]
        if not faces:
            raise RuntimeError('Select faces in Edit Mode first')
        for face in faces:
            face[layer] = region
        _sync_groups(obj, bm, layer)
        if edit:
            bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=False)
        else:
            bm.to_mesh(obj.data)
            obj.data.update()
        return len(faces)
    finally:
        if not edit:
            bm.free()


def counts(obj):
    from . import prepared_avatar
    collection=prepared_avatar.collection_for(obj)
    if collection:
        parts=prepared_avatar.body_parts(collection)
        return [0]+[len(parts[name].data.polygons) if name in parts else 0 for name in PARTS]
    result = [0] * 16
    if obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.faces.layers.int.get(REGION)
        for face in bm.faces:
            region = face[layer] if layer else 0
            result[region if 0 <= region <= 15 else 0] += 1
    else:
        attr = obj.data.attributes.get(REGION)
        if attr:
            for item in attr.data:
                result[item.value if 0 <= item.value <= 15 else 0] += 1
        else:
            result[0] = len(obj.data.polygons)
    return result


def _normal_snapshot(context, obj):
    unsupported = [m.name for m in obj.modifiers if m.show_viewport and m.type not in
                   {'ARMATURE', 'WEIGHTED_NORMAL', 'NORMAL_EDIT', 'DATA_TRANSFER'}]
    for modifier in obj.modifiers:
        if modifier.show_viewport and modifier.type == 'DATA_TRANSFER':
            if (modifier.use_vert_data or modifier.use_edge_data or modifier.use_poly_data
                    or (modifier.use_loop_data and set(modifier.data_types_loops) != {'CUSTOM_NORMAL'})):
                unsupported.append(modifier.name + ' (transfers data other than normals)')
    if unsupported:
        raise RuntimeError('Apply or disable these modifiers on the source before building: ' + ', '.join(unsupported))
    evaluation = obj.copy()
    mesh = None
    try:
        context.scene.collection.objects.link(evaluation)
        evaluation.hide_viewport = False
        for modifier in evaluation.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.show_viewport = False
        context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()
        mesh = bpy.data.meshes.new_from_object(evaluation.evaluated_get(depsgraph),
                                             preserve_all_data_layers=True, depsgraph=depsgraph)
        if (len(mesh.vertices), len(mesh.loops), len(mesh.polygons)) != (
                len(obj.data.vertices), len(obj.data.loops), len(obj.data.polygons)):
            raise RuntimeError('Normal-transfer modifiers changed topology; apply them before assigning body regions')
        return ([tuple(n.vector) for n in mesh.corner_normals],
                [tuple(v.co) for v in mesh.vertices])
    finally:
        bpy.data.objects.remove(evaluation, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        context.view_layer.update()


def _boundary_components(edges):
    remaining = set(edges)
    result = []
    while remaining:
        seed = remaining.pop()
        component = {seed}
        todo = list(seed.verts)
        while todo:
            vertex = todo.pop()
            neighbours = {edge for edge in vertex.link_edges if edge in remaining}
            remaining.difference_update(neighbours)
            component.update(neighbours)
            for edge in neighbours:
                todo.extend(edge.verts)
        degree = {}
        for edge in component:
            for vertex in edge.verts:
                degree[vertex] = degree.get(vertex, 0) + 1
        if any(n != 2 for n in degree.values()):
            raise RuntimeError('A cut has a branching or incomplete border. Fix the face-region boundary first')
        result.append(list(component))
    return result


def _set_shape_aware_normals(context, source_obj, mesh, targets, coordinates):
    """Compensate Blender's normal-space change when a preserved key mix is on."""
    mesh.normals_split_custom_set(targets)
    if mesh.shape_keys is None:
        return
    vertex_ids = mesh.attributes[VERTEX]
    if not any((vertex.co - Vector(coordinates[item.value])).length > 1e-7
               for vertex, item in zip(mesh.vertices, vertex_ids.data)):
        return
    evaluation = source_obj.copy()
    evaluation.data = mesh
    try:
        context.scene.collection.objects.link(evaluation)
        evaluation.hide_viewport = False
        for modifier in evaluation.modifiers:
            modifier.show_viewport = False
        depsgraph = context.evaluated_depsgraph_get()
        def evaluated_normals(values):
            mesh.normals_split_custom_set(values)
            mesh.update()
            depsgraph.update()
            evaluated = evaluation.evaluated_get(depsgraph)
            return [normal.vector.copy() for normal in evaluated.data.corner_normals]
        # Blender encodes custom normals in a face-corner space that changes
        # under shape keys. Refine the stored normals against the evaluated
        # current mix so that copying the donor does not double that change.
        corrected = [Vector(normal) for normal in targets]
        for iteration in range(20):
            actual = evaluated_normals(corrected)
            error = max((normal - Vector(target)).length for normal, target in zip(actual, targets))
            if error <= .001:
                break
            corrected = [(stored + (Vector(target) - shown) * .8).normalized()
                         for stored, shown, target in zip(corrected, actual, targets)]
        else:
            raise RuntimeError('Could not match current shape-key normals; enable Bake Current Shape Keys for this source')
    finally:
        bpy.data.objects.remove(evaluation, do_unlink=True)
        context.view_layer.update()


def _part_mesh(context, obj, region, normals, coordinates, bake_shapes, cap_existing):
    generate_caps = getattr(context.scene,'rbx_export_caps',True)
    mesh = obj.data.copy()
    bm = bmesh.new()
    try:
        # Persist original vertex/corner identity through extraction, including
        # loose eye/tongue shells. This avoids nearest-surface ambiguity.
        attr = mesh.attributes.get(VERTEX) or mesh.attributes.new(VERTEX, 'INT', 'POINT')
        for i, item in enumerate(attr.data):
            item.value = i
        attr = mesh.attributes.get(NORMAL) or mesh.attributes.new(NORMAL, 'FLOAT_VECTOR', 'CORNER')
        for item, normal in zip(attr.data, normals):
            item.vector = normal
        loop_ids = mesh.attributes.get('_rbx_source_loop') or mesh.attributes.new('_rbx_source_loop', 'INT', 'CORNER')
        for index, item in enumerate(loop_ids.data):item.value = index
        bm.from_mesh(mesh)
        if bake_shapes:
            # Export the evaluated key mix: validate and cap that same shape.
            # The Basis may legitimately contain flat faces repaired by a key.
            # Editing only this temporary BMesh leaves the source keys intact.
            source_ids = bm.verts.layers.int[VERTEX]
            for vertex in bm.verts:
                vertex.co = coordinates[vertex[source_ids]]
        layer = bm.faces.layers.int.get(REGION)
        adjacent=bm.edges.layers.int.get('_rbx_other_region') or bm.edges.layers.int.new('_rbx_other_region')
        for edge in bm.edges:
            other=[f[layer] for f in edge.link_faces if f[layer]!=region]
            edge[adjacent]=other[0] if other else 0
        original_boundary = bm.edges.layers.int.get(ORIGINAL_BOUNDARY) or bm.edges.layers.int.new(ORIGINAL_BOUNDARY)
        for edge in bm.edges:
            edge[original_boundary] = int(edge.is_boundary)
        # Keep UV anchors from the other side of a cut. Hands/feet can use a
        # different exterior island, while the adjacent lower limb identifies
        # the front/right/left/back corner orientation unambiguously.
        import math
        from . import cap_uv
        bm.normal_update()
        bases={uv.name:cap_uv.front_basis(bm,layer,region,uv,PARTS[region-1] in ('UpperTorso','LowerTorso')) for uv in bm.loops.layers.uv.values()} if generate_caps else {}
        counterpart={uv.name:{} for uv in bm.loops.layers.uv.values()}
        for edge in bm.edges:
            if not any(f[layer]==region for f in edge.link_faces):continue
            for face in edge.link_faces:
                if face[layer]==region:continue
                for uv in bm.loops.layers.uv.values():
                    tile=tuple(math.floor(sum(l[uv].uv[i] for l in face.loops)/len(face.loops)+1e-7) for i in (0,1))
                    for loop in face.loops:
                        if loop.vert in edge.verts:counterpart[uv.name].setdefault(loop.vert,[]).append(tuple(loop[uv].uv[i]-tile[i] for i in (0,1)))
        bmesh.ops.delete(bm, geom=[face for face in bm.faces if face[layer] != region], context='FACES')
        # Discard loose vertices/edges not used by this region.
        bmesh.ops.delete(bm, geom=[vertex for vertex in bm.verts if not vertex.link_faces], context='VERTS')
        if not bm.faces:
            raise RuntimeError('No faces remain for ' + PARTS[region - 1])
        cap_layer = bm.faces.layers.int.get(CAP) or bm.faces.layers.int.new(CAP)
        for face in bm.faces:
            face[cap_layer] = 0
        borders = [edge for edge in bm.edges if edge.is_boundary and
                   generate_caps and (cap_existing or not edge[original_boundary])]
        for border in _boundary_components(borders):
            from . import cap_uv
            neighbours={PARTS[e[adjacent]-1] for e in border if e[adjacent]>0}
            rim={uv.name:cap_uv.rim_data(border,uv) for uv in bm.loops.layers.uv.values()}
            material = border[0].link_faces[0].material_index
            cap_faces = bmesh.ops.holes_fill(bm, edges=border, sides=0)['faces']
            if not cap_faces:
                raise RuntimeError('Could not cap a border in ' + PARTS[region - 1])
            for edge in border:
                edge.smooth = False
            for face in cap_faces:
                face[cap_layer] = 1
                face.material_index = material
                face.smooth = False
            for face in cap_faces:face.normal_update()
            classic_layer=None
            for uv in bm.loops.layers.uv.values():
                classic=generate_caps and mesh.uv_layers.active and uv.name==mesh.uv_layers.active.name
                mapped=cap_uv.map_cap(cap_faces,uv,rim[uv.name],PARTS[region-1],neighbours,classic,counterpart[uv.name],bases.get(uv.name))
                if mapped:classic_layer=uv
            triangles=(cap_uv.triangulate_uv(bm,cap_faces,classic_layer) if classic_layer else
                       bmesh.ops.triangulate(bm,faces=cap_faces,quad_method='BEAUTY',ngon_method='BEAUTY')['faces'])
            for face in triangles:
                face[cap_layer]=1;face.smooth=False;face.material_index=material
        bad = [edge for edge in bm.edges if
               (not edge.is_manifold and (generate_caps or not edge.is_boundary)) or
               (edge.is_manifold and not edge.is_contiguous)]
        if any(not vertex.is_manifold for vertex in bm.verts):
            raise RuntimeError(PARTS[region - 1] + ' has non-manifold vertices. Fix the source topology first')
        if bad:
            raise RuntimeError('%s has %d open/non-manifold/inconsistently wound edges. Fix the source or enable capping existing openings' % (PARTS[region - 1], len(bad)))
        if any(face.calc_area() < 1e-12 for face in bm.faces):
            raise RuntimeError(PARTS[region - 1] + ' contains a zero-area face or cap')
        bm.to_mesh(mesh)
        mesh.update()
        # bmesh retains source shape-key layers while changing topology.
        if bake_shapes:
            ids = mesh.attributes[VERTEX]
            # Clear keys on an isolated temporary object, never on the source.
            temporary = bpy.data.objects.new('_RBX_KeyBake', mesh)
            try:
                temporary.shape_key_clear()
            finally:
                bpy.data.objects.remove(temporary, do_unlink=True)
            for vertex, item in zip(mesh.vertices, ids.data):
                vertex.co = coordinates[item.value]
            mesh.update()
        cap_attr = mesh.attributes[CAP]
        normal_attr = mesh.attributes[NORMAL]
        custom = []
        for polygon in mesh.polygons:
            cap = cap_attr.data[polygon.index].value
            for loop_index in polygon.loop_indices:
                if cap:
                    ids = mesh.attributes[VERTEX]
                    points = [Vector(coordinates[ids.data[i].value]) for i in polygon.vertices]
                    cap_normal = (points[1] - points[0]).cross(points[2] - points[0]).normalized()
                    custom.append(tuple(cap_normal))
                else:
                    custom.append(tuple(normal_attr.data[loop_index].vector))
        _set_shape_aware_normals(context, obj, mesh, custom, coordinates)
        mesh.attributes.remove(mesh.attributes[NORMAL])
        mesh.name = PARTS[region - 1] + '_Geo_Mesh'
        return mesh
    except Exception:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise
    finally:
        bm.free()


def generated_collection(scene, obj):
    return next((c for c in scene.collection.children if c.get(OWNER) == obj), None)


def build_parts(context, obj, bake_shapes=True, cap_existing=True, require_all=True, transient=False, allow_unassigned=False):
    from . import prepared_avatar
    if prepared_avatar.collection_for(obj):return prepared_avatar.copy_parts(context,obj)
    if obj.mode != 'OBJECT':
        raise RuntimeError('Switch to Object Mode before building; face assignments are retained')
    if not obj.data.polygons:
        raise RuntimeError('The body mesh has no faces')
    assigned = counts(obj)
    if assigned[0] and not allow_unassigned:
        raise RuntimeError('%d faces are unassigned. Use Select Unassigned and assign them first' % assigned[0])
    missing = [PARTS[i - 1] for i in range(1, 16) if not assigned[i]]
    if missing and require_all:
        raise RuntimeError('Missing body regions: ' + ', '.join(missing))
    old = None if transient else generated_collection(context.scene, obj)
    old_objects = {part for part in old.objects if part.get(OWNER) == obj
                   and part.get('rbx_body_region') in PARTS} if old else set()
    normals, coordinates = _normal_snapshot(context, obj)
    created = []
    try:
        for region in range(1, 16):
            if not assigned[region]:
                continue
            mesh = _part_mesh(context, obj, region, normals, coordinates, bake_shapes, cap_existing)
            part = obj.copy()
            part.data = mesh
            created.append(part)
            # Normal-only modifiers were evaluated on the full body. Retain
            # Armature modifiers; do not recalculate shading on separated pieces.
            for modifier in list(part.modifiers):
                if modifier.type != 'ARMATURE':
                    part.modifiers.remove(modifier)
            part[OWNER] = obj
            part['rbx_body_region'] = PARTS[region - 1]
            part.hide_viewport = False
        collection = old or bpy.data.collections.new('_RBX Temporary Export' if transient else 'RBX Generated Body')
        if old is None:
            context.scene.collection.children.link(collection)
        collection[OWNER] = obj
        collection.hide_viewport = True
        collection.hide_render = True
        # Commit only when every generated mesh passed validation.
        for previous in list(old_objects):
            previous_mesh = previous.data if previous.type == 'MESH' else None
            bpy.data.objects.remove(previous, do_unlink=True)
            if previous_mesh is not None and previous_mesh.users == 0:
                bpy.data.meshes.remove(previous_mesh)
        for part in created:
            target = part['rbx_body_region'] + '_Geo'
            part['rbx_export_name'] = target
            part.name = target if bpy.data.objects.get(target) is None else target + '__Generated'
            collection.objects.link(part)
            part.matrix_world = obj.matrix_world.copy()
        return collection, created
    except Exception:
        for part in created:
            mesh = part.data
            bpy.data.objects.remove(part, do_unlink=True)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        raise


def _redraw():
    global _overlay_revision
    _overlay_revision+=1
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


_overlay_cache={}
_overlay_revision=0

@bpy.app.handlers.persistent
def _overlay_changed(scene,depsgraph):
    global _overlay_revision
    obj=getattr(scene,'rbx_avatar_source',None)
    if not obj:return
    for update in depsgraph.updates:
        original=getattr(update.id,'original',update.id)
        if original in (obj,obj.data) and update.is_updated_geometry:
            _overlay_revision+=1;return

def _overlay_geometry(obj,context):
    vertices=[];colours=[];cuts=[]
    from .region_tools import CUT
    if obj.mode=='EDIT':
        bm=bmesh.from_edit_mesh(obj.data);layer=bm.faces.layers.int.get(REGION);edge_layer=bm.edges.layers.int.get(CUT)
        for triangle in bm.calc_loop_triangles():
            face=triangle[0].face;rgba=(*colour(face[layer] if layer else 0)[:3],context.scene.rbx_avatar_opacity)
            for loop in triangle:vertices.append(loop.vert.co+face.normal*.00015);colours.append(rgba)
        if edge_layer:
            for edge in bm.edges:
                if edge[edge_layer]:cuts.extend(v.co.copy() for v in edge.verts)
    else:
        evaluated=obj.evaluated_get(context.evaluated_depsgraph_get());mesh=evaluated.to_mesh()
        try:
            mesh.calc_loop_triangles();attr=mesh.attributes.get(REGION)
            for triangle in mesh.loop_triangles:
                rgba=(*colour(attr.data[triangle.polygon_index].value if attr else 0)[:3],context.scene.rbx_avatar_opacity)
                for index in triangle.vertices:vertices.append(mesh.vertices[index].co+triangle.normal*.00015);colours.append(rgba)
            attr=mesh.attributes.get(CUT)
            if attr:
                for edge,value in zip(mesh.edges,attr.data):
                    if value.value:cuts.extend(mesh.vertices[i].co.copy() for i in edge.vertices)
        finally:evaluated.to_mesh_clear()
    return vertices,colours,cuts

def _draw_overlay():
    context=bpy.context;scene=context.scene;obj=getattr(scene,'rbx_avatar_source',None)
    regions=getattr(scene,'rbx_avatar_colours',False);edges=getattr(scene,'rbx_assignment_mode','FACES')=='CUTS'
    if not (regions or edges) or obj is None or obj.type!='MESH' or not obj.visible_get():return
    import gpu
    from gpu_extras.batch import batch_for_shader
    key=(scene.as_pointer(),context.view_layer.as_pointer(),obj.as_pointer(),obj.data.as_pointer(),obj.mode,_overlay_revision,scene.rbx_avatar_opacity)
    if _overlay_cache.get('key')!=key:
        vertices,colours,cuts=_overlay_geometry(obj,context)
        shader=gpu.shader.from_builtin('SMOOTH_COLOR');line=gpu.shader.from_builtin('UNIFORM_COLOR')
        _overlay_cache.clear();_overlay_cache.update(key=key,shader=shader,line=line,
            batch=batch_for_shader(shader,'TRIS',{'pos':vertices,'color':colours}) if vertices else None,
            edges=batch_for_shader(line,'LINES',{'pos':cuts}) if cuts else None)
    gpu.state.blend_set('ALPHA');gpu.state.depth_test_set('LESS_EQUAL');gpu.state.depth_mask_set(False)
    try:
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(obj.matrix_world)
            if regions and _overlay_cache['batch']:_overlay_cache['batch'].draw(_overlay_cache['shader'])
            if edges and _overlay_cache['edges']:
                _overlay_cache['line'].bind();_overlay_cache['line'].uniform_float('color',(1,.2,.75,1));gpu.state.line_width_set(2)
                _overlay_cache['edges'].draw(_overlay_cache['line'])
    finally:
        gpu.state.line_width_set(1);gpu.state.depth_mask_set(True);gpu.state.depth_test_set('NONE');gpu.state.blend_set('NONE')


class RBXAVATAR_OT_setup(bpy.types.Operator):
    bl_idname = 'rbx_avatar.setup'
    bl_label = 'Use Active Mesh as Body Mesh'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            obj = context.active_object
            if obj is None or obj.type != 'MESH':
                raise RuntimeError('Select your body mesh')
            if obj.library or obj.data.library or obj.data.users > 1:
                raise RuntimeError('Make the body mesh object and mesh local and single-user first')
            _ensure_scene_properties()
            context.scene.rbx_avatar_source = obj
            if obj.mode == 'EDIT':
                bm = bmesh.from_edit_mesh(obj.data)
                layer = bm.faces.layers.int.get(REGION) or bm.faces.layers.int.new(REGION)
                _sync_groups(obj, bm, layer)
                bmesh.update_edit_mesh(obj.data)
            else:
                if obj.data.attributes.get(REGION) is None:
                    obj.data.attributes.new(REGION, 'INT', 'FACE')
                bm = bmesh.new()
                try:
                    bm.from_mesh(obj.data)
                    _sync_groups(obj, bm, bm.faces.layers.int[REGION])
                    bm.to_mesh(obj.data)
                finally:
                    bm.free()
            self.report({'INFO'}, 'Body regions ready. Select faces in Edit Mode and assign a part')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc)); return {'CANCELLED'}


class RBXAVATAR_OT_assign(bpy.types.Operator):
    bl_idname = 'rbx_avatar.assign'
    bl_label = 'Assign Selected Faces to Part'
    bl_options = {'REGISTER', 'UNDO'}
    clear: BoolProperty(default=False, options={'HIDDEN'})

    def execute(self, context):
        try:
            obj = source(context)
            if obj.mode != 'EDIT' or context.edit_object != obj:
                raise RuntimeError('Edit the body mesh and select faces')
            region = 0 if self.clear else int(context.scene.rbx_avatar_part)
            n = assign_faces(obj, region)
            _redraw()
            from . import panel_preview
            panel_preview.invalidate()
            self.report({'INFO'}, '%d faces assigned' % n)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc)); return {'CANCELLED'}


class RBXAVATAR_OT_select(bpy.types.Operator):
    bl_idname = 'rbx_avatar.select'
    bl_label = 'Select Part Faces'
    bl_options = {'REGISTER', 'UNDO'}
    unassigned: BoolProperty(default=False, options={'HIDDEN'})

    def execute(self, context):
        try:
            obj = source(context)
            if obj.mode != 'EDIT' or context.edit_object != obj:
                raise RuntimeError('Edit the body mesh first')
            bm = bmesh.from_edit_mesh(obj.data)
            layer = bm.faces.layers.int.get(REGION)
            region = 0 if self.unassigned else int(context.scene.rbx_avatar_part)
            context.tool_settings.mesh_select_mode = (False, False, True)
            for face in bm.faces:
                face.select_set((face[layer] if layer else 0) == region)
            bm.select_flush_mode()
            bmesh.update_edit_mesh(obj.data, destructive=False)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc)); return {'CANCELLED'}


def is_body_cage_name(name):
    """Exact body-region cage names, case-insensitive; reject accessory cages."""
    return name.lower() in {part.lower()+'_outercage' for part in PARTS}


def _related_rigs(obj):
    rigs = {modifier.object for modifier in obj.modifiers
            if modifier.type == 'ARMATURE' and modifier.object is not None}
    parent = obj.parent
    while parent:
        if parent.type == 'ARMATURE':
            rigs.add(parent)
        parent = parent.parent
    return rigs


def is_export_asset(obj):
    if obj.type == 'ARMATURE':
        return True
    name = obj.get('rbx_attachment_name') or obj.get('rbx_cage_name') or obj.get('_rbx_prepared_name') or obj.name
    return ((obj.type in {'MESH', 'EMPTY'} and name.endswith('_Att'))
            or (obj.type == 'MESH' and is_body_cage_name(name)))


def export_assets(context, obj):
    """Auto-export the body's rig and exact _Att/_OuterCage assets."""
    from . import prepared_avatar
    prepared=prepared_avatar.collection_for(obj)
    if prepared:return prepared_avatar.export_assets(prepared)
    attachment_set=getattr(context.scene,'rbx_attachment_set',None)
    set_markers=set()
    if attachment_set:
        from .attachments import owned
        set_markers=set(owned(context.scene,None))
    rigs = _related_rigs(obj)
    chosen=getattr(context.scene,'rbc_armature',None)
    if not rigs and set_markers and chosen and chosen.type=='ARMATURE' and chosen.name in context.scene.objects:
        rigs.add(chosen)
    if not rigs:
        named_rigs = [item for item in context.scene.objects
                      if item.type == 'ARMATURE' and item.name.endswith('_Rig')]
        if len(named_rigs) == 1:
            rigs.add(named_rigs[0])
        elif len(named_rigs) > 1:
            raise RuntimeError('Several _Rig objects found. Link the body mesh to its intended armature')
    assets = set(rigs)
    for candidate in context.scene.objects:
        if candidate.get('_rbx_preparation_backup') or candidate == obj or candidate.type not in {'MESH', 'EMPTY'}:
            continue
        if candidate.get('_rbx_accessory_preview') or candidate.get('_rbx_cage_preview'):continue
        label=candidate.get('rbx_attachment_name') or candidate.get('rbx_cage_name') or candidate.name
        if label.endswith('_Att') and attachment_set and candidate not in set_markers:
            continue
        if not is_export_asset(candidate):
            continue
        other_rigs = _related_rigs(candidate)
        if other_rigs and rigs and not other_rigs.intersection(rigs):
            continue
        assets.add(candidate)
        assets.update(other_rigs)
    assets.update(set_markers)
    return assets


def hide_preview(context, obj):
    collection = generated_collection(context.scene, obj)
    if collection:
        collection.hide_viewport = True
        collection.hide_render = True
    obj.hide_set(False)
    context.view_layer.update()


def _remove_generated(collection, parts):
    for part in list(parts):
        mesh = part.data if part.type == 'MESH' else None
        bpy.data.objects.remove(part, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    if collection is not None:
        bpy.data.collections.remove(collection)


def _snapshot_asset_mesh(clone, depsgraph, owned, bake_modifiers=False):
    if clone.type != 'MESH' or (clone.data.shape_keys is None and not bake_modifiers):
        return
    visibility = [(modifier, modifier.show_viewport) for modifier in clone.modifiers]
    realize = None
    group = None
    try:
        for modifier, visible in visibility:
            if modifier.type == 'ARMATURE' or not bake_modifiers:
                modifier.show_viewport = False
        if bake_modifiers and any(modifier.type == 'NODES' and visible for modifier, visible in visibility):
            group = bpy.data.node_groups.new('_RBX Export Realize', 'GeometryNodeTree')
            group.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
            group.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
            input_node = group.nodes.new('NodeGroupInput')
            output_node = group.nodes.new('NodeGroupOutput')
            realize_node = group.nodes.new('GeometryNodeRealizeInstances')
            group.links.new(input_node.outputs['Geometry'], realize_node.inputs['Geometry'])
            group.links.new(realize_node.outputs['Geometry'], output_node.inputs['Geometry'])
            realize = clone.modifiers.new('_RBX Export Realize', 'NODES')
            realize.node_group = group
        depsgraph.update()
        mesh = bpy.data.meshes.new_from_object(clone.evaluated_get(depsgraph),
                                             preserve_all_data_layers=True, depsgraph=depsgraph)
        if mesh is None or not mesh.polygons:
            if mesh is not None:
                bpy.data.meshes.remove(mesh)
            raise RuntimeError('Evaluated mesh is empty: ' + clone.get('rbx_export_name', clone.name)
                               + '. The modifier setup did not produce polygon geometry at the current frame')
        owned.append(mesh)
        clone.data = mesh
    finally:
        for modifier, visible in visibility:
            modifier.show_viewport = visible
        if realize is not None:
            clone.modifiers.remove(realize)
        if group is not None:
            bpy.data.node_groups.remove(group)
    if bake_modifiers:
        # The current evaluated geometry is frozen; do not run Geometry Nodes
        # or any other non-armature modifier a second time in the FBX writer.
        for modifier in list(clone.modifiers):
            if modifier.type != 'ARMATURE':
                clone.modifiers.remove(modifier)


texture_warnings=[]


def check_texture_files(objects, settings, filepath, resources):
    """List textures the FBX cannot find; give same-name copies their own name."""
    import os,shutil
    from pathlib import Path
    from .udim import used_nodes
    mode=settings.get('path_mode','AUTO');embed=mode=='COPY' and settings.get('embed_textures',False)
    if any(obj.get('_rbx_export_result') for obj in objects):return []  # Prepared avatars always embed.
    missing=set();copies={}
    for obj in objects:
        if obj.type!='MESH':continue
        for material in obj.data.materials:
            if not material:continue
            for node in used_nodes(material):
                image=node.image if node.type=='TEX_IMAGE' else None
                if not image or image.source!='FILE':continue
                path=os.path.normpath(bpy.path.abspath(image.filepath,library=image.library)) if image.filepath else ''
                if not path or not os.path.isfile(path):
                    if not (embed and image.packed_file):missing.add(image.name)
                elif mode=='COPY' and not embed:
                    copies.setdefault(os.path.basename(path).lower(),{}).setdefault(path,set()).add(image)
    # Copy names files by their own name, so a second texture with the same
    # name gets _1, _2... instead of overwriting the first.
    folder=Path(filepath).with_suffix('.fbm');taken=set(copies);renamed={}
    for name in sorted(copies):
        for path in sorted(copies[name])[1:]:
            stem,suffix=os.path.splitext(os.path.basename(path));number=1
            while (stem+f'_{number}'+suffix).lower() in taken:number+=1
            target=folder/(stem+f'_{number}'+suffix);taken.add(target.name.lower())
            folder.mkdir(parents=True,exist_ok=True);shutil.copyfile(path,target);resources.files.append(target)
            for image in copies[name][path]:
                loaded=bpy.data.images.load(str(target),check_existing=False);resources.images.append(loaded)
                loaded.colorspace_settings.name=image.colorspace_settings.name;loaded.alpha_mode=image.alpha_mode
                renamed[image]=loaded
    if renamed:
        # Only private copies of the materials change; the user's stay as they are.
        clones={}
        for obj in objects:
            if obj.type!='MESH':continue
            for slot in obj.material_slots:
                material=slot.material
                if not material or not material.use_nodes:continue
                if material not in clones:
                    clones[material]=None
                    if any(node.type=='TEX_IMAGE' and node.image in renamed for node in material.node_tree.nodes):
                        clone=material.copy();resources.materials.append(clone);clones[material]=clone
                        for node in clone.node_tree.nodes:
                            if node.type=='TEX_IMAGE' and node.image in renamed:node.image=renamed[node.image]
                if clones[material]:slot.material=clones[material]
    return ['Texture not saved as a file, so it will be missing: '+name for name in sorted(missing)]


def export_bundle(context, obj, filepath, options, active_uv=False):
    """Export a private scene; never change the user's selection or source data."""
    from . import _body_export_names,pose_preview
    pose_preview.stop()
    scene = context.scene
    frame, subframe = scene.frame_current, scene.frame_subframe
    context.view_layer.update()
    if getattr(scene,'rbx_attachment_setup_active',False):
        raise RuntimeError('Finish or cancel Attachment Setup before exporting')
    from . import prepared_avatar
    prepared=prepared_avatar.collection_for(obj)
    if prepared and prepared.get('_rbx_prepared_rig')!=scene.rbc_armature:
        raise RuntimeError('Choose the prepared avatar’s own rig in Export Avatar')
    assets = export_assets(context, obj)
    source_graph = context.evaluated_depsgraph_get()
    detached_world = {asset: asset.evaluated_get(source_graph).matrix_world.copy()
                      for asset in assets if asset.parent and asset.parent not in assets}
    from . import attachments
    current_poses = {}
    donor_snapshot = _normal_snapshot(context, obj) if scene.rbx_export_current_body_pose else None
    if scene.rbx_export_current_body_pose:
        graph = context.evaluated_depsgraph_get()
        for asset in assets:
            if asset.type == 'ARMATURE' and asset.data.pose_position == 'POSE':
                current_poses[asset] = {bone.name: bone.matrix.copy()
                                       for bone in asset.evaluated_get(graph).pose.bones}
    pending_bindings={}
    marker_set=attachments.owned(scene,None) if getattr(scene,'rbx_attachment_set',None) else []
    if marker_set:
        rig=scene.rbc_armature
        if not rig or rig.type!='ARMATURE' or rig not in assets:
            raise RuntimeError('Choose the avatar’s rig in Export Avatar before binding attachments')
        for marker in marker_set:
            related=_related_rigs(marker)
            if related and rig not in related:
                raise RuntimeError(f'{marker.name} is attached to a different rig')
            if marker.parent==rig and marker.parent_type=='BONE' and marker.parent_bone in rig.data.bones:
                continue
            pending_bindings[marker]=(rig,attachments.parent_bone(rig,attachments.canonical(marker)))
    if not any(asset.type == 'ARMATURE' for asset in assets):
        raise RuntimeError('No rig found. Connect the body to its armature or parent it to its rig')
    collection = None
    parts = []
    temporary_scene = None
    clones = []
    owned = []
    original_frame = (frame, subframe)
    from .udim import AtlasResources,convert
    atlas_resources=AtlasResources()
    succeeded=False
    try:
        collection, parts = build_parts(context, obj, bake_shapes=True,
                                        cap_existing=True,
                                        require_all=True,
                                        transient=True)
        temporary_scene = bpy.data.scenes.new('_RBX Bundle Export')
        temporary_scene.frame_start = scene.frame_start
        temporary_scene.frame_end = scene.frame_end
        temporary_scene.render.fps = scene.render.fps
        temporary_scene.render.fps_base = scene.render.fps_base
        temporary_scene.unit_settings.system = scene.unit_settings.system
        temporary_scene.unit_settings.scale_length = scene.unit_settings.scale_length
        mapping = {}
        for original in sorted(assets, key=lambda item: item.name):
            clone = original.copy()
            clones.append(clone)
            if original.data is not None:
                clone.data = original.data.copy()
                owned.append(clone.data)
                if clone.type == 'ARMATURE' and scene.rbx_export_current_body_pose:
                    clone.data.pose_position = 'POSE'
            if clone.type == 'ARMATURE':
                from .facs_keys import prepare_export_action
                from .suite_ui import export_facs
                prepare_export_action(clone, export_facs(obj, scene), owned)
            clone['_rbx_temporary_export'] = True
            clone['rbx_export_name'] = original.get('rbx_attachment_name') or original.get('rbx_cage_name') or original.name
            clone.hide_viewport = False
            clone.hide_render = False
            attachment = bool(original.get('rbx_attachment_name') or original.name.endswith('_Att'))
            if clone.type == 'MESH' and attachment:
                # Export the authored marker mesh and UV layers, even with Apply Modifiers on.
                clone.modifiers.clear()
            elif clone.type == 'MESH':
                cage = bool(re.search(r'_(?:OuterCage|InnerCage)(?:\.\d+)?$', original.name))
                nodes = any(modifier.type == 'NODES' and modifier.show_viewport for modifier in clone.modifiers)
                if cage or nodes or clone.data.shape_keys is not None:
                    # Evaluate in the source scene so Object/Collection Info and
                    # other scene references retain their original dependencies.
                    scene.collection.objects.link(clone)
                    try:
                        context.view_layer.update()
                        _snapshot_asset_mesh(clone, context.evaluated_depsgraph_get(), owned, cage or nodes)
                    finally:
                        scene.collection.objects.unlink(clone)
            temporary_scene.collection.objects.link(clone)
            mapping[original] = clone
        by_name = {part['rbx_export_name']: part for part in parts}
        for part in parts:
            temporary_scene.collection.objects.link(part)
        def parent_target(original):
            if original is None:
                return None
            if original == obj:
                return mapping.get(obj.parent)
            return mapping.get(original) or by_name.get(original.name)
        for original, clone in list(mapping.items()) + [(part.get('_rbx_part_source') or obj, part) for part in parts]:
            world = clone.matrix_basis.copy() if original in marker_set and original.parent is None else clone.matrix_world.copy()
            clone.parent = parent_target(original.parent)
            if clone.parent is None and original in detached_world:
                world = detached_world[original]
                clone.parent_type = 'OBJECT'
                clone.matrix_parent_inverse = Matrix.Identity(4)
                clone.matrix_basis = world
                if clone.type == 'MESH' and is_body_cage_name(clone['rbx_export_name']):
                    # FBX object transforms are TRS. Preserve any shear inherited
                    # from the omitted parents in the private cage geometry.
                    residual = clone.matrix_basis.inverted_safe() @ world
                    if any(abs(residual[i][j] - float(i == j)) > 1e-6
                           for i in range(4) for j in range(4)):
                        clone.data.transform(residual, shape_keys=True)
            elif clone in parts or original.parent not in mapping:
                clone.matrix_world = world
            else:
                # Keep local transforms for hierarchies that survive export.
                clone.matrix_parent_inverse = original.matrix_parent_inverse.copy()
                clone.matrix_basis = original.matrix_basis.copy()
            for modifier in clone.modifiers:
                if modifier.type == 'ARMATURE' and modifier.object in mapping:
                    modifier.object = mapping[modifier.object]
                if modifier.type == 'DATA_TRANSFER' and modifier.object in mapping:
                    modifier.object = mapping[modifier.object]
            constraint_sets = [clone.constraints]
            if clone.type == 'ARMATURE' and clone.pose:
                constraint_sets.extend(bone.constraints for bone in clone.pose.bones)
            for constraints in constraint_sets:
                for constraint in constraints:
                    if hasattr(constraint, 'target') and constraint.target in mapping:
                        constraint.target = mapping[constraint.target]
        # Retarget driver ID references on private object/data copies.
        for clone in clones:
            for datablock in (clone, clone.data, getattr(clone.data, 'shape_keys', None)):
                animation = getattr(datablock, 'animation_data', None)
                if animation:
                    for fcurve in animation.drivers:
                        for variable in fcurve.driver.variables:
                            for target in variable.targets:
                                if target.id in mapping:
                                    target.id = mapping[target.id]
        if active_uv:
            for part in parts:
                uv = part.data.uv_layers.active
                if uv:
                    name = uv.name
                    for layer in list(part.data.uv_layers):
                        if layer.name != name:
                            part.data.uv_layers.remove(layer)
                    part.data.uv_layers.active_index = 0
                    part.data.uv_layers[0].active_render = True
        from .suite_ui import prepare_export_metadata
        prepare_export_metadata(obj,parts,clones)
        convert(parts,scene.rbx_suite_uv,filepath,atlas_resources)
        with context.temp_override(scene=temporary_scene, view_layer=temporary_scene.view_layers[0]):
            temporary_scene.frame_set(frame, subframe=subframe)
            depsgraph = bpy.context.evaluated_depsgraph_get()
            depsgraph.update()
            for original,(rig,bone) in pending_bindings.items():
                clone=mapping[original]
                world=clone.matrix_world.copy()
                attachments.parent_keep_world(clone,mapping[rig],bone,world)
            if pending_bindings:
                depsgraph.update()
            settings = dict(options)
            settings.update(filepath=filepath, use_selection=False, use_visible=False,
                            use_active_collection=False, collection='', batch_mode='OFF')
            settings['global_matrix'] = (axis_conversion(to_forward=settings.get('axis_forward', '-Z'),
                                                       to_up=settings.get('axis_up', 'Y')).to_4x4()
                                         if settings.get('use_space_transform', True) else Matrix())
            # Path Mode is the user's choice: Auto uses the original texture files,
            # Copy writes them to a new folder next to the FBX.
            texture_warnings[:]=check_texture_files(parts+clones,settings,filepath,atlas_resources)
            if scene.rbx_export_current_body_pose:
                from .export_pose import export_in_worker, facial_region
                rigs = [(original, clone) for original, clone in mapping.items() if clone.type == 'ARMATURE']
                if len(rigs) != 1:
                    raise RuntimeError('Use Current Body Pose requires one avatar rig')
                original_rig, export_rig = rigs[0]
                face_names, reference_parents = facial_region(original_rig, scene)
                unbound = {mapping[original]: bone for original, (rig, bone) in pending_bindings.items()}
                from . import prepared_avatar
                if not prepared_avatar.collection_for(obj):
                    donor = _normal_donor(bpy.context, obj, export_rig, donor_snapshot)
                    clones.append(donor)
                    owned.append(donor.data)
                result = export_in_worker(bpy.context, export_rig, parts + clones,
                                          face_names, reference_parents, settings,
                                          unbound, current_poses.get(original_rig))
            else:
                result = _write_bundle(bpy.context, parts + clones, mapping, settings)
        succeeded=result=={'FINISHED'}
        return result
    finally:
        for clone in clones:
            bpy.data.objects.remove(clone, do_unlink=True)
        part_meshes = {part.data for part in parts}
        owned = [datablock for datablock in owned if datablock not in part_meshes]
        _remove_generated(collection, parts)
        if temporary_scene is not None:
            bpy.data.scenes.remove(temporary_scene)
        for datablock in owned:
            if datablock.users == 0:
                if isinstance(datablock, bpy.types.Mesh):
                    bpy.data.meshes.remove(datablock)
                elif isinstance(datablock, bpy.types.Armature):
                    bpy.data.armatures.remove(datablock)
                elif isinstance(datablock, bpy.types.Action):
                    bpy.data.actions.remove(datablock)
        atlas_resources.close(failed=not succeeded)
        # Native animation export visits frames in the private scene only.
        if (scene.frame_current, scene.frame_subframe) != original_frame:
            scene.frame_set(frame, subframe=subframe)
        context.view_layer.update()


def _normal_donor(context, source, rig, snapshot=None):
    normals, coordinates = snapshot if snapshot is not None else _normal_snapshot(context, source)
    donor = source.copy()
    donor.data = source.data.copy()
    donor.name = '_RBX Full Body Normal Donor'
    donor.animation_data_clear()
    donor.parent = None
    donor.matrix_world = source.matrix_world.copy()
    donor.hide_viewport = False
    donor['_rbx_normal_donor'] = True
    context.scene.collection.objects.link(donor)
    if donor.data.shape_keys:donor.shape_key_clear()
    for vertex, coordinate in zip(donor.data.vertices, coordinates):vertex.co = coordinate
    for modifier in list(donor.modifiers):
        if modifier.type == 'ARMATURE':modifier.object = rig
        else:donor.modifiers.remove(modifier)
    donor.data.update()
    donor.data.normals_split_custom_set(normals)
    return donor


def _write_bundle(context, objects, mapping, settings):
    from . import attachments, _body_export_names
    depsgraph = context.evaluated_depsgraph_get()
    from .attachments import accessory_marker_frame, studio_export_frame
    for original,clone in mapping.items():
        if original.get('rbx_attachment_name') or original.name.endswith('_Att'):
            world=accessory_marker_frame(original,clone.matrix_world.copy())
            clone.matrix_world=studio_export_frame(world,settings['global_matrix'])
    depsgraph.update()
    if any(obj.get('_rbx_export_result') for obj in objects):
        # Prepared materials are packed; embed them instead of referencing a
        # temporary extraction path from the original conversion.
        settings['path_mode']='COPY';settings['embed_textures']=True
    settings['use_custom_props']=True
    settings.setdefault('use_armature_deform_only',True)
    settings['add_leaf_bones']=False
    with _body_export_names(objects):
        # Keep user/Roblox metadata, omit tool-only bookkeeping from FBX.
        for exported in objects:
            if exported.get('rbx_export_name','').endswith('_Att'):
                for key in ('_rbx_temporary_export','_rbx_suite_attachment','rbx_attachment_name','rbx_export_name',attachments.GRIP_PITCH):
                    if key in exported:del exported[key]
                continue
            for name in list(exported.keys()):
                if name in (OWNER,'rbx_body_region','rbx_export_name') or name.startswith(('_rbx_','rbx_attachment_','rbx_cage_')):del exported[name]
        from .rig_export import save_rig_animation_only
        result = save_rig_animation_only(operator_proxy(context), context, **settings)
    return result


class operator_proxy:
    """The native writer only needs report() from its caller."""
    def __init__(self, context):
        self.context = context

    def report(self, level, message):
        if 'ERROR' in level:
            raise RuntimeError(message)
        print('Roblox Bundle Export:', message)


class RBXAVATAR_OT_build(bpy.types.Operator):
    bl_idname = 'rbx_avatar.build'
    bl_label = 'Validate Body Parts'
    bl_description = 'Check current-frame split parts and caps, then remove the test geometry; Show Parts creates an explicit preview'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        collection = None
        parts = []
        try:
            obj = source(context)
            scene = context.scene
            collection, parts = build_parts(context, obj, True, scene.rbx_avatar_cap_existing,
                                             scene.rbx_avatar_require_all, transient=True)
            hide_preview(context, obj)
            self.report({'INFO'}, 'Validated %d parts; validation geometry is removed' % len(parts))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc)); return {'CANCELLED'}
        finally:
            _remove_generated(collection, parts)


class RBXAVATAR_OT_show(bpy.types.Operator):
    bl_idname = 'rbx_avatar.show'
    bl_label = 'Show Body Mesh'
    bl_options = {'REGISTER', 'UNDO'}
    generated: BoolProperty(default=False, options={'HIDDEN'})

    def execute(self, context):
        try:
            obj = source(context)
            if self.generated:
                return bpy.ops.rbx_suite.preview()
            else:
                hide_preview(context, obj)
                context.view_layer.objects.active = obj
                obj.select_set(True)
            _redraw()
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc)); return {'CANCELLED'}


def export_summary(context, body):
    assets = export_assets(context, body)
    all_bones = deform_bones = attachments = cages = 0
    for obj in assets:
        if obj.type == 'ARMATURE':
            bones = obj.data.bones
            all_bones += len(bones)
            included = set()
            for bone in bones:
                if bone.use_deform:
                    while bone and bone.name not in included:
                        included.add(bone.name)
                        bone = bone.parent
            deform_bones += len(included)
        else:
            name = obj.get('rbx_attachment_name') or obj.get('rbx_cage_name') or obj.get('_rbx_prepared_name') or obj.name
            attachments += name.endswith('_Att')
            cages += is_body_cage_name(name)
    return sum(count > 0 for count in counts(body)[1:]), all_bones, deform_bones, attachments, cages


class _AvatarExportPanels:
    def __init__(self, layout):
        self.layout = layout

    def panel(self, panel_id, *, default_closed):
        return self.layout.panel('rbx_avatar_' + panel_id, default_closed=True)


class RBXAVATAR_OT_export(bpy.types.Operator, ExportHelper):
    bl_idname = 'rbx_avatar.export'
    bl_options = {'PRESET'}
    bl_label = 'Export FBX'
    bl_description = 'Export temporary capped parts, rig, attachments and cages without showing split geometry'
    filename_ext = '.fbx'
    __annotations__ = dict(native_fbx.ExportFBX.__annotations__)
    export_active_uv_only: BoolProperty(name='Export Active UV Only (Body)', default=True,
                                       description='Use the highlighted body UV map; cage UV maps are never trimmed')

    use_armature_deform_only: BoolProperty(name='Only Deform Bones', default=True)
    apply_scale_options: EnumProperty(name='Apply Scalings', items=[('FBX_SCALE_NONE','All Local',''),('FBX_SCALE_UNITS','FBX Units Scale',''),('FBX_SCALE_CUSTOM','FBX Custom Scale',''),('FBX_SCALE_ALL','FBX All','')], default='FBX_SCALE_UNITS')

    def invoke(self, context, event):
        from . import pose_preview
        pose_preview.stop()
        self.use_custom_props = True
        self.add_leaf_bones = False
        from .suite_ui import export_facs
        try:facs=export_facs(context.scene.rbx_avatar_source,context.scene) if context.scene.rbx_avatar_source else {}
        except RuntimeError as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        self.bake_anim = any(re.fullmatch(r'Frame[1-9]\d*',key) for key in facs)
        self.bake_anim_use_nla_strips = False
        self.bake_anim_use_all_actions = False
        self.use_armature_deform_only = True
        self.bake_anim_simplify_factor = 0.
        self._summary = None
        if context.scene.rbx_avatar_source:
            try:
                self._summary = export_summary(context, context.scene.rbx_avatar_source)
            except RuntimeError:
                pass  # The exporter reports ambiguous rig selection on execution.
        return ExportHelper.invoke(self, context, event)

    def draw(self, context):
        from . import _GeometryLayout
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        native_fbx.export_main(layout, self, False)
        settings = _AvatarExportPanels(layout)
        native_fbx.export_panel_include(settings, self, False)
        native_fbx.export_panel_transform(settings, self)
        geometry = _GeometryLayout(settings)
        native_fbx.export_panel_geometry(geometry, self)
        if geometry.body is not None:
            geometry.body.prop(self, 'export_active_uv_only')
        native_fbx.export_panel_armature(settings, self)
        native_fbx.export_panel_animation(settings, self)

        if getattr(self, '_summary', None):
            layout.separator()
            parts, bones, deform_bones, attachments, cages = self._summary
            column = layout.column(align=True)
            column.label(text=f'Body Parts: {parts} / {len(PARTS)}')
            column.label(text=f'Bones: {deform_bones if self.use_armature_deform_only else bones}')
            column.label(text=f'Attachments: {attachments}')
            column.label(text=f'Cages: {cages}')

    def execute(self, context):
        from . import pose_preview
        pose_preview.stop()
        try:
            obj = source(context)
            if obj.mode != 'OBJECT':
                raise RuntimeError('Switch the body to Object Mode before export')
            settings = self.as_keywords(ignore=('check_existing', 'filter_glob', 'ui_tab',
                                                 'filepath', 'export_active_uv_only'))
            result = export_bundle(context, obj, self.filepath, settings, self.export_active_uv_only)
            for warning in texture_warnings:self.report({'WARNING'}, warning)
            if not texture_warnings:self.report({'INFO'}, 'Avatar bundle exported; no temporary split parts remain')
            return result
        except Exception as exc:
            self.report({'ERROR'}, str(exc)); return {'CANCELLED'}


class RBXAVATAR_PT_tools(bpy.types.Panel):
    bl_label = 'Avatar Export'
    bl_idname = 'RBXAVATAR_PT_tools'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Roblox'

    def draw(self, context):
        pass


CLASSES = (RBXAVATAR_OT_setup, RBXAVATAR_OT_assign, RBXAVATAR_OT_select,
           RBXAVATAR_OT_build, RBXAVATAR_OT_show, RBXAVATAR_OT_export, RBXAVATAR_PT_tools)


@bpy.app.handlers.persistent
def _reset_previews_after_load(*args):
    _overlay_cache.clear()
    for scene in bpy.data.scenes:
        for collection in scene.collection.children:
            owner = collection.get(OWNER)
            if owner and any(part.get('rbx_body_region') in PARTS for part in collection.objects):
                collection.hide_viewport = True
                collection.hide_render = True
                for layer in scene.view_layers:
                    if owner.name in layer.objects:
                        owner.hide_set(False, view_layer=layer)


def _initialize_previews_when_ready():
    # addon_utils enables extensions under RestrictBlend: scene data is not
    # accessible until registration returns to Blender's event loop.
    if not hasattr(bpy.data, 'scenes'):
        return .1
    _ensure_scene_properties()
    for scene in bpy.data.scenes:
        if scene.rbx_avatar_source is None:
            _detect_source(scene)
        from .suite_ui import body_updated
        body_updated(scene,None)
    _reset_previews_after_load()
    return None


def _ensure_scene_properties():
    definitions = {
        'source': PointerProperty(name='Body Mesh', type=bpy.types.Object, poll=lambda self, obj: obj.type == 'MESH', update=lambda self,context: __import__(__package__+'.suite_ui',fromlist=['body_updated']).body_updated(self,context)),
        'part': EnumProperty(name='Body Part', items=[(str(i), name, '') for i, name in enumerate(PARTS, 1)]),
        'colours': BoolProperty(name='Show Region Colours', default=False, update=lambda self, context: _redraw()),
        'opacity': FloatProperty(name='Overlay Opacity', default=.65, min=.05, max=1., update=lambda self, context: _redraw()),
        'cap_existing': BoolProperty(name='Cap Existing Openings Too', default=True,
            description='Also closes existing mouth/eye/tongue openings; remaining holes block closed-part generation'),
        'require_all': BoolProperty(name='Require All 15 R15 Parts', default=True),
    }
    for name, definition in definitions.items():
        attribute = 'rbx_avatar_' + name
        if not hasattr(bpy.types.Scene, attribute):
            setattr(bpy.types.Scene, attribute, definition)


def _detect_source(scene):
    candidates = [obj for obj in scene.objects if obj.type == 'MESH'
                  and obj.data.attributes.get(REGION) is not None
                  and obj.get('rbx_body_region') not in PARTS]
    if len(candidates) == 1:
        scene.rbx_avatar_source = candidates[0]
        return candidates[0]
    return None


def _register_impl():
    if _overlay_changed not in bpy.app.handlers.depsgraph_update_post:bpy.app.handlers.depsgraph_update_post.append(_overlay_changed)
    global _handle
    _ensure_scene_properties()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _reset_previews_after_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_reset_previews_after_load)
    if not bpy.app.timers.is_registered(_initialize_previews_when_ready):
        bpy.app.timers.register(_initialize_previews_when_ready, first_interval=0.)
    if not bpy.app.background:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw_overlay, (), 'WINDOW', 'POST_VIEW')


def _registered_class(cls):
    found = getattr(bpy.types, cls.__name__, None)
    if found is not None:
        return found
    if issubclass(cls, bpy.types.Panel):
        return bpy.types.Panel.bl_rna_get_subclass_py(cls.bl_idname, None)
    category, name = cls.bl_idname.split('.', 1)
    identifier = category.upper() + '_OT_' + name
    return bpy.types.Operator.bl_rna_get_subclass_py(identifier, None)


def register():
    _cleanup_registration(remove_stale=True)
    try:
        _register_impl()
    except Exception:
        unregister()
        raise


def _cleanup_registration(remove_stale=False):
    _overlay_cache.clear()
    if _overlay_changed in bpy.app.handlers.depsgraph_update_post:bpy.app.handlers.depsgraph_update_post.remove(_overlay_changed)
    global _handle
    registered = [old for cls in CLASSES if (old := _registered_class(cls)) is not None
                  and (remove_stale or old.__module__ == __name__)]
    modules = {__name__} | {cls.__module__ for cls in registered}
    dictionaries = [globals()]
    for cls in registered:
        for method in ('execute', 'draw'):
            dictionary = getattr(getattr(cls, method, None), '__globals__', None)
            if dictionary is not None and all(dictionary is not item for item in dictionaries):
                dictionaries.append(dictionary)
    for callback in list(bpy.app.handlers.load_post):
        if (getattr(callback, '__name__', '') == '_reset_previews_after_load'
                and getattr(callback, '__module__', '') in modules):
            dictionary = getattr(callback, '__globals__', None)
            if dictionary is not None and all(dictionary is not item for item in dictionaries):
                dictionaries.append(dictionary)
            bpy.app.handlers.load_post.remove(callback)
    for dictionary in dictionaries:
        timer = dictionary.get('_initialize_previews_when_ready')
        if timer is not None and bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
        handle = dictionary.get('_handle')
        if handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
            except (ValueError, ReferenceError):
                pass
            dictionary['_handle'] = None
    _handle = None
    # Remove UI classes before their settings, and never tear down a newer
    # module's registration when an older module is disabled afterwards.
    for cls in reversed(CLASSES):
        old = _registered_class(cls)
        if old is not None and (remove_stale or old.__module__ == __name__):
            bpy.utils.unregister_class(old)
    if not any(_registered_class(cls) is not None for cls in CLASSES):
        for name in ('source', 'part', 'colours', 'legend', 'opacity', 'export_scope', 'export_collection', 'cap_existing', 'require_all'):
            attribute = 'rbx_avatar_' + name
            if hasattr(bpy.types.Scene, attribute):
                delattr(bpy.types.Scene, attribute)


def unregister():
    _cleanup_registration()
