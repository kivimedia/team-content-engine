/* Service worker for the editorial workspace.
 *
 * Two jobs: receive a push and show it, and (10-Dec-2026) carry on sending a recorded
 * take when no TCE page is open. There is deliberately no offline caching here. A
 * stale cached shell that silently serves yesterday's topics would be worse than a
 * page that fails honestly, and the studio already owns the offline story for the one
 * thing that must survive a dead connection - recording chunks, which go to IndexedDB
 * from recording.js.
 */

/* Carrying a take on with no TCE page open (10-Dec-2026, T-28457). Ziv's 9-Dec takes
 * sat on his phone for a day because only an open TCE page sent them: "I expect it to
 * not need me to be on that page". recording-resume.js copies what is owed into the
 * IndexedDB below and, when he leaves TCE, asks the browser for a Background Sync
 * (Chrome on Android; iPhone has none). The browser wakes this worker when the phone
 * has a connection, and it sends exactly what the page would: the pieces still on the
 * phone, the clip's close, the take set's hand-over. Every one of those server steps is
 * safe to repeat.
 *
 * - A TCE page that is showing is in charge (it is faster and keeps the screen on), so
 *   the worker sends nothing then. Both use the same Web Lock, so they never overlap.
 * - The browser gives one wake-up about three minutes. The worker stops after
 *   BUDGET_MS and asks for another wake-up while there is more to send; a failure is
 *   left to the browser's own retry, which waits longer each time.
 * - The site sits behind a password box. The worker reaches it while the browser still
 *   holds that sign-in; when it does not (the browser was closed for a while), the
 *   server answers 401, nothing is lost, and he gets a "tap to send" notification when
 *   notifications are on.
 * - What it finished goes on a "done" list the page reads, so it is never sent again.
 */
var OWED_DB = "tce-recording-owed";
var PIECES_DB = "tce-recording-v1";
var SEND_LOCK = "tce-recording-pending";
var SYNC_TAG = "tce-upload";
var BUDGET_MS = 150000;
var SEND_TIMEOUT_MS = 120000;
var LOCK_WAIT_MS = 60000;

function openDb(name, upgrade) {
  return new Promise(function (resolve, reject) {
    var request = indexedDB.open(name, 1);
    request.onupgradeneeded = function () { upgrade(request.result); };
    request.onsuccess = function () { resolve(request.result); };
    request.onerror = function () { reject(request.error); };
  });
}

function owedStore(mode, work) {
  return openDb(OWED_DB, function (db) { db.createObjectStore("kv"); }).then(function (db) {
    return new Promise(function (resolve, reject) {
      var tx = db.transaction("kv", mode);
      var out = work(tx.objectStore("kv"));
      tx.oncomplete = function () { db.close(); resolve(out && out.result); };
      tx.onerror = function () { db.close(); reject(tx.error); };
    });
  });
}

function piecesStore(mode, work) {
  return openDb(PIECES_DB, function (db) {
    db.createObjectStore("chunks", { keyPath: "key" }).createIndex("clip", "clipId", { unique: false });
  }).then(function (db) {
    return new Promise(function (resolve, reject) {
      var tx = db.transaction("chunks", mode);
      var out = work(tx.objectStore("chunks"));
      tx.oncomplete = function () { db.close(); resolve(out && out.result); };
      tx.onerror = function () { db.close(); reject(tx.error); };
    });
  });
}

function apiBase() {
  // The worker's scope carries the /tce prefix when the app is mounted there.
  return new URL(self.registration.scope).pathname.replace(/\/$/, "") + "/api/v1/production";
}

async function api(path, options) {
  var controller = new AbortController();
  var timer = setTimeout(function () { controller.abort(); }, SEND_TIMEOUT_MS);
  try {
    var response = await fetch(apiBase() + path, Object.assign(
      { credentials: "same-origin", signal: controller.signal }, options || {}));
    var data = await response.json().catch(function () { return {}; });
    if (!response.ok) {
      var error = new Error(data.detail || "Request failed with " + response.status);
      error.status = response.status;
      throw error;
    }
    return data;
  } finally {
    clearTimeout(timer);
  }
}

function jsonPost(body) {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

// Off the owed list, onto the done list the page reads.
async function markDone(pending, done) {
  done.clips.forEach(function (id) { delete pending.clips[id]; });
  done.sessions.forEach(function (id) { delete pending.sessions[id]; });
  await owedStore("readwrite", function (store) {
    store.put(pending, "pending");
    store.put(done, "done");
  });
}

// Sends one stopped clip. False when the time ran out before it was all out.
async function sendClip(entry, deadline) {
  var pieces = (await piecesStore("readonly", function (store) {
    return store.index("clip").getAll(entry.clipId);
  })) || [];
  pieces.sort(function (a, b) { return a.sequence - b.sequence; });
  for (var i = 0; i < pieces.length; i += 1) {
    var piece = pieces[i];
    if (piece.uploaded) continue;
    if (Date.now() > deadline) return false;
    await api("/recording-clips/" + piece.clipId + "/chunks/" + piece.sequence, {
      method: "PUT", body: piece.blob,
      headers: { "Content-Type": piece.blob.type || "application/octet-stream", "X-Chunk-Sha256": piece.sha256 },
    });
    piece.uploaded = true;
    await piecesStore("readwrite", function (store) { store.put(piece); });
  }
  var closed;
  try {
    closed = await api("/recording-clips/" + entry.clipId + "/finish", jsonPost({
      active_duration_s: entry.activeSeconds || 0, take_markers: entry.takeMarkers || [],
    }));
  } catch (error) {
    // 11-Dec-2026 (T-28628), as recording-resume.js: the server lost a piece's file and
    // says so. Once, every piece the phone holds goes again before the clip is given up.
    var gone = /not on the server/.test(String(error.message || ""));
    if (error.status === 422 && gone && !entry.resent
        && pieces.some(function (row) { return row.uploaded; })) {
      await piecesStore("readwrite", function (store) {
        pieces.forEach(function (row) { row.uploaded = false; store.put(row); });
      });
      error.resend = true;
      throw error;
    }
    // Refused for good: the phone's copy is let go, or a later page takes the pieces for
    // a take left mid-recording and asks the server about the same clip again.
    if (error.status === 422 || error.status === 404) {
      await piecesStore("readwrite", function (store) {
        pieces.forEach(function (row) { store.delete(row.key); });
      }).catch(function () {});
    }
    throw error;
  }
  await piecesStore("readwrite", function (store) {
    pieces.forEach(function (row) { store.delete(row.key); });
  });
  return (closed && closed.clip) || true;
}

// recording-resume.js: a take left mid-recording goes for editing only while its take set
// is open and it is longer than a false start.
var OPEN_TAKE_SET = ["draft", "recording", "finalizing"];
var FALSE_START_S = 20;

// One wake-up's worth of sending. Says why it stopped: "done", "time", "refused", "error".
async function sendOwed(deadline) {
  var pending = (await owedStore("readonly", function (store) { return store.get("pending"); }))
    || { clips: {}, sessions: {} };
  pending.clips = pending.clips || {};
  pending.sessions = pending.sessions || {};
  var done = (await owedStore("readonly", function (store) { return store.get("done"); }))
    || { clips: [], sessions: [] };
  var clips = Object.values(pending.clips).filter(function (clip) {
    return clip.stopped && done.clips.indexOf(clip.clipId) < 0;
  });
  var sessions = Object.values(pending.sessions).filter(function (intent) {
    return done.sessions.indexOf(intent.sessionId) < 0;
  });
  var handed = 0;
  for (var i = 0; i < clips.length; i += 1) {
    try {
      var sent = await sendClip(clips[i], deadline);
      if (!sent) return { why: "time", handed: handed };
      // A left clip with no note of its take set: the server's answer names it.
      if (clips[i].left && !clips[i].sessionId && sent.session_id && !pending.sessions[sent.session_id]) {
        pending.sessions[sent.session_id] = { sessionId: sent.session_id, left: true, at: Date.now() };
        sessions.push(pending.sessions[sent.session_id]);
      }
    } catch (error) {
      if (error.status === 401 || error.status === 403) return { why: "refused", handed: handed };
      if (error.resend) {
        // Asked again on the next wake-up, with every piece the phone still holds.
        pending.clips[clips[i].clipId] = Object.assign({}, pending.clips[clips[i].clipId], { resent: true });
        await owedStore("readwrite", function (store) { store.put(pending, "pending"); });
        return { why: "error", handed: handed };
      }
      // Refused for good (the page shows "did not arrive" for the same answer): the
      // rest of the take still goes for editing.
      if (error.status !== 422 && error.status !== 404) return { why: "error", handed: handed };
    }
    done.clips.push(clips[i].clipId);
    await markDone(pending, done);
  }
  for (var j = 0; j < sessions.length; j += 1) {
    var intent = sessions[j];
    var waiting = Object.values(pending.clips).some(function (clip) {
      return clip.stopped && clip.sessionId === intent.sessionId;
    });
    if (waiting) continue;
    try {
      var session = (await api("/recording-sessions/" + intent.sessionId)).session || {};
      var ready = (session.clips || []).filter(function (clip) { return clip.status === "ready"; })
        .sort(function (a, b) { return a.position - b.position; });
      var seconds = ready.reduce(function (sum, clip) { return sum + Number(clip.duration_s || 0); }, 0);
      var leftAside = intent.left
        && (OPEN_TAKE_SET.indexOf(session.status) < 0 || seconds < FALSE_START_S);
      if (ready.length && !leftAside) {
        await api("/recording-sessions/" + intent.sessionId + "/finish",
          jsonPost({ selected_clip_ids: ready.map(function (clip) { return clip.id; }) }));
        handed += 1;
      }
    } catch (error) {
      if (error.status === 401 || error.status === 403) return { why: "refused", handed: handed };
      return { why: "error", handed: handed };
    }
    done.sessions.push(intent.sessionId);
    await markDone(pending, done);
  }
  return { why: "done", handed: handed };
}

async function pageInCharge() {
  var list = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  return list.some(function (client) {
    return client.url.indexOf(self.registration.scope) === 0 && client.visibilityState === "visible";
  });
}

function tellHim(title, body) {
  if (!self.Notification || self.Notification.permission !== "granted") return Promise.resolve();
  return self.registration.showNotification(title, { body: body, tag: "tce-upload", data: { path: "/today" } });
}

async function carryOn(lastChance) {
  if (await pageInCharge()) return;
  var deadline = Date.now() + BUDGET_MS;
  var result;
  if (self.navigator.locks) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, LOCK_WAIT_MS);
    try {
      result = await self.navigator.locks.request(SEND_LOCK, { signal: controller.signal }, function () {
        clearTimeout(timer);
        return sendOwed(deadline);
      });
    } catch (error) {
      if (error.name !== "AbortError") throw error;
      // A TCE page is still finishing its last piece: come back after this wake-up.
      result = { why: "time", handed: 0 };
    }
  } else {
    result = await sendOwed(deadline);
  }
  if (result.why === "refused") {
    await tellHim("Your take is still on this phone", "Open TCE to send it.");
    return;
  }
  if (result.why === "time") {
    // More to send: another wake-up right after this one.
    await self.registration.sync.register(SYNC_TAG);
    return;
  }
  if (result.why === "error") {
    if (lastChance) await tellHim("Your take is still on this phone", "Open TCE to send it.");
    // The browser tries again later, waiting longer each time.
    throw new Error("The take could not be sent yet");
  }
  if (result.handed && !(await pageInCharge())) {
    await tellHim("Your take is saved", "It is on its way to editing.");
  }
}

self.addEventListener("sync", function (event) {
  if (event.tag !== SYNC_TAG) return;
  event.waitUntil(carryOn(event.lastChance));
});

self.addEventListener("install", function () {
  // Take over immediately rather than waiting for every tab to close. There is
  // one user with one phone; a worker stuck "waiting" just means no buzz.
  self.skipWaiting();
});

self.addEventListener("activate", function (event) {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", function (event) {
  var payload = { title: "TCE", body: "Something finished.", path: "/today" };
  if (event.data) {
    try {
      payload = Object.assign(payload, event.data.json());
    } catch (e) {
      payload.body = event.data.text() || payload.body;
    }
  }
  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      // One tag per kind, so a second script finishing replaces the first
      // instead of stacking four identical banners on his lock screen.
      tag: payload.kind || "tce",
      renotify: true,
      data: { path: payload.path || "/today" },
      badge: undefined,
      icon: undefined
    })
  );
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var path = (event.notification.data && event.notification.data.path) || "/today";
  // The worker is registered at the app root, so its scope already carries the
  // /tce prefix when the app is mounted there.
  var target = new URL(path.replace(/^\//, ""), self.registration.scope).href;

  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (list) {
      for (var i = 0; i < list.length; i++) {
        // Reuse the tab he already has open rather than piling up windows.
        if (list[i].url.indexOf(self.registration.scope) === 0 && "focus" in list[i]) {
          list[i].navigate(target);
          return list[i].focus();
        }
      }
      if (self.clients.openWindow) return self.clients.openWindow(target);
    })
  );
});
