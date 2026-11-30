"""Bake selected follow contributions into pose keys on the current frame."""
import json
import bpy
from mathutils import Vector


def split_curve(curve, frame):
    keys=curve.keyframe_points
    existing=next((k for k in keys if abs(k.co.x-frame)<1e-5),None)
    if existing:
        return existing
    pairs=list(zip(keys, list(keys)[1:]))
    pair=next(((a,b) for a,b in pairs if a.co.x<frame<b.co.x),None)
    value=curve.evaluate(frame)
    if not pair:
        return keys.insert(frame,value,options={'FAST'})
    a,b=pair
    mode=a.interpolation
    if mode!='BEZIER':
        new=keys.insert(frame,value,options={'FAST'})
        new.interpolation=mode
        return new
    p0,p1,p2,p3=[p.copy() for p in (a.co,a.handle_right,b.handle_left,b.co)]
    lo,hi=0.,1.
    for _ in range(40):
        t=(lo+hi)*.5
        q0,q1,q2=p0.lerp(p1,t),p1.lerp(p2,t),p2.lerp(p3,t)
        r0,r1=q0.lerp(q1,t),q1.lerp(q2,t)
        point=r0.lerp(r1,t)
        if point.x<frame:lo=t
        else:hi=t
    # Preserve the portion of the curve outside the edited frame's guards.
    a.handle_right_type='FREE'
    b.handle_left_type='FREE'
    a.handle_right=q0
    b.handle_left=q2
    new=keys.insert(frame,point.y,options={'FAST'})
    new.interpolation='BEZIER'
    new.handle_left_type=new.handle_right_type='FREE'
    new.handle_left=r0
    new.handle_right=r1
    return new


def set_local_key(curve, frame, value):
    # Freeze automatic handles at their current positions before subdivision.
    for key in curve.keyframe_points:
        left,right=key.handle_left.copy(),key.handle_right.copy()
        key.handle_left_type=key.handle_right_type='FREE'
        key.handle_left,key.handle_right=left,right
    for guard in (frame-1,frame+1):
        split_curve(curve,guard)
    key=split_curve(curve,frame)
    change=value-key.co.y
    key.co.y=value
    key.handle_left.y+=change
    key.handle_right.y+=change
    curve.update()


class RBC_OT_bake_follow(bpy.types.Operator):
    bl_idname='rbc.bake_follow'
    bl_label='Bake Follow'
    bl_description='Keep selected controllers in place, set follow to zero and key this frame; clear transforms to reset'
    bl_options={'REGISTER','UNDO'}

    @classmethod
    def poll(cls,context):
        return context.object and context.object.type=='ARMATURE' and context.object.mode=='POSE'

    def execute(self,context):
        from . import pose_preview
        if pose_preview.running():
            self.report({'ERROR'},'Stop facial preview before baking follow')
            return {'CANCELLED'}
        rig=context.object
        selected=context.selected_pose_bones or []
        bones=[p for p in selected if any(k in p and abs(p[k])>1e-8 for k in ('eye_follow','jaw_follow'))]
        if not bones:
            self.report({'INFO'},'Select controllers with a nonzero Eye Follow or Jaw Follow value')
            return {'CANCELLED'}
        animation=rig.animation_data_create()
        if any(not track.mute for track in animation.nla_tracks):
            self.report({'ERROR'},'Mute NLA tracks before baking follow')
            return {'CANCELLED'}
        frame=context.scene.frame_current+context.scene.frame_subframe
        action=animation.action
        slot=animation.action_slot
        from .controls.v3 import action_curves
        curves=list(action_curves(action)) if action else []
        paths={p.path_from_id(prop) for p in bones for prop in
               ('location','rotation_euler','rotation_quaternion','rotation_axis_angle','scale')}
        paths.update(p.path_from_id()+'['+json.dumps(key)+']' for p in bones
                     for key in ('eye_follow','jaw_follow') if key in p)
        if any(fc.data_path in paths for fc in animation.drivers):
            self.report({'ERROR'},'Selected controls have driven transforms or properties')
            return {'CANCELLED'}
        context.view_layer.update()
        evaluated=rig.evaluated_get(context.evaluated_depsgraph_get())
        targets={p.name:evaluated.pose.bones[p.name].matrix.copy() for p in bones}
        saved={p.name:(p.matrix_basis.copy(),{k:p[k] for k in ('eye_follow','jaw_follow') if k in p}) for p in bones}
        old_auto=context.scene.tool_settings.use_keyframe_insert_auto
        context.scene.tool_settings.use_keyframe_insert_auto=False
        try:
            for p in bones:
                for k in saved[p.name][1]:p[k]=0.
            rig.update_tag()
            context.view_layer.update()
            for p in sorted(bones,key=lambda p:len(p.parent_recursive)):
                parent={'parent_matrix':p.parent.matrix,'parent_matrix_local':p.parent.bone.matrix_local} if p.parent else {}
                p.matrix_basis=p.bone.convert_local_to_pose(targets[p.name],p.bone.matrix_local,invert=True,**parent)
                rig.update_tag()
                context.view_layer.update()
            evaluated=rig.evaluated_get(context.evaluated_depsgraph_get())
            if any(max(abs(targets[p.name][i][j]-evaluated.pose.bones[p.name].matrix[i][j])
                       for i in range(4) for j in range(4))>1e-4 for p in bones):
                raise ValueError('This control constraint setup cannot preserve the pose when baking follow')
            # A private action copy keeps linked rigs and saved actions unaffected.
            created=action.copy() if action else bpy.data.actions.new(rig.name+' Â· Follow Bake')
            animation.action=created
            if slot:
                animation.action_slot=next(s for s in created.slots if s.identifier==slot.identifier)
            values=[]
            for p in bones:
                rotation={'QUATERNION':'rotation_quaternion','AXIS_ANGLE':'rotation_axis_angle'}.get(p.rotation_mode,'rotation_euler')
                for prop in ('location',rotation,'scale'):
                    values.extend((p.path_from_id(prop),i,float(v)) for i,v in enumerate(getattr(p,prop)))
                values.extend((p.path_from_id()+'['+json.dumps(k)+']',0,0.) for k in saved[p.name][1])
            lookup={(fc.data_path,fc.array_index):fc for fc in action_curves(created)}
            for path,index,value in values:
                fc=lookup.get((path,index))
                if fc is None:
                    # Create the channel using Blender's action-slot machinery.
                    rig.keyframe_insert(path,index=index,frame=frame)
                    fc=next(fc for fc in action_curves(created) if fc.data_path==path and fc.array_index==index)
                    # Newly keyed pose channels need their original defaults at guards.
                    p=next(p for p in bones if path.startswith(p.path_from_id()))
                    suffix=path[len(p.path_from_id()):]
                    if suffix.startswith('['):
                        default=saved[p.name][1][json.loads(suffix[1:-1])]
                    else:
                        loc,rot,scale=saved[p.name][0].decompose()
                        prop=suffix[1:]
                        default={'location':loc,'scale':scale,'rotation_quaternion':rot,
                                 'rotation_euler':rot.to_euler(p.rotation_mode) if p.rotation_mode not in ('QUATERNION','AXIS_ANGLE') else (0,0,0),
                                 'rotation_axis_angle':(rot.angle,*rot.axis)}[prop][index]
                    for guard in (frame-1,frame+1):fc.keyframe_points.insert(guard,default)
                set_local_key(fc,frame,value)
            if action:action.use_fake_user=True
            self.report({'INFO'},f'Baked follow on {len(bones)} controls at frame {frame:g}')
            return {'FINISHED'}
        except Exception as exc:
            failed=animation.action
            animation.action=action
            if action and slot:animation.action_slot=slot
            if failed and failed!=action:bpy.data.actions.remove(failed)
            for p in bones:
                matrix,props=saved[p.name]
                p.matrix_basis=matrix
                for key,value in props.items():p[key]=value
            rig.update_tag();context.view_layer.update()
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}
        finally:
            context.scene.tool_settings.use_keyframe_insert_auto=old_auto
