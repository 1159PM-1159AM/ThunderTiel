# ThunderTiel Project Memory

_Last updated: 2026-12-09 · Yamp_

## Project overview and repo

ThunderTiel is a Blender add-on, formerly See View and a fork of GhostView. It lets a 3D Viewport show the screen behind Blender.

- Repo: [1159PM-1159AM/ThunderTiel](https://github.com/1159PM-1159AM/ThunderTiel). It was renamed from Spider1642/See-view on 2026-12-01.
- Legacy layout: an add-on folder `ThunderTiel/` with `__init__.py`, `dda.py` and `icons/`. No `blender_manifest.toml` yet.
- Blender 5.2.3 on Windows. The user installs by copying the folder into the Blender addons directory.
- Repo history was rewritten on 2026-12-07 to one orphan commit, `ThunderTiel 1.0.2`. No LICENSE is in the repo, by Yamp's choice.

## Working rules and preferences

- Merge only when Yamp replies "เมิจ" to a merge request. Never merge on your own.
- Whenever the project memory changes, update `docs/PROJECT_MEMORY.md` in the repo too. Commit it directly to main, with no PR and no asking. Standing rule from 2026-12-09. Every other change still goes through a PR and needs "เมิจ".
- All changes go under the GitHub account 1159PM-1159AM. Standing rule from 2026-12-06. Author in `bl_info` is 1159PM.
- Commits use the author `1159PM-1159AM` (set in the clone's git config). PRs are opened from the linked account, Spider1642.
- Replies to Yamp are in Thai. Show the UI in the top bar on the right: toggle, 0-100% slider, lock.
- Yamp supplies his own bird icon images. The user has rejected several icon variants, so don't propose redesigns unasked.
- Review requests to Spider1642 fail, because Spider1642 is the PR author. The repo has no CI.

## Feature history and decisions

### Merged

- PR 15, bird icon: `icons/bird_on.png` and `bird_off.png`, 64x64.
- PR 16, logo flash on toggle: 1 s hold, 0.3 s fade, label "ThunderTiel : On/Off".
- PR 19 and 29, YouTube controls in the VIEW3D header, flush right. Seek slider, REW/PLAY/FF. Controlled by hidden PowerShell and SMTC.
- PR 23, Snipaste F1 helper: the key is swallowed and re-sent to Snipaste.
- PR 27, overlays off: clear and draw model depth ourselves.
- PR 28, multi-monitor: one DXGI duplicator per monitor.
- PR 30 and 32, skip: UIA Invoke first, then focus the browser and send Shift+N.
- PR 31, pin window: Windows Graphics Capture, per area.
- PR 33, new areas start see-through off.
- PR 34, hold-to-control: hold key (default Caps Lock) makes Blender click-through.
- PR 35, README rewrite, docs only.

### Dropped by Yamp, do not re-propose

- Dot-pattern see-through (PR 18).
- Browser extension, queue list, N-panel tab for YouTube.
- 10 s skip buttons (PR 20).
- Shorts next and previous via SMTC or arrow keys (PR 21 and 22).
- Tab pinning (`tabs.py`).
- YouTube Data API idea. It is metadata only, so Yamp dropped it on 2026-12-08.
- Media keys and keyboard hooks (PR 9).

### Approach

See-through works by excluding Blender from capture (`WDA_EXCLUDEFROMCAPTURE`). It captures the screen behind each 3D Viewport with DXGI Desktop Duplication, falling back to GDI. It draws the capture in `POST_VIEW` behind the models, using depth. Colour-key and whole-window alpha were rejected.

## Open items

- [ ] Hold-to-control (PR 34) has not been tried in Blender yet. Ask Yamp for feedback before building on it.
- [ ] Pin window: the FPS fix (GPU subregion copy) is untested.
- [ ] Updater needs a new GitHub version tag. The repo has no tags or releases since 2026-12-07.
- [x] Save the memory to Git: committed here as `docs/PROJECT_MEMORY.md` (PR 36, merged 2026-12-09).
- [x] Release zip with only the ThunderTiel folder: PR 38 (merged 2026-12-09) adds `.gitattributes` export-ignore (Source_Files, docs, README, dotfiles) and a workflow that attaches `ThunderTiel_v<ver>.zip` to each v* release. Before it, `ThunderTiel-1.0.1.zip` was GitHub's auto source zip of the whole repo.
- [x] Folders renamed by Yamp (2026-12-09): `docs` -> `.docs`, `Source_Files` -> `.Source_Files`. This file now lives at `.docs/PROJECT_MEMORY.md`. PR 39 (merged 2026-12-09) makes `.gitattributes` exclude every root entry except `ThunderTiel/`.
- [x] Final zip split (Yamp, 2026-12-09): release asset `ThunderTiel_v<ver>.zip` holds only `ThunderTiel/`; GitHub "Source code" zips hold the whole repo. PR 40 (merged 2026-12-09) deletes `.gitattributes`.
- [x] Media controls missing on Yamp's other PC (2026-12-14): PR 41 (merged 2026-12-14) adds an inline fallback and a timer re-hook when another add-on takes over the 3D Viewport header draw. Same PR: opacity + lock remembered in <Blender config>/thundertiel/settings.json, and Caps Lock is now a toggle instead of hold (Yamp's wish), flashing the bird logo "ThunderTiel See : On/Off" and showing a yellow frame on editors with see-through on while active.
- [x] See mode taskbar + mouse zones (2026-12-14): PR 42 (merged 2026-12-14). Full-screen YouTube clicked through Blender made Windows hide the taskbar; re-raising it every 0.2 s didn't work and made Blender lag, so the full-screen foreground window gets the `NonRudeHWND` property + `ITaskbarList2::MarkFullscreenWindow(FALSE)` once (property removed when See mode turns off). Clicks now go through Blender only while the mouse is inside a yellow frame; outside, Blender gets the mouse (30 ms check, not while a mouse button is held).
- Auto Pilot (PR 44, opened 2026-12-15, autopilot.py): toggle button after the opacity lock, op wm.thundertiel_autopilot, default Ctrl+Shift+Alt+P. Yamp rejected smooth 'animation' shots; wants hand-like moves: MMB-style orbit drags in all directions with pauses/wobble, wheel zoom in notches, Shift+MMB pans, occasional numpad snap, Outliner wheel scroll down/back up, fake right-click Object menu drawn as a picture (fakemenu.py, can't be clicked), drawn fake mouse cursor that follows every drag/pan/zoom (no real mouse events; changes only view rotation/distance/location, restores the original view on off) + SetThreadExecutionState display-required. Yamp's hard rule: Auto Pilot must never change the model/scene.
