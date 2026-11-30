"""Sparse cage guide controls and the editing overlay."""
import json
import time
import bpy
import bmesh
from mathutils import Vector
from mathutils.kdtree import KDTree


def reduce(points, mapping, contours, face_loops):
    rings = []
    offset = 0
    for loop in face_loops:
        rings.append(list(range(offset, offset+len(loop))))
        offset += len(loop)
    rings.extend(contours)
    selected, control_rings, influences = [], [], {}
    for ring in rings:
        lengths = [0.]
        for i,j in zip(ring,ring[1:]+ring[:1]):
            lengths.append(lengths[-1]+(points[i]-points[j]).length)
        choices = []
        for k in range(min(4,len(ring))):
            choices.append(min((i for i in range(len(ring)) if i not in choices),
                               key=lambda i:abs(lengths[i]-k*lengths[-1]/4)))
        choices.sort()
        handles = list(range(len(selected),len(selected)+len(choices)))
        selected.extend(ring[i] for i in choices)
        control_rings.append(handles)
        for h,start in enumerate(choices):
            end = choices[(h+1)%len(choices)]
            if end <= start:
                end += len(ring)
            span = lengths[end%len(ring)] + (lengths[-1] if end>=len(ring) else 0) - lengths[start]
            for step in range(start,end):
                pos = step%len(ring)
                distance = lengths[pos]+(lengths[-1] if step>=len(ring) else 0)-lengths[start]
                f = distance/max(span,1e-12)
                influences[ring[pos]] = [(handles[h],1-f),(handles[(h+1)%len(handles)],f)]
    for hand in ('LeftHand','RightHand'):
        ids = [i for i,groups in enumerate(mapping) if i not in influences and any(name==hand for name,_ in groups)]
        if not ids:
            continue
        center = sum((points[i] for i in ids),Vector())/len(ids)
        picks = [min(ids,key=lambda i:(points[i]-center).length_squared)]
        while len(picks)<min(4,len(ids)):
            picks.append(max((i for i in ids if i not in picks),
                             key=lambda i:min((points[i]-points[j]).length_squared for j in picks)))
        start = len(selected)
        selected.extend(picks)
        for i in ids:
            weights = [1/max((points[i]-points[j]).length_squared,1e-14)**2 for j in picks]
            influences[i] = [(start+n,w/sum(weights)) for n,w in enumerate(weights)]
    detail = dict(points=[list(p) for p in points],mapping=mapping,rings=rings,
                  weights=[influences[i] for i in range(len(points))])
    return ([points[i] for i in selected], [], [mapping[i] for i in selected],
            control_rings[len(face_loops):],detail)


def expanded(obj, controls):
    detail = json.loads(obj['_rbx_guide_detail'])
    delta = [p-Vector(r) for p,r in zip(controls,json.loads(obj['_rbx_guide_rest']))]
    retained = set(detail.get('retained',()))
    for index,(p,weights,groups) in enumerate(zip(detail['points'],detail['weights'],detail['mapping'])):
        move = sum((delta[i]*w for i,w in weights),Vector())
        yield Vector(p)+move,index in retained or move.length_squared>1e-12,groups


cache = {}


def tick():
    from . import caging as c
    context = bpy.context
    obj = context.edit_object
    if not obj or '_rbx_guide_detail' not in obj or not context.scene.rbx_cage_live:
        cache.clear()
        return .25
    mesh = bmesh.from_edit_mesh(obj.data)
    signature = (obj.as_pointer(),tuple(tuple(v.co) for v in mesh.verts),context.scene.frame_current)
    if signature != cache.get('signature'):
        if signature[0] != cache.get('owner'):
            cache.clear()
        cache.update(owner=signature[0],signature=signature,changed=time.monotonic())
        return .15
    if cache.get('done') == signature or time.monotonic()-cache['changed'] < .55:
        return .15
    cache['done'] = signature
    parts,wire = [],None
    try:
        obj.update_from_editmode()
        parts = c.build_preview(context,whole=True,transient=True)
        wire = c.join_preview(context,parts)
        context.view_layer.update()
        ev = wire.evaluated_get(context.evaluated_depsgraph_get())
        coords = [ev.matrix_world@v.co for v in ev.data.vertices]
        handles = [obj.matrix_world@Vector(p) for p in signature[1]]
        tree = KDTree(len(handles))
        for i,p in enumerate(handles):
            tree.insert(p,i)
        tree.balance()
        reach = max((p.z for p in coords))-min(p.z for p in coords)
        links = []
        for p in coords:
            nearby = tree.find_n(p,min(4,len(handles)))
            weights = [(i,1/max(d,1e-6)**2) for _,i,d in nearby]
            total = sum(w for _,w in weights)
            fade = max(0,1-nearby[0][2]/max(reach*.16,1e-6))
            links.append([(i,w/total*fade) for i,w in weights])
        cache.update(coords=coords,edges=[tuple(e.vertices) for e in wire.data.edges],
                     handles=handles,links=links)
    except (ValueError, RuntimeError, KeyError) as exc:
        cache.pop('coords',None)
        print('Cage preview:',exc)
    finally:
        for item in parts+([wire] if wire else []):
            c.delete_mesh_object(item)
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=='VIEW_3D':
                area.tag_redraw()
    return .15


def draw(context,obj,mesh,shader):
    import gpu
    from gpu_extras.batch import batch_for_shader
    controls = [v.co for v in mesh.verts]
    if context.scene.rbx_cage_live and cache.get('owner')==obj.as_pointer() and 'coords' in cache and len(controls)==len(cache['handles']):
        delta = [obj.matrix_world@p-q for p,q in zip(controls,cache['handles'])]
        coords = [p+sum((delta[i]*w for i,w in weights),Vector()) for p,weights in zip(cache['coords'],cache['links'])]
        gpu.state.depth_test_set('LESS_EQUAL')
        shader.bind()
        shader.uniform_float('color',(.65,.83,.89,.22))
        batch_for_shader(shader,'LINES',{'pos':coords},indices=cache['edges']).draw(shader)
    gpu.state.depth_test_set('NONE')
    points = [obj.matrix_world@p for p,_,_ in expanded(obj,controls)]
    for i,ring in enumerate(json.loads(obj['_rbx_guide_detail'])['rings']):
        color = (.2,.82,1,.8) if obj['_rbx_guide_face'] and i<2 else (1,.35,.35,.8) if obj['_rbx_guide_face'] and i==2 else (.3,1,.45,.8)
        shader.bind()
        shader.uniform_float('color',color)
        batch_for_shader(shader,'LINE_STRIP',{'pos':[points[j] for j in ring+[ring[0]]]}).draw(shader)


def register():
    bpy.types.Scene.rbx_cage_live = bpy.props.BoolProperty(name='Show Cage',default=True)
    if not bpy.app.background:
        bpy.app.timers.register(tick,persistent=True)


def unregister():
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    cache.clear()
    del bpy.types.Scene.rbx_cage_live
