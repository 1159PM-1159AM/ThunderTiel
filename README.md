# See View

See View is a Blender extension that makes **only the 3D Viewport background** see-through, so you can model on top of reference material (an image, a browser, a video) sitting behind the Blender window. The menus, panels, Outliner, Properties editor, timeline and the objects drawn in the viewport all stay fully opaque.

It is a fork of [GhostView](https://github.com/JR3DFUL/ghostview) by JR3DFUL, which made the *whole* Blender window semi-transparent.

## How it works

1. The 3D View theme background is switched to a single "key" colour (magenta, `#FF00FF`).
2. The Blender window is turned into a Windows layered window with that colour as its transparency key (`LWA_COLORKEY`), so every magenta pixel becomes a hole you can see through.
3. Turning it off puts your original theme background back. The original is also saved in the add-on preferences, so it is restored even if Blender was closed while the effect was on.

## Usage

* Ghost button in the **3D Viewport header** turns the effect on/off, the lock button prevents accidental toggles.
* Shortcut `Ctrl+Alt+Shift+H` while the mouse is over a 3D Viewport.
* Use **Solid** or **Wireframe** shading with the viewport background set to **Theme** (the default). A warning icon appears in the header if it is not.

## Limitations

* **Windows only.** macOS and Linux do not offer per-colour window transparency that an add-on can reach, so the button does nothing there.
* Clicks on the transparent background pass through to the window behind it (this is how Windows treats colour-keyed pixels). Click on objects, or turn the effect off, to select or navigate on empty space.
* Anything else in the viewport that is exactly magenta (e.g. missing-texture pink in Texture colour mode) also becomes transparent.
* Anti-aliased grid lines and edges may show a thin pink fringe against the transparent area.

## License

GPL-3.0-or-later, same as the original GhostView. Original work © JR3DFUL.
