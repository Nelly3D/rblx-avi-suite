# Quick Blender check

    tests/blender/run.sh /tmp/4claude.blend -- --absent some.removed_op --present some.kept_op

- Copy the test .blend to /tmp first: the first read from /mnt/project-files takes ~50 s, a local copy ~4 s.
- Loads the add-on from `src/`, marks the avatar rig, draws every add-on sidebar panel
  (sub-panels open) and checks every drawn button's operator and property exists.
- Never saves the .blend. Exits 0 on pass, 1 on fail; hard limit 120 s.
- This is the baseline check. Feature-specific tests (export, a user's click path) still go on top.
- `tests/` is outside `src/`, so it is not shipped in the add-on ZIP.
