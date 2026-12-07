# ThunderTiel

## YouTube remote (N panel > YouTube)

The 3D Viewport sidebar has a **YouTube** tab with previous / play-pause / next / stop,
the current song with a progress bar, and the next songs in the queue (click one to play it).

To see the song and the queue, load the small browser extension once:

1. In Blender, YouTube tab > **Open Extension Folder** (or find `ThunderTiel/youtube_extension` in the add-on folder).
2. In Chrome or Edge open `chrome://extensions` (`edge://extensions`), turn on **Developer mode**, click **Load unpacked** and pick that folder.
3. Reload the YouTube Music / YouTube tab.

The extension talks only to Blender on `127.0.0.1:47811`. Without it the buttons send
Windows media keys instead (no song info or queue).
