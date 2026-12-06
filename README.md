# ThunderTiel

## Updates (Google Drive)

ThunderTiel checks the release folder on Google Drive when Blender starts
(folder id is in `ThunderTiel/updater.py`). The download icon after the
lock turns red when a newer version is there; click it, then **Update**, then restart Blender.

To publish a release: raise `version` in `bl_info`, zip the `ThunderTiel/` folder and upload it
to the Drive folder named like `ThunderTiel_v1.2.0.zip` (the folder must stay "Anyone with the link").
A Spider Tools style `versions.json` (`[{"filename", "file_id", "version"}]`) in the folder also works.

## Screenshots while ThunderTiel is on

Blender is hidden from screen capture while the see-through mode is on. Pressing the
screenshot hotkey set in the add-on preferences (default **F1**, Snipaste's default) pauses the
backdrop for a moment and lets the screenshot tool capture Blender as you see it. The key is
held back about 0.15 s, then passed on to the tool. Only that hotkey is watched.
