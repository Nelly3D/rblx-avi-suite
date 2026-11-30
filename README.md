# Roblox Avatar Suite updates

Blender extension repository. In Blender: Preferences > Get Extensions > Repositories > + > Add Remote Repository, URL:

https://raw.githubusercontent.com/Nelly3D/rblx-avi-suite/main/index.json

To publish: update `src/` (bump `version` in `src/blender_manifest.toml`) and push to `main`. The workflow builds the ZIP, creates release `v<version>`, and updates `index.json`.
