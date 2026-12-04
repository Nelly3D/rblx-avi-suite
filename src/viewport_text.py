"""Match the native viewport info origin without private Blender memory access.

Blender source: editors/screen/area.cc region_visible_rect_calc;
space_view3d/view3d_draw.cc view3d_draw_region_info;
space_info/info_stats.cc ED_info_draw_stats (Blender 5.2/5.3).
"""
import math,time
import bpy
from mathutils import Vector


# Blender 5.3 slides the toolbar and sidebar in and out over 0.22 s
# (editors/screen/screen_ops.cc ED_region_blend_alpha / ED_region_blend_rect).
# Python only sees the final region size, so replay the same curve here.
BLEND_TIME=.22
BLEND_STEP=1/60
TOGGLES={'TOOLS':'show_region_toolbar','UI':'show_region_ui'}
_pending={}   # region type -> time its show_ property changed
_slides={}    # (area, region type) -> (start time, hiding)
_seen={}      # (area, region type) -> last settled visibility
_stamps={}    # (area, region type) -> when the sliding region last drew
_owner=object()
_handles=[]


def blend_alpha(start,hiding,now):
    alpha=(now-start)/BLEND_TIME
    if hiding:alpha=.9-BLEND_STEP-alpha
    alpha=min(1.,max(0.,alpha))
    return alpha*(2.-alpha)


def slide_alpha(area,region_type,now):
    key=(area.as_pointer(),region_type)
    slide=_slides.get(key)
    if slide is None:return None
    if now-slide[0]>BLEND_TIME+.05:
        _slides.pop(key,None);_stamps.pop(key,None);return None
    # Blender's slide clock only advances when its region timer ticks at the
    # start of a redraw cycle, so the first frame still shows the old layout.
    # The sliding region draws before the viewport in each cycle; use its time.
    stamp=_stamps.get(key)
    if stamp is not None:now=stamp
    return blend_alpha(slide[0],slide[1],now)


def visible_rect(area, window, space, now=None):
    now=time.monotonic() if now is None else now
    left,bottom=window.x,window.y
    right,top=left+window.width-1,bottom+window.height-1
    hidden={'TOOLS':not space.show_region_toolbar,'UI':not space.show_region_ui,
            'TOOL_HEADER':not space.show_region_tool_header}
    for region in area.regions:
        if region==window or region.width<=1 or region.height<=1 or hidden.get(region.type,False):continue
        if region.type not in {'TOOLS','UI','HEADER','TOOL_HEADER','ASSET_SHELF','ASSET_SHELF_HEADER'}:continue
        x,y=region.x,region.y;xx=x+region.width-1;yy=y+region.height-1
        alignment=getattr(region,'alignment','NONE')
        alpha=slide_alpha(area,region.type,now) if region.type in TOGGLES else None
        if alpha is not None and alpha<1.:
            offset=int((region.width-1)*(1.-alpha))
            if alignment=='LEFT':xx-=offset
            elif alignment=='RIGHT':x+=offset
        if xx<left or x>right or yy<bottom or y>top:continue
        if alignment in {'LEFT','RIGHT'}:
            if abs(left-x)<2:left=xx
            if abs(right-xx)<2:right=x
        elif alignment in {'TOP','BOTTOM'}:
            if abs(bottom-y)<2:bottom=yy
            if abs(top-yy)<2:top=y
    return left-window.x,bottom-window.y,right-window.x,top-window.y


def _slides_enabled(context):
    prefs=context.preferences
    # Blender 5.2 jumps instead of sliding, which visible_rect already matches.
    # Without region overlap, or with Reduce Motion, Blender never slides.
    return bpy.app.version>=(5,3,0) and prefs.system.use_region_overlap and not prefs.view.use_reduce_motion


def remember_visibility(context):
    """Call before visible_rect. A region that just appeared starts sliding in."""
    area=context.area;space=context.space_data
    for region_type,prop in TOGGLES.items():
        key=(area.as_pointer(),region_type)
        visible=bool(getattr(space,prop))
        slide=_slides.get(key)
        if slide and time.monotonic()-slide[0]>BLEND_TIME+.05:
            _slides.pop(key,None);_stamps.pop(key,None);slide=None
        if slide:continue
        # Every viewport redraw records visibility, so a change seen here was just made.
        if visible and _seen.get(key) is False and _slides_enabled(context):
            started=time.monotonic()
            _slides[key]=(started,False);_stamps[key]=started
        _seen[key]=visible


def _window_drawn():
    context=bpy.context
    if context.area and context.space_data:remember_visibility(context)


def _toggled(region_type):
    _pending[region_type]=time.monotonic()


def _region_drawn():
    """Blender redraws the toggled area's sliding region right after the change."""
    context=bpy.context
    region=context.region;area=context.area;space=context.space_data
    if not region or not area:return
    key=(area.as_pointer(),region.type)
    if key in _slides:_stamps[key]=time.monotonic()
    if region.type not in _pending:return
    started=_pending.pop(region.type)
    if time.monotonic()-started>.1:return
    if key in _slides:return
    # A hiding region stays flagged visible until its slide ends, so Python
    # cannot see it start. Regions sliding in are caught in remember_visibility.
    if getattr(space,TOGGLES[region.type]) and _seen.get(key,True) and _slides_enabled(context):
        _slides[key]=(started,True);_stamps[key]=started


def subscribe(*_args):
    bpy.msgbus.clear_by_owner(_owner)
    for region_type,prop in TOGGLES.items():
        bpy.msgbus.subscribe_rna(key=(bpy.types.SpaceView3D,prop),owner=_owner,
            args=(region_type,),notify=_toggled)


@bpy.app.handlers.persistent
def _on_load(*_args):
    subscribe()


def register():
    if bpy.app.background:return
    _handles.append((bpy.types.SpaceView3D.draw_handler_add(_window_drawn,(),'WINDOW','PRE_VIEW'),'WINDOW'))
    for region_type in TOGGLES:
        _handles.append((bpy.types.SpaceView3D.draw_handler_add(_region_drawn,(),region_type,'POST_PIXEL'),region_type))
    subscribe()
    if _on_load not in bpy.app.handlers.load_post:bpy.app.handlers.load_post.append(_on_load)


def unregister():
    for handle,region_type in _handles:bpy.types.SpaceView3D.draw_handler_remove(handle,region_type)
    _handles.clear()
    bpy.msgbus.clear_by_owner(_owner)
    if _on_load in bpy.app.handlers.load_post:bpy.app.handlers.load_post.remove(_on_load)
    _pending.clear();_slides.clear();_seen.clear();_stamps.clear()


def reset_motion():
    """Kept for callers: the text has no motion of its own any more."""


def stats_rows(context):
    obj=context.active_object
    if not context.selected_objects:return 5 if context.visible_objects else 1
    if obj is None:return 1
    if obj.type=='GREASEPENCIL':return 5
    if obj.mode=='POSE':return 2
    if obj.mode=='EDIT':
        return {'MESH':5,'ARMATURE':3,'POINTCLOUD':2,'CURVE':3,'SURFACE':3,'CURVES':3,'FONT':1}.get(obj.type,2)
    if obj.mode=='SCULPT':return 3
    if obj.mode=='SCULPT_CURVES':return 2
    if obj.type=='LIGHT':return 2
    if obj.mode=='OBJECT' and obj.type in {'MESH','FONT'}:return 5
    return 1


def info_anchor(context):
    prefs=context.preferences;space=context.space_data
    scale=prefs.system.ui_scale or prefs.system.dpi/72.
    points=prefs.ui_styles[0].widget.points
    line=math.ceil(points*scale*1.6)
    unit=round(20*scale)
    remember_visibility(context)
    left,bottom,right,top=visible_rect(context.area,context.region,space)
    x=int(left+unit*.5);y=int(top-unit*.1)
    overlay=space.overlay
    if overlay.show_text:
        if prefs.view.show_view_name:y-=line
        if prefs.view.show_object_info:y-=line
        rv=context.region_data
        grid=overlay.show_floor or overlay.show_axis_x or overlay.show_axis_y or overlay.show_axis_z
        if rv and not rv.is_perspective and grid:
            normal=rv.view_rotation @ Vector((0,0,1))
            if max(abs(v) for v in normal)>1.-1e-6 and context.scene.unit_settings.system!='NONE':y-=line
        # Reserve engine-status lines when the render engine can report them.
        if space.shading.type=='RENDERED':y-=3*line
    if getattr(overlay,'show_stats',False):
        from .face_bone_count import overlay_visible
        y=int(y-.6*line)-(stats_rows(context)+overlay_visible(context))*line
    if getattr(overlay,'show_performance',False):y-=4*line
    # One full empty line separates the last native baseline from our heading.
    return x,y-2*line,right,bottom,line,points*scale,scale
