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
2. A background thread grabs, at full resolution and up to 60 times a second, the part of the screen behind each 3D Viewport, using DXGI Desktop Duplication (the same API Windows screen sharing uses, so browser video such as YouTube shows up). Because Blender is hidden from capture, that is whatever is *behind* Blender. If Desktop Duplication is not available it falls back to GDI, which shows hardware-accelerated video as black.
3. That image is drawn over the viewport at the chosen opacity.

Because the window itself is untouched, there is no colour key, no pink fringe, and no click-through.

## Limitations

* **Windows 10 (2004) or newer only.**
* While it is on, Blender does not show up in screenshots, screen recordings or screen sharing (that is what step 1 does). Turn it off before recording.
* Only 3D Viewports in the main Blender window are see-through.
* HDR displays and rotated monitors fall back to GDI capture (video may be black there).
* If a browser video still goes black or freezes while Blender is maximised, the browser thinks it is hidden and has stopped drawing. See View sets Blender to 254/255 opacity (invisible) to avoid this; if your browser still does it, open `chrome://flags` (or `edge://flags`), set **Calculate window occlusion on Windows** to *Disabled*, and restart the browser.
* DRM-protected video (Netflix etc.) stays black, Windows masks it on purpose.

## License

GPL-3.0-or-later, same as the original GhostView. Original work © JR3DFUL.
