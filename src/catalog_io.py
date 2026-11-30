"""Read public Roblox rigid-accessory data; never evaluates model scripts."""
import struct,re,json,math,urllib.request,urllib.error,urllib.parse
from pathlib import Path
MAX_BYTES=32*1024*1024

def asset_id(value):
    text=str(value).strip()
    if text.isdigit():return int(text)
    m=re.search(r'(?:rbxassetid://|[?&]id=|/catalog/|/asset/|/library/)(\d+)',text)
    if not m:raise ValueError('Enter a Roblox catalog link or numeric asset ID')
    return int(m[1])

class RobloxRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        host=(urllib.parse.urlparse(newurl).hostname or '').lower()
        if not newurl.startswith('https://') or not(host.endswith('.roblox.com') or host.endswith('.rbxcdn.com')):raise ValueError('Unexpected Roblox delivery redirect')
        result=super().redirect_request(req,fp,code,msg,headers,newurl)
        if result and host!='apis.roblox.com':result.remove_header('X-api-key');result.remove_header('x-api-key');result.remove_header('Authorization');result.remove_header('authorization')
        return result

def _request_once(url,key=None):
    parsed=urllib.parse.urlparse(url);host=(parsed.hostname or '').lower()
    if parsed.scheme!='https' or not(host.endswith('.roblox.com') or host=='roblox.com' or host.endswith('.rbxcdn.com')):raise ValueError('Asset URL is outside Roblox delivery domains')
    headers={'User-Agent':'RobloxAvatarSuite/2.4','Accept':'*/*'}
    if key:
        if host!='apis.roblox.com':raise ValueError('API keys may only be sent to Roblox Open Cloud')
        if isinstance(key,tuple) and key[0]=='oauth':headers['Authorization']='Bearer '+key[1]
        else:headers['x-api-key']=key
    try:
        with urllib.request.build_opener(RobloxRedirect()).open(urllib.request.Request(url,headers=headers),timeout=15) as r:
            final=urllib.parse.urlparse(r.geturl()).hostname or ''
            if not(final.endswith('.roblox.com') or final.endswith('.rbxcdn.com')):raise ValueError('Unexpected asset redirect host')
            data=r.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:raise ValueError('Roblox asset exceeds the preview size limit')
            if data[:2]==b'\x1f\x8b':
                import gzip,io
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:data=stream.read(MAX_BYTES+1)
                if len(data)>MAX_BYTES:raise ValueError('Expanded Roblox asset exceeds the preview size limit')
            return data
    except urllib.error.HTTPError as exc:
        if exc.code in (408,429,500,502,503,504):raise
        if exc.code in (401,403):raise ValueError('Roblox denied access to this asset. Use an authorized Open Cloud key, or choose a publicly downloadable item.') from None
        raise ValueError('Roblox download returned HTTP '+str(exc.code)) from None


def request(url,key=None):
    """Retry idempotent asset GETs only; never retry token exchanges here."""
    import time,ssl
    host=urllib.parse.urlparse(url).hostname or 'Roblox'
    for attempt in range(3):
        try:return _request_once(url,key)
        except urllib.error.HTTPError as exc:
            if exc.code not in (408,429,500,502,503,504):raise
            if attempt==2:raise ValueError('Roblox is temporarily unavailable (HTTP '+str(exc.code)+'). Retry this item shortly.') from None
        except (urllib.error.URLError,TimeoutError,ConnectionError) as exc:
            reason=getattr(exc,'reason',exc)
            if isinstance(reason,ssl.SSLCertVerificationError):raise ValueError('Could not verify the secure connection to '+host+'. Check your system clock or network certificate settings.') from None
            if attempt==2:
                code=getattr(reason,'winerror',None) or getattr(reason,'errno',None)
                refused=code in (10061,111,61) or '10061' in str(reason)
                message='The connection to '+host+' was refused' if refused else 'Could not download from '+host
                raise ValueError(message+' after 3 attempts. Check your internet connection or proxy, then retry this item.') from None
        time.sleep((.4,1.)[attempt])

def delivery_location(info):
    """Open Cloud v1 uses location; v2 delivery uses locations[]."""
    if not isinstance(info,dict):raise ValueError('Roblox returned an invalid asset-delivery response')
    location=info.get('location')
    if isinstance(location,str) and location.strip():return location
    locations=info.get('locations')
    if isinstance(locations,list):
        for entry in locations:
            if isinstance(entry,dict):
                location=entry.get('location')
                if isinstance(location,str) and location.strip():return location
    if info.get('errors'):raise ValueError('Roblox denied delivery or could not find this asset. Check the item and the Open Cloud key permissions.')
    raise ValueError('Roblox returned no download URL for this asset. It may be unavailable to this account.')


def fetch_asset(value,cache,key='',allow_network=True):
    aid=asset_id(value);cache=Path(cache);cache.mkdir(parents=True,exist_ok=True);path=cache/(str(aid)+'.asset')
    if path.exists():return path.read_bytes()
    if not allow_network:raise ValueError('Enable Blender Online Access to download this Roblox item; cached items remain available offline')
    if key:
        info=json.loads(request('https://apis.roblox.com/asset-delivery-api/v1/assetId/'+str(aid),key))
        data=request(delivery_location(info))
    else:data=request('https://assetdelivery.roblox.com/v1/asset/?id='+str(aid))
    path.write_bytes(data);return data

class Reader:
    def __init__(self,data):self.data=data;self.p=0
    def take(self,n):
        if n<0 or self.p+n>len(self.data):raise ValueError('Truncated Roblox asset data')
        result=self.data[self.p:self.p+n];self.p+=n;return result
    def u8(self):return self.take(1)[0]
    def u32(self):return struct.unpack('<I',self.take(4))[0]
    def string(self):return self.take(self.u32()).decode('utf8','replace')
    def ints(self,n,zig=False):
        raw=self.take(4*n);values=[int.from_bytes(bytes(raw[j*n+i] for j in range(4)),'big') for i in range(n)]
        return [((v>>1)^-(v&1)) for v in values] if zig else values
    def floats(self,n):return [struct.unpack('<f',struct.pack('<I',(v>>1)|((v&1)<<31)))[0] for v in self.ints(n)]
    def refs(self,n):
        total=0;result=[]
        for v in self.ints(n,True):total+=v;result.append(total)
        return result

def lz4(data,size):
    if size>MAX_BYTES:raise ValueError('Roblox chunk is too large')
    if data[:4]==b'\x28\xb5\x2f\xfd':
        try:
            from compression import zstd
            value=zstd.decompress(data)
        except ImportError:raise ValueError('This catalog model uses ZSTD compression unsupported by this Blender Python build') from None
        if len(value)!=size:raise ValueError('Invalid ZSTD asset chunk')
        return value
    r=Reader(data);out=bytearray()
    def length(n):
        if n==15:
            while True:
                x=r.u8();n+=x
                if x!=255:break
        return n
    while r.p<len(data):
        token=r.u8();n=length(token>>4);out.extend(r.take(n))
        if len(out)>size:raise ValueError('Invalid compressed asset size')
        if r.p==len(data):break
        offset=struct.unpack('<H',r.take(2))[0]
        if not offset or offset>len(out):raise ValueError('Invalid compressed asset offset')
        count=length(token&15)+4
        if len(out)+count>size:raise ValueError('Invalid compressed asset size')
        for _ in range(count):out.append(out[-offset])
    if len(out)!=size:raise ValueError('Invalid compressed asset size')
    return bytes(out)

def frame_values(r,n):
    axes=[(1,0,0),(0,1,0),(0,0,1),(-1,0,0),(0,-1,0),(0,0,-1)];rotations=[]
    for _ in range(n):
        code=r.u8()
        if not code:rotations.append(struct.unpack('<9f',r.take(36)))
        else:
            a=(code-1)//6;b=(code-1)%6
            if a>=6 or b>=6:raise ValueError('Invalid accessory rotation')
            x=axes[a];y=axes[b];z=(x[1]*y[2]-x[2]*y[1],x[2]*y[0]-x[0]*y[2],x[0]*y[1]-x[1]*y[0]);rotations.append(tuple(v for row in zip(x,y,z) for v in row))
    xs=r.floats(n);ys=r.floats(n);zs=r.floats(n)
    return [[(rot[i*3],rot[i*3+1],rot[i*3+2],(xs[j],ys[j],zs[j])[i]) for i in range(3)]+[(0,0,0,1)] for j,rot in enumerate(rotations)]

def model(data):
    if not data.startswith(b'<roblox!'):
        if not data.lstrip().startswith((b'<roblox',b'<?xml')):raise ValueError('Roblox returned an unavailable or unsupported model, not a rigid accessory')
        return xml_model(data)
    if len(data)<32:raise ValueError('Invalid Roblox model header')
    classes={};nodes={};r=Reader(data);r.take(32);expanded=0
    while r.p<len(data):
        tag=r.take(4);compressed=r.u32();size=r.u32();r.u32();expanded+=size
        if expanded>MAX_BYTES:raise ValueError('Expanded catalog model exceeds the preview limit')
        raw=r.take(compressed or size);raw=lz4(raw,size) if compressed else raw;v=Reader(raw)
        if tag==b'INST':
            cid=v.u32();name=v.string();v.u8();count=v.u32()
            if count>10000:raise ValueError('Too many accessory instances')
            refs=v.refs(count);classes[cid]=(name,refs)
            for ref in refs:nodes[ref]={'class':name,'props':{},'parent':-1}
        elif tag==b'PROP':
            cid=v.u32();name=v.string();typ=v.u8();_,refs=classes[cid];n=len(refs);values=None
            if typ==1:values=[v.string() for _ in refs]
            elif typ==2:values=[bool(v.u8()) for _ in refs]
            elif typ==3:values=v.ints(n,True)
            elif typ==4:values=v.floats(n)
            elif typ==5:values=[struct.unpack('<d',v.take(8))[0] for _ in refs]
            elif typ in (12,13,14):values=list(zip(*[v.floats(n) for _ in range(2 if typ==13 else 3)]))
            elif typ==16:values=frame_values(v,n)
            elif typ==18:values=v.ints(n)
            elif typ==34:
                types=v.ints(n);uris=iter(v.string() for _ in range(v.u32()));values=[next(uris) if t==1 else '' for t in types]
            if values is not None:
                for ref,value in zip(refs,values):nodes[ref]['props'][name]=value
        elif tag==b'PRNT':
            v.u8();n=v.u32();children=v.refs(n);parents=v.refs(n)
            for child,parent in zip(children,parents):
                if child in nodes:nodes[child]['parent']=parent
        elif tag.startswith(b'END'):break
    return nodes

def xml_model(data):
    import xml.etree.ElementTree as ET
    root=ET.fromstring(data);nodes={}
    def visit(element,parent=-1):
        if element.tag!='Item':return
        ref=element.get('referent',str(len(nodes)));props={}
        for prop in element.findall('./Properties/*'):
            name=prop.get('name');typ=prop.tag;text=prop.text or ''
            if typ in ('string','ProtectedString'):value=text
            elif typ=='Content':value=prop.findtext('url') or ''
            elif typ=='Vector3':value=tuple(float(prop.findtext(a) or 0) for a in ('X','Y','Z'))
            elif typ=='CoordinateFrame':value=[[float(prop.findtext('R'+str(i)+str(j)) or (1 if i==j else 0)) for j in range(3)]+[float(prop.findtext(('X','Y','Z')[i]) or 0)] for i in range(3)]+[[0,0,0,1]]
            elif typ in ('float','double','int','token'):value=float(text or 0)
            else:continue
            props[name]=value
        nodes[ref]={'class':element.get('class'),'parent':parent,'props':props}
        for child in element.findall('Item'):visit(child,ref)
    for item in root.findall('Item'):visit(item)
    return nodes


_draco_path=None


def configure_decoder():
    """Resolve Blender's bundled decoder on the main thread; no extra install."""
    global _draco_path
    import importlib.util,sys
    from pathlib import Path
    spec=importlib.util.find_spec('io_scene_gltf2')
    if not spec or not spec.origin:return
    base=Path(spec.origin).parent
    filename='bf_intern_draco_bridge.dll' if sys.platform=='win32' else 'libbf_intern_draco_bridge.dylib' if sys.platform=='darwin' else 'libbf_intern_draco_bridge.so'
    candidates=[base/filename]
    if sys.platform not in ('win32','darwin'):
        import bpy
        for resource in ('SYSTEM_LIBS','LOCAL'):
            path=bpy.utils.resource_path(resource)
            if path:candidates.extend([Path(path)/'scripts/addons_core/io_scene_gltf2'/filename,Path(path).parent/'lib'/filename])
    _draco_path=next((str(path) for path in candidates if path.is_file()),None)


def decode_draco(data):
    import ctypes as c
    if not _draco_path:raise ValueError('Blender bundled Draco decoder is unavailable; use a complete Blender installation')
    dll=c.CDLL(_draco_path)
    signatures={
        'decoderCreate':(c.c_void_p,[]),'decoderRelease':(None,[c.c_void_p]),
        'decoderDecode':(c.c_bool,[c.c_void_p,c.c_void_p,c.c_size_t]),
        'decoderGetVertexCount':(c.c_uint32,[c.c_void_p]),'decoderGetIndexCount':(c.c_uint32,[c.c_void_p]),
        'decoderReadIndices':(c.c_bool,[c.c_void_p,c.c_size_t]),
        'decoderGetIndicesByteLength':(c.c_size_t,[c.c_void_p]),'decoderCopyIndices':(None,[c.c_void_p,c.c_void_p]),
        'decoderReadAttribute':(c.c_bool,[c.c_void_p,c.c_uint32,c.c_size_t,c.c_char_p]),
        'decoderGetAttributeByteLength':(c.c_size_t,[c.c_void_p,c.c_uint32]),
        'decoderCopyAttribute':(None,[c.c_void_p,c.c_uint32,c.c_void_p])}
    for name,(result,args) in signatures.items():
        fn=getattr(dll,name);fn.restype=result;fn.argtypes=args
    decoder=dll.decoderCreate()
    if not decoder:raise ValueError('Unable to create the Draco decoder')
    try:
        source=c.create_string_buffer(data)
        if not dll.decoderDecode(decoder,source,len(data)):raise ValueError('Invalid compressed catalog mesh')
        verts=dll.decoderGetVertexCount(decoder);indices=dll.decoderGetIndexCount(decoder)
        if not 0<verts<=200000 or not 0<indices<=1200000 or indices%3:raise ValueError('Catalog mesh exceeds the rigid preview limits')
        def attribute(uid,components):
            if not dll.decoderReadAttribute(decoder,uid,5126,('VEC'+str(components)).encode()):raise ValueError('Missing compressed mesh attribute '+str(uid))
            size=dll.decoderGetAttributeByteLength(decoder,uid)
            if size!=verts*components*4:raise ValueError('Invalid compressed mesh attribute size')
            buffer=c.create_string_buffer(size);dll.decoderCopyAttribute(decoder,uid,buffer)
            values=struct.unpack('<'+'f'*(verts*components),buffer.raw)
            return [tuple(values[i:i+components]) for i in range(0,len(values),components)]
        positions=attribute(0,3);normals=attribute(1,3);uvs=attribute(2,2)
        if not dll.decoderReadIndices(decoder,5125):raise ValueError('Invalid compressed mesh indices')
        size=dll.decoderGetIndicesByteLength(decoder)
        if size!=indices*4:raise ValueError('Invalid compressed mesh index size')
        buffer=c.create_string_buffer(size);dll.decoderCopyIndices(decoder,buffer)
        faces=list(struct.iter_unpack('<3I',buffer.raw))
        return {'vertices':positions,'normals':normals,'uvs':[(u,1-v) for u,v in uvs],'faces':faces}
    finally:dll.decoderRelease(decoder)


def chunked_mesh(rest):
    r=Reader(rest);geometry=None;offsets=[];chunks=set()
    while r.p<len(rest):
        tag=r.take(8).rstrip(b'\0');version=r.u32();size=r.u32();raw=r.take(size)
        if tag in chunks:raise ValueError('Duplicate catalog mesh chunk')
        chunks.add(tag);v=Reader(raw)
        if tag==b'COREMESH':
            if version==2:
                stream=v.take(v.u32())
                if v.p!=len(raw):raise ValueError('Invalid compressed mesh stream size')
                geometry=decode_draco(stream)
            elif version==1:
                count=v.u32()
                if not 0<count<=200000:raise ValueError('Catalog mesh exceeds the rigid preview limits')
                vertices=[];normals=[];uvs=[]
                for i in range(count):
                    values=struct.unpack('<8f',v.take(40)[:32]);vertices.append(values[:3]);normals.append(values[3:6]);uvs.append((values[6],1-values[7]))
                faces_count=v.u32()
                if faces_count>400000:raise ValueError('Catalog mesh exceeds the rigid preview limits')
                geometry={'vertices':vertices,'normals':normals,'uvs':uvs,'faces':[struct.unpack('<3I',v.take(12)) for i in range(faces_count)]}
            else:raise ValueError('Unsupported catalog core mesh chunk')
        elif tag==b'LODS':
            if version!=1:raise ValueError('Unsupported catalog LOD chunk')
            v.take(3);count=v.u32()
            if count>64:raise ValueError('Too many catalog mesh LODs')
            offsets=[v.u32() for i in range(count)]
        elif tag==b'SKINNING' and v.u32():raise ValueError('Skinned catalog accessories are not supported by rigid attachment preview')
    if geometry is None:raise ValueError('Catalog mesh has no geometry')
    if len(offsets)>=2:
        if offsets!=sorted(offsets) or offsets[-1]>len(geometry['faces']):raise ValueError('Invalid catalog mesh LOD ranges')
        if offsets[1]:geometry['faces']=geometry['faces'][offsets[0]:offsets[1]]
    if any(i>=len(geometry['vertices']) for face in geometry['faces'] for i in face):raise ValueError('Invalid catalog mesh indices')
    if any(not math.isfinite(value) for key in ('vertices','normals','uvs') for item in geometry[key] for value in item):raise ValueError('Non-finite catalog mesh data')
    return geometry

def mesh(data):
    line,sep,rest=data.partition(b'\n')
    if not line.startswith(b'version '):raise ValueError('Roblox did not return a supported mesh file')
    version=float(line[8:].strip());major=int(version)
    if major in (6,7):return chunked_mesh(rest)
    if major==1:
        count,_,text=rest.partition(b'\n');faces_count=int(count)
        vectors=[tuple(float(v) for v in group.split(',')) for group in re.findall(r'\[([^\]]+)\]',text.decode('ascii'))]
        if len(vectors)!=faces_count*9:raise ValueError('Invalid Roblox text mesh')
        scale=.5 if version<1.01 else 1.
        positions=[tuple(c*scale for c in vectors[i]) for i in range(0,len(vectors),3)]
        return {'vertices':positions,'normals':[vectors[i] for i in range(1,len(vectors),3)],'uvs':[(vectors[i][0],1-vectors[i][1]) for i in range(2,len(vectors),3)],'faces':[(i,i+1,i+2) for i in range(0,len(positions),3)]}
    if major not in (2,3,4,5):raise ValueError('Catalog mesh version '+str(version)+' is not supported by this rigid preview importer')
    r=Reader(rest);header=struct.unpack('<H',r.take(2))[0];bones=0;lods=0
    if major>=4:
        r.take(2);verts=r.u32();faces_count=r.u32();lods=struct.unpack('<H',r.take(2))[0];bones=struct.unpack('<H',r.take(2))[0];r.take(8);stride=40
        if major>=5:r.take(8)
    else:
        stride=r.u8();face_size=r.u8()
        if face_size!=12:raise ValueError('Unsupported Roblox mesh index size')
        if major>=3:r.take(2);lods=struct.unpack('<H',r.take(2))[0]
        verts=r.u32();faces_count=r.u32()
    if verts>200000 or faces_count>400000 or stride<32 or stride>64:raise ValueError('Catalog mesh exceeds the rigid preview limits')
    r.p=header;positions=[];normals=[];uv=[]
    for _ in range(verts):
        raw=r.take(stride);values=struct.unpack_from('<8f',raw)
        positions.append(values[:3]);normals.append(values[3:6]);uv.append((values[6],1-values[7]))
    if bones:raise ValueError('Skinned catalog accessories are not supported by rigid attachment preview')
    faces=[struct.unpack('<3I',r.take(12)) for _ in range(faces_count)]
    offsets=[r.u32() for _ in range(lods)]
    if len(offsets)>=2 and offsets[1]:faces=faces[offsets[0]:offsets[1]]
    if any(i>=verts for f in faces for i in f):raise ValueError('Invalid catalog mesh indices')
    if any(not math.isfinite(c) for v in positions for c in v):raise ValueError('Non-finite catalog mesh data')
    return {'vertices':positions,'normals':normals,'uvs':uv,'faces':faces}

IDENTITY=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
def inverse(frame):
    rot=[[frame[j][i] for j in range(3)] for i in range(3)]
    return [rot[i]+[-sum(rot[i][j]*frame[j][3] for j in range(3))] for i in range(3)]+[[0,0,0,1]]
def multiply(a,b):return [[sum(a[i][k]*b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]

PREVIEW_POINTS = frozenset((
    'Hat', 'Hair', 'FaceFront', 'FaceCenter', 'Neck',
    'LeftCollar', 'RightCollar', 'LeftShoulder', 'RightShoulder',
    'BodyFront', 'BodyBack', 'WaistCenter', 'WaistFront', 'WaistBack',
    'LeftGrip', 'RightGrip', 'LeftFoot', 'RightFoot',
))


def accessory_handle(nodes):
    """Use the wearable's authored Handle attachment, not helper attachments."""
    matches = []
    for node in nodes.values():
        if node['class'] != 'Attachment':
            continue
        name = node['props'].get('Name', '')
        if not name.endswith('Attachment') or name.removesuffix('Attachment') not in PREVIEW_POINTS:
            continue
        handle = nodes.get(node['parent'])
        if not handle or handle['class'] not in ('Part', 'MeshPart') or handle['props'].get('Name') != 'Handle':
            continue
        wearable = nodes.get(handle['parent'])
        if not wearable or wearable['class'] not in ('Accessory', 'Hat', 'Tool'):
            continue
        if wearable['class'] == 'Tool' and name not in ('LeftGripAttachment', 'RightGripAttachment'):
            continue
        matches.append((node, handle, wearable))
    if not matches:
        tools = [(ref, node) for ref, node in nodes.items() if node['class'] == 'Tool']
        handles = [(node, tool) for ref, tool in tools for node in nodes.values()
                   if node['parent'] == ref and node['class'] in ('Part', 'MeshPart')
                   and node['props'].get('Name') == 'Handle']
        if len(handles) == 1:
            handle, tool = handles[0]
            props = tool['props']
            grip = props.get('Grip')
            if grip is None:
                right = props.get('GripRight', (1, 0, 0))
                up = props.get('GripUp', (0, 1, 0))
                forward = props.get('GripForward', (0, 0, -1))
                offset = props.get('GripPos', (0, 0, 0))
                grip = [[right[i], up[i], -forward[i], offset[i]] for i in range(3)] + [[0, 0, 0, 1]]
            return {'props': {'Name': 'RightGripAttachment', 'CFrame': grip}}, handle, tool
        if tools:
            raise ValueError('Gear needs one physical Handle for a placement preview')
        raise ValueError('This item has no supported attachment on its accessory handle')
    anchor, handle, wearable = matches[0]
    if any(other_handle is not handle or other['props'].get('Name') != anchor['props'].get('Name')
           or other['props'].get('CFrame', IDENTITY) != anchor['props'].get('CFrame', IDENTITY)
           for other, other_handle, _ in matches[1:]):
        raise ValueError('This item has multiple conflicting handle attachments')
    return anchor, handle, wearable


def load_accessory(value,cache,key='',allow_network=True):
    aid=asset_id(value);nodes=model(fetch_asset(aid,cache,key,allow_network));parts=[]
    if any(n['class'] in ('Bone','WrapLayer') for n in nodes.values()):raise ValueError('This item is skinned/layered; attachment preview currently supports rigid accessories')
    anchor,handle,wearable=accessory_handle(nodes)
    gear=wearable['class']=='Tool'
    handle_frame=handle['props'].get('CFrame',IDENTITY);to_handle=inverse(handle_frame)
    for ref,node in nodes.items():
        if node['class'] not in ('MeshPart','Part'):continue
        props=node['props']
        if gear:
            parent_ref=node['parent']
            visited=set()
            while parent_ref in nodes and parent_ref not in visited and nodes[parent_ref] is not wearable:
                visited.add(parent_ref)
                parent_ref=nodes[parent_ref]['parent']
            if nodes.get(parent_ref) is not wearable or props.get('Transparency',0)>=1:continue
        special=next((n for n in nodes.values() if n['parent']==ref and n['class']=='SpecialMesh'),None)
        source=special['props'] if special else props
        mid=source.get('MeshId') or source.get('MeshID') or source.get('MeshContent')
        if not mid:
            if gear and node['class']=='Part' and not special and props.get('shape',props.get('Shape',1))==1:
                size=props.get('Size') or props.get('size') or (1,1,1)
                vertices=[tuple(c*size[i]/2 for i,c in enumerate(v)) for v in
                          ((-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1))]
                faces=[(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
                geometry={'vertices':vertices,'faces':faces,'uvs':[(0,0)]*8}
                parts.append({'geometry':geometry,'frame':multiply(to_handle,props.get('CFrame',IDENTITY)),'texture':''})
            continue
        geometry=mesh(fetch_asset(mid,cache,key,allow_network))
        if special:scale=source.get('Scale',(1,1,1));offset=source.get('Offset',(0,0,0))
        else:
            size=props.get('Size') or props.get('size');initial=props.get('InitialSize') or props.get('MeshSize')
            if not initial:initial=tuple(max(v[i] for v in geometry['vertices'])-min(v[i] for v in geometry['vertices']) for i in range(3))
            scale=tuple(size[i]/initial[i] if initial[i] else 1 for i in range(3)) if size else (1,1,1);offset=(0,0,0)
        geometry['vertices']=[tuple(v[i]*scale[i]+offset[i] for i in range(3)) for v in geometry['vertices']]
        geometry['normals']=[tuple(n[i]/scale[i] if scale[i] else n[i] for i in range(3)) for n in geometry.get('normals',[])]
        texture=source.get('TextureId') or source.get('TextureID') or source.get('TextureContent')
        if not texture:
            appearance=next((n for n in nodes.values() if n['parent']==ref and n['class']=='SurfaceAppearance'),None)
            if appearance:texture=appearance['props'].get('ColorMap') or appearance['props'].get('ColorMapContent')
        texture_path=''
        if texture:
            tid=asset_id(texture);fetch_asset(tid,cache,key,allow_network);texture_path=str(Path(cache).resolve()/(str(tid)+'.asset'))
        parts.append({'geometry':geometry,'frame':multiply(to_handle,props.get('CFrame',IDENTITY)),'texture':texture_path})
    if not parts:raise ValueError('This Roblox accessory has no supported rigid mesh')
    name=wearable['props'].get('Name','Accessory')
    return {'asset_id':str(aid),'name':name,'gear':gear,'attachment':anchor['props']['Name'].removesuffix('Attachment')+'_Att','frame':anchor['props'].get('CFrame',IDENTITY),'parts':parts}
