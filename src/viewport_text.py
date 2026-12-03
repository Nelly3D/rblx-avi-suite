"""Match the native viewport info origin without private Blender memory access.

Blender source: editors/screen/area.cc region_visible_rect_calc;
space_view3d/view3d_draw.cc view3d_draw_region_info;
space_info/info_stats.cc ED_info_draw_stats (Blender 5.2/5.3).
"""
import math,time
from mathutils import Vector


def visible_rect(area, window, space):
    left,bottom=window.x,window.y
    right,top=left+window.width-1,bottom+window.height-1
    hidden={'TOOLS':not space.show_region_toolbar,'UI':not space.show_region_ui,
            'TOOL_HEADER':not space.show_region_tool_header}
    for region in area.regions:
        if region==window or region.width<=1 or region.height<=1 or hidden.get(region.type,False):continue
        if region.type not in {'TOOLS','UI','HEADER','TOOL_HEADER','ASSET_SHELF','ASSET_SHELF_HEADER'}:continue
        x,y=region.x,region.y;xx=x+region.width-1;yy=y+region.height-1
        if xx<left or x>right or yy<bottom or y>top:continue
        alignment=getattr(region,'alignment','NONE')
        if alignment in {'LEFT','RIGHT'}:
            if abs(left-x)<2:left=xx
            if abs(right-xx)<2:right=x
        elif alignment in {'TOP','BOTTOM'}:
            if abs(bottom-y)<2:bottom=yy
            if abs(top-yy)<2:top=y
    return left-window.x,bottom-window.y,right-window.x,top-window.y


_motion={}


def reset_motion():
    _motion.clear()


def smooth_rect(key,target,now,duration=.2):
    """Animate only the text coordinates; never touch the rig or dependency graph."""
    state=_motion.get(key)
    if state is None:
        state={'target':target,'start':target,'value':target,'time':now,'seen':now}
        _motion[key]=state
    if target!=state['target']:
        state['start']=state['value'];state['target']=target;state['time']=now
    t=min(1.,max(0.,(now-state['time'])/duration)) if duration else 1.
    factor=t*t*(3.-2.*t)
    state['value']=tuple(a+(b-a)*factor for a,b in zip(state['start'],target))
    state['seen']=now
    return state['value'],t<1. and state['start']!=target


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


def redraw_soon(area):
    """A redraw tagged while drawing is dropped, so tag it from a timer instead."""
    import bpy
    pointer=area.as_pointer()
    def tick():
        for window in bpy.context.window_manager.windows:
            for other in window.screen.areas:
                if other.as_pointer()==pointer:other.tag_redraw()
        return None
    bpy.app.timers.register(tick,first_interval=1/60)


def info_anchor(context):
    prefs=context.preferences;space=context.space_data
    scale=prefs.system.ui_scale or prefs.system.dpi/72.
    points=prefs.ui_styles[0].widget.points
    line=math.ceil(points*scale*1.6)
    unit=round(20*scale)
    target=visible_rect(context.area,context.region,space)
    duration=0. if prefs.view.use_reduce_motion else .2
    (left,bottom,right,top),moving=smooth_rect(
        (context.area.as_pointer(),context.region.as_pointer()),target,time.monotonic(),duration)
    if moving:redraw_soon(context.area)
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
