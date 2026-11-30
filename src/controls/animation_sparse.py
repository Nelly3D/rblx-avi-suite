"""Keep source FK keys and handle interpolation when transforms map directly."""
import bpy,json

def preserve_fk_curves(obj,action,state,names):
    from . import ctl
    from .v3 import action_curves
    source=bpy.data.actions.get(state.get('action') or '')
    if not source or any(not muted for muted in state['tracks'].values()):return
    target={(c.data_path,c.array_index):c for c in action_curves(action)}
    for name in names:
        if any(not v for v in state['constraints'].get(name,{}).values()):continue
        prefix='pose.bones['+json.dumps(name)+']'
        if any(path.startswith(prefix) and not muted for path,index,muted in state['drivers']):continue
        replacement='pose.bones['+json.dumps(ctl(name))+']'
        for original in action_curves(source):
            if not original.data_path.startswith(prefix+'.'):continue
            channel=original.data_path[len(prefix)+1:]
            if channel not in ('location','rotation_euler','rotation_quaternion','rotation_axis_angle','scale'):continue
            curve=target.get((replacement+'.'+channel,original.array_index))
            if not curve:continue
            curve.keyframe_points.clear();curve.keyframe_points.add(len(original.keyframe_points))
            for a,b in zip(original.keyframe_points,curve.keyframe_points):
                b.co=a.co;b.interpolation=a.interpolation;b.easing=a.easing
                b.handle_left_type=a.handle_left_type;b.handle_right_type=a.handle_right_type
                b.handle_left=a.handle_left;b.handle_right=a.handle_right
                for key in ('amplitude','back','period'):setattr(b,key,getattr(a,key))
            curve.extrapolation=original.extrapolation;curve.update()
