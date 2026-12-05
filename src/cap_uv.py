"""Classic joint cap slots, oriented from the existing front/side rim UVs.
Sources: Corecii's R15 templates and MackenzieFontana's corrected cap guide.
https://devforum.roblox.com/t/1760371
https://devforum.roblox.com/t/2566314
"""
import math
from collections import Counter,defaultdict

def rim_data(border,uv):
 faces={face for edge in border for face in edge.link_faces}
 tiles=Counter((math.floor(sum(l[uv].uv.x for l in f.loops)/len(f.loops)+1e-7),math.floor(sum(l[uv].uv.y for l in f.loops)/len(f.loops)+1e-7)) for f in faces)
 tile=tiles.most_common(1)[0][0]
 values=defaultdict(list)
 for edge in border:
  for face in edge.link_faces:
   for loop in face.loops:
    if loop.vert in edge.verts:values[loop.vert].append((loop[uv].uv.x-tile[0],loop[uv].uv.y-tile[1]))
 return tile,values

def slot(part,neighbours):
 for upper,lower,end in [('UpperArm','LowerArm','Hand'),('UpperLeg','LowerLeg','Foot')]:
  for side in ('Left','Right'):
   if (part==side+upper and side+lower in neighbours) or (part==side+lower and side+upper in neighbours):return 'LIMB_JOINT'
   if part==side+lower and side+end in neighbours:return 'LIMB_DISTAL'
   if part==side+end and side+lower in neighbours:return 'LIMB_END'
   if part==side+upper and neighbours & {'UpperTorso','LowerTorso'}:return 'LIMB_TOP'
 if part in ('UpperTorso','LowerTorso') and neighbours & ({'UpperTorso','LowerTorso'}-{part}):return 'TORSO_JOINT'
 if part=='UpperTorso' and 'Head' in neighbours:return 'TORSO_TOP'
 if part=='LowerTorso' and any('UpperLeg' in n for n in neighbours):return 'TORSO_BOTTOM'
 return None

# Pixel coordinates of the coloured interiors; image Y grows downwards.
RECTS={'LIMB_JOINT':(70,30,102,62,264,284),'LIMB_DISTAL':(38,182,70,214,264,284),'LIMB_END':(162,240,194,272,264,284),'LIMB_TOP':(1,1,65,65,264,284),'TORSO_JOINT':(132,38,198,70,388,272),'TORSO_TOP':(2,9,130,73,388,272),'TORSO_BOTTOM':(2,204,130,268,388,272)}

def perimeter_uv(values,torso):
 # F -> L -> B -> R around the source's unfolded side strip.
 strips=[('F',2,130),('L',130,194),('B',194,322),('R',322,386)] if torso else [('R',2,66),('F',66,130),('L',130,194),('B',194,258)]
 width=388 if torso else 264
 positions=[];sides=set()
 for u,v in values:
  pixel=u*width
  for name,lo,hi in strips:
   if lo-1e-4<=pixel<=hi+1e-4:
    t=max(0,min(1,(pixel-lo)/(hi-lo)))
    point={'F':(t,0),'L':(1,t),'B':(1-t,1),'R':(0,1-t)}[name]
    positions.append(point);sides.add(name)
 if not positions:return None,set()
 return (sum(p[0] for p in positions)/len(positions),sum(p[1] for p in positions)/len(positions)),sides

def front_basis(bm,region_layer,region,uv,torso):
    import numpy as np
    from mathutils import Vector
    width=388 if torso else 264;low,high=(2/388,130/388) if torso else (66/264,130/264)
    points=[];coordinates=[];normal=Vector((0,0,0))
    for face in bm.faces:
        if face[region_layer]!=region:continue
        tile=tuple(math.floor(sum(l[uv].uv[i] for l in face.loops)/len(face.loops)+1e-7) for i in (0,1))
        values=[l[uv].uv.x-tile[0] for l in face.loops]
        if not all(low-1e-4<=u<=high+1e-4 for u in values):continue
        normal+=face.normal*face.calc_area()
        for loop,u in zip(face.loops,values):points.append(tuple(loop.vert.co));coordinates.append((u-low)/(high-low))
    if len(points)<3 or normal.length<1e-8:return None
    array=np.array(points);target=np.array(coordinates);axis=np.linalg.lstsq(array-array.mean(axis=0),target-target.mean(),rcond=None)[0]
    tangent=Vector(tuple(axis))
    if tangent.length<1e-8:return None
    return tangent.normalized(),-normal.normalized()

def projected_square(triangles,basis):
    from mathutils import Vector
    if basis is None:raise ValueError('Cannot find the front UV orientation for this root cap. Use Planar caps or check its template UVs.')
    normal=triangles[0].normal.normalized();x=basis[0]-normal*basis[0].dot(normal)
    if x.length<1e-8:raise ValueError('Front UV direction is parallel to the cap normal; cannot orient this cap.')
    x.normalize();y=normal.cross(x).normalized()
    if y.dot(basis[1])<0:y=-y
    vertices={v for face in triangles for v in face.verts}
    values={v:(v.co.dot(x),v.co.dot(y)) for v in vertices}
    lo=[min(p[i] for p in values.values()) for i in (0,1)];span=[max(p[i] for p in values.values())-lo[i] for i in (0,1)]
    if min(span)<1e-10:raise ValueError('Degenerate cap UV projection.')
    return {v:tuple((p[i]-lo[i])/span[i] for i in (0,1)) for v,p in values.items()}

def square_boundary(face,mapped):
    """Keep source-identified corners; distribute intervening points by arc length."""
    import itertools
    vertices=list(face.verts);n=len(vertices);corners=[(0,0),(1,0),(1,1),(0,1)]
    if n<4:return mapped
    candidates=[sorted(range(n),key=lambda j:sum((mapped[vertices[j]][k]-corner[k])**2 for k in (0,1)))[:min(6,n)] for corner in corners]
    best=None
    for indices in itertools.product(*candidates):
        if len(set(indices))!=4:continue
        for order in ((0,1,2,3),(0,3,2,1)):
            cycle=[indices[i] for i in order]
            if sum((b-a)%n for a,b in zip(cycle,cycle[1:]+cycle[:1]))!=n:continue
            cost=sum(sum((mapped[vertices[index]][k]-corners[i][k])**2 for k in (0,1)) for i,index in enumerate(indices))
            if best is None or cost<best[0]:best=(cost,indices,order)
    if best is None:raise ValueError('Cannot order the template cap corners around this border.')
    _,indices,order=best;result={}
    for a,b in zip(order,order[1:]+order[:1]):
        start,end=indices[a],indices[b];path=[start]
        while path[-1]!=end:path.append((path[-1]+1)%n)
        lengths=[0.]
        for u,v in zip(path,path[1:]):lengths.append(lengths[-1]+(vertices[u].co-vertices[v].co).length)
        if lengths[-1]<1e-12:raise ValueError('Coincident vertices on a cap boundary.')
        for index,distance in zip(path,lengths):
            t=distance/lengths[-1];result[vertices[index]]=tuple((1-t)*corners[a][k]+t*corners[b][k] for k in (0,1))
    return result

def triangulate_uv(bm,faces,uv,on_fallback=None):
    """Ear clipping in the mapped UV domain preserves collinear rim vertices.
    A cap it cannot clip cleanly is filled by Blender's own triangulation."""
    import bmesh
    result=[]
    def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    for face in faces:
        if len(face.verts)==3:result.append(face);continue
        loops=list(face.loops);points=[tuple(l[uv].uv) for l in loops];vertices=[l.vert for l in loops]
        area=sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(points,points[1:]+points[:1]));direction=1 if area>0 else -1
        epsilon=max(abs(area)*1e-10,1e-14)
        def clip(geometry):
            ga=sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(geometry,geometry[1:]+geometry[:1]));gd=1 if ga>0 else -1;ge=max(abs(ga)*1e-10,1e-14)
            remaining=list(range(len(loops)));triangles=[]
            while len(remaining)>3:
                ears=[]
                for j,b in enumerate(remaining):
                    a=remaining[j-1];c=remaining[(j+1)%len(remaining)];size=direction*cross(points[a],points[b],points[c])
                    if size<=epsilon or gd*cross(geometry[a],geometry[b],geometry[c])<=ge:continue
                    blocked=False
                    for other in remaining:
                        if other in (a,b,c):continue
                        if (all(direction*cross(points[u],points[v],points[other])>=-epsilon for u,v in ((a,b),(b,c),(c,a))) or
                            all(gd*cross(geometry[u],geometry[v],geometry[other])>=-ge for u,v in ((a,b),(b,c),(c,a)))):blocked=True;break
                    if not blocked:ears.append((size,j,(a,b,c)))
                if not ears:return None,remaining
                # Small ears avoid prematurely collapsing a polygon to a collinear tail.
                _,j,triangle=min(ears);triangles.append(triangle);remaining.pop(j)
            return triangles,remaining
        axis=max(range(3),key=lambda i:abs(face.normal[i]));axes=[i for i in range(3) if i!=axis]
        triangles,remaining=clip([tuple(v.co[i] for i in axes) for v in vertices])
        if triangles is None:
            # A world-axis view flattens a folded rim (e.g. a thigh top that runs
            # down the crotch centre line) into overlapping collinear edges.
            # Retry in the cap's own best-fit plane (its Newell normal).
            normal=face.normal.normalized();helper=normal.orthogonal().normalized();other=normal.cross(helper)
            triangles,remaining=clip([(v.co.dot(helper),v.co.dot(other)) for v in vertices])
        if triangles is None or direction*cross(*(points[i] for i in remaining))<=epsilon:
            result.extend(bmesh.ops.triangulate(bm,faces=[face],quad_method='BEAUTY',ngon_method='BEAUTY')['faces'])
            if on_fallback:on_fallback()
            continue
        triangles.append(tuple(remaining));layers=list(bm.loops.layers.uv.values())
        source={l.vert:{layer.name:tuple(l[layer].uv) for layer in layers} for l in loops}
        for triangle in triangles:
            created=bm.faces.new([vertices[i] for i in triangle])
            for loop in created.loops:
                for layer in layers:loop[layer].uv=source[loop.vert][layer.name]
            result.append(created)
        bm.faces.remove(face)
    return result

def map_cap(triangles,uv,data,part,neighbours,classic,alternative=None,basis=None):
 tile,values=data;kind=slot(part,neighbours) if classic else None
 if kind:
  root=kind in {'LIMB_TOP','TORSO_TOP','TORSO_BOTTOM'}
  mapped={};sides=set()
  for vert,source in values.items():
   point,found=perimeter_uv(source,kind.startswith('TORSO'));sides.update(found)
   if point is not None:mapped[vert]=point
  if alternative and (len(sides)<3 or kind=='LIMB_END'):
   other={};found_sides=set()
   for vert in values:
    point,found=perimeter_uv(alternative.get(vert,[]),kind.startswith('TORSO'));found_sides.update(found)
    if point is not None:other[vert]=point
   if len(other)==len(values) and len(found_sides)>=3:mapped=other;sides=found_sides
  if root:mapped=projected_square(triangles,basis);sides={'F','L','B','R'}
  if len(mapped)!=len(values) or len(sides)<3:
   raise ValueError('Cannot infer classic cap corners for '+part+'. Check its front/side template UVs or use Planar caps.')
  if not root:
   for face in triangles:mapped.update(square_boundary(face,mapped))
  x0,y0,x1,y1,w,h=RECTS[kind];x0+=.5;y0+=.5;x1-=.5;y1-=.5
  for face in triangles:
   for loop in face.loops:
    x,y=mapped[loop.vert]
    # Main top face is unfolded above the limb's R side, or torso F side.
    if kind=='LIMB_TOP':x,y=1-y,1-x
    elif kind=='TORSO_TOP':x,y=x,1-y
    loop[uv].uv=(tile[0]+(x0+x*(x1-x0))/w,tile[1]+1-(y0+y*(y1-y0))/h)
  return True
 # Planar caps still belong to the surrounding surface's UDIM tile.
 vertices={v for face in triangles for v in face.verts};axis=max(range(3),key=lambda i:abs(triangles[0].normal[i]));axes=[i for i in range(3) if i!=axis]
 lows=[min(v.co[i] for v in vertices) for i in axes];spans=[max(v.co[i] for v in vertices)-low for i,low in zip(axes,lows)]
 for face in triangles:
  for loop in face.loops:loop[uv].uv=tuple(tile[j]+(loop.vert.co[i]-low)/(span if span>1e-12 else 1) for j,(i,low,span) in enumerate(zip(axes,lows,spans)))
 return False
