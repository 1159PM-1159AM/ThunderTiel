# ThunderTiel

A Blender add-on (Windows only) that makes the background of the 3D Viewport and the Image Editor / UV Editor see-through, so you can see the screen behind Blender, such as a reference image or a YouTube video, while your models stay solid. It also adds media controls to the 3D Viewport header.

## Requirements

- Windows 10 version 2004 or newer, or Windows 11
- Blender 5.2 or newer

## Installation

1. Download `ThunderTiel_v<version>.zip` from the latest [Release](https://github.com/1159PM-1159AM/ThunderTiel/releases/latest), unzip it, and copy the `ThunderTiel` folder (the one containing `__init__.py`) into
   `%APPDATA%\Blender Foundation\Blender\5.2\scripts\addons\`
2. Open Blender, go to **Edit > Preferences > Add-ons**, and enable **ThunderTiel**.

## How to use

The controls sit in a frame at the right end of the Top Bar.

| Control | What it does |
|---|---|
| Bird icon | Turns see-through mode on or off (default shortcut **Ctrl+Shift+Alt+H**) |
| Arrow ▸ / ◂ | Shows or hides the other controls |
| % slider | Viewport opacity, 0-100% (lower shows more of the screen behind; default 60%) |
| Cube icon | Keeps models fully solid, or lets them fade with the background |
| Lock icon | Locks the opacity slider so it can't be changed by accident |
| Update icon | Checks for and installs a new version from Google Drive (turns red when one is available) |

- **Bird icon:** when on, it shows a light bird with its eye open; when off, a grey bird with its eye closed. Each time you toggle, the logo and "ThunderTiel : On/Off" appear briefly in the bottom-right corner of the viewport, then fade out.
- **Pin a window:** while see-through mode is on, each 3D Viewport header has a pin button (left of the media controls), and each Image Editor header has one next to the bird button. Each area has its own pin, so one viewport can show YouTube, another PureRef, and another the normal see-through view. Pick any open window from its list, such as a YouTube browser window (fullscreen works too) or PureRef, and the see-through view shows only that window: ThunderTiel captures that window's own image (Windows Graphics Capture), so other windows on top of it don't show, and the rest of the viewport keeps Blender's own background. Pick **Unpin** to see everything again in that area. The pinned window must stay open and not minimised (it shows where it really is on screen, so move or resize it to place it). On Windows 10 a yellow frame may appear around the pinned window while it is captured; Windows 11 hides it. The pin lasts until you unpin, close that window, or restart Blender.
- **Control the window behind (toggle):** while see-through mode is on and Blender is in front, press **Caps Lock** once and the mouse goes through Blender to the window behind it, so you can click, scroll, drag or type there (for example pause YouTube or pan in PureRef). If the area under the mouse has a pinned window, the clicks go to that pinned window, even if other windows cover it. Press Caps Lock again (wherever the focus is) and Blender takes the clicks and the focus back. Each press flashes the bird logo with "ThunderTiel See : On" or "Off", and while it is on every 3D Viewport and Image Editor with see-through on gets a yellow frame. To use another key, click the key button in **Preferences > Add-ons > ThunderTiel** and press any key (Esc cancels); the X button turns it off. The chosen key no longer reaches Blender while ThunderTiel is on.
- **Per-area toggle:** while see-through mode is on, each 3D Viewport and Image Editor header gets a small bird button that turns see-through on or off for that area only. Areas and windows you open after turning ThunderTiel on start with see-through off; click their bird button to turn it on.
- **Shortcuts and Quick Favorites:** right-click the bird button, the cube button, or a media button and choose **Assign Shortcut** to set your own key, or **Add to Quick Favorites** to reach it from the Q menu.

## Main features

- **See-through viewport:** captures the screen behind Blender at 60 fps and draws it behind your models. It uses DXGI Desktop Duplication, so hardware-accelerated video such as YouTube shows up; if that is not available it falls back to GDI.
- **Works in every shading mode:** models stay solid in Solid, Material Preview and Rendered mode, even with overlays turned off, and when you orbit the view.
- **Multiple monitors:** each viewport shows the screen behind it on whichever monitor it is on, including viewports that span two monitors.
- **Image Editor / UV Editor:** see-through works here too. With models kept solid, the image (or the empty UV grid) stays opaque and only the area around it is see-through. Floating editor windows are supported.
- **Media controls:** at the right of the 3D Viewport header, just before the visibility / gizmo / overlay / shading buttons: a timeline bar you can drag to seek, with the clip title scrolling inside it, the current time, and Previous / Play-Pause / Next buttons. They control browsers such as Chrome, Edge and Firefox through Windows media controls, with nothing extra to install. Next and Previous also work on a single YouTube video (Next goes to the top "Up next" video, Previous starts the video over) and on YouTube Shorts; for these ThunderTiel briefly brings the browser to the front, presses YouTube's own button, then gives the focus back to Blender. While "Loading..." shows, the buttons are greyed out. Hide the controls with **Preferences > Add-ons > ThunderTiel > Show in 3D Viewport Header** (under Media Controls).
- **Snipaste screenshots (F1):** while see-through mode is on, Blender is hidden from screen capture. ThunderTiel catches F1, shows Blender to the capture for a moment, then passes F1 on to Snipaste, so your screenshot includes Blender. When see-through mode is off, F1 works as usual.

## Good to know

- While see-through mode is on, Blender does not appear in screenshots or screen sharing (except Snipaste F1 captures, described above).
