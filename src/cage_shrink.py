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


def inflate_fit(points, faces, body_coords, body_parts, face_parts, clearance, rounds=12):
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
            if offset.length > edge_scale[i]*2.5:
                offset.length = edge_scale[i]*2.5
            updated.append(points[i]+offset)
        values = updated
    return values, outside
