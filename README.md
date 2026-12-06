# ThunderTiel

## Updates (Google Drive)

ThunderTiel checks the release folder on Google Drive when Blender starts
(folder id is in `ThunderTiel/updater.py`). The download icon in front of the
bird turns red when a newer version is there; click it, then **Update**, then restart Blender.

To publish a release: raise `version` in `bl_info`, zip the `ThunderTiel/` folder and upload it
to the Drive folder named like `ThunderTiel_v1.2.0.zip` (the folder must stay "Anyone with the link").
A Spider Tools style `versions.json` (`[{"filename", "file_id", "version"}]`) in the folder also works.
