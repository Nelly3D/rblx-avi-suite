"""Viewport stroke placement of existing template contour rows."""
import json
import bpy
import bmesh
from mathutils import Vector
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d, region_2d_to_vector_3d


def section_segments(vertices, triangles, origin, normal):
    segments = []
    for triangle in triangles:
        points = [vertices[i] for i in triangle]
        distances = [(point-origin).dot(normal) for point in points]
        hits = []
        for i,j in ((0,1),(1,2),(2,0)):
            if distances[i]*distances[j]<0:
                hits.append(points[i].lerp(points[j],distances[i]/(distances[i]-distances[j])))
            elif abs(distances[i])<1e-8:
                hits.append(points[i])
        unique=[]
        for point in hits:
            if all((point-other).length_squared>1e-14 for other in unique):
                unique.append(point)
        if len(unique)==2:
            segments.append(tuple(unique))
    return segments


def fit_section(seeds, segments, origin, normal, clearance):
    center=sum(seeds,Vector())/len(seeds)
    center-=normal*(center-origin).dot(normal)
    result=[]
    for seed in seeds:
        radial=seed-center
        radial-=normal*radial.dot(normal)
        if radial.length<1e-8:
            raise ValueError('Draw across the guide rather than along its axis')
        direction=radial.normalized()
        side=normal.cross(direction)
        hits=[]
        for a,b in segments:
            da,db=(a-center).dot(side),(b-center).dot(side)
            tolerance=max(radial.length*1e-6,1e-8)
            if abs(da)<tolerance:
                point=a
            elif abs(db)<tolerance:
                point=b
            elif da*db<0 and abs(da-db)>1e-10:
                point=a.lerp(b,da/(da-db))
            else:
                continue
            distance=(point-center).dot(direction)
            if distance>0:
                hits.append((abs(distance-radial.length),point))
        if not hits:
            raise ValueError('The stroke does not cross a complete body contour. Try nearer the joint')
        point=min(hits,key=lambda entry:entry[0])[1]
        result.append(point+direction*clearance)
    return result


def posed_matrix(guide,index):
    rig = guide.parent
    if guide.get('_rbx_edge_editor') and rig and rig.type=='ARMATURE' and rig.data.pose_position=='POSE':
        from .caging import skin_matrix
        weights = {guide.vertex_groups[g.group].name:g.weight for g in guide.data.vertices[index].groups}
        if weights:
            return guide.matrix_world @ skin_matrix(weights,rig)
    return guide.matrix_world


def place_ring(context, guide, ring, origin, normal):
    from . import caging as c
    body=guide.get('_rbx_fit_body') or guide.parent
    evaluated=body.evaluated_get(context.evaluated_depsgraph_get())
    mesh=evaluated.data
    mesh.calc_loop_triangles()
    mapping=json.loads(guide['_rbx_guide_mapping'])
    parts={part for i in ring for part,_ in mapping[i]}
    regions=mesh.attributes.get(c.a.REGION)
    triangles=[tuple(t.vertices) for t in mesh.loop_triangles
               if c.cage_part(body) in parts or
               (regions and 0<regions.data[t.polygon_index].value<=len(c.a.PARTS)
                and c.a.PARTS[regions.data[t.polygon_index].value-1] in parts)]
    vertices=[evaluated.matrix_world@v.co for v in mesh.vertices]
    bm=bmesh.from_edit_mesh(guide.data)
    bm.verts.ensure_lookup_table()
    seeds=[posed_matrix(guide,i)@bm.verts[i].co for i in ring]
    height=max(v.z for v in vertices)-min(v.z for v in vertices)
    points=fit_section(seeds,section_segments(vertices,triangles,origin,normal),origin,normal,
                       height*context.scene.rbx_cage_clearance)
    return points


class RBXSUITE_OT_cage_stroke(bpy.types.Operator):
    bl_idname='rbx_suite.cage_stroke'
    bl_label='Draw Contour'
    bl_description='Drag across a body joint to place its nearest contour; matching contours mirror when enabled'
    bl_options={'UNDO'}

    @classmethod
    def poll(cls,context):
        return context.edit_object and (context.edit_object.get('_rbx_cage_guides_mesh') or context.edit_object.get('_rbx_edge_editor'))

    def invoke(self,context,event):
        self.area=context.area
        self.region=next(r for r in self.area.regions if r.type=='WINDOW')
        self.rv3d=context.space_data.region_3d
        self.start=None
        self.area.header_text_set('Drag across a joint to place its contour · Esc cancels')
        context.window.cursor_modal_set('CROSSHAIR')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def finish(self,context):
        self.area.header_text_set(None)
        context.window.cursor_modal_restore()

    def modal(self,context,event):
        if event.type in {'ESC','RIGHTMOUSE'}:
            self.finish(context)
            return {'CANCELLED'}
        point=Vector((event.mouse_x-self.region.x,event.mouse_y-self.region.y))
        if event.type=='LEFTMOUSE' and event.value=='PRESS':
            if 0<=point.x<self.region.width and 0<=point.y<self.region.height:
                self.start=point
            return {'RUNNING_MODAL'}
        if event.type!='LEFTMOUSE' or event.value!='RELEASE' or self.start is None:
            return {'PASS_THROUGH'}
        try:
            if (point-self.start).length<12:
                raise ValueError('Draw a longer line across the body')
            guide=context.edit_object
            bm=bmesh.from_edit_mesh(guide.data)
            bm.verts.ensure_lookup_table()
            rings=json.loads(guide['_rbx_guide_contours'])
            middle=(point+self.start)*.5
            candidates=[]
            for ring in rings:
                center=sum((posed_matrix(guide,i)@bm.verts[i].co for i in ring),Vector())/len(ring)
                screen=location_3d_to_region_2d(self.region,self.rv3d,center)
                if screen is not None:
                    candidates.append(((screen-middle).length,ring,center))
            if not candidates:
                raise ValueError('No contour is visible')
            _,ring,center=min(candidates,key=lambda item:item[0])
            origin=region_2d_to_location_3d(self.region,self.rv3d,middle,center)
            end=region_2d_to_location_3d(self.region,self.rv3d,point,center)
            view=region_2d_to_vector_3d(self.region,self.rv3d,middle)
            normal=(end-origin).cross(view).normalized()
            pending=[(ring,place_ring(context,guide,ring,origin,normal))]
            if guide.data.use_mirror_x:
                mapping=json.loads(guide['_rbx_guide_mapping'])
                names={part for i in ring for part,_ in mapping[i]}
                opposite={name.replace('Left','@').replace('Right','Left').replace('@','Right') for name in names}
                partner=next((other for other in rings if other!=ring and
                              {part for i in other for part,_ in mapping[i]}==opposite),None)
                if partner:
                    inverse=guide.matrix_world.inverted_safe()
                    local=inverse@origin;local.x=-local.x
                    axis=guide.matrix_world.to_3x3().transposed()@normal;axis.x=-axis.x
                    mirrored_normal=guide.matrix_world.to_3x3().inverted_safe().transposed()@axis
                    pending.append((partner,place_ring(context,guide,partner,guide.matrix_world@local,mirrored_normal.normalized())))
            inverse=guide.matrix_world.inverted_safe()
            for vertex in bm.verts:
                vertex.select=False
            for indices,points in pending:
                for i,p in zip(indices,points):
                    bm.verts[i].co=posed_matrix(guide,i).inverted_safe()@p
                    bm.verts[i].select=True
            bmesh.update_edit_mesh(guide.data)
        except (ValueError,RuntimeError) as exc:
            self.report({'ERROR'},str(exc))
            self.finish(context)
            return {'CANCELLED'}
        self.finish(context)
        return {'FINISHED'}
