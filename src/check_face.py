"""Playback of Roblox Avatar Setup's published facial test curves."""
from bisect import bisect_right
from functools import lru_cache
import json
import math
from pathlib import Path

from mathutils import Matrix, Quaternion, Vector

CLIPS = ('Expressions', 'Dialogue', 'Mouth ROM', 'Brows ROM', 'Eyes ROM', 'FACS')


@lru_cache(maxsize=1)
def library():
    return json.loads(Path(__file__).with_name('data').joinpath('check_face_curves.json').read_text(encoding='utf-8'))


def sample(keys, times, t):
    index = max(0, bisect_right(times, t)-1)
    first = keys[index]
    if t <= first[0] or index == len(keys)-1 or first[1] == 0:
        return first[3]
    second = keys[index+1]
    duration = second[0]-first[0]
    u = (t-first[0])/duration
    if first[1] == 1:
        return first[3]+(second[3]-first[3])*u
    return ((2*u**3-3*u*u+1)*first[3]+(-2*u**3+3*u*u)*second[3]
            + duration*((u**3-2*u*u+u)*first[5]+(u**3-u*u)*second[4]))


def split_name(name):
    return frozenset(name.split('_'))


def prepare(context, rig, name):
    clip = library()[name]
    duration = max(keys[-1][0] for keys in clip['curves'].values() if keys)
    curves = {name:(keys, tuple(k[0] for k in keys)) for name, keys in clip['curves'].items()
              if any(abs(key[3]) > 1e-7 for key in keys)}
    neutral, parts, by_bone, missing = prepare_poses(context, rig, set(curves))
    return curves, duration, neutral, parts, by_bone, missing


class PoseSampler:
    """Sample the rig's mapped FACS poses, all at once or a few frames at a time.

    Each ``step`` evaluates frames and puts the scene back on the current frame,
    so sampling can be spread over timer ticks without the viewport showing it.
    """

    def __init__(self, context, rig, requested, resolve_follow=True):
        from . import pose_preview
        from .facs_keys import bone_channels
        scene = context.scene
        from .controls.facs.pose_data import enabled_definitions
        mapping = enabled_definitions(scene.rbx_avatar_source, scene)
        frames = {key: int(frame[5:]) for frame, key in mapping.items()
                  if frame.startswith('Frame') and frame[5:].isdigit() and isinstance(key, str)}
        if 'Neutral' not in frames:
            raise ValueError('Map a Neutral pose before playing Check Face')
        self.requested = set(requested)
        self.rig = rig
        self.resolve_follow = resolve_follow
        self.neutral_frame = frames['Neutral']
        self.queue = [(None, self.neutral_frame)] + [
            (split_name(key), frame) for key, frame in frames.items() if split_name(key) <= self.requested]
        self.helpers = pose_preview.follow_helpers(rig, {p.name for p in rig.pose.bones}) if resolve_follow else []
        self.channels = bone_channels(rig)
        self.neutral = None
        self.poses = {}

    @property
    def done(self):
        return not self.queue

    def _sample(self):
        from . import pose_preview
        result = pose_preview.pose(self.rig)
        if self.resolve_follow:
            # Resolve the driven follow constraints at each authored pose, then
            # interpolate those transforms with the same weights as the facial bones.
            for bone, matrix in pose_preview.resolved_follow_pose(self.rig, self.helpers).items():
                result[bone] = (matrix, result[bone][1])
        return result

    def step(self, context, budget=None):
        """Sample the remaining frames, or only as many as fit in ``budget`` seconds (at least one)."""
        import time
        from .facs_keys import authored_pose
        scene = context.scene
        frame, subframe = scene.frame_current, scene.frame_subframe
        started = time.perf_counter()
        try:
            while self.queue:
                key, number = self.queue.pop(0)
                scene.frame_set(number)
                context.view_layer.update()
                if key is None:
                    self.neutral = authored_pose(self.rig, number, self._sample(), channels=self.channels)
                else:
                    self.poses[key] = authored_pose(self.rig, number, self._sample(), self.neutral,
                                                    channels=self.channels)
                if budget is not None and time.perf_counter() - started >= budget:
                    break
        finally:
            scene.frame_set(frame, subframe=subframe)
            context.view_layer.update()

    def build(self):
        return build_poses(self.neutral, self.poses, self.requested)


def prepare_poses(context, rig, requested, resolve_follow=True):
    """Sample the rig's mapped FACS poses as deltas from Neutral.

    With ``resolve_follow`` the follow mechanism bones are sampled as posed
    (for live previews that mute their constraints); without it they are left
    to the rig's own drivers, which suits baking keys onto the controls.
    """
    sampler = PoseSampler(context, rig, requested, resolve_follow)
    sampler.step(context)
    return sampler.build()


def build_poses(neutral, poses, requested):
    """Turn sampled poses into per-bone deltas from Neutral, correctives last."""
    # Remove the already represented lower-order poses from each corrective.
    # Multiply the participating weights for the residual's activation.
    sources = {}
    neutral_parts = {bone:matrix.decompose() for bone,(matrix,_) in neutral.items()}
    for key in sorted(poses, key=lambda key:(len(key),sorted(key))):
        if len(key)>1 and any(frozenset({unit}) not in poses for unit in key):
            continue
        entries = {}
        subsets = [source for other,source in sources.items() if other<key]
        for bone,(matrix,props) in poses[key].items():
            loc, rot, scale = matrix.decompose()
            nloc, nrot, nscale = neutral_parts[bone]
            difference = nrot.inverted() @ rot
            if difference.w < 0:
                difference.negate()
            angle = difference.axis*difference.angle if difference.angle>1e-6 else Vector()
            position = loc-nloc
            scaling = scale-nscale
            properties = {prop:value-neutral[bone][1][prop] for prop,value in props.items()
                          if prop in neutral[bone][1] and prop!='shape_size'}
            for subset in subsets:
                if bone not in subset:
                    continue
                dloc,drot,dscale,dprops = subset[bone]
                position -= dloc
                angle -= drot
                scaling -= dscale
                for prop,value in dprops.items():
                    properties[prop] = properties.get(prop,0)-value
            properties = {prop:value for prop,value in properties.items() if abs(value)>1e-6}
            if position.length+angle.length+scaling.length>1e-6 or properties:
                entries[bone] = (position,angle,scaling,properties)
        sources[key] = entries

    by_bone = {}
    for key,entries in sources.items():
        for bone,delta in entries.items():
            by_bone.setdefault(bone,[]).append((key,delta))
    if not by_bone:
        raise ValueError('This clip needs keyed FACS poses on the selected rig')
    missing = sorted(key for key in requested if frozenset({key}) not in sources or not sources[frozenset({key})])
    return neutral, neutral_parts, by_bone, missing


def weights_at(prepared, elapsed):
    return {name:min(1.,max(0.,sample(keys,times,elapsed)))
            for name,(keys,times) in prepared[0].items()}


def pose_times(prepared):
    """Distinct expression holds and activity peaks, never transition keys."""
    duration=prepared[1]
    knots=sorted({0.,duration} | {key[0] for keys,_ in prepared[0].values() for key in keys})
    def vector(t):return tuple(weights_at(prepared,t).values())
    def different(a,b):return max((abs(x-y) for x,y in zip(a,b)),default=0.)>.005
    holds=[]
    for left,right in zip(knots,knots[1:]):
        a=vector(left)
        if sum(x*x for x in a)<1e-6:continue
        if all(max((abs(x-y) for x,y in zip(a,vector(left+(right-left)*u))),default=0.)<1e-5
               for u in (.25,.5,.75,1.)):
            if holds and abs(holds[-1][1]-left)<1e-6 and not different(holds[-1][2],a):
                holds[-1]=(holds[-1][0],right,a)
            else:holds.append((left,right,a))
    count=max(2,math.ceil(duration*120))
    times=sorted(set(knots) | {duration*i/count for i in range(count+1)})
    vectors=[vector(t) for t in times]
    energy=[sum(x*x for x in values) for values in vectors]
    peaks=[]
    for i in range(1,len(times)-1):
        if (energy[i]>1e-6 and energy[i]>=energy[i-1]-1e-9 and energy[i]>=energy[i+1]-1e-9
                and (energy[i]>energy[i-1]+1e-9 or energy[i]>energy[i+1]+1e-9)):
            peaks.append((times[i],vectors[i]))
    if energy[0]>energy[1]+1e-9:peaks.append((times[0],vectors[0]))
    if energy[-1]>energy[-2]+1e-9:peaks.append((times[-1],vectors[-1]))
    # Prefer the centre of an authored hold to its arrival/departure samples.
    chosen=[]
    for t,values in [((a+b)*.5,v) for a,b,v in holds]+sorted(peaks,key=lambda item:-sum(x*x for x in item[1])):
        # Merge tiny adjacent extrema around one expression's arrival/hold.
        if all(abs(t-old_t)>.08 and different(values,old) for old_t,old in chosen):
            chosen.append((t,values))
    return sorted(t for t,_ in chosen) or [0.]


def next_peak(prepared, times, position, forward):
    current=weights_at(prepared,position)
    ordered=times if forward else reversed(times)
    for t in ordered:
        if (t>position+1e-6 if forward else t<position-1e-6):
            target=weights_at(prepared,t)
            if any(abs(value-target[name])>.005 for name,value in current.items()):return t
    return None


def influences(prepared, elapsed):
    weights = weights_at(prepared, elapsed)
    missing = set(prepared[-1])
    result = [(name, value, name in missing, False) for name,value in sorted(weights.items())]
    combinations = {key for sources in prepared[4].values() for key,_ in sources if len(key)>1}
    result.extend(('_'.join(sorted(key)), math.prod(weights[unit] for unit in key), False, True)
                  for key in sorted(combinations, key=lambda key:sorted(key)))
    return result


def apply(rig, prepared, elapsed):
    curves, _, neutral, parts, by_bone, _ = prepared
    apply_weights(rig, neutral, parts, by_bone, weights_at(prepared, elapsed))


def apply_weights(rig, neutral, parts, by_bone, weights):
    for name,(matrix,properties) in blended(neutral, parts, by_bone, weights).items():
        bone = rig.pose.bones[name]
        bone.matrix_basis = matrix
        for prop,value in properties.items():
            bone[prop] = value


def blended(neutral, parts, by_bone, weights):
    """Basis matrix and custom properties per bone for FACS ``weights``."""
    result = {}
    for name,sources in by_bone.items():
        base_position, base_rotation, base_scale = parts[name]
        position, rotation, scale = base_position.copy(), Vector(), base_scale.copy()
        properties = {}
        for key,(dl,dr,ds,dp) in sources:
            weight = math.prod(weights.get(unit, 0.) for unit in key)
            position += dl*weight
            rotation += dr*weight
            scale += ds*weight
            for prop,value in dp.items():
                properties[prop] = properties.get(prop,neutral[name][1][prop])+value*weight
        orientation = base_rotation @ Quaternion(rotation,rotation.length) if rotation.length>1e-8 else base_rotation
        result[name] = (Matrix.LocRotScale(position,orientation,scale), properties)
    return result
