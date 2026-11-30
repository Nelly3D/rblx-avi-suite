"""Direct manipulation of shared cage loops in mesh Edit Mode."""
import json
import math

import bpy
import bmesh
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d
from mathutils import Vector
from .cage_contours import posed_matrix


def arc(points):
    distances = [0.]
    for a,b in zip(points, points[1:]+points[:1]):
        distances.append(distances[-1]+(a-b).length)
    return [d/max(distances[-1],1e-9) for d in distances[:-1]]


def controls(phase):
    chosen = []
    for target in (0,.25,.5,.75):
        chosen.append(min((i for i in range(len(phase)) if i not in chosen),
                          key=lambda i: abs(phase[i]-target)))
    return chosen


def influence(bm, rings, index, phase, handle):
    ring = rings[index]
    fixed = {i for j,r in enumerate(rings) if j!=index for i in r}
    weights = {}
    for k,i in enumerate(ring):
        distance = abs(phase[k]-phase[handle]) if handle is not None else 0.
        distance = min(distance,1-distance)
        weights[i] = max(0., math.cos(min(1.,distance*4)*math.pi/2))**2
    frontier = set(ring)
    for strength in (.58,.22):
        following = {}
        for i in frontier:
            for edge in bm.verts[i].link_edges:
                j = edge.other_vert(bm.verts[i]).index
                if j not in fixed and j not in weights:
                    following.setdefault(j,[]).append(weights[i])
        previous = 1. if frontier==set(ring) else .58
        weights.update({j:strength*sum(ws)/(previous*len(ws)) for j,ws in following.items()})
        frontier = set(following)
    return weights


def edit_data(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    return bm,json.loads(obj['_rbx_guide_contours'])


def world_points(obj,bm,ring):
    return [posed_matrix(obj,i) @ bm.verts[i].co for i in ring]


def draw():
    import gpu
    from gpu_extras.batch import batch_for_shader
    ctx = bpy.context
    obj = ctx.edit_object
    if not obj or not obj.get('_rbx_edge_editor') or not ctx.space_data.overlay.show_overlays:
        return
    active = obj.get('_rbx_active_contour',-1)
    if active<0:
        return
    bm,rings = edit_data(obj)
    if active>=len(rings) or max(rings[active])>=len(bm.verts):
        return
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    previous_depth = gpu.state.depth_test_get()
    gpu.state.depth_test_set('LESS_EQUAL')
    try:
        points = {}
        for j,ring in enumerate(rings):
            if max(ring)>=len(bm.verts):
                return
            pts = world_points(obj,bm,ring)
            if j==active:
                points = pts
            shader.bind()
            shader.uniform_float('viewportSize',gpu.state.viewport_get()[2:])
            shader.uniform_float('lineWidth',4.5 if j==active else 2.5)
            shader.uniform_float('color',(1,.64,.08,1) if j==active else (.12,.67,.57,1))
            batch_for_shader(shader,'LINE_STRIP',{'pos':pts+pts[:1]}).draw(shader)
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        shader.bind()
        for k in obj.get('_rbx_loop_handles',controls(arc(points))):
            selected = k==obj.get('_rbx_selected_handle',-1)
            for size,color in ((15 if selected else 11,(.08,.1,.1,1)),
                               (11 if selected else 7,(1,.35,.04,1) if selected else (1,1,.89,1))):
                gpu.state.point_size_set(size)
                shader.uniform_float('color',color)
                batch_for_shader(shader,'POINTS',{'pos':[points[k]]}).draw(shader)
    finally:
        gpu.state.point_size_set(1)
        gpu.state.depth_test_set(previous_depth)


def body_surfaces(ctx,obj):
    from . import caging as c
    from mathutils.bvhtree import BVHTree
    body = c.cage_body(ctx.scene)
    target = body.evaluated_get(ctx.evaluated_depsgraph_get())
    mesh = target.data
    mesh.calc_loop_triangles()
    coords = [target.matrix_world @ v.co for v in mesh.vertices]
    attr = mesh.attributes.get(c.a.REGION)
    split = c.cage_part(body)
    triangles = {}
    for tri in mesh.loop_triangles:
        region = attr.data[tri.polygon_index].value if attr else 0
        part = split or (c.a.PARTS[region-1] if 0<region<=len(c.a.PARTS) else None)
        if part:
            triangles.setdefault(part,[]).append(tuple(tri.vertices))
    if 'Head' in triangles:
        triangles['Head'] = c.outer_head_triangles(triangles['Head'],coords)
    trees = {name:BVHTree.FromPolygons(coords,faces,all_triangles=True) for name,faces in triangles.items()}
    height = max(v.z for v in coords)-min(v.z for v in coords)
    margin = height * ctx.scene.rbx_cage_clearance
    return trees, -margin if target.matrix_world.to_3x3().determinant()<0 else margin


def settle(entries, delta, rings, margin):
    def project(i,point):
        hits = (tree.find_nearest(point) for tree in entries[i][4])
        hit,normal,_,_ = min(hits,key=lambda result:result[3])
        return hit + normal*margin
    points = {i:project(i,base + reflection @ delta * weight)
              for i,(base,inverse,reflection,weight,trees) in entries.items()}
    for ring,handles in rings:
        for _ in range(8):
            previous = points.copy()
            for k,i in enumerate(ring):
                if k in handles or i not in points:
                    continue
                left,right = ring[k-1],ring[(k+1)%len(ring)]
                if left in points and right in points:
                    middle = (previous[left]+previous[right])*.5
                    points[i] = project(i,previous[i].lerp(middle,.55))
    return points


class RBXSUITE_OT_drag_loop(bpy.types.Operator):
    bl_idname = 'rbx_suite.drag_loop'
    bl_label = 'Drag Cage Loop'
    bl_options = {'UNDO','BLOCKING'}

    @classmethod
    def poll(cls,ctx):
        return bool(ctx.edit_object and ctx.edit_object.get('_rbx_edge_editor') and ctx.region.type=='WINDOW')

    def invoke(self,ctx,event):
        obj = ctx.edit_object
        bm,rings = edit_data(obj)
        self.start = Vector((event.mouse_region_x,event.mouse_region_y))
        active = obj.get('_rbx_active_contour',-1)
        candidates = []
        for j,ring in enumerate(rings):
            if max(ring)>=len(bm.verts):return {'PASS_THROUGH'}
            pts = world_points(obj,bm,ring)
            screen = [location_3d_to_region_2d(ctx.region,ctx.region_data,p) for p in pts]
            for k,(a,b) in enumerate(zip(screen,screen[1:]+screen[:1])):
                if a is None or b is None:continue
                v=b-a
                u=max(0,min(1,(self.start-a).dot(v)/max(v.length_squared,1e-8)))
                d=(self.start-(a+u*v)).length
                if d<=8:candidates.append((1,d,j,-1,k))
            if j==active:
                for k in obj.get('_rbx_loop_handles',controls(arc(pts))):
                    if screen[k] is not None:
                        d=(self.start-screen[k]).length
                        if d<=9:candidates.append((0,d,j,k,k))
        if not candidates:return {'PASS_THROUGH'}
        _,_,j,handle,near = min(candidates)
        ring=rings[j]
        pts=world_points(obj,bm,ring)
        phase=arc(pts)
        if j!=active:obj['_rbx_loop_handles']=controls(phase)
        obj['_rbx_active_contour']=j
        obj['_rbx_selected_handle']=handle
        self.depth=pts[near]
        self.entries={}
        self.original={}
        self.rings=[]
        trees,self.margin=body_surfaces(ctx,obj)
        mapping=json.loads(obj['_rbx_guide_mapping'])
        def capture(index,phase,h,reflection):
            self.rings.append((rings[index],set(controls(phase)) | ({h} if h is not None else set())))
            for i,w in influence(bm,rings,index,phase,h).items():
                surfaces=list(trees.values())
                if w<1e-8 or not surfaces:
                    continue
                matrix=posed_matrix(obj,i)
                base=bm.verts[i].co.copy()
                self.original[i]=base
                self.entries[i]=(matrix @ base,matrix.inverted_safe(),reflection,w,surfaces)
        from mathutils import Matrix
        capture(j,phase,None if handle<0 else handle,Matrix.Identity(3))
        if obj.data.use_mirror_x:
            mapping=json.loads(obj['_rbx_guide_mapping'])
            names=lambda r:{name for i in r for name,_ in mapping[i]}
            original=names(ring)
            opposite={n.replace('Left','@').replace('Right','Left').replace('@','Right') for n in original}
            partner=next((k for k,r in enumerate(rings) if names(r)==opposite),None)
            if original!=opposite and partner is not None:
                basis=obj.matrix_world.to_3x3()
                reflect=basis @ Matrix.Diagonal(Vector((-1,1,1))) @ basis.inverted_safe()
                other=world_points(obj,bm,rings[partner])
                target=obj.matrix_world.translation + reflect @ (pts[near]-obj.matrix_world.translation)
                mirror_handle=min(range(len(other)),key=lambda k:(other[k]-target).length_squared)
                capture(partner,arc(other),None if handle<0 else mirror_handle,reflect)
        ctx.area.tag_redraw()
        ctx.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self,ctx,event):
        if event.type=='LEFTMOUSE' and event.value=='RELEASE':return {'FINISHED'}
        cancel=event.type in {'ESC','RIGHTMOUSE'}
        if cancel or event.type=='MOUSEMOVE':
            obj=ctx.edit_object
            bm=bmesh.from_edit_mesh(obj.data)
            bm.verts.ensure_lookup_table()
            def position(xy):
                return region_2d_to_location_3d(ctx.region,ctx.region_data,xy,self.depth)
            delta=Vector() if cancel else position((event.mouse_region_x,event.mouse_region_y))-position(self.start)
            if cancel or delta.length_squared < 1e-14:
                for i,base in self.original.items():
                    bm.verts[i].co=base
            else:
                for i,point in settle(self.entries,delta,self.rings,self.margin).items():
                    bm.verts[i].co=self.entries[i][1] @ point
            bmesh.update_edit_mesh(obj.data,loop_triangles=False,destructive=False)
            ctx.area.tag_redraw()
        return {'CANCELLED'} if cancel else {'RUNNING_MODAL'}


keymap=None
overlay=None


def register():
    global keymap,overlay
    bpy.utils.register_class(RBXSUITE_OT_drag_loop)
    config=bpy.context.window_manager.keyconfigs.addon
    if config:
        km=config.keymaps.new(name='Mesh',space_type='EMPTY')
        keymap=(km,km.keymap_items.new('rbx_suite.drag_loop','LEFTMOUSE','PRESS',head=True))
    if not bpy.app.background:
        overlay=bpy.types.SpaceView3D.draw_handler_add(draw,(),'WINDOW','POST_VIEW')


def unregister():
    if overlay:bpy.types.SpaceView3D.draw_handler_remove(overlay,'WINDOW')
    if keymap:keymap[0].keymap_items.remove(keymap[1])
    bpy.utils.unregister_class(RBXSUITE_OT_drag_loop)
