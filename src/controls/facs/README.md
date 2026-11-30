# Roblox FACS 1.16.2

Install roblox_facs_1.16.2.zip through Edit > Preferences > Add-ons > Install
from Disk. Save your work and restart Blender after replacing an older version.
Enable Roblox FACS and open its tab in the 3D Viewport sidebar.

## Pose panel

The independent native N-panel is titled <ObjectName> - FACS Poses with the
object icon. It can be reordered using Blender's panel controls. There is no
extra enclosing layout box or duplicate object heading. Native panel framing
and the list's own background remain part of Blender's UI.

Rows display fixed frame slots at left and pose names without icons at right.
Search is case-insensitive. The invert button shows nonmatching names; an empty
search shows everything. Alphabetical and reverse-sort controls are removed.

Side controls: plus, minus, a separate trash button, then up/down. There is no
dropdown menu. Plus opens only a custom-name dialog. Duplicate or empty names
are errors. A new pose is stored at one more than the highest existing frame.
Core Poses and All Poses below the list append only missing built-in poses.

Frame custom properties on the active selected object are the source of truth.
Every addition writes a Frame<number> string property; property changes outside
the panel are reflected in the list. Reordering swaps names across the existing
frame slots, preserving even sparse frame numbers, and updates the corresponding
properties and timeline markers. Removing a single pose compacts remaining
positive frame slots as before. Frame0 remains the internal neutral reference.

The trash button retains the original Delete All Poses operation: it removes
FACS Frame properties, RootFaceJoint, and matching markers on selected objects.
It does not erase animation keyframes. Reordering does not retime animation.

## RootFaceJoint

RootFaceJoint controls are below the pose buttons within the same panel.
Set creates the string property on the active selected object. Update replaces
it; the label is Update only when the current property contains nonblank string
text. Find selects the immediate child of HeadBase in the chosen rig, fills the
field, and writes the property to the active selected object. The separate X
button removes only RootFaceJoint. These operators support undo.

Timeline Markers remains in the preview panel without an inner box. Its
original marker-backup/restore mode remains available.

## Videos and cache

Previews discover Roblox reference URLs and use A videos, the first LipsTogether
A variant, and the three unsuffixed tongue videos. Downloads and frame decoding
run in a separate Blender process. No separate FFmpeg installation is needed.
The cache is under Blender's CONFIG path, roblox_facs/cache; valid MP4s and PNG
frames are reused offline. Custom combinations have no reference video and show
Preview unavailable. Disable cleans runtime previews, timers, and worker jobs;
disk caches remain for reuse. Module reload handling prevents older imported
pose-list code from surviving a normal add-on update.

## Verification

Sixteen Python checks pass. Additional tests ran successfully in Blender 5.2.1
with factory-startup background mode: real custom properties, adding after all
50 poses, duplicates, property-to-list refresh, sparse frame swapping, markers,
inverse search, RootFaceJoint creation/replacement/removal and rig discovery,
registration and module reload. Panel draw calls were checked with a recording
layout. The finished layout was not screenshot-tested in the user's session.

Original FACS functionality by M3D. Roblox reference media is downloaded
from https://create.roblox.com/docs/avatar/dynamic-heads/facs-poses-reference
and is not bundled in the ZIP.

## 1.16.2 changes

Pose operations create, move, or remove timeline markers only while FACS Pose
Markers is enabled. Enabling backs up the existing markers; disabling restores
the backup, including camera bindings. Adding Core, All, or custom poses while
disabled leaves existing markers untouched. The caption above the toggle has
been removed. RootFaceJoint controls have their own box again. The trash button
is disabled when selected editable objects have no FACS properties to remove.

Verified in Blender 5.2.1: disabled additions/reorder/remove leave markers
unchanged, enabled additions synchronize, repeated toggle preserves and restores
original markers/camera assignments, empty-trash operator availability, removal
of the toggle heading, RootFaceJoint box, and clean module reload.

## Marker list behavior

FACS Pose Markers is greyed out when the active selected object's pose list is
empty. Only displayed Frame mappings generate markers; there are no fallback
preset markers or extra Neutral marker. Enabled markers follow list edits and
object changes. If the list becomes empty, marker mode turns off and restores
the original backup so the disabled button cannot trap the scene in marker mode.
This behavior was tested in Blender 5.2.1, including sparse frames, custom poses,
empty lists and switching to an object without poses.
