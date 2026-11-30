"""Compact pose titles, descriptive tooltips and persistent reference pop-ups."""
import json,textwrap,struct,zlib,sys
from pathlib import Path
from functools import lru_cache
import bpy
import bpy.utils.previews
from array import array

_icons=None

def register_icons():
    global _icons
    _icons=bpy.utils.previews.new()
    load_icon('facial_pose', 'facial_expression.png')
    for group in ('eyes', 'brows', 'nose', 'mouth', 'tongue', 'jaw', 'combination', 'markers'):
        load_icon(group, f'facs_{group}.png')


def load_icon(key, filename):
    # This bundled PNG uses RGBA scanlines with filter 0. Decode without bpy.data:
    # add-on enable runs in Blender's restricted registration context.
    png=(Path(__file__).parents[2]/'data/icons'/filename).read_bytes()
    position=8;compressed=b''
    while position<len(png):
        length=struct.unpack('>I',png[position:position+4])[0]
        if png[position+4:position+8]==b'IDAT':compressed+=png[position+8:position+8+length]
        position+=length+12
    raw=zlib.decompress(compressed)
    rows=[bytearray(raw[y*257+1:(y+1)*257]) for y in reversed(range(64))]
    # Native preview buffers expect premultiplied RGBA; transparent RGB must be zero.
    for row in rows:
        for offset in range(0,len(row),4):
            alpha=row[offset+3]
            for channel in range(3):row[offset+channel]=round(row[offset+channel]*alpha/255)
    pixels=array('i');pixels.frombytes(b''.join(rows))
    if sys.byteorder!='little':pixels.byteswap()
    icon=_icons.new(key);icon.image_size=(64,64);icon.image_pixels=pixels
    small=bytearray()
    for y in range(32):
        for x in range(32):
            for channel in range(4):small.append(round(sum(rows[y*2+dy][(x*2+dx)*4+channel] for dy in (0,1) for dx in (0,1))/4))
    pixels=array('i');pixels.frombytes(small)
    if sys.byteorder!='little':pixels.byteswap()
    icon.icon_size=(32,32);icon.icon_pixels=pixels


def unregister_icons():
    global _icons
    if _icons is not None:bpy.utils.previews.remove(_icons);_icons=None

def icon_value(key='facial_pose'):return _icons[key].icon_id if _icons is not None else 0


@lru_cache(maxsize=1)
def reference():
    return json.loads(Path(__file__).parents[2].joinpath('data/facs_descriptions.json').read_text(encoding='utf8'))

def playback_active(context):
    from . import preview
    return preview.redact_pose_name(context)


def tooltip(pose):
    entry=reference()['poses'].get(pose)
    if not entry:return 'No official description for this pose'
    paragraphs=[pose]+entry['paragraphs']
    if entry['required']:paragraphs=paragraphs+['Required for Marketplace']
    return '\n\n'.join(paragraphs)

class ROBLOXFACS_OT_pose_info(bpy.types.Operator):
    bl_idname='roblox_facs.pose_info'
    bl_label='Pose Description'
    bl_description='Read the full description of this FACS pose'
    pose:bpy.props.StringProperty(options={'HIDDEN'})

    @classmethod
    def description(cls,context,properties):
        return 'Pose information is temporarily hidden during playback.' if playback_active(context) else tooltip(properties.pose)

    def invoke(self,context,event):
        return context.window_manager.invoke_popup(self,width=440)

    def execute(self,context):
        return {'FINISHED'}

    def draw(self,context):
        entry=reference()['poses'].get(self.pose)
        layout=self.layout
        title=layout.row();title.scale_y=1.25
        if playback_active(context):
            title.label(text='-------',icon_value=icon_value())
            layout.label(text='Pause playback to view pose information.')
            return
        title.label(text=self.pose,icon_value=icon_value())
        if not entry:return
        layout.separator()
        for index,paragraph in enumerate(entry['paragraphs']):
            if index:layout.separator(factor=.5)
            col=layout.column(align=True)
            for line in textwrap.wrap(paragraph,width=52,break_long_words=True,break_on_hyphens=False):col.label(text=line)
        if entry['required']:
            layout.separator();layout.label(text='Required for Marketplace',icon='INFO')


def draw(layout,context,pose):
    if pose not in reference()['poses']:return
    box=layout.box()
    title=box.row(align=True);title.scale_y=1.3
    if playback_active(context):
        title.label(text='-------',icon_value=icon_value())
        info=title.row();info.enabled=False;info.label(text='',icon='INFO')
        return
    title.operator('roblox_facs.pose_info',text=pose,icon_value=icon_value(),emboss=False).pose=pose
    title.operator('roblox_facs.pose_info',text='',icon='INFO',emboss=False).pose=pose
