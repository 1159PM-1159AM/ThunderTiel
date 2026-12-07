// Relays each tab's player state to Blender (127.0.0.1:47811) and hands Blender's
// commands back to that tab. Fetching from here avoids the page's CORS rules.
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || msg.type !== "state" || !sender.tab) return;
  fetch("http://127.0.0.1:47811/state", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tab: sender.tab.id, state: msg.state }),
  })
    .then((r) => r.json())
    .then((d) => sendResponse(d.commands || []))
    .catch(() => sendResponse([])); // Blender closed or add-on off
  return true; // async sendResponse
});
