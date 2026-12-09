/* One login, two people (7-Dec, T-28066, The Integral Approach). Faye asked for one
   login for her and Leor; Ziv on the call: one login with a switch at the top.

   The server draws this only for a client login whose workspace is in a switch group
   AND whose proxy maps the tce_person cookie to each person's own key. So the switch
   never chooses a workspace itself: it sets the cookie and reloads, and the proxy
   sends the other person's key, which is fenced to that person's workspace exactly
   as a separate login would be.

   It is a strip at the very top of the page that pushes everything down, never a
   layer over the page. While a take is still leaving the phone it refuses to switch,
   so a save is never sent under the other person's login. */
(function () {
  "use strict";

  var people = window.TCE_PERSONS;
  if (!Array.isArray(people) || people.length < 2) return;

  var COOKIE = "tce_person";
  var PENDING = "tce-recording-pending";
  var CAMERA = "tce-camera-active";
  // Set while a clip is being captured and cleared when it stops or the tab closes;
  // a flag older than two hours is a crashed tab, not a recording.
  var CAMERA_FRESH_MS = 2 * 3600 * 1000;

  function saveStillOwed() {
    try {
      var data = JSON.parse(localStorage.getItem(PENDING) || "null") || {};
      var clips = data.clips || {};
      var sessions = data.sessions || {};
      var owed = Object.keys(sessions).length > 0;
      Object.keys(clips).forEach(function (id) { if (clips[id] && clips[id].stopped) owed = true; });
      return owed;
    } catch (e) {
      return false;
    }
  }

  function cameraRunning() {
    try {
      var at = Number(localStorage.getItem(CAMERA) || 0);
      return at > 0 && Date.now() - at < CAMERA_FRESH_MS;
    } catch (e) {
      return false;
    }
  }

  function home() {
    // The person's own Today: a topic or script open now belongs to the other
    // workspace and would not open for them. Relative, so it stays under a /tce mount.
    return window.location.pathname.indexOf("/tce/") === 0 ? "/tce/today" : "/today";
  }

  function choose(person, status) {
    if (person.current) return;
    if (cameraRunning()) {
      status.textContent = "Stop the recording first, then switch.";
      return;
    }
    if (saveStillOwed()) {
      status.textContent = "A take is still saving. Switch when it says saved.";
      return;
    }
    var secure = window.location.protocol === "https:" ? "; Secure" : "";
    document.cookie = COOKIE + "=" + encodeURIComponent(person.slug) +
      "; Path=/; Max-Age=31536000; SameSite=Lax" + secure;
    status.textContent = "Opening " + person.label + "...";
    window.location.assign(home());
  }

  function draw() {
    if (document.getElementById("personSwitch")) return;
    var bar = document.createElement("nav");
    bar.id = "personSwitch";
    bar.className = "person-switch";
    bar.setAttribute("aria-label", "Whose content");

    var label = document.createElement("span");
    label.className = "person-switch-label";
    label.textContent = "Content for";
    bar.appendChild(label);

    var group = document.createElement("div");
    group.className = "person-switch-group";
    bar.appendChild(group);

    var status = document.createElement("span");
    status.className = "person-switch-status";
    status.setAttribute("role", "status");

    people.forEach(function (person) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "person-switch-option";
      button.dataset.person = person.slug;
      button.textContent = person.label;
      button.setAttribute("aria-pressed", person.current ? "true" : "false");
      if (person.current) button.setAttribute("aria-current", "true");
      button.addEventListener("click", function () { choose(person, status); });
      group.appendChild(button);
    });
    bar.appendChild(status);

    document.body.insertBefore(bar, document.body.firstChild);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", draw, { once: true });
  else draw();
})();
