"""Cage helpers: viewport handles that pin parts of the Roblox template cage.

Each helper is an Empty. It stores the template points it controls as
coordinates in its own local space, so moving, rotating or scaling the helper
moves, turns or stretches that part of the cage. Joint rings and eye/mouth
outlines are circle Empties (scale them into ellipses); tips and the nose are
small sphere Empties. Fit Cage pins those template points exactly to the
helpers and fills the rest of the cage smoothly between them.
"""
import json
import bpy
from mathutils import Matrix, Vector

COLLECTION = 'Cage Helpers'
MIRROR = Matrix.Diagonal((-1, 1, 1, 1))
# Template nose points (orange in the Roblox template's colour coding).
NOSE = (212, 281, 282, 302)


def helpers(scene, body=None):
    found = [o for o in scene.objects if o.get('rbx_cage_helper')]
    if body is not None:
        found = [o for o in found if o.get('rbx_cage_helper_body') == body.name]
    return found


def _label(key):
    names = {'EYE_L': 'Left Eye', 'EYE_R': 'Right Eye', 'MOUTH': 'Mouth', 'NOSE': 'Nose'}
    if key in names:
        return names[key]
    if key.startswith('RING:'):
        first, second = key[5:].split('|')
        return f'{first} Ring'
    if key.startswith('TIP:'):
        part, finger = key[4:].split('|')
        return f"{part[:-4]} {finger} Tip" if finger != 'Web' else f"{part[:-4]} Thumb Web"
    return key


def partner_key(key):
    for a, b in (('Left', 'Right'), ('_L', '_R')):
        if a in key:
            return key.replace(a, b)
        if b in key:
            return key.replace(b, a)
    return None


def helper_specs():
    """Every helper: key -> list of (part, template index) it pins, plus its look."""
    from . import caging as c
    from .attachments import templates
    sources = templates()['cages']
    specs = {}
    for part, other in c.CONTOUR_JOINTS:
        loop = c.joint_contour(part, other, sources)
        specs[f'RING:{part}|{other}'] = ([(part, i) for i, _ in loop]+[(other, j) for _, j in loop], 'CIRCLE')
    for key in ('EYE_L', 'EYE_R', 'MOUTH'):
        specs[key] = ([('Head', i) for i in c.HEAD_GUIDES[key][1]], 'CIRCLE')
    specs['NOSE'] = ([('Head', i) for i in NOSE], 'SPHERE')
    for part, tips in c.HAND_TIPS.items():
        for finger, ids in tips.items():
            specs[f'TIP:{part}|{finger}'] = ([(part, i) for i in ids], 'SPHERE')
        specs[f'TIP:{part}|Web'] = ([(part, i) for i in c.HAND_WEB[part]], 'SPHERE')
    return specs


def _frame(points, kind):
    """A matrix whose XY plane holds the points (for rings) and whose scale is their size."""
    center = sum(points, Vector())/len(points)
    if kind == 'SPHERE' or len(points) < 3:
        size = max(max((p-center).length for p in points), 1e-3)
        return Matrix.Translation(center) @ Matrix.Diagonal((size, size, size, 1))
    normal = Vector()
    for a, b in zip(points, points[1:]+points[:1]):
        normal += (a-center).cross(b-center)
    if normal.length_squared < 1e-16:
        normal = Vector((0, -1, 0))
    normal.normalize()
    x = max((p-center for p in points), key=lambda p: p.length_squared)
    x = (x-normal*normal.dot(x)).normalized()
    y = normal.cross(x)
    sx = max(abs((p-center).dot(x)) for p in points) or 1e-3
    sy = max(abs((p-center).dot(y)) for p in points) or sx
    rotation = Matrix((x, y, normal)).transposed().to_4x4()
    return Matrix.Translation(center) @ rotation @ Matrix.Diagonal((sx, sy, (sx+sy)*.5, 1))


def create_helpers(context, body, fitted, surface=None, clearance=0.):
    """Place helpers on a fitted cage. fitted: part -> list of world points.
    surface: optional world-space BVH of the body; pinned points are lifted to
    clearance above it so helpers never start inside the body."""
    scene = context.scene
    remove_helpers(scene, body)
    collection = bpy.data.collections.get(COLLECTION)
    if collection is None:
        collection = bpy.data.collections.new(COLLECTION)
    if collection.name not in scene.collection.children:
        scene.collection.children.link(collection)
    created = {}
    for key, (pins, kind) in helper_specs().items():
        pins = [(part, i) for part, i in pins if part in fitted and i < len(fitted[part])]
        if not pins:
            continue
        # A ring pins the same welded points from both parts: give each pair one shared position.
        positions = {pin: fitted[pin[0]][pin[1]].copy() for pin in pins}
        if key.startswith('RING:'):
            half = len(pins)//2
            for first, second in zip(pins[:half], pins[half:]):
                if first in positions and second in positions:
                    shared = (positions[first]+positions[second])*.5
                    positions[first] = positions[second] = shared
        if surface is not None and key.startswith('RING:'):
            # Lay each ring point on the limb surface, cast outward from the ring's centre
            # so it lands on its own limb (not the other leg or the torso).
            middle = sum(positions.values(), Vector())/len(positions)
            for pin, point in positions.items():
                direction = point-middle
                if direction.length_squared < 1e-12:
                    continue
                hit, normal, _, _ = surface.ray_cast(middle, direction.normalized(), direction.length*3)
                if hit is not None:
                    if normal.dot(direction) < 0:
                        normal = -normal
                    positions[pin] = hit+normal*clearance
            # The ring's straight edges cut the curved limb; lift points until edge middles clear it too.
            half = len(pins)//2
            loop = pins[:half]
            for _ in range(4):
                lifted = False
                for a, b in zip(loop, loop[1:]+loop[:1]):
                    middle_point = (positions[a]+positions[b])*.5
                    hit, normal, _, _ = surface.find_nearest(middle_point)
                    if hit is None:
                        continue
                    if normal.dot(middle_point-middle) < 0:
                        normal = -normal
                    deficit = clearance-(middle_point-hit).dot(normal)
                    if deficit > 1e-6:
                        lifted = True
                        for pin in (a, b):
                            outward = (positions[pin]-middle).normalized()
                            positions[pin] = positions[pin]+outward*deficit
                if not lifted:
                    break
            for first, second in zip(pins[:half], pins[half:]):
                positions[second] = positions[first]
        if surface is not None:
            for pin, point in positions.items():
                hit, normal, _, _ = surface.find_nearest(point)
                if hit is not None:
                    height = (point-hit).dot(normal)
                    if height < clearance:
                        positions[pin] = point+normal*(clearance-height)
        unique = {}
        for pin in pins:
            unique.setdefault(tuple(round(v, 6) for v in positions[pin]), positions[pin])
        matrix = _frame(list(unique.values()), kind)
        partner = partner_key(key)
        if partner in created and kind:
            # Make the right side an exact mirror of the left so Mirror keeps them in step.
            matrix = MIRROR @ created[partner].matrix_world @ MIRROR
        obj = bpy.data.objects.new('Helper '+_label(key), None)
        collection.objects.link(obj)
        obj.empty_display_type = kind
        obj.empty_display_size = 1.
        obj.matrix_world = matrix
        obj.show_in_front = True
        obj.hide_render = True
        obj['rbx_cage_helper'] = key
        obj['rbx_cage_helper_body'] = body.name
        inverse = matrix.inverted_safe()
        obj['rbx_cage_pins'] = json.dumps([[part, i, *tuple(inverse @ positions[(part, i)])] for part, i in pins])
        created[key] = obj
    return list(created.values())


def remove_helpers(scene, body=None):
    for obj in helpers(scene, body):
        bpy.data.objects.remove(obj, do_unlink=True)


def helper_anchors(scene, body):
    """part -> {template index: world target} from the body's helpers."""
    anchors = {}
    for obj in helpers(scene, body):
        matrix = obj.matrix_world
        for part, index, x, y, z in json.loads(obj['rbx_cage_pins']):
            anchors.setdefault(part, {})[index] = matrix @ Vector((x, y, z))
    return anchors


def mirror_helper(scene, obj):
    """Copy a helper's transform onto its left/right partner."""
    key = partner_key(obj.get('rbx_cage_helper', ''))
    if not key:
        return
    partner = next((o for o in helpers(scene) if o.get('rbx_cage_helper') == key
                    and o.get('rbx_cage_helper_body') == obj.get('rbx_cage_helper_body')), None)
    if partner:
        target = MIRROR @ obj.matrix_world @ MIRROR
        if any(abs(a-b) > 1e-6 for row, other in zip(partner.matrix_world, target) for a, b in zip(row, other)):
            partner.matrix_world = target


_last = {}


@bpy.app.handlers.persistent
def _sync_mirror(scene, depsgraph):
    if not getattr(scene, 'rbx_cage_helper_mirror', False):
        return
    obj = bpy.context.view_layer.objects.active if bpy.context.view_layer else None
    if not obj or not obj.get('rbx_cage_helper'):
        return
    state = tuple(tuple(row) for row in obj.matrix_world)
    if _last.get(obj.name) == state:
        return
    _last[obj.name] = state
    mirror_helper(scene, obj)


def register():
    if _sync_mirror not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_sync_mirror)


def unregister():
    if _sync_mirror in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_sync_mirror)
