"""Cage guides: lines of the Roblox template cage that you place on the body.

All guides live in one mesh object, "Cage Guides". Each vertex is one template
cage point (its welded index is stored in the rbx_cage_point attribute), and
edges follow the template between points of the same guide, so rings select as
edge loops and X Mirror works in Edit Mode. Guides are added by region (Head,
Torso, Arms, Legs). Fit Cage pins every guide point exactly and fills the rest
of the cage between them. The fill uses the cage's flat UV layout as its
smoothness reference, not the template's curvy 3D shape, so flat or blocky
bodies stay flat. No rig and no body part assignment are needed.
"""
import json
from functools import lru_cache
from pathlib import Path
import bpy
from mathutils import Matrix, Vector
from . import avatar_parts as a
from .attachments import templates

TAG = 'rbx_cage_guides'
POINT = 'rbx_cage_point'
REGIONS = (('head', 'Head'), ('torso', 'Torso'), ('arms', 'Arms'), ('legs', 'Legs'))


@lru_cache(maxsize=1)
def template():
    """The template's 15 part cages welded into one cage.

    Returns (points, faces, face_uvs, mapping): mapping is part -> welded index
    of each of that part's template vertices."""
    from mathutils.kdtree import KDTree
    source = templates()['cages']
    entries = [(part, Vector(v)) for part in a.PARTS for v in source[part+'_OuterCage']['vertices']]
    tree = KDTree(len(entries))
    for i, (_, p) in enumerate(entries):
        tree.insert(p, i)
    tree.balance()
    points, welded = [], [None]*len(entries)
    for i, (_, p) in enumerate(entries):
        if welded[i] is not None:
            continue
        for _, j, _ in tree.find_range(p, 1e-5):
            if welded[j] is None:
                welded[j] = len(points)
        points.append(p)
    mapping, start = {}, 0
    for part in a.PARTS:
        count = len(source[part+'_OuterCage']['vertices'])
        mapping[part] = welded[start:start+count]
        start += count
    faces, uvs = [], []
    for part in a.PARTS:
        cage = source[part+'_OuterCage']
        layer = next(iter(cage['uv_layers'].values()))
        k = 0
        for face in cage['faces']:
            faces.append(tuple(mapping[part][i] for i in face))
            uvs.append([Vector(layer[k+j]) for j in range(len(face))])
            k += len(face)
    return points, faces, uvs, mapping


@lru_cache(maxsize=1)
def mirror_index():
    """Welded index -> its left/right twin (centre points map to themselves)."""
    from mathutils.kdtree import KDTree
    points = template()[0]
    tree = KDTree(len(points))
    for i, p in enumerate(points):
        tree.insert(p, i)
    tree.balance()
    pairs = {}
    for i, p in enumerate(points):
        found, j, distance = tree.find(Vector((-p.x, p.y, p.z)))
        if found is not None and distance < 1e-4:
            pairs[i] = j
    return pairs


@lru_cache(maxsize=1)
def guides():
    """Every guide: name, region, welded points and the template edges between them."""
    data = json.loads(Path(__file__).with_name('data').joinpath('cage_guides.json').read_text())
    _, faces, _, mapping = template()
    edges = set()
    for face in faces:
        for p, q in zip(face, face[1:]+face[:1]):
            if p != q:
                edges.add((min(p, q), max(p, q)))
    result = []
    for guide in data:
        points = sorted({mapping[part][i] for part, i in guide['points']})
        inside = set(points)
        result.append({'name': guide['name'], 'region': guide['region'], 'points': points,
                       'edges': sorted(e for e in edges if e[0] in inside and e[1] in inside)})
    return result


def guide_object(scene, body=None):
    return next((o for o in scene.objects if o.get(TAG) and (body is None or o.get(TAG) == body.name)), None)


def active_regions(obj):
    return json.loads(obj.get('rbx_cage_regions', '[]')) if obj else []


class BodySurface:
    """The body's outer surface in world space (small inner pieces such as eyes and teeth left out)."""

    def __init__(self, context, body, keep_mesh=False):
        from mathutils.bvhtree import BVHTree
        graph = context.evaluated_depsgraph_get()
        evaluated = body.evaluated_get(graph)
        self.mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=graph)
        mesh = self.mesh
        mesh.calc_loop_triangles()
        matrix = body.matrix_world
        self.flip = matrix.determinant() < 0
        self.coords = [matrix @ v.co for v in mesh.vertices]
        normal_matrix = matrix.to_3x3().inverted_safe().transposed()
        self.normals = [(normal_matrix @ v.normal).normalized()*(-1 if self.flip else 1) for v in mesh.vertices]
        every = [tuple(t.vertices) for t in mesh.loop_triangles]
        self.triangles = outer_shell(every, self.coords)
        self.tree = BVHTree.FromPolygons(self.coords, self.triangles, all_triangles=True)
        # Every piece, small ones too (eyebrows, lashes): the finished cage must stay outside them all.
        self.full_tree = BVHTree.FromPolygons(self.coords, every, all_triangles=True)
        low, high = bounds(self.coords)
        self.low, self.high = low, high
        self.height = high.z-low.z
        self.clearance = self.height*context.scene.rbx_cage_clearance
        if not keep_mesh:
            self.free()

    def free(self):
        if self.mesh and not self.mesh.users:
            bpy.data.meshes.remove(self.mesh)
        self.mesh = None

    def samples(self, count=60000):
        """Points spread evenly over the surface (by area)."""
        return sample_triangles(self.coords, self.triangles, count)

    def nearest(self, point):
        """Closest surface point, its outward normal, and the triangle index."""
        hit, normal, index, _ = self.tree.find_nearest(point)
        if hit is None:
            return None, None, None
        return hit, (-normal if self.flip else normal), index

    def lift(self, point):
        """The point moved onto the surface plus the offset, along the surface normal."""
        hit, normal, _ = self.nearest(point)
        return point if hit is None else hit+normal*self.clearance


def bounds(points):
    return (Vector(tuple(min(p[i] for p in points) for i in range(3))),
            Vector(tuple(max(p[i] for p in points) for i in range(3))))


def outer_shell(triangles, coords):
    """Drop loose pieces under 3% of the largest piece's area (eyeballs, teeth, tongue)."""
    parent = {}

    def find(i):
        while parent.setdefault(i, i) != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for p, q, r in triangles:
        root = find(p)
        for other in (q, r):
            o = find(other)
            if o != root:
                parent[o] = root
    areas = {}
    for p, q, r in triangles:
        root = find(p)
        areas[root] = areas.get(root, 0.)+(coords[q]-coords[p]).cross(coords[r]-coords[p]).length
    if not areas:
        return triangles
    largest = max(areas.values())
    return [t for t in triangles if areas[find(t[0])] >= largest*.03]


def _profile(points, centre, low, high, bins=120):
    """Half-width of the body's middle column at each height (arms beside it are left out)."""
    size = (high-low)/bins
    rows = [[] for _ in range(bins)]
    for p in points:
        k = min(int((p.z-low)/size), bins-1)
        rows[k].append(abs(p.x-centre))
    gap = (high-low)*.02
    widths = []
    for row in rows:
        row.sort()
        width = 0.
        for value in row:
            if value-width > gap:
                break
            width = value
        widths.append(width if row else 0.)
    return widths, size


def _landmarks(points, centre, low, high):
    """Crotch, neck and widths of a standing body, from its shape alone."""
    widths, size = _profile(points, centre, low, high)
    bins = len(widths)
    height = high-low
    middle = [p.z for p in points if abs(p.x-centre) < height*.01 and p.z > low+height*.15]
    crotch = min(middle) if middle else low+height*.45
    smooth = [sum(widths[max(0, k-2):k+3])/len(widths[max(0, k-2):k+3]) for k in range(bins)]
    start = min(int((crotch-low)/size)+1, bins-1)
    neck_bin, peak = None, 0.
    for k in range(bins-1, start, -1):
        peak = max(peak, smooth[k])
        if peak and smooth[k] < peak*.85 and all(smooth[k] <= smooth[j] for j in range(max(start, k-4), k)):
            # a narrowing below the head that widens again further down
            below = smooth[max(start, k-int(bins*.08)):k]
            if below and max(below) > smooth[k]*1.2:
                neck_bin = k
                break
    neck = low+(neck_bin+.5)*size if neck_bin is not None else low+height*.82
    head = max(smooth[int((neck-low)/size):] or [0.])
    chest_bin = int((neck-low)/size)-max(2, int((neck-crotch)/size*.35))
    return {'crotch': crotch, 'neck': neck, 'head_width': head,
            'chest_width': smooth[max(start, chest_bin)], 'top': high, 'bottom': low,
            'ankle': _ankle(points, centre, low, crotch)}


def _ankle(points, centre, bottom, crotch, bins=20):
    """Where the foot ends: the first height above the floor at which one leg is
    no longer much deeper (front to back) than at mid-leg."""
    size = (crotch-bottom)/bins
    depth = []
    for k in range(bins):
        z0 = bottom+k*size
        ys = [p.y for p in points if z0 <= p.z < z0+size and p.x > centre]
        depth.append(max(ys)-min(ys) if ys else 0.)
    limit = (depth[0]+depth[bins//2])*.5
    for k, d in enumerate(depth):
        if d <= limit:
            return bottom+k*size
    return bottom+(crotch-bottom)*.1


def _template_landmarks():
    points, _, _, mapping = template()
    low, high = bounds(points)
    neck = _ring_centre(points, 'Head', 'UpperTorso').z
    lower = mapping['LowerTorso']
    middle = [points[i].z for i in lower if abs(points[i].x) < .02]
    crotch = min(middle)
    widths, size = _profile(points, 0., low.z, high.z)
    head = max(abs(points[i].x) for i in mapping['Head'])
    chest_z = neck-(neck-crotch)*.35
    chest = max(abs(points[i].x) for part in ('UpperTorso',) for i in mapping[part]
                if abs(points[i].z-chest_z) < (high.z-low.z)*.02)
    return {'crotch': crotch, 'neck': neck, 'head_width': head, 'chest_width': chest,
            'top': high.z, 'bottom': low.z, 'ankle': _ankle(_template_samples(), 0., low.z, crotch)}


def _ring_centre(points, first, second):
    mapping = template()[3]
    shared = set(mapping[first]) & set(mapping[second])
    return sum((points[i] for i in shared), Vector())/len(shared)


CHAINS = [((side+'UpperArm', side+'LowerArm', side+'Hand'), 'UpperTorso', (-90, 91), (.6, 1.7), 30) for side in ('Left', 'Right')] + \
         [((side+'UpperLeg', side+'LowerLeg', side+'Foot'), 'LowerTorso', (-20, 21), (.8, 1.25), 0) for side in ('Left', 'Right')]


def _chain_cost(surface, points, indices, centre=None, sign=0):
    cost = 0.
    for i in indices:
        if sign and (points[i].x-centre)*sign < 0:
            cost += 10*abs(points[i].x-centre)
            continue
        hit, normal, _ = surface.nearest(points[i])
        if hit is None:
            continue
        height = (points[i]-hit).dot(normal)
        cost += height if height > 0 else -4*height
    return cost/len(indices)


def _pose_chain(surface, points, indices, pivot, tip, spins, stretches, tilt, centre, sign):
    """Turn and stretch one limb about its pivot to where it lies best on the body."""
    base = {i: points[i]-pivot for i in indices}

    def moved(rotation, stretch):
        axis = (rotation @ tip).normalized()
        result = {}
        for i in indices:
            v = rotation @ base[i]
            result[i] = pivot+v+axis*(v.dot(axis)*(stretch-1))
        return result
    best = (_chain_cost(surface, points, indices, centre, sign), 0, 0, 1.)
    coarse = [(y, x, stretches[0]+(stretches[1]-stretches[0])*k/8)
              for y in range(spins[0], spins[1], 10) for x in range(-tilt, tilt+1, 5 if tilt < 20 else 10) for k in range(9)]
    for rounds, candidates in enumerate((coarse, None)):
        if candidates is None:
            _, y0, x0, s0 = best
            candidates = [(y, x, s0*f) for y in range(y0-9, y0+10, 3) for x in range(max(x0-9, -tilt), min(x0+10, tilt+1), 3) for f in (.95, 1., 1.05)]
        for spin_y, spin_x, stretch in candidates:
            cost = _chain_cost(surface, moved(_rotation(spin_y, spin_x), stretch), indices, centre, sign)
            if cost < best[0]:
                best = (cost, spin_y, spin_x, stretch)
    for i, p in moved(_rotation(best[1], best[2]), best[3]).items():
        points[i] = p


def _rotation(spin_y, spin_x):
    from math import radians
    return Matrix.Rotation(radians(spin_y), 3, 'Y') @ Matrix.Rotation(radians(spin_x), 3, 'X')


def sample_triangles(coords, triangles, count=60000):
    """Points spread evenly over triangles (by area)."""
    import random
    rng = random.Random(1)
    areas = [(coords[q]-coords[p]).cross(coords[r]-coords[p]).length for p, q, r in triangles]
    total = sum(areas) or 1.
    result = []
    for (p, q, r), area in zip(triangles, areas):
        n = area/total*count
        k = int(n)+(1 if rng.random() < n-int(n) else 0)
        for _ in range(k):
            u, v = rng.random(), rng.random()
            if u+v > 1:
                u, v = 1-u, 1-v
            result.append(coords[p]+(coords[q]-coords[p])*u+(coords[r]-coords[p])*v)
    return result


def _band(points, centre, z0, z1, column):
    """Width, depth and middle of the body between two heights.

    column: only the middle column counts (head, torso); otherwise both legs
    are measured as one pair (side = average distance from the centre line)."""
    inside = [p for p in points if z0 <= p.z <= z1]
    if not inside:
        return None
    if column:
        widths, _ = _profile(inside, centre, z0, z1, bins=12)
        widths = sorted(w for w in widths if w > 0) or [0.]
        width = widths[len(widths)//2]
        inside = [p for p in inside if abs(p.x-centre) <= width*1.05]
    ys = sorted(p.y for p in inside)
    lo, hi = ys[int(len(ys)*.02)], ys[int(len(ys)*.98)-1]
    offsets = [abs(p.x-centre) for p in inside]
    side = sum(offsets)/len(offsets)
    spread = (sum((o-side)**2 for o in offsets)/len(offsets))**.5
    return {'width': width if column else spread, 'side': side, 'depth': hi-lo, 'y': (lo+hi)*.5}


def _leg_centres(points, centre, z0, z1, bins=24):
    """Distance of the legs' middle line from the centre line, at each height."""
    size = (z1-z0)/bins
    sums = [[0., 0] for _ in range(bins)]
    for p in points:
        if z0 <= p.z < z1:
            k = min(int((p.z-z0)/size), bins-1)
            sums[k][0] += abs(p.x-centre)
            sums[k][1] += 1
    values = [total/count if count else None for total, count in sums]
    known = [v for v in values if v is not None] or [0.]
    filled = []
    for v in values:
        filled.append(v if v is not None else (filled[-1] if filled else known[0]))

    def at(z):
        k = min(max(int((z-z0)/size), 0), bins-1)
        return filled[k]
    return at


@lru_cache(maxsize=1)
def _template_samples():
    points, faces, _, _ = template()
    triangles = [(f[0], f[k], f[k+1]) for f in faces for k in range(1, len(f)-1)]
    return sample_triangles(points, triangles, 30000)


EYE_L = (55, 84, 285, 103, 53, 58, 284, 57)
EYE_R = (176, 205, 299, 224, 174, 179, 300, 178)
MOUTH = (3, 20, 21, 19, 23, 22, 2, 12, 13, 9, 11, 10)


def face_features(surface, centre, neck, top, half_width, cells=80):
    """Find the eye sockets and the mouth as hollows in the front of the head.

    Rays from the front give a depth map of the face; spots clearly deeper than
    their surroundings are hollows. Returns world boxes (x0, x1, z0, z1) for
    'left', 'right' (eyes) and 'mouth', each only when found."""
    depth = [[None]*cells for _ in range(cells)]
    start_y = surface.low.y-1.
    for r in range(cells):
        z = neck+(top-neck)*(r+.5)/cells
        for c in range(cells):
            x = centre-half_width+2*half_width*(c+.5)/cells
            hit, _, _, _ = surface.tree.ray_cast(Vector((x, start_y, z)), Vector((0, 1, 0)), surface.high.y-start_y+1)
            depth[r][c] = hit.y if hit is not None else None
    k = max(3, cells//13)
    limit = surface.height*.006
    hollow = set()
    for r in range(cells//10, cells-cells//10):
        for c in range(cells//10, cells-cells//10):
            if depth[r][c] is None:
                continue
            window = [depth[i][j] for i in range(r-k, r+k+1) for j in range(c-k, c+k+1)
                      if 0 <= i < cells and 0 <= j < cells]
            if any(v is None for v in window):
                continue
            window.sort()
            if depth[r][c]-window[len(window)//2] > limit:
                hollow.add((r, c))
    blobs = []
    while hollow:
        stack = [hollow.pop()]
        blob = []
        while stack:
            r, c = stack.pop()
            blob.append((r, c))
            for cell in ((r+1, c), (r-1, c), (r, c+1), (r, c-1)):
                if cell in hollow:
                    hollow.remove(cell)
                    stack.append(cell)
        if len(blob) >= 3:
            rows = [r for r, _ in blob]
            cols = [c for _, c in blob]
            blobs.append((len(blob), min(cols), max(cols)+1, min(rows), max(rows)+1))

    def box(blob):
        _, c0, c1, r0, r1 = blob
        to_x = lambda c: centre-half_width+2*half_width*c/cells
        to_z = lambda r: neck+(top-neck)*r/cells
        return (to_x(c0), to_x(c1), to_z(r0), to_z(r1))
    middle = cells/2
    found = {}
    best = None
    for a_ in blobs:
        for b_ in blobs:
            ca, cb = (a_[1]+a_[2])/2, (b_[1]+b_[2])/2
            if ca <= middle or cb >= middle:
                continue
            if abs((ca-middle)-(middle-cb)) > cells*.06 or abs((a_[3]+a_[4])/2-(b_[3]+b_[4])/2) > cells*.06:
                continue
            if best is None or a_[0]+b_[0] > best[0][0]+best[1][0]:
                best = (a_, b_)
    if best:
        found['left'], found['right'] = box(best[0]), box(best[1])
        eye_row = min(best[0][3], best[1][3])
        mouths = [b for b in blobs if b[4] <= eye_row and abs((b[1]+b[2])/2-middle) < cells*.08]
        if mouths:
            found['mouth'] = box(max(mouths, key=lambda b: b[0]))
    return found


def _fit_loop(points, loop, box, surface, grow, front_only=False):
    """Fit a template loop to a box on the face, then lay it on the front surface."""
    ring = [points[i] for i in loop]
    x0, x1 = min(p.x for p in ring), max(p.x for p in ring)
    z0, z1 = min(p.z for p in ring), max(p.z for p in ring)
    bx0, bx1, bz0, bz1 = box
    cxb, czb = (bx0+bx1)*.5, (bz0+bz1)*.5
    width = (bx1-bx0)*grow
    height = max((bz1-bz0)*grow, width*(z1-z0)/max(x1-x0, 1e-8))
    start_y = surface.low.y-1.
    for i in loop:
        p = points[i]
        x = cxb+((p.x-x0)/max(x1-x0, 1e-8)-.5)*width
        z = czb+((p.z-z0)/max(z1-z0, 1e-8)-.5)*height
        hit, normal, _, _ = surface.tree.ray_cast(Vector((x, start_y, z)), Vector((0, 1, 0)), surface.high.y-start_y+1)
        if hit is None:
            continue
        if front_only:
            # Rays into an eye socket or between the lips go deep: rest on the
            # most forward surface just above and below instead (the lips, the lids).
            front = hit.y
            for dz in (-.02, -.01, .01, .02):
                other, _, _, _ = surface.tree.ray_cast(Vector((x, start_y, z+dz*surface.height)), Vector((0, 1, 0)), surface.high.y-start_y+1)
                if other is not None:
                    front = min(front, other.y)
            hit, normal, _ = surface.nearest(Vector((x, front, z)))
            points[i] = Vector((x, min(front, hit.y), z))+Vector((0, -surface.clearance, 0))
            continue
        elif normal.y > 0:
            normal = -normal
        points[i] = hit+normal*surface.clearance


def template_on_body(surface):
    """A starting place for the template on the body, found from the body's shape alone.

    The head, torso and legs are matched by height bands (crown to neck, neck
    to crotch, crotch to floor) and by their widths and depths, so a big head
    or short legs are followed. Each arm and leg is then turned about its
    shoulder or hip and stretched to where it lies best on the body, so T and
    A poses both work. No rig is used."""
    points = [p.copy() for p in template()[0]]
    mapping = template()[3]
    shell = surface.samples()
    centre = (surface.low.x+surface.high.x)*.5
    body = _landmarks(shell, centre, surface.low.z, surface.high.z)
    tpl = _template_landmarks()
    tshell = _template_samples()

    def bands(marks, samples, x):
        head = _band(samples, x, marks['neck'], marks['top'], True)
        torso_low = marks['crotch']+(marks['neck']-marks['crotch'])*.2
        torso_high = marks['crotch']+(marks['neck']-marks['crotch'])*.8
        torso = _band(samples, x, torso_low, torso_high, True)
        leg_low = marks['bottom']+(marks['crotch']-marks['bottom'])*.3
        leg_high = marks['bottom']+(marks['crotch']-marks['bottom'])*.7
        legs = _band(samples, x, leg_low, leg_high, False)
        return head, torso, legs
    b_head, b_torso, b_legs = bands(body, shell, centre)
    t_head, t_torso, t_legs = bands(tpl, tshell, 0.)
    b_leg_line = _leg_centres(shell, centre, body['bottom'], body['crotch'])
    t_leg_line = _leg_centres(tshell, 0., tpl['bottom'], tpl['crotch'])

    def ratio(b, t, key):
        return b[key]/t[key] if b and t and t[key] > 1e-8 else 1.

    def band(z, a, b, c, d):
        return c+(z-a)/(b-a)*(d-c)
    # The neck ring is shared with the torso and follows the torso's depth.
    head = set(mapping['Head'])-set(mapping['UpperTorso'])
    for i, p in enumerate(points):
        if p.z > tpl['neck'] or i in head:
            z = band(p.z, tpl['neck'], tpl['top'], body['neck'], body['top'])
            b, t = b_head, t_head
            x = centre+p.x*ratio(b, t, 'width')
        elif p.z >= tpl['crotch']:
            z = band(p.z, tpl['crotch'], tpl['neck'], body['crotch'], body['neck'])
            b, t = b_torso, t_torso
            x = centre+p.x*ratio(b, t, 'width')
        else:
            if p.z >= tpl['ankle']:
                z = band(p.z, tpl['ankle'], tpl['crotch'], body['ankle'], body['crotch'])
            else:
                z = band(p.z, tpl['bottom'], tpl['ankle'], body['bottom'], body['ankle'])
            b, t = b_legs, t_legs
            sign = 1 if p.x >= 0 else -1
            x = centre+sign*(b_leg_line(z)+(abs(p.x)-t_leg_line(p.z))*ratio(b, t, 'width'))
        y = b['y']+(p.y-t['y'])*ratio(b, t, 'depth') if b and t else p.y
        points[i] = Vector((x, y, z))
    for parts, parent, spins, stretches, tilt in CHAINS:
        indices = sorted({i for part in parts for i in mapping[part]}-set(mapping[parent]))
        pivot = _ring_centre(points, parts[0], parent)
        hand = mapping[parts[-1]]
        tip = sum((points[i] for i in hand), Vector())/len(hand)-pivot
        _pose_chain(surface, points, indices, pivot, tip, spins, stretches, tilt, centre, 1 if parts[0].startswith('Left') else -1)
    _place_face(surface, points, centre, body, b_head)
    return points


def _place_face(surface, points, centre, body, head_band):
    """Move the head's points so the template eyes and mouth sit on the body's own."""
    if not head_band:
        return
    head = template()[3]['Head']
    features = face_features(surface, centre, body['neck'], body['top'], max(head_band['width'], body['head_width'])*1.05)
    if 'left' not in features:
        return
    eyes_z = sum((features['left'][2]+features['left'][3], features['right'][2]+features['right'][3]))/4
    current_eyes = sum((points[head[i]].z for i in EYE_L+EYE_R))/len(EYE_L+EYE_R)
    anchors = [(body['neck'], body['neck']), (current_eyes, eyes_z), (body['top'], body['top'])]
    if 'mouth' in features:
        current_mouth = sum(points[head[i]].z for i in MOUTH)/len(MOUTH)
        mouth_z = (features['mouth'][2]+features['mouth'][3])*.5
        if body['neck'] < current_mouth < current_eyes and body['neck'] < mouth_z < eyes_z:
            anchors.insert(1, (current_mouth, mouth_z))
    moved = set(head)
    for i in moved:
        p = points[i]
        if p.z <= anchors[0][0]:
            continue
        for (a0, b0), (a1, b1) in zip(anchors, anchors[1:]):
            if a0 <= p.z <= a1:
                p.z = b0+(p.z-a0)/(a1-a0)*(b1-b0) if a1 > a0 else b0
                break
    welded = {i: head[i] for i in range(len(head))}
    for loop, key in ((EYE_L, 'left'), (EYE_R, 'right'), (MOUTH, 'mouth')):
        if key not in features:
            continue
        indices = [welded[i] for i in loop]
        box = features[key]
        if key == 'mouth':
            # The hollow is only the gap between the lips: centre the lips on it, keep their size.
            ring = [points[i] for i in indices]
            half_x = (max(p.x for p in ring)-min(p.x for p in ring))*.5
            half_z = (max(p.z for p in ring)-min(p.z for p in ring))*.5
            middle = (box[2]+box[3])*.5
            box = (centre-half_x, centre+half_x, middle-half_z, middle+half_z)
        _fit_loop(points, indices, box, surface, 1.2 if key != 'mouth' else 1., True)


def _is_ring(guide):
    count = {}
    for p, q in guide['edges']:
        count[p] = count.get(p, 0)+1
        count[q] = count.get(q, 0)+1
    return len(guide['points']) > 3 and all(count.get(i) == 2 for i in guide['points'])


def place_guide_points(surface, guide_list):
    """Starting positions for the given guides: stretched template, laid on the body."""
    start = template_on_body(surface)
    placed = {}
    for guide in guide_list:
        points = guide['points']
        if _is_ring(guide) and guide['region'] != 'head' or guide['name'] == 'Neck ring':
            # Cast outward from the ring's middle so each point lands on its own limb.
            middle = sum((start[i] for i in points), Vector())/len(points)
            for i in points:
                direction = start[i]-middle
                hit = None
                if direction.length_squared > 1e-12:
                    hit, normal, _, _ = surface.tree.ray_cast(middle, direction.normalized(), direction.length*3)
                if hit is not None:
                    if normal.dot(direction) < 0:
                        normal = -normal
                    placed[i] = hit+normal*surface.clearance
                else:
                    placed[i] = surface.lift(start[i])
        else:
            for i in points:
                placed.setdefault(i, surface.lift(start[i]))
    placed = clear_chords(placed, surface)
    return symmetric(placed, (surface.low.x+surface.high.x)*.5)


def clear_chords(points, surface, rounds=6):
    """Lift guide points so the straight cage edges and faces between them stay
    outside the body too, not only the points themselves (a straight edge cuts
    into a curved body). points: welded index -> world position."""
    _, faces, _, _ = template()
    spans = set()
    for face in faces:
        inside = [i for i in face if i in points]
        for p, q in zip(face, face[1:]+face[:1]):
            if p in points and q in points and p != q:
                spans.add((min(p, q), max(p, q)))
        if len(inside) == len(face):
            spans.add(tuple(sorted(set(face))))
    points = dict(points)
    for _ in range(rounds):
        need = {}
        for span in spans:
            middle = sum((points[i] for i in span), Vector())/len(span)
            hit, normal, _ = surface.nearest(middle)
            if hit is None:
                continue
            deficit = surface.clearance-(middle-hit).dot(normal)
            if deficit > 1e-6:
                for i in span:
                    if deficit > need.get(i, (0, None))[0]:
                        need[i] = (deficit, normal)
        if not need:
            break
        for i, (deficit, normal) in need.items():
            points[i] = points[i]+normal*deficit
    return points


def symmetric(points, centre):
    """Make left and right points exact mirrors about x = centre."""
    pairs = mirror_index()
    result = dict(points)
    for i, p in points.items():
        j = pairs.get(i)
        if j is None or j not in points:
            continue
        q = points[j]
        result[i] = Vector((centre+((p.x-centre)-(q.x-centre))*.5, (p.y+q.y)*.5, (p.z+q.z)*.5))
    return result


def read_points(obj):
    """Welded template index -> world position of each guide vertex."""
    layer = obj.data.attributes.get(POINT)
    if layer is None:
        return {}
    if obj.mode == 'EDIT':
        obj.update_from_editmode()
    matrix = obj.matrix_world
    return {item.value: matrix @ v.co for item, v in zip(layer.data, obj.data.vertices)}


def build_object(context, body, regions, positions, centre_x):
    """(Re)build the guide object for the given regions from world positions."""
    scene = context.scene
    obj = guide_object(scene, body)
    chosen = [g for g in guides() if g['region'] in regions]
    order = sorted({i for g in chosen for i in g['points']})
    local = {i: n for n, i in enumerate(order)}
    edges = sorted({(local[p], local[q]) for g in chosen for p, q in g['edges']})
    matrix = Matrix.Translation((centre_x, 0, 0))
    inverse = matrix.inverted()
    mesh = bpy.data.meshes.new('Cage Guides')
    mesh.from_pydata([inverse @ positions[i] for i in order], edges, [])
    layer = mesh.attributes.new(POINT, 'INT', 'POINT')
    layer.data.foreach_set('value', order)
    mesh.use_mirror_x = True
    if obj is None:
        obj = bpy.data.objects.new('Cage Guides', mesh)
        scene.collection.objects.link(obj)
        obj[TAG] = body.name
        obj.show_in_front = True
        obj.hide_render = True
        obj.color = (1., .55, .1, 1.)
    else:
        old = obj.data
        obj.data = mesh
        obj.vertex_groups.clear()
        if not old.users:
            bpy.data.meshes.remove(old)
        mesh.name = 'Cage Guides'
    obj.matrix_world = matrix
    for g in chosen:
        group = obj.vertex_groups.new(name=g['name'])
        group.add([local[i] for i in g['points']], 1., 'REPLACE')
    obj['rbx_cage_regions'] = json.dumps([r for r, _ in REGIONS if r in regions])
    mesh.update()
    return obj


def toggle_region(context, body, region):
    """Add a region's guides, or remove them if they are already there."""
    scene = context.scene
    obj = guide_object(scene, body)
    regions = active_regions(obj)
    current = read_points(obj) if obj else {}
    surface = BodySurface(context, body)
    if region in regions:
        regions.remove(region)
    else:
        regions.append(region)
        keep = {i for g in guides() if g['region'] in regions and g['region'] != region for i in g['points']}
        fresh = place_guide_points(surface, [g for g in guides() if g['region'] == region])
        for i, p in fresh.items():
            if i not in keep or i not in current:
                current[i] = p
    if not regions:
        remove(scene, body)
        return None
    centre = obj.matrix_world.translation.x if obj else (surface.low.x+surface.high.x)*.5
    return build_object(context, body, regions, current, centre)


def remove(scene, body=None):
    obj = guide_object(scene, body)
    if obj:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if not mesh.users:
            bpy.data.meshes.remove(mesh)


def snap_selected(context, obj, body):
    """Lay the selected guide points on the body surface plus the offset (and their mirror twins)."""
    import bmesh
    surface = BodySurface(context, body)
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.verts.layers.int.get(POINT)
    matrix = obj.matrix_world
    inverse = matrix.inverted_safe()
    by_point = {v[layer]: v for v in bm.verts}
    pairs = mirror_index()
    moved = 0
    chosen = {v[layer]: surface.lift(matrix @ v.co) for v in bm.verts if v.select}
    others = {v[layer]: matrix @ v.co for v in bm.verts if not v.select}
    cleared = clear_chords({**others, **chosen}, surface)
    for v in [v for v in bm.verts if v.select]:
        v.co = inverse @ cleared[v[layer]]
        moved += 1
        twin = by_point.get(pairs.get(v[layer]))
        if obj.data.use_mirror_x and twin is not None and twin is not v and not twin.select:
            twin.co = Vector((-v.co.x, v.co.y, v.co.z))
    bmesh.update_edit_mesh(obj.data)
    return moved


def uv_laplacian(count, faces, face_uvs):
    """Row-normalised Laplacian whose edge weights come from the cage's UV layout.

    Short UV edges pull harder, so the fill keeps the UV layout's even spacing
    instead of the template's curves."""
    import numpy as np
    lengths = {}
    for face, uv in zip(faces, face_uvs):
        size = sum((uv[k]-uv[k-1]).length for k in range(len(face)))/len(face)
        for k in range(len(face)):
            p, q = face[k-1], face[k]
            if p == q:
                continue
            length = (uv[k]-uv[k-1]).length/max(size, 1e-8)
            key = (min(p, q), max(p, q))
            lengths.setdefault(key, []).append(length)
    L = np.zeros((count, count))
    for (p, q), values in lengths.items():
        w = 1./max(sum(values)/len(values), .05)
        L[p, q] -= w
        L[q, p] -= w
    for i in range(count):
        total = -L[i].sum()
        if total > 0:
            L[i] /= total
        L[i, i] = 1.
    return L


def fill(pins, prior, faces, face_uvs):
    """Smooth surface through the pinned points (biharmonic on the UV layout)."""
    import numpy as np
    count = len(prior)
    L = uv_laplacian(count, faces, face_uvs)
    A = L.T @ L
    B = np.zeros((count, 3))
    soft = 1e-3
    A += np.eye(count)*soft
    B += np.array([tuple(p) for p in prior])*soft
    for i, p in pins.items():
        A[i, i] += 1e4
        B[i] += np.array(tuple(p))*1e4
    X = np.linalg.solve(A, B)
    return [Vector(row) for row in X]


# Template ear tabs: the body rarely has matching ears, so they keep the
# template's layout while fitting and are then laid flat on the head.
EARS = (45, 46, 47, 51, 52, 118, 119)


def relax(points, faces, surface, fixed, rounds):
    """Smooth the cage between guides while keeping it outside the body, so it
    floats over small dents (eye sockets, the sides of the nose) instead of
    following every one of them."""
    neighbors = [set() for _ in points]
    for face in faces:
        for p, q in zip(face, face[1:]+face[:1]):
            if p != q:
                neighbors[p].add(q)
                neighbors[q].add(p)
    points = [p.copy() for p in points]
    # Taubin smoothing: a shrinking step then an inflating one, so rounded
    # shapes (a boxy head's corners) keep their size while dents even out.
    for step in [factor for _ in range(rounds) for factor in (.5, -.53)]:
        previous = [p.copy() for p in points]
        for i, linked in enumerate(neighbors):
            if i in fixed or not linked:
                continue
            average = sum((previous[j] for j in linked), Vector())/len(linked)
            point = previous[i]+(average-previous[i])*step
            hit, normal, _ = surface.nearest(point)
            if hit is not None:
                height = (point-hit).dot(normal)
                if height < surface.clearance:
                    point = point+normal*(surface.clearance-height)
            points[i] = point
    return points


def push_out(points, faces, surface, fixed, rounds=12):
    """Push faces that still cut into the body outward, a little at a time."""
    from mathutils.bvhtree import BVHTree
    from .cage_shrink import _normals
    points = [p.copy() for p in points]
    step = max(surface.clearance, surface.height*.001)
    for _ in range(rounds):
        cage = BVHTree.FromPolygons(points, [list(f) for f in faces])
        hits = {f for f, _ in cage.overlap(surface.full_tree)}
        moving = {i for f in hits for i in faces[f]} - fixed
        if not moving:
            break
        normals = _normals(points, faces)
        for i in moving:
            points[i] = points[i]+normals[i]*step
    return points


def ear_points():
    source = templates()['cages']['Head_OuterCage']['vertices']
    head = template()[3]['Head']
    ears = set(EARS)
    for i in EARS:
        x, y, z = source[i]
        ears.add(min(range(len(source)), key=lambda j: (source[j][0]+x)**2+(source[j][1]-y)**2+(source[j][2]-z)**2))
    return {head[i] for i in ears}


def fit(context, body, obj, hug=1.):
    """Fit the whole cage to the body from the guides. Returns (world points, surface)."""
    from .cage_shrink import conform_fit
    pins = read_points(obj)
    if not pins:
        raise ValueError('Add guides first')
    surface = BodySurface(context, body, keep_mesh=True)
    points, faces, uvs, _ = template()
    start = fill(pins, template_on_body(surface), faces, uvs)
    shell = sorted({i for t in surface.triangles for i in t})
    result = conform_fit(start, [list(f) for f in faces], [surface.coords[i] for i in shell],
                         [surface.normals[i] for i in shell], surface.clearance, pins,
                         surface=surface.tree, flip=surface.flip, hug=hug, anchor_weight=1e4,
                         free=ear_points(), lift_rounds=2)
    result = relax(result, faces, surface, set(pins), round(30*(1-hug)))
    result = push_out(result, faces, surface, set(pins))
    centre = obj.matrix_world.translation.x
    result = symmetric(dict(enumerate(result)), centre)
    for i, p in pins.items():
        result[i] = p
    return [result[i] for i in range(len(points))], surface
