"""Outside-in cage fitting.

The welded avatar cage starts from the template placement, is pushed fully
outside the body, then shrinks inward along its normals until it rests a small
clearance above the outermost body surface. Rays are cast from outside, so the
cage bridges gaps such as thumb webbing, armpits and the crotch instead of
diving into them, and smoothing keeps the template's edge spacing.
"""
import json
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def _normals(points, faces):
    normals = [Vector() for _ in points]
    for face in faces:
        corners = [points[i] for i in face]
        normal = Vector()
        for k in range(1, len(corners)-1):
            normal += (corners[k]-corners[0]).cross(corners[k+1]-corners[0])
        for i in face:
            normals[i] += normal
    return [n.normalized() if n.length_squared > 1e-20 else Vector((0, 0, 1)) for n in normals]


def _face_normal(points, face):
    corners = [points[i] for i in face]
    normal = Vector()
    for k in range(1, len(corners)-1):
        normal += (corners[k]-corners[0]).cross(corners[k+1]-corners[0])
    return normal.normalized()


def inflate_fit(points, faces, body_coords, body_parts, face_parts, clearance, rounds=12, caps=None):
    """Push the cage outward only, as a smooth offset field, until it encloses
    each part's body points. Smoothing the offsets (rather than the positions)
    keeps the template shape and avoids spikes."""
    count = len(points)
    values = [p.copy() for p in points]
    neighbors = [set() for _ in range(count)]
    for face in faces:
        for a, b in zip(face, face[1:]+face[:1]):
            neighbors[a].add(b)
            neighbors[b].add(a)
    edge_scale = [
        sorted((points[i]-points[j]).length for j in neighbors[i])[len(neighbors[i])//2] if neighbors[i] else 0.
        for i in range(count)]
    by_part = {}
    for index, part in enumerate(body_parts):
        if part:
            by_part.setdefault(part, []).append(index)
    part_faces = {}
    for k, part in enumerate(face_parts):
        if part:
            part_faces.setdefault(part, []).append(k)
    outside = 0
    for _ in range(rounds):
        normals = _normals(values, faces)
        need = [0.]*count
        outside = 0
        for part, ids in by_part.items():
            face_ids = part_faces.get(part)
            if not face_ids:
                continue
            cage = BVHTree.FromPolygons(values, [faces[k] for k in face_ids])
            for b in ids:
                hit, normal, local, distance = cage.find_nearest(body_coords[b])
                if hit is None:
                    continue
                face = faces[face_ids[local]]
                if distance > max(edge_scale[i] for i in face)*2:
                    continue
                excess = (body_coords[b]-hit).dot(normal)+clearance
                if excess <= 0:
                    continue
                if excess > clearance:
                    outside += 1
                for i in face:
                    # Convert the face-normal requirement into a push along the vertex normal.
                    along = max(normals[i].dot(normal), .5)
                    need[i] = max(need[i], min(excess/along, edge_scale[i]*.3))
        if not any(need):
            break
        # Spread each push to neighbours so the surface rises as a smooth bump.
        for _ in range(3):
            need = [max(need[i], .55*sum(need[j] for j in neighbors[i])/len(neighbors[i]) if neighbors[i] else 0.)
                    for i in range(count)]
        updated = []
        for i in range(count):
            candidate = values[i]+normals[i]*need[i]
            offset = candidate-points[i]
            # Never drift far from the fitted template shape.
            cap = edge_scale[i]*(caps[i] if caps else .8)
            if offset.length > cap:
                offset.length = cap
            updated.append(points[i]+offset)
        values = updated
    return values, outside


def radial_fit(points, faces, tree, body_points, clearance, axis=True, anchors=()):
    """Project each cage point onto the outermost body surface along a ray from
    the part's centre line, so the cage follows the silhouette (muzzle, chin,
    calves) instead of a scaled box."""
    count = len(points)
    center = sum(body_points, Vector())/len(body_points)
    direction = Vector((0, 0, 1))
    if axis:
        offsets = [p-center for p in body_points]
        direction = max(offsets, key=lambda p: p.length_squared).normalized()
        for _ in range(9):
            direction = sum((p*p.dot(direction) for p in offsets), Vector()).normalized()
    extent = max((p-center).length for p in body_points)
    def anchor(point):
        if not axis:
            return center
        t = (point-center).dot(direction)
        return center+direction*t
    neighbors = [set() for _ in range(count)]
    for face in faces:
        for a, b in zip(face, face[1:]+face[:1]):
            neighbors[a].add(b)
            neighbors[b].add(a)
    offsets = []
    for i, point in enumerate(points):
        if i in anchors:
            offsets.append(None)
            continue
        base = anchor(point)
        ray = point-base
        if ray.length_squared < 1e-12:
            offsets.append(None)
            continue
        ray.normalize()
        hit = tree.ray_cast(base+ray*extent*2.5, -ray, extent*2.5)[0]
        offsets.append(None if hit is None else hit+ray*clearance-point)
    # Fill and smooth the offset field so neighbouring points move together.
    field = [o if o is not None else Vector() for o in offsets]
    known = [o is not None for o in offsets]
    for _ in range(6):
        field = [field[i]*.6+sum((field[j] for j in neighbors[i]), Vector())*.4/len(neighbors[i])
                 if neighbors[i] and (known[i] or any(known[j] for j in neighbors[i])) else field[i]
                 for i in range(count)]
    result = []
    for i, point in enumerate(points):
        if i in anchors:
            result.append(point)
            continue
        moved = point+field[i]
        # Keep the outermost of the raw projection and the smoothed one so nothing sinks in.
        if offsets[i] is not None and (offsets[i]).length > field[i].length and offsets[i].dot(field[i]) > 0:
            moved = point+offsets[i]
        result.append(moved)
    return result


def conform_fit(points, faces, body_coords, body_normals, clearance, anchors=None, iterations=12, surface=None, flip=False, hug=1., anchor_weight=20.):
    """Non-rigid registration of a template cage onto a body part.

    Each round pulls cage points toward the body surface (cage -> body) and
    pulls the cage over body points it does not yet cover (body -> cage),
    while a Laplacian term keeps the template's local shape. Stiffness drops
    each round so the cage first lines up, then hugs the details.
    """
    import numpy as np
    from mathutils.kdtree import KDTree
    from mathutils.bvhtree import BVHTree
    count = len(points)
    anchors = anchors or {}
    neighbors = [set() for _ in range(count)]
    for face in faces:
        for a, b in zip(face, face[1:]+face[:1]):
            neighbors[a].add(b)
            neighbors[b].add(a)
    L = np.zeros((count, count))
    for i, linked in enumerate(neighbors):
        L[i, i] = 1.
        for j in linked:
            L[i, j] = -1./len(linked)
    X0 = np.array([tuple(p) for p in points])
    delta = L@X0
    LtL = L.T@L
    X = X0.copy()
    tri = []
    body = [Vector(p) for p in body_coords]
    # Triangulate nothing here: callers pass body points with normals; the
    # nearest-surface query uses a point cloud KD-tree.
    body_tree = KDTree(len(body))
    for k, p in enumerate(body):
        body_tree.insert(p, k)
    body_tree.balance()
    offset = [body[k]+Vector(body_normals[k])*clearance for k in range(len(body))]
    for step in range(iterations):
        stiffness = max(30.*(.6**step), 1.5)
        cage_tree = KDTree(count)
        for i in range(count):
            cage_tree.insert(Vector(X[i]), i)
        cage_tree.balance()
        target = np.zeros((count, 3))
        weight = np.zeros(count)
        # cage -> body: nearest offset surface point with a compatible normal.
        current = [Vector(X[i]) for i in range(count)]
        cnormals = _normals(current, faces)
        for i in range(count):
            if surface is not None:
                hit, normal, _, _ = surface.find_nearest(current[i])
                if hit is not None:
                    if flip:
                        normal = -normal
                    # Facing-away hits (the far side of a thin part) count less.
                    w = (1. if normal.dot(cnormals[i]) > .2 else .3)*hug
                    target[i] += np.array(tuple(hit+normal*clearance))*w
                    weight[i] += w
                continue
            for _, k, _ in body_tree.find_n(current[i], 4):
                if Vector(body_normals[k]).dot(cnormals[i]) > .2:
                    target[i] += np.array(tuple(offset[k]))
                    weight[i] += 1.
                    break
        # body -> cage: every body point pulls its nearest cage point outward over it.
        pulls = {}
        for k in range(len(body)):
            _, i, _ = cage_tree.find(body[k])
            if Vector(body_normals[k]).dot(cnormals[i]) <= .2:
                continue
            excess = (offset[k]-current[i]).dot(cnormals[i])
            if excess > 0 and (i not in pulls or excess > pulls[i][0]):
                pulls[i] = (excess, offset[k])
        for i, (_, point) in pulls.items():
            target[i] += np.array(tuple(point))*2.*hug
            weight[i] += 2.*hug
        for i, point in anchors.items():
            target[i] += np.array(tuple(point))*anchor_weight
            weight[i] += anchor_weight
        W = np.diag(weight)
        A = W+stiffness*LtL
        B = target+stiffness*(L.T@delta)
        X = np.linalg.solve(A+np.eye(count)*1e-9, B)
    result = [Vector(X[i]) for i in range(count)]
    if anchor_weight >= 1e3:
        for i, point in anchors.items():
            result[i] = Vector(point)
    return result
