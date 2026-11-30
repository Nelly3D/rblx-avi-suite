# Roblox Avatar Suite 2.2.1

## Install
Save the project, disable the current suite and restart Blender. Install
roblox_avatar_suite-2.2.1.zip through Preferences > Add-ons > Install from Disk.
Keep the four original separate add-ons disabled. Open N > Roblox.
Existing region assignments, rig controls, manual mappings and FACS definitions
are retained. Installing the ZIP does not edit or save your scene.

## Select the body and rig
Both inputs now live at the top of the Export panel. Each uses a full-width,
left-aligned inline field. The small cursor icon uses the active selected mesh
or armature; its tooltip explains it. Blender's normal picker/eyedropper remains.
The body detects its bound rig. Picking a rig does not rebind mesh weights.

## Rigging
The former Rig Controls panel is now Rigging. Bone Visibility is at the top of
the generated-rig tools, before pose controls. Controller Bones shows the
animator's control bones; Reference Bones shows the underlying original rig.
These are visibility choices, not conversion/rebuild actions. Bone names and
Roblox hierarchy are unchanged.

The redundant Isolate Controls button is removed. Remove Controller Bones is
a direct action below the editing tools, not hidden inside Maintenance.
Map Bones / Edit Bones remain together. Finish Rig Editing keeps the chosen
visibility. Optional deleted bones are pruned and new bones can be mapped.
Required R15 structure and facial dependencies are still validated. Controls
never rebuild merely from selecting/importing a rig. Save before major rest-rig
edits/removal when you have animation; stable names preserve surviving channels.

## Body parts: direct assignment or marked split edges
The scroll list is replaced by compact paired body-part buttons. Dots identify
region colours; checkmarks show assigned parts. Hover for face counts. A normal
click chooses the target; Shift-click assigns the selected faces/section.

Faces mode retains normal face assignment, Assign & Next, Select Faces and Clear.
To use boundaries instead:
1. Click Edit Body Faces and choose Split Edges. Select the boundary edges.
2. Mark Edges stores non-destructive split boundaries, shown pink. UV seams,
   vertex positions and topology are not cut or changed. Clear Edges removes
   markers on selected edges.
3. Click Pick a Section, then click one face inside a section in the viewport.
4. Shift-click its body-part button, or choose the target and Assign Selection.
   Assignment floods through connected faces, stopping at your marked edges.
   Pick one section at a time. Closed boundaries are needed where you want a
   complete separation; a gap lets the flood continue through it.

The body stays whole for editing. Only export copies are separated and capped.
Existing assignments are not reset by marking edges. The edge markers remain
stored with the mesh, so they can be reused after weight/shape edits.

## Loose eyes, teeth and tongue shells
Assign the main head surface, then use Include Loose Head Pieces in Edit Mode.
It collects unassigned disconnected shells inside the head bounds, or shells
primarily weighted to the head/facial bone hierarchy. Other already assigned
parts are not changed. Undo is available; inspect the result if you have unusual
unassigned geometry near the head. This operates on loose shells within the
Body mesh. It does not automatically join or export separate scene objects.

## Region colours
GPU batches and evaluated triangle data are cached. Orbiting/redrawing and
rigid object transforms reuse the buffers; mesh/pose/assignment changes rebuild
them. Opacity changes rebuild colours. Pink split-edge lines use the same cache.
This removes the previous per-redraw mesh evaluation/triangulation, but dynamic
geometry and drawing the extra overlay still have a cost. No claim of zero
performance impact or a measured interactive frame rate is made.

## Automatic panel preview
Auto Refresh is enabled by default inside Export Preview. Changes are debounced
for about 0.65 seconds, then rendering runs in a hidden background Blender
process. You can keep working while that worker renders. Outdated results are
ignored and the latest state is rendered next. The preview updates while its
panel is visible; disable Auto Refresh to use the refresh icon manually.

Part/view/camera, geometry, assignments, pose/frame, materials and UV/cap mode
changes invalidate the image. Target-part changes alone matter only for Selected
Body Part previews. Edit Mode uses an isolated mesh snapshot without exiting
Edit Mode or changing face selection. Weight/face editing can therefore keep
the preview updated. Background generation still takes a snapshot on the main
thread, which can briefly pause on large meshes. It is automatic rendered
feedback, not a live draggable viewport or game-rate real-time renderer.

All Parts / Selected Body Part / individual parts and Regions + Caps / Caps /
Texture / UV Layout are retained. Camera Turn/Tilt controls adjust the next
image. Original body visibility, selection and Render Result are preserved.
No persistent split geometry is added. Incomplete assignments can be previewed;
export still rejects unassigned faces. Temporary geometry and worker resources
are cleaned up; thumbnails are cleared on file load/disable. Worker errors are
shown inline for automatic updates rather than repeatedly opening reports.

## Single-image textures per body type
Body UVs now includes Single Image per Body Type, alongside Keep UVs, Move Tiles
to 0-1 and Atlas + Textures. This is optional; non-UDIM workflows can use Keep.

Single-image mode expects each body type to occupy one UDIM tile:
Head, Torso, Left Arm, Right Arm, Left Leg, Right Leg. It subtracts that tile's
UV offset and gives each body type its own material with ordinary image files.
Upper/lower segments and the hand/foot of one limb share its material/images.
Torso halves share theirs. Image resolution and saved pixels are retained;
there is no global atlas downsampling. If you use four PBR maps per type,
there will be 24 images: six sets of colour/metalness/roughness/normal maps,
not six images containing all PBR channels.

Files are placed beside the FBX in its _textures folder and linked from private
material copies. Original body materials and UDIM images are unchanged. Save
painted tile changes and unpack/save disk files first. Multi-tile body types
are reported: use Atlas mode for those, or revise their source UVs. Direct UV
image textures, reroutes and static identity Mapping nodes are supported;
procedural/group/transformed coordinates need baking first. Multiple source
materials are retained as distinct materials within each body type.

## Classic clothing cap UVs
Set Cap UVs to Classic Clothing when the limb/torso surface UVs already follow
the classic templates. Planar remains the default for arbitrary UV workflows.
Classic mode exports the active body UV map; cages keep their original maps.

Joint caps use corrected template slots: elbow/knee pairs share the upper slot;
the lower limb's distal cap and the hand/foot's top use their corresponding
small squares. Both waist caps use the corrected upper torso slot. Shoulder,
hip and torso end caps use the appropriate main up/down areas. The half-pixel
inset stays inside the coloured template regions.

Orientation is derived from front/right/left/back UVs around the cut, including
UVs on the other side of the interface. Wrist/ankle caps can therefore use the
lower limb's anchors even when the hand/foot has a different exterior island.
Root cap orientation is fitted from the region's existing front UV direction.
Existing surface UVs remain unchanged; only generated cap loops are mapped.
Cap triangulation checks the UV and geometric boundary to avoid collapsed
texture triangles, while retaining the original rim vertices and skin weights.
The rim's UDIM tile is retained until the optional export conversion.

Head/other unrelated pre-existing openings use planar mapping in their own tile;
these templates do not define facial-opening slots. If the source does not
provide usable front/side template information, Classic reports an error rather
than silently guessing. Use Planar for non-template UVs.

Template sources and the missing torso reference:
- Corecii's limb, torso and face templates:
  https://devforum.roblox.com/t/uv-map-references-for-r15-r6-humanoid-body-parts-to-support-clothing/1760371
- MackenzieFontana's corrected R15 cap-placement guide:
  https://devforum.roblox.com/t/classic-clothing-uv-mapping-guidelinesr15/2566314

These guides describe template quirks; the corrected common slots avoid the
known misaligned/mirrored alternatives. Cage UVs are unrelated and are never
mapped to these clothing templates.

## Face Poses and export
The pose reference is inline at the top of Face Poses, without its own header
or collapse control. Pose Root Joint and generation/adjustment remain compact
sections. The shared rig input is no longer duplicated in the face section.
FACS working definitions stay on Body; only exported Head_Geo receives Frame0,
FrameN and RootFaceJoint. Animated face bones still need rig animation exported.

Export selection is unnecessary: body parts, bound rig, _OuterCage, _Att and
required empty/rig parents are collected automatically. Recognizably other-rig
assets are excluded; unparented suffix matches can be ambiguous. Shape keys are
frozen at current evaluated values. Rig metadata is stripped from private
copies, only original/deforming bones are written, and native FBX stays enabled.
Use Animation Offset 0 when comparing an FBX re-import in Blender.

## Validation limits
Checks used background Blender 5.2.3 and the supplied test.blend. Original files
were not saved over and no live user screen was controlled. UI draw paths,
background preview, cap slots/orientation, source surface UV preservation,
single-image FBX re-import, split-edge assignment and loose-shell collection
were checked. Overlay cache reuse was verified with a mocked graphics backend;
no on-screen GPU frame-rate benchmark or sidebar visual review was performed.
No Roblox Studio upload/Marketplace validation has been performed.

## 2.2.1 export fixes
FACS properties are resolved from Body first (including custom Frame names and
number gaps). If Body has no Frame definitions, the exporter reads mesh-data
definitions, an explicitly associated same-rig FACS mesh, or the existing
Head_Geo on that rig. Unrelated rigs/meshes are excluded. Ambiguous conflicting
mappings are reported instead of guessed. Sources are not modified. The chosen
Frame0/FrameN and RootFaceJoint values are written only to the generated Head_Geo
with FBX custom-property export enabled. Frame0 Neutral is added if missing.
The animation default also recognizes these legacy-head mappings.

Animation baking outputs armature and bone tracks only, including when
simplification is zero. Meshes, cages, attachments and other empty objects get
no direct animation tracks. They can still follow the rig via skinning/parenting.
The private baker preserves live dependencies while sampling the rig; it does
not remove source keys/drivers or patch Blender's default exporter globally.
Use the suite's Export Avatar FBX action for this policy. Native Blender FBX
retains its own normal animation behavior. Rigging's visibility choice is now
Controller Bones / Reference Bones, and the main suite panel is named Export.


2.17.0 — Export body rest pose
Based on 2.16.0; the 2.16.1 torso-boundary blocker and automatic weight cleanup are not included.
Export Avatar > Use Current Body Pose (off by default): use body rotation and movement at the current frame as the exported rest pose. Facial reference bones retain their local rest relationships; evaluated facial animation, including follow constraints, is sampled to export-only keys. Body animation is held at the chosen pose for this export. Working rigs, actions and meshes are never saved or edited by this operation. Cages retain topology and UV data. Body pose-bone scaling/stretch must be reset before using the option. Resolve the Face Root in Advanced when a custom facial hierarchy cannot be identified.

2.17.1 — Isolate rest-pose conversion
Use Current Body Pose now captures evaluated facial motion and performs rest-armature editing in a hidden, factory-settings background Blender process. The interactive session never enters Edit Mode on the temporary rig. A background failure reports an export error instead of editing the working rig. No account connection or add-on preferences are loaded in the worker.

2.18.0 — Avatar Preparation and post-pose normals
Avatar Preparation holds the Body and Rig inputs and Set Rest Pose. Choose Create Copy or Update Current; Update Current keeps a hidden Before Rest Pose collection and supports Blender Undo. Copy can hide originals. All shape-key coordinates (including Basis), relative-key links, values, ranges, masks, drivers and shape-key actions are retained. Suite controllers are rebuilt and animation-transfer matrices verified; controller shapes are retained. Plain deform rigs are supported; unsupported custom controller rigs are rejected before changing the avatar. Body animation is held at the chosen pose; facial motion is retained within the scene frame range. Scaling/stretch is not supported. Changing the bind pose can change subsequent blended-weight deformation, so check shoulder motion afterward.
UV conversion, Use Current Body Pose and FBX settings stay in Export Avatar because they affect only exported output.
Exported rest-pose parts now receive exterior corner normals from a complete posed-body donor after body pose conversion. Source loop identities preserve sharp/smooth corners and avoid nearest-surface ambiguity; cap normals stay separate. The donor is never exported.
