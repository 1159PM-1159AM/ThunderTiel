// Reads the player and queue on YouTube Music / YouTube and runs Blender's commands.
(() => {
  const MUSIC = location.hostname === "music.youtube.com";
  const $ = (sel, root = document) => root.querySelector(sel);
  const txt = (el) => (el ? el.textContent.trim().replace(/\s+/g, " ") : "");
  const video = () => $("video");

  // YouTube without a playlist: the "Up next" suggestions on the right.
  const RELATED = "ytd-watch-next-secondary-results-renderer yt-lockup-view-model";
  const relatedLink = (el) => $("a.ytLockupMetadataViewModelTitle", el);

  function queueItems() {
    if (MUSIC) return [...document.querySelectorAll("ytmusic-player-queue ytmusic-player-queue-item")];
    const list = [...document.querySelectorAll("ytd-playlist-panel-renderer#playlist ytd-playlist-panel-video-renderer")];
    if (list.length) return list;
    // single videos only: playlists show "24 videos" instead of a length
    return [...document.querySelectorAll(RELATED)].filter((el) =>
      (relatedLink(el)?.getAttribute("href") || "").startsWith("/watch?v=") &&
      /^\d+(:\d\d)+$/.test(txt($(".ytBadgeShapeText", el))));
  }

  function itemInfo(el) {
    if (MUSIC)
      return { title: txt($(".song-title", el)), artist: txt($(".byline", el)), duration: txt($(".duration", el)) };
    if (el.tagName === "YT-LOCKUP-VIEW-MODEL")
      return { title: txt(relatedLink(el)), artist: txt($(".ytContentMetadataViewModelMetadataRow", el)),
               duration: txt($(".ytBadgeShapeText", el)) };
    return { title: txt($("#video-title", el)), artist: txt($("#byline", el)),
             duration: txt($("ytd-thumbnail-overlay-time-status-renderer #text, badge-shape", el)) };
  }

  function readState() {
    const v = video();
    const items = queueItems();
    let current = items.findIndex((el) =>
      el.hasAttribute("selected") ||
      (MUSIC && (el.getAttribute("play-button-state") || "default") !== "default"));
    const queue = items.map(itemInfo);
    let title, artist;
    if (MUSIC) {
      title = txt($("ytmusic-player-bar .title"));
      artist = txt($("ytmusic-player-bar .byline")).split(" • ")[0];
    } else {
      title = txt($("ytd-watch-metadata h1")) || document.title.replace(/ - YouTube$/, "");
      artist = txt($("ytd-watch-metadata ytd-channel-name a"));
    }
    return {
      site: MUSIC ? "music" : "youtube",
      title, artist, queue, current,
      playing: !!(v && !v.paused && !v.ended),
      time: v ? Math.floor(v.currentTime) : 0,
      duration: v && isFinite(v.duration) ? Math.floor(v.duration) : 0,
    };
  }

  function click(sel) {
    const el = $(sel);
    if (el) el.click();
    return !!el;
  }

  function run(cmd) {
    const v = video();
    switch (cmd.action) {
      case "play_pause":
        if (v) v.paused ? v.play() : v.pause();
        break;
      case "stop":
        if (v) { v.pause(); v.currentTime = 0; }
        break;
      case "next":
        MUSIC ? click("ytmusic-player-bar .next-button") : click(".ytp-next-button");
        break;
      case "prev":
        MUSIC ? click("ytmusic-player-bar .previous-button") : (click(".ytp-prev-button") || (v && (v.currentTime = 0)));
        break;
      case "play_index": {
        const el = queueItems()[cmd.index];
        if (!el) break;
        const target = MUSIC
          ? $("ytmusic-play-button-renderer", el) || $(".song-title", el)
          : $("a#wc-endpoint", el) || relatedLink(el) || el;
        target.click();
        break;
      }
    }
  }

  let busy = false;
  function report() {
    if (busy || !video()) return; // only pages with a player
    busy = true;
    try {
      chrome.runtime.sendMessage({ type: "state", state: readState() }, (cmds) => {
        busy = false;
        if (chrome.runtime.lastError || !Array.isArray(cmds)) return;
        cmds.forEach(run);
        if (cmds.length) setTimeout(report, 300); // show the result quickly
      });
    } catch (e) {
      busy = false; // extension was reloaded; this old script stops talking
    }
  }

  setInterval(report, 1000);
})();
