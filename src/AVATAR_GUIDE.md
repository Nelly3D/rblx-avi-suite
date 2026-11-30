# Roblox Avatar Suite 2.5.5

## Install
Save your project, disable the current suite, restart Blender, then install
roblox_avatar_suite-2.5.5.zip with Preferences > Add-ons > Install from Disk.
Keep the old separate add-ons disabled. The six top-level N > Roblox panels are
ordered Rigging, FACS, Attachments, Caging, Object Groups, Export Avatar.
Each has a panel icon. Choose Body and Rig in Export Avatar; Body auto-detects
its bound rig. Existing body-face assignments and FACS definitions are reused.

## Reference examples: memory and transparency (2.5.0)
The examples still use prepared 24-fps frames. Standard sidebar image widgets do
not directly play MP4s; using video would still require decoding frames for them.
The preview cache is now capped at 32 MiB of decoded RGBA pixel data, rather
than retaining all 450 MiB. This is not a cap on Blender's total memory: Python,
preview objects and GPU textures add overhead.
A still first frame of each pose is kept ready (12.75 MiB including Neutral). Visible animations
load current and upcoming frames first, then warm their remaining frames while
space permits. Older non-poster frames can be evicted. Switching to a pose can
show its first frame immediately after the brief initial poster warm-up; animation
frames may need a short local read. No network download or background Blender
process is started for the bundled examples. Busy hardware can still drop frames.
The border-connected white studio background has been removed, preserving
interior whites such as eyes and teeth. Matte edges are cleaned and stored as
premultiplied transparent RGBA so the reference blends with the sidebar theme.

## Rigging / custom shapes
Bone Visibility has no eye icon in its label. Controller Bones and Reference
Bones remain independent toggles. Reference-only hides generated RBC bones in
Pose/Object Mode as well as Edit Mode. The visibility buttons also appear in
the existing Auto-Rig Pro > Rig Main Properties > Settings panel, alongside the
suite's IK/FK and follow settings. No duplicate Rig Main Properties panel is
registered. Without ARP, pose settings stay inside the existing Rigging panel.

Edit Reference Bones, Map Reference Bones and Edit Custom Shapes are in one
Blender UI box (the dark frame). Edit precedes Map. Delete Controls has its own
box. The Controller Shapes collapsible panel and Size field are removed.
Select a controller in Pose Mode to enable Edit Custom Shapes. The mirror icon
beside it copies the active side's shape to the opposite controller.

During custom-shape editing:
- Reset Custom Shape restores the generated mesh default; older rigs without a
  saved default use their first-edit mesh snapshot.
- Head ↔ Tail slides the mesh along the bone. 1 moves one bone length toward the
  tail; -1 moves toward/beyond the head. It does not move or resize the bone.
- Choose Circle, Square, Diamond, Cube, Sphere or Arrow, then Use Shape.
- Native mesh editing remains available for further changes.
- Finish Shape Editing returns to the control rig.

## FACS preview
The temporary pose preview samples the authored neutral at frame 0 and the
current facial-pose frame. It changes no FACS keys or curve handles. The easing
curve uses virtual horizontal Bezier handles: Ease In extends the starting
handle right; Ease Out extends the ending handle left. Each maximum is half
one transition's duration. Both zero is exactly linear; strengths adjust handle
length, not a separate easing-style menu. Speed sets transition duration.

Hold Pose is measured in seconds at the target facial pose, independent of Speed.
With Bounce enabled, playback holds the target before returning to neutral.
Without Bounce, it holds before the next loop or the end of one-shot playback.

Loop Pause is measured in seconds, after each complete cycle. Forward-only
playback holds the target pose during the pause, then resets for the next loop.
Bounce goes forward/back and holds neutral during the pause. It applies only
when Loop is enabled. Stop/Space/Esc, frame changes, save, undo, render, export, file
load or disabling the suite restore the original pose/action/NLA/Auto Key state.
Preview remains independent of the export face-root resolver. Export thumbnails
pause their automatic refresh during FACS playback.

## Attachments: official templates and markers
Create / Bind Attachments creates missing markers and binds existing ones to
the correct reference bones without resetting their current world placement.
The data was extracted from Roblox's official Standard Rig and Attachments
project and Higher-Fidelity Mannequin reference. All 19 points are included:
FaceCenter, FaceFront, Hair, Hat, Left/RightCollar, Neck, BodyBack, BodyFront,
Root, WaistFront, WaistBack, WaistCenter, Left/RightShoulder, Left/RightGrip,
and Left/RightFoot (all named with _Att).

The standard profile uses Head, UpperTorso, LowerTorso, Root and limb bones.
The advanced profile uses HeadBase for head points, Chest for torso points,
Left/RightClavicle for collars, and LowerTorso for Root_Att, matching the official
advanced reference. If an optional advanced bone is missing, its corresponding
standard parent is used when available. New Root_Att starts at world origin.

Markers are selectable wire meshes with an in-front circle overlay and an
active-marker label. Click a marker's name in the panel to select/place it;
move/rotate it using Blender's normal gizmos or G/R. Mirror reflects paired
collar, shoulder, grip and foot marker transforms across rig-local X. Disable
Mirror for asymmetric placement. Markers toggles the overlay; Object Groups can
hide attachment objects. The existing _Att objects themselves are exported.
Name conflicts from other rigs are handled through canonical export names.

## Online Roblox item library — no manual local files
The starting library contains real Roblox items: Classic ROBLOX Fedora,
ROBLOX Girl Hair, Crimson Winter Scarf, Totally Loaded Backpack, Spider Shoulder
Friend, and Snake Eyes. Show Item downloads the model, mesh and texture data,
caches it automatically, and aligns the accessory's own attachment with your
corresponding _Att marker. The item follows marker edits live. Use Material
Preview to see its texture. Preview Scale adjusts only the displayed accessory,
not the exported attachment. Hide removes its displayed preview; Remove also
removes the library entry.

Paste a catalog URL or numeric asset ID and click Add Roblox Item to extend
the library. No local file import, stand-in or placeholder is substituted.
Supported items are rigid accessories with a mesh and recognizable attachment
(hats, hair, face, neck, shoulders, front, back and waist). Layered/skinned items
need Roblox's deformation system and are reported as unsupported. Mesh versions
1–5, XML models and LZ4 binary models are supported; ZSTD models require that
Python's ZSTD decoder be available. Unsupported formats report an error.

Downloads use official Roblox delivery services and obey access restrictions.
Publicly downloadable items were tested without an account cookie. Restricted
items can return an access error; the optional Roblox Access section accepts an
authorized Open Cloud asset-delivery key. The key is kept only in module memory,
not stored in the .blend file, logged or sent to CDN hosts. No browser cookies
are read. Online Access in Blender must be enabled for new downloads; cached
items remain usable offline. Network transfers run off the UI thread. Models'
scripts/cameras are never imported or executed. Preview items are excluded from
Export Avatar FBX. They are for fitting attachment positions, not publishing
someone else's accessories as part of your avatar. Roblox's final character
scaling, deformation and lighting can differ from this rigid Blender preview.

## Caging: define regions, then guide the fit
Body Parts has moved to Caging. These are the same 15 face assignments used by
split export, so existing work is retained. Define head, torso, arms, hands,
legs and feet with the existing face/cut-edge tools. Region Colours and opacity
remain together. Include Loose Head Pieces can include eyes/tongue/teeth that
are loose components of the same Body mesh.

Fit uses the selected region(s) at frame 0. It preserves the official template's
vertex order, faces and UV loops; no remeshing, subdivision or UV replacement.
The initial fit uses corresponding body-part bounds in reference-bone frames,
then the outer region envelope and sampled edge/face clearance relaxation.
Clearance is a fraction of body height. Source body geometry/weights are not
edited. Fitted cage weights are transferred from nearby body triangles, limited
to four original deform bones per vertex, and converted back to rig rest space.
The cage then follows the rig rather than receiving object animation tracks.

Suggested workflow:
1. Define/check the 15 Body Parts face regions.
2. At neutral frame 0, put the 3D Cursor on the intended mouth/eye/neck position.
3. In Fit Guide Points, choose Mouth Center, Left Eye Center, Right Eye Center,
   or Neck Base and Set Landmark at 3D Cursor. Mirror Eyes can set both eyes from
   one side. Place targets on the body's surface, not inside an eyeball.
4. Preview Guided Fit for Head, another individual part, or All Parts.
5. For extra precision, select one vertex of a preview cage in Edit Mode, place
   the 3D Cursor at its intended body point, then Pair Cage Vertex with Cursor.
   Update Target changes the selected guide. Named head guides move the matching
   template eye/mouth/neck loops together, retaining their topology and UVs.
6. Refit after changing guides/regions/clearance. Orange/teal guide rings and
   connector lines show cage vs body targets while a preview is visible.
7. Inspect the wire cages from several views, especially eyes, mouth, fingers,
   crotch, armpits and folds. Sampled contacts needing review are shown in the
   panel. The checks are samples, not a proof of no intersections everywhere.
8. Apply Fitted Cages replaces the cage mesh data, binds it to the rig, and
   disables prior non-armature cage generator modifiers so they do not override
   the fit. A backup stores previous mesh/groups, parenting and modifier flags.
   Restore Previous Cages restores that state; newly created cages are removed.
   Discard Preview restores previous cage visibility without applying the fit.

Previews are excluded from export until applied. UV or topology edits to the
preview are rejected on Apply; move vertices only if refining manually. This is
a guided fitter, not a promise of a perfect automatic wrap or Roblox acceptance.
The all-part supplied-file test had unresolved lower-torso contacts that require
extra guides or manual adjustment. Sampled checks describe neutral frame 0;
inspect animation poses too. Roblox body cages may have intentional openings.

## Export Avatar
Use Export Avatar FBX; body parts, the bound rig, matching _Att/_OuterCage objects
and necessary parents are gathered automatically. Preview accessories/cages are
excluded. Current shape-key values are baked on temporary body copies. Only the
exported head receives Frame0/FrameN/RootFaceJoint; FACS mappings remain internal
settings on the rig. Pose names/gaps and legacy same-rig head mappings are kept.
The face root must be an immediate reference child of HeadBase when present,
otherwise Head. Its name can be arbitrary; Advanced provides an override within
that same branch. No guessed arbitrary-parent/common-ancestor fallback is used.

Torso and limb export materials now carry only base-colour image routes. Normal,
roughness, metallic and other shader-map links are removed on private copies;
the head retains its PBR maps. Geometric/custom mesh normals are preserved. Your
working materials/images are unchanged. With the supplied four-map/six-tile
UDIM setup in Single Image per Body Type mode, the result is nine images: four
for Head and one colour image for Torso/each limb, instead of 24.

Keep UVs, Move Tiles to 0–1, Atlas + Textures and Single Image per Body Type remain.
Classic Clothing cap UVs retain corrected template slots and source surface UVs.
Cage UVs are unrelated and remain unchanged. Rig/bone animation alone is written;
meshes, cages, attachments and helpers receive no direct animation actions.
Blender's default FBX exporter remains enabled and unchanged.

## Verification limits
Tests use background Blender 5.2.3 LTS and the supplied test.blend. Checks include
real catalog downloads/geometry/anchor alignment, marker parenting/mirroring,
shape reset/slide/presets, actual Blender Bezier-curve comparisons, loop pauses,
all 15 cage topology/UV/weight preservation, guide points, cage apply/restore,
material isolation, panel draw paths, ZIP lifecycle and FBX round-trips.
A rendered head/cage/real-fedora preview was visually inspected. Interactive
sidebar appearance and GPU marker overlays were not reviewed on a live screen.
No user's live session was controlled or original .blend file overwritten.
No Roblox Studio import, full Marketplace validation or layered-accessory
simulation was performed. See the separate verification report for exact results.

## Primary references
- https://create.roblox.com/docs/avatar/resources
- https://create.roblox.com/docs/avatar/character-bodies/specifications
- https://create.roblox.com/docs/art/characters/facial-animation/create-basic-heads
- https://devforum.roblox.com/t/creator-action-required-new-asset-delivery-api-endpoints-for-community-tools/3574403
- https://www.lucky3d.fr/auto-rig-pro/doc/faq.html
- https://dom.rojo.space/binary.html
- https://devforum.roblox.com/t/roblox-filemesh-format-specification/326114

The timestamped YouTube reference could not be loaded by the browsing tool;
ARP documentation and its installed marker implementation informed the workflow.
Official Roblox template geometry/data is credited to Roblox Corporation.

## 2.4.1 fixes
Open Cloud downloads now read the v1 response's singular `location` field,
while also accepting `locations` lists. Authenticated download parsing was
regression-tested with representative responses; no real API key was used.

## 2.4.2 preview follow timing
Jaw Follow, Eye Follow and other numeric follow settings use the same virtual
easing curve as the previewed bone transforms. For generated follow mechanisms,
the preview samples their evaluated neutral and target motion, then blends that
motion directly. This prevents a changing follow amount multiplying an already
eased jaw/eye animation and making the follow motion fall behind.
Only during preview, those helper constraints are bypassed; Stop, Esc, save,
frame changes and disabling the add-on restore their original states and channels.
Existing action keys, driver definitions and export behaviour are unchanged.

## 2.4.3 preview shortcut
Press Space or Esc during the face-pose preview to stop and restore the original
pose. The key press is consumed by the preview so Space does not start timeline
playback at the same time. The viewport banner shows both shortcuts.

## 2.4.4 FACS reference descriptions
The current pose now shows its Roblox description and additional pose-specific
notes beneath its animated reference. Text wraps to the sidebar width and is
bundled for offline use. Known required poses show a Marketplace note. Custom
pose names without an official reference do not receive an invented description.
Descriptions: Roblox Creator Documentation, CC BY 4.0, retrieved 2026-11-04.
Markdown/API markup converted to plain text; videos remain in the existing preview.
Source: https://create.roblox.com/docs/avatar/dynamic-heads/facs-poses-reference
License: https://creativecommons.org/licenses/by/4.0/
Full license: data/ROBLOX_DOCS_LICENSE.txt.

## Previous 2.4.5 cache (replaced in 2.5.0)
The pose name appears directly with its description. The redundant reference
button is removed. The source attribution and CC BY 4.0 license remain bundled.
All 50 official example animations are bundled as prepared 24-fps, up-to-256-pixel
frames. No downloads or background Blender decoding processes are needed for
these examples. An incremental warm-up loads them when the add-on starts;
a visible pose is prioritized if warm-up is still in progress.
All frames remain in memory until the add-on is disabled or Blender exits,
including across file changes. Switching among ready poses does no disk reads
and cannot evict an older pose. This increases ZIP size and memory usage.
The background test needed about 34 seconds for all 50 poses; incremental UI
warm-up may take longer. The visible pose gets priority during that time.
UI playback is time-based at 24 fps; an overloaded Blender UI can still drop
frames, and the initial startup warm-up is not guaranteed to be instantaneous.
Bundled images are resized/resampled derivatives of Roblox's official FACS
reference videos, licensed CC BY 4.0; see data/ROBLOX_DOCS_LICENSE.txt.

## 2.4.6 pose title, tooltip and full-text pop-up
The reference animation stays at the top. Beneath it, the pose name appears in
its own compact title strip with a Pose Mode icon and an info icon. Hover the name or info icon to
read the pose's official description and notes. Click either to open the full
text in a pop-up that stays open while you read; click outside or press Esc to
close it. The pop-up is pinned to the pose you clicked, so changing frames does
not replace its text. The panel title strip stays the same height for every
pose, with no reserved blank description area and no Roblox Reference button.

## 2.4.7 title icon
The pose title and information pop-up use Blender's POSE_HLT icon rather than
the person bust. Standard sidebar buttons and tooltip descriptions have no
per-item font-weight setting in Blender 5.2.3; no artificial bold characters
are substituted into pose names.

## 2.4.8 facial-expression icon
The title and description pop-up now use a custom monochrome face with brows,
eyes and a smiling mouth. This replaces the full-body Pose Mode symbol. The
icon is bundled locally, needs no download, and is released when disabled.

## 2.4.9 simple smiley
The pose title icon is a simple circle, two dot eyes and a curved smile. Native
icon pixels now use premultiplied alpha to prevent a pale square behind it.

## 2.5.0 changes
Bounded 32-MiB frame cache, persistent per-pose posters, current/next-frame
priority, and transparent backgrounds replace the large all-animation cache.

## 2.5.1 tongue guides and inactive-window performance
All three tongue references now retain their complete translucent teeth/guide
geometry. Their semi-transparency is reconstructed from the white-composited
source, with cleaned tongue edges, using the approved image treatment.
On Windows, the examples and viewport face-pose preview pause automatically
when this Blender process is not the foreground application, and resume without
jumping ahead. References stop loading and redrawing while inactive, checking
for focus at four times per second. Other platforms keep the previous focus
behaviour; no equivalent OS-specific focus detector is installed there.
Active reference animations now schedule updates at their 24-fps frame
boundaries and redraw only the visible reference sidebar areas when the frame
changes. Quick preload scheduling remains while required frames are missing.
This preserves resolution, animation frames and immediate cached pose posters.
The decoded reference pixel cache remains capped at 32 MiB; further reducing
that budget would evict more ready frames. Blender and GPU overhead are extra.

## 2.5.2 pause references while the playhead moves
The reference example remains still during timeline playback or scrubbing. After
frame changes stop, playback resumes after 0.2 seconds of inactivity, without
jumping ahead. Cached pose posters remain immediately available when scrubbing
between poses. Reference frame loading, prefetch and animation redraws are also
suspended during that interval. This affects the examples, not Blender's timeline
playback. The existing 32-MiB cache cap and inactive-window pause remain in place.

## 2.5.3 first-use references, Neutral and empty state
Reference metadata and pixel buffers no longer load when the add-on is enabled.
The reference timer and frame-change handler also start only when a reference
is first drawn in the FACS panel. The small title icon is independent of this
cache. An empty pose list shows a face graphic with “No FACS Poses Added” and a
short hint, without warming the reference cache. Neutral at frame 0 uses a
transparent static image extracted from the beginning of Roblox's JawDrop clip.
It has its own title and description and requires no animation redraw loop.
Unmapped frames and custom poses without official references have distinct
placeholder messages. Existing cache cap, timeline settling and focus pause stay.

## 2.5.4 pose-name redaction during playback
While timeline playback runs, the reference title shows an em dash instead of
the current pose name. Its information control is disabled until playback stops.
The normal title and tooltip return immediately afterward. Custom-pose headings
and already-open information pop-ups follow the same rule. Pose mappings,
timeline marker names and exported data are not altered.

## 2.5.5 playback title refresh and shorter empty message
The empty-state hint is now exactly “Add facial poses below”. Pose names are
covered by “-------” during playback, scrubbing and the brief playhead settling
interval. Explicit playback start/stop handlers refresh the title independently
of reference animation redraws. The last reference remains visible while frames
change, including unmapped frames. The normal title returns after settling.
Information controls and tooltips do not expose the covered pose name.
Lightweight title watchers attach when a nonempty FACS panel is opened; the
reference pixel cache is still loaded only when a reference is actually shown.
