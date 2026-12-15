"""Tell real Action edits apart from other updates.

Blender lists an Action in depsgraph updates for many reasons that change no key,
for example showing, hiding or excluding a collection. Handlers that react to key
edits compare a fingerprint of the keys instead, so those updates are ignored.
"""
from array import array
import hashlib

_last = {}


def fingerprint(action):
    """Hash of every curve's path and key positions and values in the Action."""
    digest = hashlib.blake2b(digest_size=16)
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in bag.fcurves:
                    points = curve.keyframe_points
                    count = len(points) * 2
                    digest.update(f'{curve.data_path}[{curve.array_index}]{len(points)}'.encode())
                    values = array('f', bytes(4 * count))
                    points.foreach_get('co', values)
                    digest.update(values.tobytes())
    return digest.digest()


def remember(owner, action):
    """Note the Action's keys as ``owner`` has now seen them."""
    if action is not None:
        _last[(owner, action.as_pointer())] = fingerprint(action)


def keys_changed(owner, depsgraph, action):
    """True when this update changed the keys of ``action`` since ``owner`` last looked."""
    import bpy
    if action is None:
        return False
    pointer = action.as_pointer()
    if not any(isinstance(update.id, bpy.types.Action) and update.id.original.as_pointer() == pointer
               for update in depsgraph.updates):
        return False
    value = fingerprint(action)
    if _last.get((owner, pointer)) == value:
        return False
    _last[(owner, pointer)] = value
    return True


def forget(owner):
    for key in [key for key in _last if key[0] == owner]:
        del _last[key]
