# Roblox Avatar Bundle Tool 4.3

## Install

Tested with Blender 5.2.1 LTS. Disable the previous Roblox Controls version, restart Blender, then install roblox_avatar_bundle_tool_4.3.0.zip through Preferences > Add-ons > Install from Disk. Open the Roblox Avatar Bundle Tool tab in the 3D View sidebar. The internal package remains roblox_controls.

The supplied FACS 1.16.2 tools are bundled in this tab, including pose lists, Frame properties, reordering, markers and previews. An already enabled standalone FACS installation is reused.

Roblox Avatar Bundle Tool - test.blend contains the prepared armature test with its 103 original bones. DynamicHead has Deform enabled as requested. Your original supplied file is unchanged. Earlier generated rigs need removal and regeneration to receive all changes; save a copy first. Conversion of old control animation to changed foot controls is not provided.

## Map and generate

Select the armature. Standard R15 body names are detected automatically; supported Advanced R15 torso, clavicle, finger and toe additions are used when present. Missing required bones produce an error identifying names to check or create.

Facial tabs start empty. No facial detection runs until you click Detect and Map Bones. Body names are still mapped automatically. Face Map works in Pose Mode and Edit Mode:

1. Detect and Map Bones detects facial roles from names such as Jaw_DEF. Explicitly running this button resets manual roles to name-based detection.
2. Group tabs only filter. Adjacent selection buttons select the group's bones. All then Unassigned occupy separate groups on the top row, each with its adjacent selector. Bone names are plain native list rows.
3. Select bones in the viewport or Ctrl/Shift-click list names. Choose a group and its relevant role, then Assign Selected. Unassign Selected clears roles, including Jaw.
4. Mapping status distinguishes automatic, manual and unassigned points. Tab changes never re-detect. General Controls explicitly gives ordinary controls to ears, nostrils or other points. Unassigned bones receive no generated controls.

Assign upper/lower lip groups and the two corners. Any number of lip points is supported; ordering is spatial and a center is identified only when present near the midpoint. Review ambiguous points. There is no additional LowerLipCenter master; individual lower-lip controls remain. Each lip and cheek retains adjustable Jaw Follow, decreasing toward lower-lip corners. Eyelids have adjustable Eye Follow.

Generate Controls keeps everything inside the selected armature, separates controls from hidden mechanisms, and preserves original names, parents and rest structure.

## Animation

Transfer Body and Transfer Face are independent toggles, both OFF by default. With both off, the original action and source setup are archived and restored by Remove Generated Controls; they do not play underneath the new controls.

Body transfer uses FK. Both regions key only existing source key times, not every frame. Ordinary FK curves retain original keys, handles and interpolation when direct transfer is valid. Constrained, driven or NLA motion is evaluated at existing key times; between-key facial or constrained motion can differ. Driver-only motion without keys is not densely baked. Sampled transfer is checked and unsupported results are reported.

When transferring one region, the other keeps its sampled motion on original bones with its generated output constraints muted. Enable both toggles to animate both regions through controls. Source actions are not rewritten.

## Controls

- Limbs default to IK unless body animation transfers into FK. Selecting a limb shows its switch and blend slider only. Shapes shrink smoothly while blending and disappear at the opposite endpoint.
- Torso controls use incremental spine names. The global Master drives the original Root and moves the entire rig, including IK goals. LegRoot uses LowerTorso’s tail as its pivot and points back toward the pelvis, like the supplied ARP c_root.x control. Rotating it swings the pelvis and leg roots while the upper spine remains independent. Redundant root/first-spine handles are hidden mechanisms. Translating the pelvis can still move the connected upper-spine attachment; original connections remain preserved. Arm pole handles sit behind elbows; hidden targets preserve each original limb’s bend plane so neutral IK does not twist the arms. Generation checks limb-neutral error and rejects a visibly altered result; knee poles follow foot rotation.
- Translate Roll.leg on local Z to roll forward on the toe tip or backward on the heel. Foot and toes roll together. Heel/tip pivots are hidden mechanics. Ball.leg bends the foot with the toe planted; toe shapes sit at the tail.
- Finger curl handles follow their finger bases and use chevron shapes. Every segment receives the same curl angle around one consistent anatomical hinge axis per finger, converted into each bone’s local frame to accommodate different rolls. Thumbs bend toward the palm. Scale local Y below 1 to curl or above 1 to extend in either IK or FK.
- Mapped facial controls include eyebrow masters and points, shared/individual eyes, eye offsets, eyelids, jaw, lips, cheeks and tongue. Key Facial Pose keys facial controls and follow influences only.

Isolate Control Bones starts enabled and isolates only control collections. Isolate and Show Original Bones use fixed labels and pressed states; Show Original Bones is disabled while isolated. Shape Size and Edit Control Shape sit below them. Each shape has its own editable mesh; Finish Shape Editing returns to the rig.

## FACS poses

Select the generated rig and its body/head mesh. Configure the mesh Frame properties using the FACS list, then Generate FACS Poses. The mesh association is remembered while selecting rig controls.

The 50 named pose rules use descriptions from the official Roblox reference:
https://create.roblox.com/docs/avatar/dynamic-heads/facs-poses-reference

Facial control keys are created at the configured Frame slots plus Neutral. The previous action is preserved and existing body curves are retained. Adjust Pose Strength, Jaw Angle and Eye Angle, then review and refine for the character's geometry and weights. Generated poses are editable starting poses, not guaranteed final expressions on every mesh.

Missing required controls are reported and affected poses skipped. Unsupported slots receive neutral keys, and their Frame mappings are removed from the selected mesh and matching export parts bound to the same rig. This prevents adjacent-pose interpolation being advertised as an unsupported expression. Re-add a mapping after adding the required controls. The FACS report also flags vertices with more than four deformation-bone weights. Nose-wrinkle poses need side-named nose/nostril bones mapped as General Controls. Unweighted or nondeforming bones are reported but their control poses are still generated.

The example generates 48 named poses plus Neutral; two nose-wrinkle poses lack nose bones. Its original eyebrows have no matching weights. A separate weighted test copy verified left/right inner and outer brow deformation without movement of the opposite brow. Your original mesh was not modified.

The bundled previews remain available; website descriptions were used as the reference. LipsTogether is a corrective for JawDrop and should be evaluated with jaw opening.

## Bone Pose Tweaks

Below Generate FACS Poses, Bone Pose Tweaks contains two separate tools for selected facial controls. Blend to Default opens a live Reset Amount slider: 0% keeps the captured transforms and 100% gives zero location/rotation and scale 1. Amplify Transforms opens a live Strength slider: 100% keeps the captured transforms and higher values exaggerate offsets from neutral. Each tool captures its own starting transforms, so dragging does not compound changes. Apply commits the preview; Cancel restores it. Undo is supported. Key the facial pose afterwards if you want to save the change into animation. Unselected bones and facial follow properties are not changed.

## Edit, remove and export

Edit Original Rig exposes source bones. Adjust them in Edit Mode, then Finish Rig Editing; leaving Edit Mode also triggers an update while the add-on is enabled. Rebuilds retain control actions, numeric properties and edited shapes. The chosen bone display style (for example B-Bone or Octahedral) is retained after finishing/rebuilding. Rest edits naturally change animation appearance. Keep required body names/hierarchy and generated control names stable.

Remove Generated Controls removes generated bones, constraints and drivers and restores the original setup. Save before removing or rebuilding a rig with control animation.

Tongue scale channels are unlocked. Connected bones can stretch by scaling, but cannot independently translate their heads away from the parent tail. No original connections are removed automatically.

Generated paired controls use Blender-compatible .L/.R suffixes; original bone names stay unchanged. Remove and regenerate older control rigs to adopt this naming. Save a copy first; old control animation is not automatically renamed for the new controls.

Deform is not required for a bone to follow controls; it is required to deform weighted vertices. Original flags are preserved and all generated bones have Deform disabled.

For FBX enable Only Deform Bones, disable Add Leaf Bones and bake control animation. Blender includes nondeforming ancestors needed by deforming descendants. The supplied rig's export/import check retained all 103 original bones and hierarchy, excluded generated bones and matched sampled animation. Roblox upload validation was not performed.

Checks cover R15 variants, mapping, visibility, feet, sparse transfer, FACS, weighted brows, rest edits, removal, export and standalone FACS coexistence.
