"""Export-only FACS metadata and structural reference-rig face-root discovery."""
import bpy,json,re

MAP_KEY='rbc_facs_export_map'

def definitions(body,scene):
    rig=getattr(scene,'rbc_armature',None)
    if rig and MAP_KEY in rig:
        try:return json.loads(rig[MAP_KEY])
        except (ValueError,TypeError):raise RuntimeError('FACS pose list is unreadable; restore its mapping before export')
    from .suite_ui import legacy_facs
    values=legacy_facs(body,scene) if body else {}
    if any(re.fullmatch(r'Frame\d+',k) for k in values):return values
    from .controls.facs import get_selected_pose_list_from_settings
    poses=get_selected_pose_list_from_settings(scene.roblox_facs_settings)
    return {'Frame0':'Neutral',**{'Frame'+str(i):name for i,name in enumerate(poses,1)}} if poses else {}

class PoseStore:
    """Dictionary facade: pose tools edit rig settings, never the working mesh."""
    def __init__(self,body,scene):self.body=body;self.scene=scene;self._values=None
    def values(self):
        if self._values is None:self._values=definitions(self.body,self.scene)
        return self._values
    def keys(self):return self.values().keys()
    def get(self,key,default=None):return self.values().get(key,default)
    def __contains__(self,key):return key in self.values()
    def __getitem__(self,key):return self.values()[key]
    def __setitem__(self,key,value):
        values=self.values();values[key]=value;self.save(values)
    def __delitem__(self,key):
        values=self.values();del values[key];self.save(values)
    def save(self,values):
        rig=self.scene.rbc_armature
        if not rig:raise RuntimeError('Select your rig and press Use as Avatar Rig first')
        rig[MAP_KEY]=json.dumps(values,ensure_ascii=False);self._values=dict(values)
    def __getattr__(self,name):return getattr(self.body,name)

def store(obj,scene=None):
    scene=scene or bpy.context.scene
    if isinstance(obj,PoseStore):return obj
    if obj and obj==getattr(scene,'rbx_avatar_source',None) and getattr(scene,'rbc_armature',None):return PoseStore(obj,scene)
    return obj

def reference_tree(rig):
    from .controls.maintenance import is_generated,manifest
    bones={b.name:b for b in rig.data.bones if not is_generated(rig,b)}
    original=manifest(rig.get('rbc_manifest','{}')).get('original',{})
    parents={}
    for name,b in bones.items():
        parent=b.parent.name if b.parent else None
        if parent and parent not in bones:parent=original.get(name,{}).get('parent')
        parents[name]=parent if parent in bones else None
    def ancestry(name):
        result=[];seen=set()
        while name in bones and name not in seen:
            seen.add(name);result.append(name);name=parents.get(name)
        return result
    return bones,parents,ancestry

def root_joint(scene,hint='',ignore_override=False):
    """Resolve only immediate reference children of the prescribed head joint."""
    rig=getattr(scene,'rbc_armature',None)
    if not rig or rig.type!='ARMATURE':raise RuntimeError('Select your rig and press Use as Avatar Rig first')
    bones,parents,ancestry=reference_tree(rig)
    # An advanced head has both bones. Never fall back to Head while HeadBase
    # exists, even if HeadBase has no usable child.
    parent='HeadBase' if 'HeadBase' in bones else 'Head'
    if parent not in bones:raise RuntimeError('Export rig needs a reference bone named Head or HeadBase')
    if parent=='HeadBase' and 'Head' not in bones:raise RuntimeError('Export rig has HeadBase but is missing Head')
    children={name:[] for name in bones}
    for name,p in parents.items():
        if p:children[p].append(name)
    direct=children[parent]
    candidates=list(direct)
    override='' if ignore_override else getattr(scene,'rbx_face_root_override','').strip()
    if override:
        if override not in bones:raise RuntimeError('Face root override must be a reference bone on the Export rig')
        if parents[override]!=parent:raise RuntimeError('Face root override must be an immediate child of '+parent)
        if not children[override]:raise RuntimeError('Face root override must parent at least one facial bone')
        return override
    settings=rig.rbc_settings
    roles=[b.name for b in bones.values() if b.get('rbc_face_role')=='HEAD_ROOT' and b.name in candidates and children[b.name]]
    if len(roles)==1:return roles[0]
    if len(roles)>1:raise RuntimeError('Multiple face roots mapped under '+parent+'; choose Face Root Override')
    hints=[hint]
    if MAP_KEY in rig:
        try:hints.append(json.loads(rig[MAP_KEY]).get('RootFaceJoint',''))
        except (ValueError,TypeError,AttributeError):pass
    body=getattr(scene,'rbx_avatar_source',None)
    if body:hints.append(body.get('RootFaceJoint',''))
    from .suite_ui import legacy_facs
    if body:hints.append(legacy_facs(body,scene).get('RootFaceJoint',''))
    explicit=list(hints)
    hints.append(settings.head)
    for name in hints:
        if name in candidates and children[name]:return name
    if parent in explicit:raise RuntimeError('RootFaceJoint points to '+parent+'; select an immediate child of '+parent)
    # Do not reinterpret a renamed HeadBase (now a child of Head) as the face
    # root when existing metadata identifies the actual root below it.
    invalid=[name for name in hints if name in bones and parents[name] not in ('Head','HeadBase',None) and name not in ('Head','HeadBase')]
    if invalid:
        name=invalid[0]
        raise RuntimeError('Face root '+name+' is under '+str(parents[name])+'; expected immediate child of '+parent)
    if len(candidates)==1 and children[candidates[0]]:return candidates[0]
    if not candidates or not any(children[name] for name in candidates):raise RuntimeError(parent+' has no immediate child that parents facial bones')
    raise RuntimeError('Multiple possible face roots under '+parent+'; choose Face Root Override')
