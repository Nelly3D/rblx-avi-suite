"""Region- and landmark-guided cage fitting, retaining Roblox template topology/UVs."""
import bpy,bmesh,json
from mathutils import Vector,Matrix
from mathutils.bvhtree import BVHTree
from bpy.props import PointerProperty,CollectionProperty,StringProperty,IntProperty,FloatProperty,FloatVectorProperty,EnumProperty,BoolProperty
from . import avatar_parts as a
from .attachments import templates

HEAD_GUIDES={
 'MOUTH':('Mouth Center',(3,20,21,19,23,22,2,12,13,9,11,10)),
 'EYE_L':('Left Eye Center',(55,84,285,103,53,58,284,57)),
 'EYE_R':('Right Eye Center',(176,205,299,224,174,179,300,178)),
 'NECK':('Neck Base',(42,245,255,241,242,254,243,246,43,125,122,133,121,120,134,124))}
PAIRED_GUIDES = {
    'SHOULDER': ('Shoulder', 'LeftUpperArm', 'UpperTorso'),
    'ELBOW': ('Elbow', 'LeftUpperArm', 'LeftLowerArm'),
    'WRIST': ('Wrist', 'LeftLowerArm', 'LeftHand'),
    'PALM': ('Palm', 'LeftHand', None),
    'HIP': ('Hip', 'LeftUpperLeg', 'LowerTorso'),
    'KNEE': ('Knee', 'LeftUpperLeg', 'LeftLowerLeg'),
    'ANKLE': ('Ankle', 'LeftLowerLeg', 'LeftFoot'),
}
FACE_GUIDES = {
    'UPPER_LIP': ('Upper Lip', (3, 20, 10)),
    'LOWER_LIP': ('Lower Lip', (2, 22, 12)),
}
GUIDE_LABELS = {key: label for key, (label, _) in (HEAD_GUIDES | FACE_GUIDES).items()}
for key, (label, _, _) in PAIRED_GUIDES.items():
    for side, suffix in (('Left', 'L'), ('Right', 'R')):
        GUIDE_LABELS[f'{key}_{suffix}'] = f'{side} {label}'
GUIDE_ORDER = ('EYE_L', 'EYE_R', 'UPPER_LIP', 'LOWER_LIP', 'NECK') + tuple(
    f'{key}_{side}' for key in PAIRED_GUIDES for side in ('L', 'R')
)


def cage_body(scene):
    body = scene.rbx_cage_body or scene.rbx_avatar_source
    return body if body and body.name in scene.objects else None


def landmark_anchors(key):
    head = HEAD_GUIDES | FACE_GUIDES
    if key in head:
        return [('Head', head[key][1])]
    landmark, side = key.rsplit('_', 1)
    _, part, neighbor = PAIRED_GUIDES[landmark]
    if side == 'R':
        part = part.replace('Left', 'Right')
        neighbor = neighbor.replace('Left', 'Right') if neighbor else None
    cages = templates()['cages']
    points = [Vector(v) for v in cages[part+'_OuterCage']['vertices']]
    if not neighbor:
        center = sum(points, Vector()) / len(points)
        front = Vector((center.x, min(p.y for p in points), center.z))
        return [(part, sorted(range(len(points)), key=lambda i: (points[i]-front).length_squared)[:4])]
    adjacent = [Vector(v) for v in cages[neighbor+'_OuterCage']['vertices']]
    # Find matching neighborhoods on both sides of the template joint.
    distances = sorted(
        ((p-q).length_squared, i, j) for i, p in enumerate(points) for j, q in enumerate(adjacent)
    )
    indices = list(dict.fromkeys(i for _, i, _ in distances))[:6]
    other_indices = list(dict.fromkeys(j for _, _, j in distances))[:6]
    return [(part, indices), (neighbor, other_indices)]


def set_landmark(scene, body, key, world):
    points = [(key, body.matrix_world.inverted_safe() @ world)]
    if scene.rbx_cage_guide_mirror and key.endswith(('_L', '_R')):
        point = points[0][1].copy()
        point.x = -point.x
        points.append((key[:-1]+('R' if key.endswith('_L') else 'L'), point))
    for landmark, target in points:
        for part, indices in landmark_anchors(landmark):
            guide = next((g for g in scene.rbx_cage_guides
                          if g.part == part and g.landmark == landmark
                          and (g.body == body or (not g.body and body == scene.rbx_avatar_source))), None)
            if guide is None:
                guide = scene.rbx_cage_guides.add()
            guide.part = part
            guide.body = body
            guide.landmark = landmark
            guide.indices = json.dumps(indices)
            guide.vertex = indices[0]
            guide.target = target


def body_guides(scene, body):
    return [g for g in scene.rbx_cage_guides
            if g.body == body or (not g.body and body == scene.rbx_avatar_source)]


def guide_indices(guide):return json.loads(guide.indices) if guide.indices else [guide.vertex]

FACE_LOOPS = (HEAD_GUIDES['EYE_L'][1], HEAD_GUIDES['EYE_R'][1], HEAD_GUIDES['MOUTH'][1])


def face_edges():
    source = templates()['cages']['Head_OuterCage']
    counts = {}
    for face in source['faces']:
        for a, b in zip(face, face[1:]+face[:1]):
            edge = tuple(sorted((a,b)))
            counts[edge] = counts.get(edge,0)+1
    return [tuple(sorted((a,b))) for loop in FACE_LOOPS
            for a,b in zip(loop, loop[1:]+loop[:1]) if counts.get(tuple(sorted((a,b))))==1]


def guide_mesh(scene, body):
    return next((obj for obj in scene.objects if obj.get('_rbx_cage_guides_mesh') and obj.parent==body), None)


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


def cage_part(body):
    return next((part for part in a.PARTS if body.name.casefold()==(part+'_Geo').casefold()), None)


def fitted_points(source_coords, region):
    source_min, source_max = bounds(source_coords)
    target_min, target_max = bounds(region)
    return [Vector(tuple(
        target_min[i]+(point[i]-source_min[i])/(source_max[i]-source_min[i])*(target_max[i]-target_min[i])
        if source_max[i]-source_min[i]>1e-8 else (target_min[i]+target_max[i])*.5 for i in range(3)
    )) for point in source_coords]


CONTOUR_JOINTS = [('Head','UpperTorso'), ('LowerTorso','UpperTorso'), ('LeftUpperArm','UpperTorso'), ('RightUpperArm','UpperTorso'), ('LeftUpperLeg','LowerTorso'), ('RightUpperLeg','LowerTorso')] + [
    (side+distal, side+proximal)
    for side in ('Left','Right')
    for distal,proximal in (('LowerArm','UpperArm'),('Hand','LowerArm'),
                             ('LowerLeg','UpperLeg'),('Foot','LowerLeg'))
]


def joint_contour(part, other, source):
    first = source[part+'_OuterCage']
    second = source[other+'_OuterCage']
    pairs = {}
    for i, point in enumerate(first['vertices']):
        point = Vector(point)
        for j, candidate in enumerate(second['vertices']):
            if (point-Vector(candidate)).length_squared < 1e-10:
                pairs[i] = j
                break
    reverse = {j:i for i,j in pairs.items()}
    edges = set()
    for cage, indices in ((first, {i:i for i in pairs}), (second, reverse)):
        for face in cage['faces']:
            for a,b in zip(face,face[1:]+face[:1]):
                if a in indices and b in indices:
                    edges.add(tuple(sorted((indices[a],indices[b]))))
    neighbors = {i: sorted(b if a==i else a for a,b in edges if i in (a,b)) for i in pairs}
    if not pairs or any(len(adjacent)!=2 for adjacent in neighbors.values()):
        raise ValueError(f'Template contour for {part} and {other} is incomplete')
    loop = [min(pairs)]
    while len(loop)<len(pairs):
        next_index = next((i for i in neighbors[loop[-1]] if i not in loop),None)
        if next_index is None:
            raise ValueError(f'Template contour for {part} and {other} is disconnected')
        loop.append(next_index)
    return [(i,pairs[i]) for i in loop]


def contour_points(first, second, loop, tree, clearance):
    seeds = [(first[i]+second[j])*.5 for i,j in loop]
    center = sum(seeds,Vector())/len(seeds)
    # The oriented area of the loop defines the cross-section plane.
    normal = sum(((a-center).cross(b-center) for a,b in zip(seeds,seeds[1:]+seeds[:1])),Vector()).normalized()
    if normal.length_squared<.5:
        return seeds
    radius = max((p-center).length for p in seeds)
    result = []
    for seed in seeds:
        radial = seed-center
        radial -= normal*normal.dot(radial)
        direction = radial.normalized()
        origin = center+direction*radius*1.75
        hit,_,_,_ = tree.ray_cast(origin,-direction,radius*1.75)
        if hit is not None and (hit-seed).length<radius*.65:
            result.append(hit+direction*clearance)
        else:
            result.append(seed+direction*clearance)
    return result


def oriented_fit(part, source_points, target_points, basis):
    if part in ('Head','UpperTorso','LowerTorso','LeftFoot','RightFoot'):
        source_rotation,target_rotation=Matrix.Identity(3),basis
    else:
        source_rotation=part_basis(Matrix.Identity(3),source_points)
        target_rotation=part_basis(basis,target_points)
    source_inv=source_rotation.transposed()
    target_inv=target_rotation.transposed()
    return [target_rotation@point for point in fitted_points(
        [source_inv@point for point in source_points],
        [target_inv@point for point in target_points])]


def create_guide_mesh(context, body):
    scene = context.scene
    evaluated = body.evaluated_get(context.evaluated_depsgraph_get())
    mesh = evaluated.data
    regions = mesh.attributes.get(a.REGION)
    split = cage_part(body)
    by_part = {}
    if split:
        by_part[split] = [v.co.copy() for v in mesh.vertices]
    elif regions:
        for poly in mesh.polygons:
            region = regions.data[poly.index].value
            if 0 < region <= len(a.PARTS):
                by_part.setdefault(a.PARTS[region-1], set()).update(poly.vertices)
        by_part = {part: [mesh.vertices[i].co.copy() for i in ids] for part, ids in by_part.items()}
    if not by_part:
        raise ValueError('Assign body regions in Export Avatar first')
    sources = templates()['cages']
    mapped = {part: fitted_points([Vector(v) for v in sources[part+'_OuterCage']['vertices']], points)
              for part, points in by_part.items()}
    points, edges, mapping = [], [], []
    contours = []
    if 'Head' in mapped:
        ids = [i for loop in FACE_LOOPS for i in loop]
        offsets = {vertex: i for i, vertex in enumerate(ids)}
        edges = [(offsets[a], offsets[b]) for a,b in face_edges()]
        points.extend(mapped['Head'][i] for i in ids)
        mapping.extend([[['Head', [i]]] for i in ids])
    if not split:
        world = body.matrix_world
        inverse = world.inverted_safe()
        coords = [world@v.co for v in mesh.vertices]
        basis = body_basis(body,mesh,coords,regions)
        joint_maps = {part: oriented_fit(part,[Vector(v) for v in sources[part+'_OuterCage']['vertices']],
                                          [world@v for v in points],basis)
                      for part,points in by_part.items()}
        mesh.calc_loop_triangles()
        by_region = {}
        for triangle in mesh.loop_triangles:
            region = regions.data[triangle.polygon_index].value
            if 0<region<=len(a.PARTS):
                by_region.setdefault(a.PARTS[region-1], []).append(tuple(triangle.vertices))
        clearance = (max(v.z for v in coords)-min(v.z for v in coords))*scene.rbx_cage_clearance
        for part,other in CONTOUR_JOINTS:
            if part not in mapped or other not in mapped:
                continue
            loop = joint_contour(part, other, sources)
            tree = BVHTree.FromPolygons(coords,by_region[part]+by_region[other],all_triangles=True)
            start = len(points)
            ring = list(range(start,start+len(loop)))
            points.extend(inverse@point for point in contour_points(joint_maps[part],joint_maps[other],loop,tree,clearance))
            edges.extend(zip(ring,ring[1:]+ring[:1]))
            mapping.extend([[(part,[i]),(other,[j])] for i,j in loop])
            contours.append(ring)
    if 'Head' in mapped:
        head=sources['Head_OuterCage']
        boundary=set(HEAD_GUIDES['NECK'][1])
        head_edges={tuple(sorted((u,v))) for face in head['faces'] for u,v in zip(face,face[1:]+face[:1])}
        upper={v if u in boundary else u for u,v in head_edges if (u in boundary)!=(v in boundary)}
        links={u:[v if u==a else a for a,v in head_edges if u in (a,v) and a in upper and v in upper] for u in upper}
        if all(len(v)==2 for v in links.values()):
            loop=[min(upper)]
            while len(loop)<len(upper):
                loop.append(next(v for v in links[loop[-1]] if v not in loop))
            start=len(points)
            ring=list(range(start,start+len(loop)))
            points.extend(mapped['Head'][i] for i in loop)
            mapping.extend([[('Head',[i])] for i in loop])
            edges.extend(zip(ring,ring[1:]+ring[:1]))
            contours.append(ring)
    for part in ('LeftHand','RightHand'):
        if part not in mapped:
            continue
        source=sources[part+'_OuterCage']
        offsets={ids[0]:i for i,groups in enumerate(mapping) for name,ids in groups
                 if name==part and len(ids)==1}
        seeds=joint_maps[part] if not split else [body.matrix_world@point for point in mapped[part]]
        for index,point in enumerate(seeds):
            if index in offsets:
                continue
            offsets[index]=len(points)
            points.append(body.matrix_world.inverted_safe()@point)
            mapping.append([(part,[index])])
        existing={tuple(sorted(edge)) for edge in edges}
        for face in source['faces']:
            for first,second in zip(face,face[1:]+face[:1]):
                edge=tuple(sorted((offsets[first],offsets[second])))
                if edge not in existing:
                    edges.append(edge)
                    existing.add(edge)
    from . import cage_handles
    points, edges, mapping, contours, detail = cage_handles.reduce(points, mapping, contours, FACE_LOOPS if 'Head' in mapped else ())
    data = bpy.data.meshes.new('Cage Guides')
    data.from_pydata(points, edges, [])
    obj = bpy.data.objects.new('Cage Guides', data)
    scene.collection.objects.link(obj)
    obj.parent = body
    obj.show_in_front = True
    obj.hide_render = True
    obj.lock_location = obj.lock_rotation = obj.lock_scale = (True, True, True)
    obj['_rbx_cage_preview'] = True
    obj['_rbx_cage_guides_mesh'] = True
    obj['_rbx_guide_mapping'] = json.dumps(mapping)
    obj['_rbx_guide_face'] = 'Head' in mapped
    obj['_rbx_guide_contours'] = json.dumps(contours)
    obj['_rbx_guide_version'] = 3
    obj['_rbx_guide_detail'] = json.dumps(detail)
    obj['_rbx_guide_rest'] = json.dumps([list(point) for point in points])
    obj['_rbx_guide_edges'] = json.dumps(sorted(tuple(sorted(edge)) for edge in edges))
    data.use_mirror_x = True
    for vertex in data.vertices:
        vertex.select = False
    return obj


def edited_anchors(scene, body):
    obj = guide_mesh(scene, body)
    if not obj:
        return {}
    mapping = json.loads(obj['_rbx_guide_mapping'])
    expected = json.loads(obj['_rbx_guide_edges'])
    edges = sorted(sorted(edge.vertices) for edge in obj.data.edges)
    if len(obj.data.vertices)!=len(mapping) or edges!=expected or obj.data.polygons:
        raise ValueError('Cage guide topology changed. Undo added or deleted points before fitting')
    if '_rbx_guide_detail' in obj:
        from .cage_handles import expanded
        controls = [v.co for v in obj.data.vertices]
        anchors = {}
        for point, moved, groups in expanded(obj, controls):
            if moved:
                for part, indices in groups:
                    anchors.setdefault(part, []).append((indices,obj.matrix_world @ point))
        return anchors
    anchors = {}
    for vertex, rest, groups in zip(obj.data.vertices, json.loads(obj['_rbx_guide_rest']), mapping):
        if (vertex.co-Vector(rest)).length_squared<1e-12:
            continue
        target = obj.matrix_world @ vertex.co
        for part, indices in groups:
            anchors.setdefault(part, []).append((indices, target))
    return anchors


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


def outer_head_triangles(triangles, coords):
    """Ignore detached eyes, teeth and tongue when checking the head shell."""
    links = {}
    for a,b,c in triangles:
        links.setdefault(a,set()).update((b,c))
        links.setdefault(b,set()).update((a,c))
        links.setdefault(c,set()).update((a,b))
    remaining = set(links)
    components = {}
    while remaining:
        root = remaining.pop()
        pending = [root]
        while pending:
            vertex = pending.pop()
            components[vertex] = root
            adjacent = links[vertex] & remaining
            remaining.difference_update(adjacent)
            pending.extend(adjacent)
    areas = {}
    for a,b,c in triangles:
        root = components[a]
        areas[root] = areas.get(root,0)+(coords[b]-coords[a]).cross(coords[c]-coords[a]).length
    if not areas:
        return triangles
    main = max(areas,key=areas.get)
    return [tri for tri in triangles if components[tri[0]]==main]


class _Regions:
    def __init__(self, values):
        from types import SimpleNamespace
        self.data = [SimpleNamespace(value=v) for v in values]


def cage_regions(body, mesh, rig):
    """Split the body for caging the way Roblox does: at the rig's joints.

    Each face goes to the body part whose bone (or a child such as a finger or
    the jaw) has the most skin weight on it. Returns None when the rig cannot
    tell every part apart, so the painted body regions are used instead."""
    if not rig or rig.type != 'ARMATURE' or not body.vertex_groups:
        return None
    def owner(name):
        bone = rig.data.bones.get(name)
        while bone:
            if bone.name in a.PARTS:
                return bone.name
            if bone.name in ('HeadBase', 'DynamicHead'):
                return 'Head'
            bone = bone.parent
        return None
    group_part = {g.index: owner(g.name) for g in body.vertex_groups}
    vertex_part = []
    for vertex in mesh.vertices:
        totals = {}
        for g in vertex.groups:
            part = group_part.get(g.group)
            if part and g.weight > 0:
                totals[part] = totals.get(part, 0)+g.weight
        vertex_part.append(max(totals, key=totals.get) if totals else None)
    if len({p for p in vertex_part if p}) < len(a.PARTS):
        return None
    values = []
    for poly in mesh.polygons:
        counts = {}
        for i in poly.vertices:
            if vertex_part[i]:
                counts[vertex_part[i]] = counts.get(vertex_part[i], 0)+1
        values.append(a.PARTS.index(max(counts, key=counts.get))+1 if counts else 0)
    return _Regions(values)


def repair_wire_clearance(context, wire, parts):
    """Resolve sampled penetrations on the welded surface in its displayed pose."""
    body = cage_body(context.scene)
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    target = body.evaluated_get(depsgraph)
    mesh = target.data
    mesh.calc_loop_triangles()
    coords = [target.matrix_world @ v.co for v in mesh.vertices]
    height = max(p.z for p in coords)-min(p.z for p in coords)
    margin = height*context.scene.rbx_cage_clearance
    tolerance = max(height*.00015, 1e-8)
    flip = target.matrix_world.to_3x3().determinant()<0
    attr = cage_regions(body, mesh, wire.parent) or mesh.attributes.get(a.REGION)
    split = cage_part(body)
    by_region = {}
    for tri in mesh.loop_triangles:
        region = split or (a.PARTS[attr.data[tri.polygon_index].value-1]
                           if 0<attr.data[tri.polygon_index].value<=len(a.PARTS) else '')
        by_region.setdefault(region,[]).append(tuple(tri.vertices))
    mapping = json.loads(wire['_rbx_cage_fitted_wire'])
    samples = {}
    for part in parts:
        key = part['rbx_cage_part']
        triangles = by_region[key]
        if key=='Head':
            triangles = outer_head_triangles(triangles,coords)
        tree = BVHTree.FromPolygons(coords,triangles,all_triangles=True)
        indices = mapping[key]
        # Sample corners, edge midpoints and face interiors to catch bridging through convex areas.
        locations = {(i,) for i in indices}
        for poly in part.data.polygons:
            face = tuple(indices[i] for i in poly.vertices)
            locations.add(face)
            locations.update(tuple(sorted((i,j))) for i,j in zip(face,face[1:]+face[:1]))
            for i in range(1,len(face)-1):
                locations.add((face[0],face[i],face[i+1]))
        samples[key] = (tree, sorted(locations))

    rig = wire.parent
    transforms = []
    for vertex in wire.data.vertices:
        matrix = wire.matrix_world.copy()
        if rig and rig.data.pose_position!='REST' and vertex.groups:
            influences = {wire.vertex_groups[g.group].name:g.weight for g in vertex.groups}
            matrix = matrix @ skin_matrix(influences,rig)
        transforms.append(matrix)
    initial = [matrix@v.co for matrix,v in zip(transforms,wire.data.vertices)]
    values = [point.copy() for point in initial]
    neighbors = [set() for _ in values]
    for edge in wire.data.edges:
        i,j = edge.vertices
        neighbors[i].add(j)
        neighbors[j].add(i)
    scales = [sorted((initial[i]-initial[j]).length for j in linked) for i,linked in enumerate(neighbors)]
    from .cage_helpers import helper_anchors
    locked = {mapping[part][i] for part, pins in helper_anchors(context.scene, body).items() if part in mapping for i in pins}
    head = set(mapping.get('Head', ()))
    limits = [min(height*(.04 if i in head else .025),
                  max(margin*2,row[len(row)//2]*(.95 if i in head else .6))) if row else margin
              for i,row in enumerate(scales)]
    for i in locked:
        limits[i] = -1.  # helpers decide these points

    def measure(points, collect=False):
        shifts = [Vector() for _ in points] if collect else None
        counts = [0]*len(points) if collect else None
        contacts = {}
        penalty = 0.
        for key,(tree,locations) in samples.items():
            count = 0
            for ids in locations:
                point = sum((points[i] for i in ids),Vector())/len(ids)
                hit,normal,_,_ = tree.find_nearest(point)
                if hit is None:
                    continue
                if flip:
                    normal = -normal
                signed = (point-hit).dot(normal)
                if signed < -tolerance:
                    count += 1
                    penalty += signed*signed
                    if collect:
                        for i in ids:
                            shifts[i] += normal*min(margin-signed,limits[i])
                            counts[i] += 1
            contacts[key] = count
        return penalty,contacts,shifts,counts

    before = measure(values)[1]
    for _ in range(18):
        score,_,shifts,counts = measure(values,True)
        if not score:
            break
        direct = [shift/max(count,1) for shift,count in zip(shifts,counts)]
        deltas = [direct[i]*.8+sum((direct[j] for j in linked),Vector())*.2/max(1,len(linked))
                  for i,linked in enumerate(neighbors)]
        for scale in (1.,.5,.25):
            trial = [point.copy() for point in values]
            for i,point in enumerate(values):
                candidate = point+deltas[i]*scale
                if (candidate-initial[i]).length>limits[i]:
                    continue
                if any((reference:=initial[i]-initial[j]).length>tolerance and
                       ((edge:=candidate-trial[j]).length<reference.length*.5 or
                        edge.length>reference.length*1.6 or edge.dot(reference)<0)
                       for j in neighbors[i]):
                    continue
                trial[i] = candidate
            if measure(trial)[0]<score:
                values = trial
                break
        else:
            break
    after = measure(values)[1]
    # Resolve triangle crossings that fall between the original clearance samples.
    triangles = [tuple(tri.vertices) for tri in mesh.loop_triangles]
    body_tree = BVHTree.FromPolygons(coords, triangles, all_triangles=True)
    faces = [tuple(face.vertices) for face in wire.data.polygons]
    normals = [(coords[b]-coords[a]).cross(coords[c]-coords[a]).normalized()
               for a,b,c in triangles]
    baseline = values[:]
    best = values[:]
    best_count = float('inf')
    for _ in range(80):
        overlaps = BVHTree.FromPolygons(values, faces).overlap(body_tree)
        if len(overlaps) < best_count:
            best, best_count = values[:], len(overlaps)
        if not overlaps:
            break
        shifts = {}
        for face_id, triangle_id in overlaps:
            normal = -normals[triangle_id] if flip else normals[triangle_id]
            surface = coords[triangles[triangle_id][0]]
            face = faces[face_id]
            moved = False
            for i in face:
                depth = margin + (surface-values[i]).dot(normal)
                if depth > 0:
                    moved = True
                    shifts.setdefault(i, []).append(normal * min(depth, height*.004))
            if not moved:
                # A convex body feature pokes through the face between its corners:
                # lift the whole face by how far the body rises above it.
                corners = [values[i] for i in face]
                center = sum(corners, Vector())/len(corners)
                lift = (corners[1]-corners[0]).cross(corners[-1]-corners[0]).normalized()
                if lift.dot(normal) < 0:
                    lift = -lift
                rise = max((coords[v]-center).dot(lift) for v in triangles[triangle_id]) + margin
                if rise > 0:
                    for i in face:
                        shifts.setdefault(i, []).append(lift * min(rise, height*.004))
        if not shifts:
            break
        trial = values[:]
        for i, offsets in shifts.items():
            candidate = values[i] + sum(offsets, Vector()) / len(offsets)
            if (candidate-baseline[i]).length > limits[i]:
                continue
            for j in neighbors[i]:
                reference = baseline[i]-baseline[j]
                edge = candidate-trial[j]
                if reference.length > tolerance and (edge.dot(reference) <= 0 or
                        edge.length < reference.length*.45 or edge.length > reference.length*1.7):
                    break
            else:
                trial[i] = candidate
        values = trial
    values = best
    after = measure(values)[1]
    for vertex,point,matrix in zip(wire.data.vertices,values,transforms):
        if (point-initial[vertex.index]).length_squared>0:
            vertex.co = matrix.inverted_safe()@point
    wire.data.update()
    for part in parts:
        key = part['rbx_cage_part']
        part['_rbx_cage_contacts_before_repair'] = before[key]
        part['_rbx_cage_contacts'] = after[key]


def shrink_wire(context, wire, parts):
    """Fit the welded cage from outside in, in its displayed pose."""
    from .cage_shrink import inflate_fit
    body = cage_body(context.scene)
    context.view_layer.update()
    target = body.evaluated_get(context.evaluated_depsgraph_get())
    mesh = target.data
    mesh.calc_loop_triangles()
    coords = [target.matrix_world @ v.co for v in mesh.vertices]
    height = max(p.z for p in coords)-min(p.z for p in coords)
    clearance = height*context.scene.rbx_cage_clearance
    rig = wire.parent
    transforms = []
    for vertex in wire.data.vertices:
        matrix = wire.matrix_world.copy()
        if rig and rig.data.pose_position!='REST' and vertex.groups:
            influences = {wire.vertex_groups[g.group].name:g.weight for g in vertex.groups}
            matrix = matrix @ skin_matrix(influences,rig)
        transforms.append(matrix)
    points = [matrix@v.co for matrix,v in zip(transforms,wire.data.vertices)]
    faces = [tuple(face.vertices) for face in wire.data.polygons]
    attr = mesh.attributes.get(a.REGION)
    split = cage_part(body)
    body_parts = [None]*len(coords)
    for poly in mesh.polygons:
        value = attr.data[poly.index].value if attr else 0
        part = split or (a.PARTS[value-1] if 0<value<=len(a.PARTS) else None)
        for index in poly.vertices:
            body_parts[index] = part
    mapping = json.loads(wire['_rbx_cage_fitted_wire'])
    owner = {}
    for part,indices in mapping.items():
        for index in indices:
            owner.setdefault(index,set()).add(part)
    face_parts = []
    for face in faces:
        shared = set.intersection(*(owner[i] for i in face))
        face_parts.append(next(iter(shared)) if len(shared)==1 else (sorted(shared)[0] if shared else None))
    # The face needs room to cover lips and brows; small parts such as hands stay close to the template.
    caps = [2.5 if 'Head' in owner.get(i,()) else .8 for i in range(len(points))]
    fitted, outside = inflate_fit(points, faces, coords, body_parts, face_parts, clearance, caps=caps)
    for vertex,point,matrix in zip(wire.data.vertices,fitted,transforms):
        vertex.co = matrix.inverted_safe()@point
    wire.data.update()
    wire['_rbx_cage_outside'] = outside


def mirror_pairs(mapping):
    """Pair each welded cage point with its left/right twin on the template."""
    from mathutils.kdtree import KDTree
    source = templates()['cages']
    position = {}
    for part, indices in mapping.items():
        for k, index in enumerate(indices):
            position.setdefault(index, Vector(source[part+'_OuterCage']['vertices'][k]))
    keys = sorted(position)
    tree = KDTree(len(keys))
    for n, index in enumerate(keys):
        tree.insert(position[index], n)
    tree.balance()
    pairs = {}
    for index in keys:
        p = position[index]
        found, n, distance = tree.find(Vector((-p.x, p.y, p.z)))
        if found is not None and distance < 1e-4:
            pairs[index] = keys[n]
    return pairs


def symmetric_coords(coords, mapping):
    """Average each point with its mirrored twin so the cage is exactly symmetrical."""
    pairs = mirror_pairs(mapping)
    result = [Vector(c) for c in coords]
    for i, j in pairs.items():
        a, b = Vector(coords[i]), Vector(coords[j])
        result[i] = Vector(((a.x-b.x)*.5, (a.y+b.y)*.5, (a.z+b.z)*.5))
    return result


def pin_helpers(context, wire, mapping):
    """Put helper-pinned points exactly on their helpers in the displayed pose."""
    from .cage_helpers import helper_anchors
    targets = {}
    for part, pins in helper_anchors(context.scene, cage_body(context.scene)).items():
        if part in mapping:
            for i, point in pins.items():
                targets.setdefault(mapping[part][i], []).append(point)
    rig = wire.parent
    for index, points in targets.items():
        vertex = wire.data.vertices[index]
        matrix = wire.matrix_world.copy()
        if rig and rig.data.pose_position!='REST' and vertex.groups:
            matrix = matrix @ skin_matrix({wire.vertex_groups[g.group].name:g.weight for g in vertex.groups}, rig)
        vertex.co = matrix.inverted_safe() @ (sum(points, Vector())/len(points))
    wire.data.update()


def join_preview(context, parts):
    scene = context.scene
    coords, faces, groups, mapping = shared_wire_data(parts)
    coords = symmetric_coords(coords, mapping)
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
    from .cage_drag import body_surfaces
    from .cage_contours import posed_matrix
    trees,margin = body_surfaces(context,obj)
    sources = templates()['cages']
    from .cage_helpers import helpers as _helpers
    pinned_rings = bool(_helpers(scene, cage_body(scene)))
    for first,second in ([] if pinned_rings else CONTOUR_JOINTS):
        if first not in mapping or second not in mapping:
            continue
        for index,_ in joint_contour(first,second,sources):
            i = mapping[first][index]
            vertex = obj.data.vertices[i]
            # posed_matrix uses the fitted cage's pose during direct editing.
            matrix = obj.matrix_world
            if obj.parent and obj.parent.data.pose_position=='POSE' and vertex.groups:
                weights = {obj.vertex_groups[g.group].name:g.weight for g in vertex.groups}
                matrix = matrix @ skin_matrix(weights,obj.parent)
            point = matrix @ vertex.co
            hit,normal,_,_ = min((trees[n].find_nearest(point) for n in (first,second)),key=lambda x:x[3])
            vertex.co = matrix.inverted_safe() @ (hit+normal*margin)
    obj.data.update()
    # Resolve clearance last so joint snapping cannot push faces back into the body.
    # Clearance is handled per part by conform_fit (face lift), so no extra repair pass here.
    # Clearance repair works per point; restore exact left/right symmetry afterwards.
    for vertex, point in zip(obj.data.vertices, symmetric_coords([v.co.copy() for v in obj.data.vertices], mapping)):
        vertex.co = point
    obj.data.update()
    pin_helpers(context, obj, mapping)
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

def bounds(points):return (Vector(tuple(min(p[i] for p in points) for i in range(3))),Vector(tuple(max(p[i] for p in points) for i in range(3))))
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

def contact_samples(vertices,faces):
    for face in faces:
        yield tuple(face),sum((vertices[i] for i in face),Vector())/len(face)
        for j,index in enumerate(face):
            pair=(index,face[(j+1)%len(face)])
            yield pair,(vertices[pair[0]]+vertices[pair[1]])*.5

def fit_surface(initial, faces, tree, clearance, anchors, flip):
    """Relax toward the surface while retaining the template's local edge flow."""
    neighbors = [set() for _ in initial]
    for face in faces:
        for a, b in zip(face, face[1:]+face[:1]):
            neighbors[a].add(b)
            neighbors[b].add(a)
    lengths = [{j:(point-initial[j]).length for j in linked}
               for point, linked in zip(initial, neighbors)]
    def acceptable(i, point, values):
        for j, length in lengths[i].items():
            if length<1e-8:
                continue
            edge=point-values[j]
            rest=initial[i]-initial[j]
            if not .38*length<=edge.length<=1.85*length or edge.dot(rest)<0:
                return False
        return True

    offsets = [Vector() for _ in initial]
    # Spread landmark movement along connected cage edges.
    for _ in range(22):
        offsets = [anchors[i]-point if i in anchors else
                   .94*sum((offsets[j] for j in neighbors[i]),Vector())/max(1,len(neighbors[i]))
                   for i,point in enumerate(initial)]
    values = [point.copy() for point in initial]
    # Advance the complete warp together so neighboring guides can move coherently.
    for fraction in (1.,.8,.6,.4,.2):
        warped = [point+offset*fraction for point,offset in zip(initial,offsets)]
        if all(acceptable(i,point,warped) for i,point in enumerate(warped)):
            values = warped
            break
    def surface(point):
        location, normal, _, _ = tree.find_nearest(point)
        if location is None:
            return None, None
        return location, (-normal if flip else normal)

    def loose(i, point, values):
        # Only reject folds and extreme stretching; smoothing restores even spacing.
        for j, length in lengths[i].items():
            if length<1e-8:
                continue
            edge=point-values[j]
            if not .2*length<=edge.length<=3.*length or edge.dot(initial[i]-initial[j])<=0:
                return False
        return True

    free = [i for i in range(len(values)) if i not in anchors]
    medians = []
    for i in range(len(values)):
        rest_edges = sorted(length for length in lengths[i].values() if length>1e-8)
        medians.append(rest_edges[len(rest_edges)//2] if rest_edges else 0.)
    # Alternate surface projection with tangential smoothing so the cage follows
    # strong shape changes (jaw, knees, thumbs) while keeping template spacing.
    for step in range(40):
        weight = .35 if step<30 else .15
        for i in free:
            point = values[i]
            location, normal = surface(point)
            if location is None:
                continue
            correction = location+normal*clearance-point
            limit = medians[i]*.6
            if limit and correction.length>limit:
                correction.length = limit
            linked = neighbors[i]
            if linked:
                average = sum((values[j] for j in linked), Vector())/len(linked)
                rest = sum((initial[j] for j in linked), Vector())/len(linked)-initial[i]
                relax = average-point-rest
                relax -= normal*normal.dot(relax)
                correction += relax*weight
            for factor in (1.,.5,.25):
                candidate = point+correction*factor
                if loose(i,candidate,values):
                    values[i]=candidate
                    break
    # Final pass: nothing may stay inside the surface.
    for i in free:
        location, normal = surface(values[i])
        if location is not None and (values[i]-location).dot(normal)<clearance*.5:
            candidate = location+normal*clearance
            if loose(i,candidate,values):
                values[i] = candidate
    contacts = 0
    for _,point in contact_samples(values,faces):
        location,normal,_,_=tree.find_nearest(point)
        if location is not None and (point-location).dot(-normal if flip else normal)<-clearance*.5:
            contacts += 1
    return values,contacts


def body_basis(body, mesh, coords, attr):
    fallback = body.matrix_world.to_quaternion().to_matrix()
    if not attr:
        return fallback
    points = {}
    for poly in mesh.polygons:
        region = attr.data[poly.index].value
        if 0<region<=len(a.PARTS):
            points.setdefault(a.PARTS[region-1],set()).update(poly.vertices)
    def center(part):
        ids = points.get(part)
        return sum((coords[i] for i in ids),Vector())/len(ids) if ids else None
    left,right,head,hips = map(center,('LeftUpperArm','RightUpperArm','Head','LowerTorso'))
    if any(p is None for p in (left,right,head,hips)):
        return fallback
    x=(left-right).normalized()
    y=(head-hips).cross(x).normalized()
    if y.length_squared<.5:
        return fallback
    return Matrix((x,y,x.cross(y))).transposed()


def part_basis(basis, points):
    # The longitudinal axis follows the mesh rather than the reference bone roll.
    center=sum(points,Vector())/len(points)
    offsets=[point-center for point in points]
    axis=max(offsets,key=lambda p:p.length_squared).normalized()
    for _ in range(9):
        axis=sum((p*p.dot(axis) for p in offsets),Vector()).normalized()
    up=basis.col[2]
    if axis.dot(up)<0:axis=-axis
    x=basis.col[1].cross(axis).normalized()
    if x.length_squared<.5 or axis.length_squared<.5:
        return basis
    return Matrix((x,axis.cross(x),axis)).transposed()


def _face_bone(rig, include, side=None):
    """Find a facial bone by name parts, e.g. ('eye',) on the left side."""
    import re
    best=None
    matches=[]
    for bone in rig.pose.bones:
        name=bone.name.casefold()
        if not all(word in name for word in include) or any(word in name for word in ('brow','lid','lash','track','target','ctrl','mch')):
            continue
        if side:
            left=bool(re.search(r'(^|[^a-z])l([^a-z]|$)|left',name))
            right=bool(re.search(r'(^|[^a-z])r([^a-z]|$)|right',name))
            if (side=='L' and (not left or right)) or (side=='R' and (not right or left)):
                continue
        score=(not bone.bone.use_deform, len(name))
        if best is None or score<best[0]:
            best=(score,bone)
            matches=[bone]
        elif score==best[0]:
            matches.append(bone)
    if not best:
        return None
    # Without a side, average equally good matches (e.g. UpperLip.L/.C/.R) so the point stays centred.
    return rig.matrix_world@(sum((b.head for b in matches),Vector())/len(matches)) if not side else rig.matrix_world@best[1].head


# Template hand cage points at the finger tips, found on the Roblox template
# hand cage (fixed topology): thumb tip, index tip, middle tip, pinky tip.
HAND_TIPS = {
    'LeftHand': {'Thumb': (25, 24), 'Index': (18, 17), 'Middle': (35,), 'Pinky': (16, 15)},
    'RightHand': {'Thumb': (35, 34), 'Index': (14, 15), 'Middle': (13,), 'Pinky': (28, 27)},
}
# Template points in the webbing between thumb and index finger.
HAND_WEB = {'LeftHand': (2, 21), 'RightHand': (17, 40)}


def _finger_bones(rig, part, finger):
    side = part[:-4]
    names = [b.name for b in rig.pose.bones if b.name.startswith(side) and finger in b.name and 'Hand' in b.name]
    return [rig.pose.bones[n] for n in sorted(names)]


def auto_hand_anchors(rig, part, tree, clearance):
    """Put the template's finger-tip points on the tips of the rig's thumb and fingers."""
    anchors = {}
    for finger, ids in HAND_TIPS[part].items():
        bones = _finger_bones(rig, part, finger)
        if not bones:
            continue
        last = bones[-1]
        head = rig.matrix_world @ last.head
        tail = rig.matrix_world @ last.tail
        direction = (tail-head).normalized()
        hit = tree.ray_cast(head, direction)[0]
        tip = (hit if hit is not None else tail) + direction*clearance
        for i in ids:
            anchors[i] = tip
    thumb, index = _finger_bones(rig, part, 'Thumb'), _finger_bones(rig, part, 'Index')
    if len(thumb) >= 2 and index:
        # Pull the webbing down between the thumb and the index finger.
        web = rig.matrix_world @ ((thumb[1].head+index[0].head)*.5)
        hit, normal, _, _ = tree.find_nearest(web)
        if hit is not None:
            for i in HAND_WEB[part]:
                anchors[i] = hit+normal*clearance
    return anchors


def _rim(center, front, template_loop, coords, normals, candidates, radius, clearance, half_width=None):
    """Match a template loop to the visible rim of an opening (eyelids, lips).

    For each template point, look in the same direction from the opening's
    centre and take the closest body point that still faces forward: that is
    the edge of the eyelid or lip as seen from the front."""
    up = Vector((0, 0, 1))
    side = up.cross(front).normalized()
    up = front.cross(side).normalized()
    def planar(v):
        return Vector((v.dot(side), v.dot(up)))
    tcenter = sum(template_loop, Vector())/len(template_loop)
    usable = []
    for i in candidates:
        if normals[i].dot(front) < .3:
            continue
        offset = planar(coords[i]-center)
        if 1e-6 < offset.length < radius:
            usable.append((i, offset))
    if len(usable) < len(template_loop):
        return None
    if half_width:
        # Second pass: match by position across the opening, upper or lower lid/lip.
        offsets = [planar(p-tcenter) for p in template_loop]
        template_half = max(abs(o.x) for o in offsets) or 1.
        template_height = max(abs(o.y) for o in offsets) or 1.
        result = []
        for o in offsets:
            u = o.x/template_half*half_width
            corner = abs(o.y) < template_height*.25
            best = None
            for i, offset in usable:
                if not corner and offset.y*o.y <= 0:
                    continue
                # Prefer points at the same place across the opening, then the closest to its middle line.
                score = abs(offset.y)+abs(offset.x-u)*3.
                if best is None or score < best[0]:
                    best = (score, i)
            if best is None:
                return None
            result.append(coords[best[1]]+normals[best[1]]*clearance)
        return result
    result = []
    for point in template_loop:
        direction = planar(point-tcenter)
        if direction.length < 1e-9:
            return None
        direction.normalize()
        best = None
        for i, offset in usable:
            if offset.normalized().dot(direction) > .9:
                if best is None or offset.length < best[0]:
                    best = (offset.length, i)
        if best is None:
            return None
        i = best[1]
        result.append(coords[i]+normals[i]*clearance)
    return result


# Template ear tabs: the body rarely has matching ears, so they keep the
# template's layout while fitting and are then laid flat on the head.
EARS = (45, 46, 47, 51, 52, 118, 119)


def head_ears(template):
    ears = set(EARS)
    for i in EARS:
        x, y, z = template[i]
        ears.add(min(range(len(template)), key=lambda j: (template[j][0]+x)**2+(template[j][1]-y)**2+(template[j][2]-z)**2))
    return ears


def _eye_opening(center, front, template_loop, coords, triangles, piece, spacing, clearance):
    """Fit a template eye loop around the part of the eye that shows between the lids.

    Rays from the front find where the eye piece is visible; the template loop
    keeps its own shape, is fitted to that visible area and laid on the first
    surface the rays meet (eyelid or eye), so it never sinks into the socket."""
    from mathutils.bvhtree import BVHTree
    if not piece:
        return None
    used = sorted({v for t in triangles for v in t})
    remap = {v: k for k, v in enumerate(used)}
    tree = BVHTree.FromPolygons([coords[v] for v in used], [[remap[v] for v in t] for t in triangles])
    eye_faces = {k for k, t in enumerate(triangles) if all(v in piece for v in t)}
    up = Vector((0, 0, 1))
    side = up.cross(front).normalized()
    up = front.cross(side).normalized()
    reach = spacing*.6
    start = center+front*spacing*3
    seen = []
    steps = 40
    for a in range(-steps, steps+1):
        for b in range(-steps, steps+1):
            u, w = a/steps*reach, b/steps*reach
            hit, _, face, _ = tree.ray_cast(start+side*u+up*w, -front, spacing*6)
            if hit is not None and face in eye_faces:
                seen.append((u, w))
    if len(seen) < 8:
        return None
    us, ws = [u for u, _ in seen], [w for _, w in seen]
    middle = Vector(((min(us)+max(us))*.5, (min(ws)+max(ws))*.5))
    half = Vector(((max(us)-min(us))*.5, (max(ws)-min(ws))*.5))
    tcenter = sum(template_loop, Vector())/len(template_loop)
    offsets = [Vector(((p-tcenter).dot(side), (p-tcenter).dot(up))) for p in template_loop]
    tu = max(abs(o.x) for o in offsets) or 1.
    tw = max(abs(o.y) for o in offsets) or 1.
    result = []
    for o in offsets:
        # Sit just outside the visible eye so the lid edge stays inside the loop.
        u = middle.x+o.x/tu*half.x*1.1
        w = middle.y+o.y/tw*half.y*1.15
        hit, normal, _, _ = tree.ray_cast(start+side*u+up*w, -front, spacing*6)
        if hit is None:
            return None
        if normal.dot(front) < 0:
            normal = -normal
        result.append(hit+normal*clearance)
    return result


def auto_face_rims(rig, triangles, coords, mesh, body, initial, clearance, whole=()):
    """Snap the template's eye and mouth loops onto the model's eye and lip openings."""
    eyes = {side: _face_bone(rig, ('eye',), side) for side in ('L', 'R')}
    upper, lower = _face_bone(rig, ('upper', 'lip')), _face_bone(rig, ('lower', 'lip'))
    corners = [_face_bone(rig, ('corner',), side) for side in ('L', 'R')]
    if not all(eyes.values()):
        return {}
    ids = {i for t in triangles for i in t}
    center = sum((coords[i] for i in ids), Vector())/len(ids)
    front = (eyes['L']+eyes['R'])*.5-center
    front.z = 0
    if front.length_squared < 1e-12:
        return {}
    front.normalize()
    rotation = body.matrix_world.to_3x3().inverted_safe().transposed()
    normals = {i: (rotation@mesh.vertices[i].normal).normalized() for i in ids}
    if body.matrix_world.determinant() < 0:
        normals = {i: -n for i, n in normals.items()}
    spacing = (eyes['L']-eyes['R']).length
    # Eye bones often sit behind the eye; a detached eyeball or eye shell
    # near the bone marks the real opening.
    shell = set(triangles)
    links = {}
    for t in whole:
        if t not in shell:
            for v in t:
                links.setdefault(v, set()).update(t)
    pieces, seen = [], set()
    for start in links:
        if start in seen:
            continue
        stack, piece = [start], set()
        while stack:
            v = stack.pop()
            if v in seen:
                continue
            seen.add(v)
            piece.add(v)
            stack.extend(links[v]-seen)
        middle = sum((coords[v] for v in piece), Vector())/len(piece)
        pieces.append((middle, sum((coords[v]-middle).length for v in piece)/len(piece), piece))
    widths = {'L': spacing*.3, 'R': spacing*.3}
    eye_pieces = {}
    for side in ('L', 'R'):
        sign = 1 if eyes[side].x >= (eyes['L'].x+eyes['R'].x)*.5 else -1
        nearby = [item for item in pieces if (item[0]-eyes[side]).length < spacing and (item[0].x-(eyes['L'].x+eyes['R'].x)*.5)*sign > 0]
        if nearby:
            eyes[side], widths[side], eye_pieces[side] = min(nearby, key=lambda item: (item[0]-eyes[side]).length)
    anchors = {}
    openings = []
    for key, side in (('EYE_L', 'L'), ('EYE_R', 'R')):
        rim = _eye_opening(eyes[side], front, [initial[i] for i in HEAD_GUIDES[key][1]], coords, list(whole) or list(triangles), eye_pieces.get(side), spacing, clearance)
        if rim:
            anchors.update(zip(HEAD_GUIDES[key][1], rim))
        else:
            openings.append((key, eyes[side], spacing*.45, widths[side]))
    if upper and lower:
        width = (corners[0]-corners[1]).length if all(corners) else spacing
        openings.append(('MOUTH', (upper+lower)*.5, width*.75, width*.5))
    for key, guess, radius, half in openings:
        loop = HEAD_GUIDES[key][1]
        template_loop = [initial[i] for i in loop]
        rim = None
        middle = guess
        rim = (_rim(middle, front, template_loop, coords, normals, ids, radius, clearance, half)
               or _rim(middle, front, template_loop, coords, normals, ids, radius, clearance))
        if rim:
            anchors.update(zip(loop, rim))
    return anchors


def auto_face_anchors(rig, tree, triangles, coords):
    """Line the template's eye and mouth loops up with the rig's eye and lip bones."""
    eyes={side:_face_bone(rig,('eye',),side) for side in ('L','R')}
    upper=_face_bone(rig,('upper','lip'))
    lower=_face_bone(rig,('lower','lip'))
    if not all(eyes.values()):
        return []
    ids={i for t in triangles for i in t}
    center=sum((coords[i] for i in ids),Vector())/len(ids)
    front=(eyes['L']+eyes['R'])*.5-center
    front.z=0
    if front.length_squared<1e-12:
        return []
    front.normalize()
    def surface(point):
        hit=tree.ray_cast(point,front)[0]
        return hit if hit is not None else tree.find_nearest(point)[0]
    anchors=[]
    for key,point in (('EYE_L',eyes['L']),('EYE_R',eyes['R']),('UPPER_LIP',upper),('LOWER_LIP',lower)):
        if point is None:
            continue
        target=surface(point)
        if target is not None:
            loop=(HEAD_GUIDES|FACE_GUIDES)[key][1]
            anchors.append((list(loop),target))
    return anchors


def build_preview(context, whole=False, transient=False, use_helpers=True):
    scene=context.scene;body=cage_body(scene);rig=scene.rbc_armature
    if not body:raise ValueError('Choose the body mesh in Caging')
    if body.mode=='EDIT':body.update_from_editmode()
    if not transient and bpy.context.object and bpy.context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    mesh=None;built=[]
    try:
        context.view_layer.update()
        dg=context.evaluated_depsgraph_get();mesh=bpy.data.meshes.new_from_object(body.evaluated_get(dg),preserve_all_data_layers=True,depsgraph=dg)
        attr=(cage_regions(body,mesh,rig) if not scene.get('_rbx_cage_painted_regions') else None) or mesh.attributes.get(a.REGION)
        split_part=next((part for part in a.PARTS if body.name.casefold()==(part+'_Geo').casefold()),None)
        if not split_part and (not attr or len(attr.data)!=len(mesh.polygons)):
            raise ValueError('Assign body regions in Export Avatar, or choose a named body part such as Head_Geo')
        mesh.calc_loop_triangles();coords=[body.matrix_world@v.co for v in mesh.vertices]
        selected=[split_part] if split_part else list(a.PARTS) if whole or scene.rbx_cage_part=='ALL' else [scene.rbx_cage_part]
        viewport_anchors=edited_anchors(scene,body)
        from .cage_helpers import helper_anchors
        helper_targets={} if use_helpers is False else helper_anchors(scene,body)
        template=templates();basis=body_basis(body,mesh,coords,attr);height=max(p.z for p in coords)-min(p.z for p in coords);clearance=height*scene.rbx_cage_clearance
        for part in selected:
            region=a.PARTS.index(part)+1;triangles=[tuple(t.vertices) for t in mesh.loop_triangles if split_part or attr.data[t.polygon_index].value==region]
            if not triangles:raise ValueError('No body faces assigned to '+part)
            whole_part=triangles
            if part=='Head':triangles=outer_head_triangles(triangles,coords)
            tree=BVHTree.FromPolygons(coords,triangles,all_triangles=True)
            indices={i for t in triangles for i in t};bone=('HeadBase' if 'HeadBase' in rig.data.bones else 'Head') if rig and part=='Head' else part
            source=template['cages'][part+'_OuterCage']
            source_points=[Vector(v) for v in source['vertices']]
            target_points=[coords[i] for i in indices]
            initial=oriented_fit(part,source_points,target_points,basis)
            guides=[g for g in body_guides(scene,body) if g.part==part and all(i<len(initial) for i in guide_indices(g))]
            anchors={}
            automatic=[]
            for ids,target in [(guide_indices(g),body.matrix_world@Vector(g.target)) for g in guides]+automatic+viewport_anchors.get(part,[]):
                centroid=sum((initial[i] for i in ids),Vector())/len(ids)
                for i in ids:
                    movement=target-centroid
                    if len(ids)>1:
                        limit=max((point-centroid).length for point in initial)*.25
                        if movement.length>limit:movement.length=limit
                    anchors[i]=initial[i]+movement
            pinned=helper_targets.get(part)
            if pinned is not None:
                # Helpers decide this part: pin their template points, skip automatic placement.
                anchors.update(pinned)
            elif rig and part=='Head' and not guides:
                anchors.update(auto_face_rims(rig,triangles,coords,mesh,body,initial,clearance,whole_part))
            if pinned is None and rig and part in ('LeftHand','RightHand') and not guides:
                anchors.update(auto_hand_anchors(rig,part,tree,clearance))
            if scene.get('_rbx_cage_legacy_fit'):
                projected,contacts=fit_surface(initial,source['faces'],tree,clearance,anchors,body.matrix_world.determinant()<0)
            else:
                from .cage_shrink import conform_fit
                ids=sorted(indices)
                normal_matrix=body.matrix_world.to_3x3().inverted_safe().transposed()
                normals=[(normal_matrix@mesh.vertices[i].normal).normalized() for i in ids]
                if body.matrix_world.determinant()<0:normals=[-n for n in normals]
                projected=conform_fit(initial,source['faces'],[coords[i] for i in ids],normals,clearance,anchors,surface=tree,flip=body.matrix_world.determinant()<0,hug=scene.rbx_cage_hug if helper_targets else 1.,anchor_weight=1e4 if pinned is not None else 20.,free=head_ears(source['vertices']) if part=='Head' else (),lift_rounds=4 if part.endswith('Hand') else 1)
                contacts=0
            vertices=[];groups=[]
            for point in projected:
                location,normal,index,distance=tree.find_nearest(point)
                if rig:
                    skin=weights(mesh,body,rig,triangles[index],location,coords,part)
                    vertices.append(skin_to_rest(point,skin,rig));groups.append(skin)
                else:
                    vertices.append(point)
            cage_mesh=bpy.data.meshes.new('_RBX Fitted '+part);cage_mesh.from_pydata(vertices,[],source['faces']);cage_mesh.shade_smooth();cage_mesh.update()
            for name,values in source['uv_layers'].items():
                layer=cage_mesh.uv_layers.new(name=name)
                if len(layer.data)!=len(values):raise ValueError('Template cage UV loop count changed')
                for item,value in zip(layer.data,values):item.uv=value
            obj=bpy.data.objects.new('_RBX Cage Preview '+part,cage_mesh);scene.collection.objects.link(obj);built.append(obj)
            obj['_rbx_cage_preview']=True;obj['_rbx_cage_contacts']=contacts;obj['rbx_cage_name']=part+'_OuterCage';obj['rbx_cage_part']=part;obj.parent=rig;obj.matrix_parent_inverse=Matrix.Identity(4);obj.matrix_basis=Matrix.Identity(4)
            for name in sorted({name for values in groups for name in values}):obj.vertex_groups.new(name=name)
            for i,values in enumerate(groups):
                for name,weight in values.items():obj.vertex_groups[name].add([i],weight,'REPLACE')
            if rig:
                mod=obj.modifiers.new('Armature','ARMATURE');mod.object=rig
            obj.display_type='WIRE';obj.show_in_front=True;obj.hide_render=True;obj.color=(.2,.75,1,1)
        if transient:
            return built
        # Swap complete preview only after all selected regions succeed.
        previous_wire=fitted_wire(scene)
        if previous_wire:delete_mesh_object(previous_wire)
        old=[o for o in previews(scene) if o not in built]
        for obj in old:
            oldmesh=obj.data;bpy.data.objects.remove(obj,do_unlink=True)
            if not oldmesh.users:bpy.data.meshes.remove(oldmesh)
        saved=json.loads(scene.get('_rbx_cage_hidden','{}'))
        if rig:
            for obj in actual_cages(scene,rig):saved.setdefault(obj.name,obj.hide_get());obj.hide_set(True)
        scene['_rbx_cage_hidden']=json.dumps(saved)
        return built
    except Exception:
        for obj in built:
            data=obj.data;bpy.data.objects.remove(obj,do_unlink=True)
            if not data.users:bpy.data.meshes.remove(data)
        raise
    finally:
        if mesh and not mesh.users:bpy.data.meshes.remove(mesh)
        context.view_layer.update()

class RBXSUITE_PG_cage_guide(bpy.types.PropertyGroup):
    body:PointerProperty(type=bpy.types.Object)
    part:StringProperty();vertex:IntProperty();target:FloatVectorProperty(size=3);indices:StringProperty();landmark:StringProperty()
class RBXSUITE_PG_cage_backup(bpy.types.PropertyGroup):
    target:PointerProperty(type=bpy.types.Object);mesh:PointerProperty(type=bpy.types.Mesh);parent:PointerProperty(type=bpy.types.Object);state:StringProperty();created:BoolProperty()
class RBXSUITE_UL_cage_guides(bpy.types.UIList):
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):layout.label(text=GUIDE_LABELS[item.landmark]+' Ã‚Â· '+item.part if item.landmark in GUIDE_LABELS else item.part+' Ã‚Â· vertex '+str(item.vertex),icon='EMPTY_AXIS')

class RBXSUITE_OT_cage_guide(bpy.types.Operator):
    bl_idname='rbx_suite.cage_guide';bl_label='Add Guide at 3D Cursor';bl_options={'REGISTER','UNDO'}
    action:EnumProperty(items=[('ADD','Add',''),('REMOVE','Remove',''),('UPDATE','Update',''),('LANDMARK','Landmark','')],default='ADD')
    def execute(self,context):
        s=context.scene
        if self.action=='REMOVE':
            if 0<=s.rbx_cage_guide_index<len(s.rbx_cage_guides):s.rbx_cage_guides.remove(s.rbx_cage_guide_index)
            return {'FINISHED'}
        body=cage_body(s)
        if not body:return {'CANCELLED'}
        if self.action=='LANDMARK':
            set_landmark(s,body,s.rbx_cage_landmark,s.cursor.location)
            return {'FINISHED'}
        if self.action=='UPDATE':
            if not 0<=s.rbx_cage_guide_index<len(s.rbx_cage_guides):return {'CANCELLED'}
            guide=s.rbx_cage_guides[s.rbx_cage_guide_index]
        else:
            obj=context.edit_object
            if not obj or not obj.get('_rbx_cage_preview'):
                self.report({'ERROR'},'Select one cage-preview vertex in Edit Mode, then put the 3D Cursor on its intended body point');return {'CANCELLED'}
            bm=bmesh.from_edit_mesh(obj.data);bm.verts.ensure_lookup_table();selected=[v for v in bm.verts if v.select]
            if len(selected)!=1:self.report({'ERROR'},'Select exactly one cage vertex');return {'CANCELLED'}
            guide=next((g for g in s.rbx_cage_guides if g.part==obj['rbx_cage_part'] and g.vertex==selected[0].index),None)
            if guide is None:guide=s.rbx_cage_guides.add()
            guide.part=obj['rbx_cage_part'];guide.vertex=selected[0].index;s.rbx_cage_guide_index=list(s.rbx_cage_guides).index(guide)
        body=guide.body or body
        guide.body=body
        guide.target=body.matrix_world.inverted_safe()@s.cursor.location
        return {'FINISHED'}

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


class RBXSUITE_OT_cage_place(bpy.types.Operator):
    bl_idname = 'rbx_suite.cage_place'
    bl_label = 'Place Marker'
    bl_description = 'Click the selected body mesh to place this landmark'
    bl_options = {'UNDO'}

    def invoke(self, context, event):
        body = cage_body(context.scene)
        if not body or body.type != 'MESH' or not context.area or context.area.type != 'VIEW_3D':
            return {'CANCELLED'}
        self.body = body
        self.area = context.area
        self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
        self.rv3d = context.space_data.region_3d
        self.key = context.scene.rbx_cage_landmark
        self.area.header_text_set(f'Click the body to place {GUIDE_LABELS[self.key]}  Ã‚Â·  Esc to cancel')
        context.window.cursor_modal_set('CROSSHAIR')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def finish(self, context):
        self.area.header_text_set(None)
        self.area.tag_redraw()
        context.window.cursor_modal_restore()

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self.finish(context)
            return {'CANCELLED'}
        if event.type != 'LEFTMOUSE' or event.value != 'PRESS':
            return {'PASS_THROUGH'}
        from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d
        pos = (event.mouse_x-self.region.x, event.mouse_y-self.region.y)
        if not (0 <= pos[0] < self.region.width and 0 <= pos[1] < self.region.height):
            return {'RUNNING_MODAL'}
        body = self.body.evaluated_get(context.evaluated_depsgraph_get())
        inverse = body.matrix_world.inverted_safe()
        origin = inverse @ region_2d_to_origin_3d(self.region, self.rv3d, pos, clamp=10000)
        direction = inverse.to_3x3() @ region_2d_to_vector_3d(self.region, self.rv3d, pos)
        hit, point, _, _ = body.ray_cast(origin, direction.normalized())
        if not hit:
            return {'RUNNING_MODAL'}
        scene = context.scene
        set_landmark(scene, self.body, self.key, body.matrix_world @ point)
        if self.key in GUIDE_ORDER:
            completed = {g.landmark for g in body_guides(scene, self.body)}
            remaining = GUIDE_ORDER[GUIDE_ORDER.index(self.key)+1:]
            scene.rbx_cage_landmark = next((key for key in remaining if key not in completed), self.key)
        self.finish(context)
        return {'FINISHED'}


class RBXSUITE_OT_cage_edit_guides(bpy.types.Operator):
    bl_idname='rbx_suite.cage_edit_guides'
    bl_label='Edit Guides'
    bl_description='Adjust eyelid and lip guides and the contour rings around body joints'
    bl_options={'UNDO'}

    def execute(self,context):
        body=cage_body(context.scene)
        if not body:return {'CANCELLED'}
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        try:
            obj=guide_mesh(context.scene,body)
            if obj and obj.get('_rbx_guide_version',0)<3:
                previous=obj
                obj=create_guide_mesh(context,body)
                saved=json.loads(previous['_rbx_guide_mapping'])
                rest=json.loads(previous['_rbx_guide_rest'])
                def signature(groups):
                    return tuple(sorted((part,tuple(ids)) for part,ids in groups))
                edits={signature(groups):vertex.co.copy() for groups,vertex,original in zip(saved,previous.data.vertices,rest)
                       if (vertex.co-Vector(original)).length_squared>1e-12}
                for groups,vertex in zip(json.loads(obj['_rbx_guide_mapping']),obj.data.vertices):
                    point=edits.get(signature(groups))
                    if point is not None:vertex.co=point
                detail = json.loads(obj['_rbx_guide_detail'])
                retained = []
                for i,groups in enumerate(detail['mapping']):
                    point = edits.get(signature(groups))
                    if point is not None:
                        detail['points'][i] = list(point)
                        retained.append(i)
                detail['retained'] = retained
                obj['_rbx_guide_detail'] = json.dumps(detail)
                obj['_rbx_guide_rest'] = json.dumps([list(v.co) for v in obj.data.vertices])
                delete_mesh_object(previous)
            elif not obj:
                obj=create_guide_mesh(context,body)
        except ValueError as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        bpy.ops.object.select_all(action='DESELECT')
        obj.hide_set(False)
        obj.select_set(True)
        context.view_layer.objects.active=obj
        context.scene.tool_settings.mesh_select_mode=(True,False,False)
        bpy.ops.object.mode_set(mode='EDIT')
        return {'FINISHED'}


class RBXSUITE_OT_edit_cage_edges(bpy.types.Operator):
    bl_idname = 'rbx_suite.edit_cage_edges'
    bl_label = 'Edit Cage Guides'
    bl_description = 'Edit the fitted cage directly, or redraw a shared joint seam'
    bl_options = {'REGISTER','UNDO'}

    def execute(self, context):
        scene = context.scene
        wire = fitted_wire(scene)
        if wire and context.edit_object == wire:
            bpy.ops.object.mode_set(mode='OBJECT')
            return {'FINISHED'}
        body = cage_body(scene)
        if not body:
            return {'CANCELLED'}
        if wire and wire.get('_rbx_fit_body') != body:
            self.report({'ERROR'}, 'Discard the previous preview and fit this body first')
            return {'CANCELLED'}
        if not wire:
            if bpy.ops.rbx_suite.cage_fit() != {'FINISHED'}:
                return {'CANCELLED'}
            wire = fitted_wire(scene)
        activate_wire(context)
        wire.show_in_front = False
        wire.display_type = 'SOLID'
        if context.space_data and context.space_data.type=='VIEW_3D':
            context.space_data.shading.show_xray = False
            if context.space_data.shading.type=='WIREFRAME':
                context.space_data.shading.type='SOLID'
        mapping = json.loads(wire['_rbx_cage_fitted_wire'])
        groups = [[] for v in wire.data.vertices]
        for name,indices in mapping.items():
            for source,index in enumerate(indices):
                groups[index].append((name,[source]))
        rings = []
        for first,second in CONTOUR_JOINTS:
            if first in mapping and second in mapping:
                rings.append([mapping[first][i] for i,j in joint_contour(first,second,templates()['cages'])])
        wire['_rbx_guide_mapping'] = json.dumps(groups)
        wire['_rbx_guide_contours'] = json.dumps(rings)
        if '_rbx_edge_editor' not in wire:
            wire.data.use_mirror_x = True
        if rings and wire.get('_rbx_active_contour',-1)<0:
            from .cage_drag import arc,controls
            first = next((k for k,ring in enumerate(rings) if {name for name,_ in groups[ring[0]]}=={'LeftUpperArm','LeftLowerArm'}),0)
            wire['_rbx_active_contour']=first
            wire['_rbx_loop_handles']=controls(arc([wire.data.vertices[i].co for i in rings[first]]))
        wire['_rbx_edge_editor'] = True
        guide_edges = {tuple(sorted(pair)) for ring in rings for pair in zip(ring,ring[1:]+ring[:1])}
        if 'Head' in mapping:
            head = mapping['Head']
            guide_edges.update(tuple(sorted((head[i],head[j]))) for i,j in face_edges())
        for edge in wire.data.edges:
            if tuple(sorted(edge.vertices)) in guide_edges:
                edge.use_seam = True
        for modifier in wire.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.show_in_editmode = True
                modifier.show_on_cage = True
        context.scene.tool_settings.mesh_select_mode = (False,True,False)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='DESELECT')
        return {'FINISHED'}


class RBXSUITE_OT_cage_fit(bpy.types.Operator):
    bl_idname='rbx_suite.cage_fit';bl_label='Fit Cage';bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        try:
            parts=build_preview(context,whole=True)
            wire=join_preview(context,parts)
            wire['_rbx_fit_body'] = cage_body(context.scene)
            result=applied_wire(context.scene)
            if result:result.hide_set(True)
            guides=guide_mesh(context.scene,cage_body(context.scene))
            if guides:guides.hide_set(True)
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
        if not items:return {'CANCELLED'}
        if not rig or any(obj.parent != rig for obj in items):
            self.report({'ERROR'},'Choose the export rig and refit before applying cages')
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

class RBXSUITE_OT_cage_add_helpers(bpy.types.Operator):
    bl_idname='rbx_suite.cage_add_helpers'
    bl_label='Add Helpers'
    bl_description='Place cage helpers on the body: joint rings, eye and mouth outlines, nose and hand points. Move, rotate or scale them, then Fit Cage'
    bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from .cage_helpers import create_helpers
        body=cage_body(context.scene)
        if not body:
            self.report({'ERROR'},'Choose the body mesh first');return {'CANCELLED'}
        if context.object and context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
        parts=[]
        try:
            parts=build_preview(context,whole=True,transient=True,use_helpers=False)
            context.view_layer.update()
            graph=context.evaluated_depsgraph_get()
            fitted={}
            for obj in parts:
                evaluated=obj.evaluated_get(graph)
                fitted[obj['rbx_cage_part']]=[evaluated.matrix_world@v.co for v in evaluated.data.vertices]
            from mathutils.bvhtree import BVHTree
            evaluated=body.evaluated_get(graph);mesh=evaluated.to_mesh()
            try:
                surface=BVHTree.FromPolygons([body.matrix_world@v.co for v in mesh.vertices],[tuple(f.vertices) for f in mesh.polygons])
            finally:
                evaluated.to_mesh_clear()
            points=[p for values in fitted.values() for p in values]
            height=max(p.z for p in points)-min(p.z for p in points)
            if body.matrix_world.determinant()<0:surface=None  # mirrored body: normals point inward
            made=create_helpers(context,body,fitted,surface,height*context.scene.rbx_cage_clearance)
        except Exception as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        finally:
            for obj in parts:delete_mesh_object(obj)
        self.report({'INFO'},f'Placed {len(made)} helpers')
        return {'FINISHED'}


class RBXSUITE_OT_cage_remove_helpers(bpy.types.Operator):
    bl_idname='rbx_suite.cage_remove_helpers'
    bl_label='Remove Helpers'
    bl_description='Delete this body\'s cage helpers. Fit Cage then places the cage automatically'
    bl_options={'REGISTER','UNDO'}
    def execute(self,context):
        from .cage_helpers import remove_helpers
        remove_helpers(context.scene,cage_body(context.scene));return {'FINISHED'}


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
        from .cage_helpers import helpers
        placed=helpers(scene,body) if body else []
        wire = fitted_wire(scene)
        editing = wire is not None and context.edit_object == wire
        col=layout.column(align=True)
        col.enabled=bool(body)
        row=col.row(align=True)
        row.operator('rbx_suite.cage_add_helpers',text='Reset Helpers' if placed else 'Add Helpers',icon='EMPTY_AXIS')
        if placed:row.operator('rbx_suite.cage_remove_helpers',text='',icon='X')
        row.prop(scene,'rbx_cage_helper_mirror',text='',icon='MOD_MIRROR')
        if placed:col.prop(scene,'rbx_cage_hug',slider=True)
        col.prop(scene,'rbx_cage_clearance',text='Offset',slider=True)
        row=layout.row(align=True)
        row.enabled=bool(body)
        if not wire:row.operator('rbx_suite.cage_fit',icon='MOD_SHRINKWRAP')
        else:row.operator('rbx_suite.edit_cage_edges',text='Finish Editing' if editing else 'Edit Cage',icon='EDITMODE_HLT')
        if editing:
            row=layout.row(align=True)
            row.operator('rbx_suite.cage_stroke',text='Redraw Joint',icon='GREASEPENCIL')
            row.prop(wire.data,'use_mirror_x',text='Mirror')
        parts=previews(scene)
        if parts:
            if fitted_wire(scene):
                tools = layout.row(align=True)
                sculpting = context.mode == 'SCULPT' and context.object == fitted_wire(scene)
                tools.operator('rbx_suite.cage_sculpt', text='Finish Sculpting' if sculpting else 'Sculpt Cage')
                tools.operator('rbx_suite.cage_displace')
            contacts=sum(obj.get('_rbx_cage_contacts',0) for obj in parts)
            if contacts:layout.label(text='Check cage clearance',icon='INFO')
            row=layout.row(align=True)
            apply=row.row(align=True)
            apply.enabled=bool(scene.rbc_armature and all(obj.parent==scene.rbc_armature for obj in parts))
            apply.operator('rbx_suite.cage_apply',text='Apply Cage',icon='CHECKMARK')
            row.operator('rbx_suite.cage_discard',text='',icon='X')
        elif scene.rbx_cage_backups:
            layout.operator('rbx_suite.cage_restore',icon='LOOP_BACK')


_handle=None
def draw_guides():
    context=bpy.context;s=context.scene
    if context.edit_object and context.edit_object.get('_rbx_cage_guides_mesh'):return
    if not getattr(s,'rbx_cage_guides',None) or not context.region_data or fitted_wire(s):return
    body=cage_body(s)
    if not body:return
    objects={o['rbx_cage_part']:o for o in previews(s)}
    if not objects and body!=context.active_object:return
    import gpu,blf,math
    from gpu_extras.batch import batch_for_shader
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    shader=gpu.shader.from_builtin('UNIFORM_COLOR');gpu.state.blend_set('ALPHA');gpu.state.depth_test_set('NONE')
    try:
        dg=context.evaluated_depsgraph_get()
        seen=set()
        for g in body_guides(s,body):
            obj=objects.get(g.part)
            ids=guide_indices(g)
            target=body.matrix_world@Vector(g.target)
            target_2d=location_3d_to_region_2d(context.region,context.region_data,target)
            if target_2d is None:continue
            markers=[]
            if not g.landmark or g.landmark not in seen:
                markers.append((target_2d,(.2,1,.9,1)))
                seen.add(g.landmark)
                if g.landmark in GUIDE_LABELS:
                    blf.position(0,target_2d.x+10,target_2d.y+5,0);blf.size(0,12)
                    blf.color(0,.6,1,.9,1);blf.draw(0,GUIDE_LABELS[g.landmark])
            if obj and all(i<len(obj.data.vertices) for i in ids):
                evaluated=obj.evaluated_get(dg)
                source=evaluated.matrix_world@(sum((evaluated.data.vertices[i].co for i in ids),Vector())/len(ids))
                source_2d=location_3d_to_region_2d(context.region,context.region_data,source)
                if source_2d is not None:
                    shader.bind();shader.uniform_float('color',(.4,.8,1,.8))
                    batch_for_shader(shader,'LINES',{'pos':[(p.x,p.y,0) for p in (source_2d,target_2d)]}).draw(shader)
                    markers.append((source_2d,(1,.55,.12,1)))
            for point,colour in markers:
                shader.bind()
                circle=[(point.x+7*math.cos(i*math.tau/24),point.y+7*math.sin(i*math.tau/24),0) for i in range(25)]
                shader.uniform_float('color',colour);batch_for_shader(shader,'LINE_STRIP',{'pos':circle}).draw(shader)
    finally:gpu.state.blend_set('NONE');gpu.state.depth_test_set('LESS_EQUAL')

from .cage_contours import RBXSUITE_OT_cage_stroke

CLASSES=(RBXSUITE_OT_cage_add_helpers,RBXSUITE_OT_cage_remove_helpers,RBXSUITE_OT_edit_cage_edges,RBXSUITE_OT_cage_sculpt,RBXSUITE_OT_cage_displace,RBXSUITE_OT_cage_stroke,RBXSUITE_PG_cage_guide,RBXSUITE_PG_cage_backup,RBXSUITE_UL_cage_guides,RBXSUITE_OT_cage_guide,RBXSUITE_OT_cage_body,RBXSUITE_OT_cage_place,RBXSUITE_OT_cage_fit,RBXSUITE_OT_cage_discard,RBXSUITE_OT_cage_apply,RBXSUITE_OT_cage_restore,RBXSUITE_PT_caging)
def register():
    from . import cage_drag, cage_helpers
    cage_drag.register()
    cage_helpers.register()
    global _handle
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Scene.rbx_cage_guides=CollectionProperty(type=RBXSUITE_PG_cage_guide);bpy.types.Scene.rbx_cage_guide_index=IntProperty(default=0,min=0)
    bpy.types.Scene.rbx_cage_backups=CollectionProperty(type=RBXSUITE_PG_cage_backup)
    bpy.types.Scene.rbx_cage_body=PointerProperty(type=bpy.types.Object,poll=lambda self,obj:obj.type=='MESH')
    bpy.types.Scene.rbx_cage_landmark=EnumProperty(items=[(key,label,'') for key,label in GUIDE_LABELS.items()],default='EYE_L')
    bpy.types.Scene.rbx_cage_guide_mirror=BoolProperty(default=True)
    bpy.types.Scene.rbx_cage_part=EnumProperty(items=[('ALL','All Parts','')]+[(n,n,'') for n in a.PARTS],default='ALL')
    if not bpy.app.background:
        _handle=bpy.types.SpaceView3D.draw_handler_add(draw_guides,(),'WINDOW','POST_PIXEL')
    bpy.types.Scene.rbx_cage_helper_mirror=BoolProperty(name='Mirror Helpers',description='Moving a left or right helper moves its partner on the other side',default=True)
    bpy.types.Scene.rbx_cage_hug=FloatProperty(name='Hug Surface',description='How closely the cage follows the body between helpers. 0 keeps the template shape, 1 hugs the body',default=1.,min=0,max=1)
    bpy.types.Scene.rbx_cage_clearance=FloatProperty(name='Clearance',description='Surface offset as a fraction of body height',default=.002,min=0,max=.02,precision=4)
def unregister():
    from . import cage_drag, cage_helpers
    cage_drag.unregister()
    cage_helpers.unregister()
    global _handle
    if _handle is not None:bpy.types.SpaceView3D.draw_handler_remove(_handle,'WINDOW');_handle=None
    if hasattr(bpy.data,'scenes'):
        for scene in bpy.data.scenes:discard(scene)
    for name in ('rbx_cage_body','rbx_cage_guides','rbx_cage_guide_index','rbx_cage_backups','rbx_cage_part','rbx_cage_clearance','rbx_cage_landmark','rbx_cage_guide_mirror','rbx_cage_helper_mirror','rbx_cage_hug'):
        if hasattr(bpy.types.Scene,name):delattr(bpy.types.Scene,name)
    for cls in reversed(CLASSES):
        if getattr(cls,'is_registered',False):bpy.utils.unregister_class(cls)
