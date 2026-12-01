"""Cage fitting: conform the Roblox template cage onto one body part (see conform_fit)."""
# Lowest Laplacian stiffness reached in the last fitting rounds.
MIN_STIFFNESS = .3
# Pull toward body surfaces that face away from a cage point (the far side of a thin part).
FACING_AWAY = 0.
# How much a face lift spreads to neighbouring points.
SPREAD = .5
from mathutils import Vector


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


def conform_fit(points, faces, body_coords, body_normals, clearance, anchors=None, iterations=12, surface=None, flip=False, hug=1., anchor_weight=20., free=(), lift_rounds=1):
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
        stiffness = max(30.*(.6**step), MIN_STIFFNESS)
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
            if i in free:
                continue
            if surface is not None:
                hit, normal, _, _ = surface.find_nearest(current[i])
                if hit is not None:
                    if flip:
                        normal = -normal
                    # Facing-away hits (the far side of a thin part) count less.
                    w = (1. if normal.dot(cnormals[i]) > .2 else FACING_AWAY)*hug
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
            if i in free:
                continue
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
    result = _unfold([Vector(X[i]) for i in range(count)], points, faces, neighbors,
                     set(anchors) if anchor_weight >= 1e3 else set())
    if surface is not None:
        # Free points (ear tabs) kept the template layout; now lay them flat on the body.
        for i in free:
            hit, normal, _, _ = surface.find_nearest(result[i])
            if hit is not None:
                result[i] = hit+(-normal if flip else normal)*clearance
        result = _lift_faces(result, faces, neighbors, surface, clearance, flip, (set(anchors) if anchor_weight >= 1e3 else set()) | set(free), lift_rounds)
    if anchor_weight >= 1e3:
        for i, point in anchors.items():
            result[i] = Vector(point)
    return result


def _lift_faces(points, faces, neighbors, surface, clearance, flip, fixed, rounds=1):
    """Lift faces whose middle dips into the body (a flat face over a curved
    surface), as a smooth offset so the cage stays close without bumps."""
    points = [p.copy() for p in points]
    for _ in range(rounds):
        normals = _normals(points, faces)
        need = [0.]*len(points)
        for face in faces:
            corners = [points[i] for i in face]
            middle = sum(corners, Vector())/len(corners)
            samples = [middle]+[(a+b)*.5 for a, b in zip(corners, corners[1:]+corners[:1])]
            normal = _face_normal(points, face)
            for sample in samples:
                hit, hit_normal, _, _ = surface.find_nearest(sample)
                if hit is None:
                    continue
                if flip:
                    hit_normal = -hit_normal
                if hit_normal.dot(normal) < .3:
                    continue
                depth = clearance-(sample-hit).dot(hit_normal)
                if depth > 1e-6:
                    for i in face:
                        need[i] = max(need[i], depth)
        if not any(need):
            break
        # Spread a little so neighbouring points rise together.
        need = [max(need[i], SPREAD*sum(need[j] for j in neighbors[i])/len(neighbors[i]) if neighbors[i] else 0.)
                for i in range(len(points))]
        for i, value in enumerate(need):
            if value and i not in fixed:
                points[i] = points[i]+normals[i]*value
    return points


def _unfold(points, start, faces, neighbors, fixed, rounds=30):
    """Relax points around faces that flipped over while hugging the body
    (a template bump pressed onto a flat area), until no face is folded."""
    points = [p.copy() for p in points]
    reference = [_face_normal(start, face) for face in faces]
    for _ in range(rounds):
        folded = {i for face, normal in zip(faces, reference)
                  if _face_normal(points, face).dot(normal) < .2 for i in face}
        moving = [i for i in folded if i not in fixed]
        if not moving:
            break
        # Include a ring of neighbours so the fix blends in.
        area = set(moving)
        for i in moving:
            area.update(j for j in neighbors[i] if j not in fixed)
        for i in area:
            if neighbors[i]:
                average = sum((points[j] for j in neighbors[i]), Vector())/len(neighbors[i])
                points[i] = points[i].lerp(average, .6)
    return points

