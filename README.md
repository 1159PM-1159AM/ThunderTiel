# See View

See View is a Blender extension that makes **only the 3D Viewport** see-through, so you can model on top of reference material (an image, a browser, a video) sitting behind the Blender window. Menus, panels, the Outliner and the Properties editor stay fully opaque, and Blender keeps working exactly as normal: clicks never pass through to the window behind.

It is a fork of [GhostView](https://github.com/JR3DFUL/ghostview) by JR3DFUL, which made the *whole* Blender window semi-transparent.

## Install

Copy this folder (named `see_view`) into `%APPDATA%\Blender Foundation\Blender\<version>\scripts\addons\`, then enable **See View** in Preferences → Add-ons.

## Usage

* **Top bar, top right** (same place as GhostView): ghost button to turn it on/off, opacity slider (10 to 100%), lock button.
* Shortcut `Ctrl+Alt+Shift+H` toggles it.
* Lower opacity = more of what's behind Blender shows through the viewport.

## How it works

The real window is never made transparent. Instead:

1. The Blender window is hidden from screen capture (`SetWindowDisplayAffinity` with `WDA_EXCLUDEFROMCAPTURE`).
2. About 30 times a second, See View grabs the part of the screen behind each 3D Viewport. Because Blender is hidden from capture, that is whatever is *behind* Blender.
3. That image is drawn over the viewport at the chosen opacity.

Because the window itself is untouched, there is no colour key, no pink fringe, and no click-through.

## Limitations

* **Windows 10 (2004) or newer only.**
* While it is on, Blender does not show up in screenshots, screen recordings or screen sharing (that is what step 1 does). Turn it off before recording.
* The backdrop is captured at half resolution, so it is slightly soft.
* Only 3D Viewports in the main Blender window are see-through.

## License

GPL-3.0-or-later, same as the original GhostView. Original work © JR3DFUL.
