# ThunderTiel

## Updates (GitHub)

ThunderTiel checks this repository's version tags on GitHub when Blender starts
(repo name is in `ThunderTiel/updater.py`). The download icon after the
lock turns red when a newer version is there; click it, then **Update**, then restart Blender.

To publish a release: raise `version` in `bl_info`, commit and push to `main`, then push a tag
named like `v1.3.0` (`git tag v1.3.0 && git push origin v1.3.0`), or create a GitHub Release with
that tag. The repository must stay public so the add-on can download without a token.
