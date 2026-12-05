# SPDX-License-Identifier: GPL-3.0-or-later
"""Triangle budget meter for Roblox Marketplace bodies.

Counts follow the export path in avatar_parts._part_mesh: every face of a
part becomes (corners - 2) triangles, and with Generate Caps on, every open
border loop of n edges is filled with one n-gon and triangulated into n - 2
triangles (holes_fill + triangulate/triangulate_uv). Export always caps
existing openings too, so this does as well.

Results are cached and only recomputed when the face assignments, topology
or cap option change, so drawing the panel stays cheap.
"""
import bmesh
from .avatar_parts import PARTS, REGION

# create.roblox.com/docs/avatar/character-bodies/specifications (Nov 2026)
GROUPS = (
    ('Head', 4000, ('Head',)),
    ('Torso', 1750, ('UpperTorso', 'LowerTorso')),
    ('Left Arm', 1248, ('LeftUpperArm', 'LeftLowerArm', 'LeftHand')),
    ('Right Arm', 1248, ('RightUpperArm', 'RightLowerArm', 'RightHand')),
    ('Left Leg', 1248, ('LeftUpperLeg', 'LeftLowerLeg', 'LeftFoot')),
    ('Right Leg', 1248, ('RightUpperLeg', 'RightLowerLeg', 'RightFoot')),
)
TOTAL = sum(limit for _, limit, _ in GROUPS)

_cache = {}


def _count_source(bm, caps):
    """Return {part: (surface_tris, cap_tris)} for an unsplit body."""
    layer = bm.faces.layers.int.get(REGION)
    surface = [0] * 16
    for face in bm.faces:
        region = face[layer] if layer else 0
        if 1 <= region <= 15:
            surface[region] += len(face.verts) - 2
    cap = [0] * 16
    if caps and layer:
        bm.verts.index_update()
        # Border edges of each part: edges with exactly one face of that part.
        borders = {}
        for edge in bm.edges:
            seen = {}
            for face in edge.link_faces:
                region = face[layer]
                seen[region] = seen.get(region, 0) + 1
            for region, n in seen.items():
                if n == 1 and 1 <= region <= 15:
                    borders.setdefault(region, []).append(edge)
        for region, edges in borders.items():
            # Union-find on vertex indices: each component is one capped loop.
            parent = {}
            def find(v):
                root = v
                while parent.get(root, root) != root:
                    root = parent[root]
                while v != root:
                    parent[v], v = root, parent[v]
                return root
            for edge in edges:
                a, b = (find(v.index) for v in edge.verts)
                if a != b:
                    parent[a] = b
            loops = {}
            for edge in edges:
                root = find(edge.verts[0].index)
                loops[root] = loops.get(root, 0) + 1
            cap[region] = sum(max(n - 2, 0) for n in loops.values())
    return {name: (surface[i], cap[i]) for i, name in enumerate(PARTS, 1)}


def _count_prepared(parts):
    """Separated parts already contain their caps."""
    result = {}
    for name in PARTS:
        obj = parts.get(name)
        if obj is None:
            result[name] = (0, 0)
            continue
        mesh = obj.data
        attr = mesh.attributes.get('rbx_generated_cap')
        surface = cap = 0
        for polygon in mesh.polygons:
            tris = polygon.loop_total - 2
            if attr and attr.data[polygon.index].value:
                cap += tris
            else:
                surface += tris
        result[name] = (surface, cap)
    return result


def counts(context, body, face_counts):
    """Per-part (surface, cap) triangles. face_counts is avatar_parts.counts().

    A body collection is counted piece by piece: pieces share no edges, so
    their triangles and cap loops simply add up, as in the joined export.
    """
    from .avatar_parts import members, _piece_counts
    pieces = members(body, context.scene)
    if len(pieces) == 1:
        return _counts(context, body, face_counts)
    totals = {name: (0, 0) for name in PARTS}
    for piece in pieces:
        for name, (surface, cap) in _counts(context, piece, _piece_counts(piece)).items():
            totals[name] = (totals[name][0] + surface, totals[name][1] + cap)
    return totals


def _counts(context, body, face_counts):
    from . import prepared_avatar
    scene = context.scene
    caps = bool(getattr(scene, 'rbx_export_caps', True))
    collection = prepared_avatar.collection_for(body)
    if collection:
        parts = prepared_avatar.body_parts(collection)
        key = ('prepared', tuple((n, o.data.name, len(o.data.polygons), len(o.data.loops))
                                 for n, o in sorted(parts.items())))
    else:
        mesh = body.data
        if body.mode != 'EDIT':
            # Export cuts the parts from the body with its live modifiers, so
            # count that mesh when a modifier adds or removes faces.
            evaluated = body.evaluated_get(context.evaluated_depsgraph_get()).data
            if (len(evaluated.polygons), len(evaluated.loops)) != (len(mesh.polygons), len(mesh.loops)):
                mesh = evaluated
        key = ('source', body.mode, caps, tuple(face_counts), mesh is body.data)
        if body.mode == 'EDIT':
            bm = bmesh.from_edit_mesh(mesh)
            key += (len(bm.verts), len(bm.edges))
        else:
            key += (len(mesh.vertices), len(mesh.edges), len(mesh.loops))
    entry = _cache.get(body.as_pointer())
    if entry and entry[0] == key:
        return entry[1]
    if collection:
        result = _count_prepared(parts)
    elif body.mode == 'EDIT':
        result = _count_source(bmesh.from_edit_mesh(body.data), caps)
    else:
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            result = _count_source(bm, caps)
        finally:
            bm.free()
    _cache[body.as_pointer()] = (key, result)
    return result


def _fmt(n):
    return f'{n:,}'


def draw(layout, context, body, face_counts):
    try:
        values = counts(context, body, face_counts)
    except Exception as exc:  # never break the panel
        layout.label(text='Triangle count unavailable: ' + str(exc), icon='ERROR')
        return
    total = sum(s + c for s, c in values.values())
    header, section = layout.panel('suite_tri_budget', default_closed=True)
    header.label(text='Triangles')
    over_total = total > TOTAL
    label = header.row()
    label.alert = over_total or any(sum(sum(values[p]) for p in parts) > limit for _, limit, parts in GROUPS)
    label.label(text=f'{_fmt(total)} / {_fmt(TOTAL)}')
    if not section:
        return
    for group, limit, parts in GROUPS:
        used = sum(sum(values[p]) for p in parts)
        row = section.row(align=True)
        row.alert = used > limit
        split = row.split(factor=.3, align=True)
        split.label(text=group)
        split.progress(factor=min(used / limit, 1.), type='BAR', text=f'{_fmt(used)} / {_fmt(limit)}')
    caps_on = any(c for _, c in values.values())
    sub_header, parts_section = section.panel('suite_tri_budget_parts', default_closed=True)
    sub_header.label(text='Per Part' + (' (body + caps)' if caps_on else ''))
    if parts_section:
        column = parts_section.column(align=True)
        for name in PARTS:
            surface, cap = values[name]
            row = column.row()
            row.label(text=name)
            row.label(text=f'{_fmt(surface)} + {_fmt(cap)}' if cap else _fmt(surface))
