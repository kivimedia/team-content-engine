/* The editorial workspace.
 *
 * One page, real URLs, six surfaces: Today, Topics, This week, the topic room,
 * the script workshop and the Library. `/record` stays the separate studio and
 * is linked, never absorbed - it is the one screen that must not grow.
 *
 * Conventions, all borrowed from recording.js so the two pages behave alike:
 *
 *   - No framework, no build step. Template literals into innerHTML, with every
 *     interpolated value through `esc`. User content is never concatenated raw.
 *   - Every long operation says what is happening right now. There are no bare
 *     spinners in this file; `working()` always takes a sentence.
 *   - Nothing is applied because the page felt like it. A change is proposed,
 *     shown as a before/after, and written only when he taps the accept button.
 */
(function () {
  "use strict";

  var prefix = window.location.pathname.indexOf("/tce/") === 0 ? "/tce" : "";
  if (!window.TCE_SCOPED && location.hash === "#editorial" && /\/today\/?$/.test(location.pathname)) {
    location.replace(prefix + "/dashboard" + location.search + location.hash);
    return;
  }
  var apiV1 = prefix + "/api/v1";

  var $ = function (id) { return document.getElementById(id); };

  var state = {
    watchedCutRefs: Object.create(null),
    route: null,
    params: {},
    today: null,
    topics: null,
    turnedDown: null,  // his own ideas the checks turned down, under Best matches
    ideaDraft: { line: "", story: "" },  // what he is typing in Add my own idea
    ideaRun: null,     // the idea he added last: checking, saved, turned_down, waiting or failed
    painted: null,     // the page now drawn from a finished read (B8): "topics", "room:<id>"...
    topicFilter: "best",
    lengthFilters: { topics: [], week: [] },
    topicLimit: 30,
    catFilter: "all",
    week: null,
    weekGrowth: null,
    room: null,
    roomVoice: null,   // what the voice call changed on this topic, in the room's panel
    workshop: null,
    workshopTab: "outline",
    library: null,
    watchedSent: {},    // 1-Dec: videos already told to TCE as watched, this page
    libraryTally: null, // 1-Dec: how many videos are on each of the four steps
    libraryFilter: "todo",
    pending: null,     // a change set awaiting his yes or no
    thread: null,      // the open conversation
    talkMode: "discuss",
    talkTimer: null,
    talkContext: null, // {type, id, label} for the current page
    notifyConfig: null
  };

  // The conversation footer markup, captured before anything replaces it. The
  // review sheet reuses the same shell with different controls, so it has to be
  // able to put this back.
  var TALK_FOOTER = null;

  // ----------------------------------------------------------------- utils

  function esc(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  /* Client workspaces retain the older evidence tags. Owner ideas have one
     initiating source, separate from their subject and supporting citations. */
  function sourceTag(tags) {
    if (!tags || !tags.length) return "";
    return '<span class="tag is-src">From ' + esc(tags.join(" + ")) + "</span>";
  }

  var CLIENT_CATS = [["all", "All"], ["calls", "Calls"], ["code", "Code"], ["news", "AI news"]];
  var OWNER_CATS = [["all", "All ideas"], ["calls", "From my calls"],
                    ["builds", "From my builds"], ["news", "From the news"]];

  function ownerSource(item) {
    return !!item && Object.prototype.hasOwnProperty.call(item, "source_category");
  }

  function sourceIdentity(item) {
    if (!ownerSource(item)) {
      return sourceTag(item.source_tags)
           + (item.lane_label ? '<span class="tag is-lane">' + esc(item.lane_label) + "</span>" : "");
    }
    var fallback = "Source to review";
    var tags = item.source_tags || [];
    if (tags.length === 1 && tags[0] === "Your idea") fallback = "Your idea";
    else if (tags.length === 1 && tags[0] === "Clip") fallback = "From a clip";
    else if (tags.length === 1 && tags[0] === "Story") fallback = "From a story";
    var html = '<span class="tag is-src">' + esc(item.source_category_label || fallback) + "</span>";
    if (item.topic_shape_label) html += '<span class="tag is-shape">' + esc(item.topic_shape_label) + "</span>";
    if (item.news_kind === "ai") html += '<span class="tag is-news-kind">AI news</span>';
    else if (item.news_kind === "software") html += '<span class="tag is-news-kind">Software news</span>';
    else if (item.news_kind === "other") html += '<span class="tag is-news-kind">Tool news</span>';
    else if (item.news_kind === "unknown") html += '<span class="tag is-news-kind">News to classify</span>';
    return html;
  }

  function solutionIdentity(item) {
    if (!ownerSource(item) || !item.solution_label) return "";
    return '<p class="solution-line"><strong>Solution: </strong>' + esc(item.solution_label) + "</p>";
  }

  function suggestedTitle(item) {
    if (!ownerSource(item) || !item.suggested_title || item.suggested_title === item.title) return "";
    return '<p class="title-suggestion"><strong>Suggested title: </strong>' + esc(item.suggested_title) + "</p>";
  }

  function catMatch(item, key) {
    if (ownerSource(item)) {
      if (key === "all") return true;
      return item.source_category === (key === "code" ? "builds" : key);
    }
    // 23-Oct: a lane-tab workspace (Connie) filters its week by her lanes.
    if (window.TCE_LANE_TABS && key !== "all") return item.lane === key;
    var tags = item.source_tags || [];
    if (key === "calls") return tags.indexOf("Fathom call") !== -1;
    if (key === "code") return tags.indexOf("Code") !== -1;
    if (key === "news") return item.lane === "ai_news" || tags.indexOf("AI news") !== -1;
    return true;
  }

  function catChips(items) {
    if (!items || !items.length) return "";
    var html = '<div class="chips" role="group" aria-label="Filter by kind of idea">';
    var cats = items.some(ownerSource) ? OWNER_CATS
             : (window.TCE_LANE_TABS ? [["all", "All"]].concat(window.TCE_LANE_TABS) : CLIENT_CATS);
    cats.forEach(function (c) {
      var pressed = c[0] === state.catFilter || (c[0] === "builds" && state.catFilter === "code");
      html += '<button class="chip" type="button" data-catfilter="' + c[0] + '" aria-pressed="'
           + (pressed ? "true" : "false") + '">' + c[1] + "</button>";
    });
    return html + "</div>";
  }

  function catList(items, empty) {
    var selected = state.route === "week" ? state.lengthFilters.week : [];
    var shown = (items || []).filter(function (i) {
      return catMatch(i, state.catFilter) && (!selected.length || selected.indexOf(i.video_length || i.video_format) >= 0);
    });
    if (!shown.length) return '<p class="section-hint">' + empty + "</p>";
    return shown;
  }

  function toast(message, bad, ms) {
    var existing = document.querySelector(".toast");
    if (existing) existing.remove();
    var node = document.createElement("div");
    node.className = "toast" + (bad ? " is-bad" : "");
    node.setAttribute("role", "status");
    node.textContent = message;
    document.body.appendChild(node);
    setTimeout(function () { if (node.parentNode) node.remove(); }, ms || 4600);
    return node;
  }

  /* FastAPI sends `detail` as a string for plain errors and as an object for
   * ours, which carries the sentence a human should read plus the newer state
   * on a conflict. Both shapes have to end up as something worth showing. */
  function errorText(payload, status) {
    var detail = payload && payload.detail;
    if (Array.isArray(detail)) return detail.map(d => [d?.loc?.at(-1),d?.msg].filter(Boolean).join(" · ")).filter(Boolean).join(". ") || "Check the details and retry.";
    if (typeof detail?.message==="string" && detail.message) return detail.message;
    if (typeof detail === "string" && detail) return detail;
    if (status === 401 || status === 403) return "This workspace refused the request.";
    if (status === 503) return "The engine is not available right now.";
    if (status === 502 || status === 504) return "TCE did not answer in time. It may be restarting.";
    return "Something went wrong (" + status + ").";
  }

  /* 13-Nov (T-21112): Today on his phone painted the browser's raw "Failed to
   * fetch". TCE had sent the first answer; the phone lost it on the way (a
   * mobile connection drops, or the phone sleeps mid-load) and the page gave up
   * after one try. A read is safe to repeat, so a GET now tries three times, and
   * a stalled one is cut after GET_TIMEOUT_MS instead of spinning for ever.
   * Writes are never repeated here: a POST that lost its answer may have landed. */
  var GET_RETRY_WAITS = [0, 1500, 4000];
  var GET_TIMEOUT_MS = 30000;
  var RETRY_STATUS = { 502: true, 503: true, 504: true };

  function networkError(cause) {
    var error = new Error("The connection to TCE dropped while this was loading.");
    error.network = true;
    error.cause = cause;
    return error;
  }

  function waitMs(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }

  // Waits ms or, when the browser knows it is offline, until it is back (10 s at most).
  function waitForConnection(ms) {
    if (navigator.onLine !== false) return waitMs(ms);
    return new Promise(function (resolve) {
      var timer = null;
      var done = function () {
        window.removeEventListener("online", done);
        clearTimeout(timer);
        resolve();
      };
      timer = setTimeout(done, Math.max(ms, 10000));
      window.addEventListener("online", done);
    });
  }

  // One request, body included. The time limit covers reading the body too,
  // because that is where the 13-Nov answer was lost.
  async function fetchOnce(url, init, timeoutMs) {
    var controller = (timeoutMs && typeof AbortController === "function") ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, timeoutMs) : null;
    var req = controller ? Object.assign({}, init, { signal: controller.signal }) : init;
    try {
      var response = await fetch(url, req);
      var text = await response.text();
      return { response: response, text: text };
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  // Says on the loading line what is happening, so a retry never looks frozen.
  function showRetry(attempt, total) {
    var line = document.querySelector("#view .working");
    if (line) line.textContent = "Connection dropped, trying again (" + attempt + " of " + total + ")";
  }

  async function api(path, options) {
    var opts = options || {};
    var init = { method: opts.method || "GET", credentials: "same-origin", headers: {} };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    var isRead = init.method === "GET" && opts.retry !== false;
    var waits = isRead ? GET_RETRY_WAITS : [0];
    var got = null;
    var lastError = null;
    for (var i = 0; i < waits.length; i++) {
      if (i) {
        showRetry(i + 1, waits.length);
        await waitForConnection(waits[i]);
      }
      try {
        got = await fetchOnce(apiV1 + path, init, isRead ? GET_TIMEOUT_MS : (opts.timeoutMs || 180000));
      } catch (e) {
        got = null;
        lastError = e;
        continue;
      }
      if (isRead && RETRY_STATUS[got.response.status] && i < waits.length - 1) continue;
      break;
    }
    if (!got) throw networkError(lastError);
    var response = got.response;
    var payload = null;
    var text = got.text;
    if (text) { try { payload = JSON.parse(text); } catch (e) { payload = null; } }
    if (!response.ok) {
      var error = new Error(errorText(payload, response.status));
      error.status = response.status;
      error.detail = payload && payload.detail;
      throw error;
    }
    return payload;
  }

  function working(sentence) {
    return '<p class="working">' + esc(sentence) + "</p>";
  }

  function plural(n, one, many) { return n === 1 ? one : (many || one + "s"); }

  function clock(seconds) {
    if (seconds === null || seconds === undefined) return "";
    var total = Math.round(seconds);
    return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
  }

  function when(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return "";
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  // ---------------------------------------------------------------- routing

  var ROUTES = [
    { name: "today",    pattern: /^\/today\/?$/,               title: "Today" },
    { name: "topics",   pattern: /^\/topics\/?$/,              title: "Topics" },
    { name: "week",     pattern: /^\/week\/?$/,                title: "This week" },
    // 26-Nov (T-25210): the hook library, picked for the week beside its topics.
    { name: "hooks",    pattern: /^\/hooks\/?$/,               title: "Hooks" },
    // 27-Nov (T-26074): trends on a page of their own: see what it is, say yes or no.
    { name: "trends",   pattern: /^\/trends\/?$/,              title: "Trends" },
    { name: "library",  pattern: /^\/library\/?$/,             title: "Library" },
    // 3-Oct: the rules Jennifer learned from his notes, each with its source video.
    { name: "rules",    pattern: /^\/library\/rules\/?$/,      title: "Jennifer's rules" },
    { name: "settings", pattern: /^\/settings\/?$/,            title: "Settings" },
    // 8-Dec (T-28067): the Connect Hootsuite link; Settings, opened at that card.
    { name: "settings", pattern: /^\/hootsuite\/?$/,           title: "Settings" },
    { name: "room",     pattern: /^\/topics\/([0-9a-f-]{36})\/?$/, title: "Topic" },
    { name: "workshop", pattern: /^\/scripts\/([0-9a-f-]{36})\/?$/, title: "Script" },
    // 1-Oct: the notes sheet of one video, over its Library.
    { name: "talk",     pattern: /^\/library\/([0-9a-f-]{36})\/talk\/?$/, title: "Library" }
  ];

  ROUTES.push({ name: "make", pattern: /^\/make\/?$/, title: "Make one video" });

  function parse() {
    var path = window.location.pathname;
    if (prefix && path.indexOf(prefix) === 0) path = path.slice(prefix.length) || "/";
    for (var i = 0; i < ROUTES.length; i++) {
      var match = path.match(ROUTES[i].pattern);
      if (match) return { name: ROUTES[i].name, title: ROUTES[i].title, id: match[1] || null };
    }
    return { name: "today", title: "Today", id: null };
  }

  function go(path, replace) {
    /* The studio is a different page, not one of this shell's routes. Pushing
       it would change the URL and then re-render Today, because `parse` has no
       pattern for /record - the address bar would say one thing and the screen
       another. Anything outside the shell gets a real navigation. */
    if (path.indexOf("/record") === 0) {
      window.location.href = prefix + path;
      return;
    }
    var full = prefix + path;
    if (replace) window.history.replaceState({}, "", full);
    else window.history.pushState({}, "", full);
    takeFilterFromUrl();
    render();
  }

  /* A link can name the list it opens: Today's "being edited" card goes to
     /library?filter=editing, the list it counted (28-Sep), not to Everything.
     Read when the page is reached (a tap, Back, or the link opened directly),
     not on every render, so a chip tapped afterwards still changes the list. */
  function takeFilterFromUrl() {
    var query = new URLSearchParams(window.location.search);
    var name = parse().name;
    if (!noLengths() && (name === "topics" || name === "week")) {
      var requested = (query.get("video_formats") || "").split(",");
      state.lengthFilters[name] = Object.keys(lengths).filter(function (key) { return requested.indexOf(key) >= 0; });
    }
    var wanted = query.get("filter");
    if (!wanted) return;
    if (name === "library") state.libraryFilter = wanted;
    else if (name === "topics") state.topicFilter = wanted;
  }

  function setChrome(route) {
    $("pageTitle").textContent = route.title;
    var nav = $("bottomNav");
    var active = { today: "today", topics: "topics", week: "week", library: "library",
                   room: "topics", workshop: "week", talk: "library", rules: "library",
                   hooks: "hooks", trends: "trends" }[route.name];
    Array.prototype.forEach.call(nav.querySelectorAll("a"), function (a) {
      if (a.dataset.route === active) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
  }

  function status(text) { $("pageStatus").textContent = text; }

  // ------------------------------------------------------------------ Today

  function newsProgressPanel(data) {
    if (!data || (!data.enabled && !data.unavailable)) return "";
    if (data.unavailable) return '<section class="news-progress"><h2>AI news</h2>'
      + '<p>Could not read news progress. Refresh to try again.</p></section>';
    var mix = data.mix || {};
    var count = mix.published_originals || 0;
    var share = count ? Math.round(mix.share * 100) + "%" : "No published videos yet";
    var html = '<section class="news-progress" aria-label="AI news progress">';
    html += '<div class="news-progress-head"><div><p class="kicker">Your content mix</p>'
      + '<h2>AI news: aim for about 1 in 4 videos</h2></div>'
      + '<strong class="news-share">' + esc(share) + '</strong></div>';
    html += '<p>' + (mix.ai_news_originals || 0) + " of " + count
      + " original videos in the last " + data.window_days + " days. "
      + "Posting the same video on several platforms counts once.</p>";
    if (mix.unclassified_news) html += '<p class="notice">' + mix.unclassified_news
      + " older news videos still need an AI or software label.</p>";
    html += '<p class="section-hint">' + data.ready_to_record
      + " AI news briefs ready. Recording owner: " + esc(data.recording_owner) + ".</p>";
    var choices = (data.queue || []).filter(function (q) {
      return q.category === "ai" && q.state !== "recorded";
    }).slice(0, 4);
    if (!choices.length) html += '<p>No AI news brief is ready yet. The next news run checks sources,'
      + ' judges relevance and prepares qualifying stories for recording.</p>';
    choices.forEach(function (q) {
      html += '<article class="news-progress-item"><div><strong>' + esc(q.title) + '</strong>'
        + '<p>' + esc(q.next_action) + '</p>';
      if (q.reason) html += '<p class="section-hint">' + esc(q.reason) + '</p>';
      if (q.deadline) html += '<p class="section-hint">Review by '
        + esc(new Date(q.deadline).toLocaleDateString()) + '</p>';
      html += '</div>';
      if (q.candidate_id) html += '<button class="btn" type="button" data-go="/topics/'
        + esc(q.candidate_id) + '">' + (q.state === "ready_to_record" ? "Open brief" : "Review topic")
        + '</button>';
      html += '</article>';
    });
    return html + '</section>';
  }

  function creatorHome() {
    return '<div class="page creator-home" id="creatorHome"><section class="creator-desk" aria-labelledby="createTitle">'
      + '<h1 id="createTitle">Record a video</h1>'
      + '<a class="btn primary hooks-entry make-entry" href="make" data-go="/make">Make one video</a>'
      + '<div id="creatorScript">' + working("Finding your next script") + '</div>'
      + '<a class="btn quiet" href="trends" data-go="/trends">Ready-to-read scripts</a>'
      + '<a class="creator-solo" href="' + prefix + '/record/solo">Record without a script</a></section>'
      + '<a class="creator-book" href="' + prefix + '/book"><span class="book-mark" aria-hidden="true">&#128214;</span>'
      + '<strong>Review my book</strong><span class="creator-arrow" aria-hidden="true">&#8250;</span></a>'
      + '<details class="workflow-summary creator-details" id="productionDetails"><summary>Production details</summary>'
      + '<div id="creatorDetails">' + working("Reading your week") + '</div>'
      + '<div id="todayConversation"></div><a class="desk-operator" href="' + prefix + '/dashboard">Operator dashboard</a>'
      + '</details></div>';
  }

  async function refreshTodayDetails(target, data, owner) {
    var results = await Promise.all([
      window.TCE_SCOPED ? null : api("/news/workflow").catch(function (e) { return e.status === 403 ? null : { unavailable: true }; }),
      voiceActivity(), api("/editorial/notifications/config").catch(function () { return null; })
    ]);
    if (!target.isConnected || state.route !== "today") return;
    state.notifyConfig = results[2];
    target.innerHTML = todayDetails(data, results[0], results[1], owner);
  }

  function todayDetails(data, newsProgress, voiceItems, owner) {
    var week = data.week || {};
    var counts = data.attention || {};
    var action = data.next_action || {};
    var primary = week.primary || [];

    var html = '<div class="page">';
    if (!owner) {
      html += '<div class="page-head"><p class="kicker">Editorial workspace</p><h1>Today</h1>'
        + '<p class="lede">Your next useful action.</p></div>';
    }

    if (!(data.worker || {}).online && (data.worker || {}).detail) {
      html += '<p class="notice">' + esc(data.worker.detail) + "</p>";
    }

    // Home already offers the first script to a client who may record without one (17-Dec).
    if (action.key !== "record" || (!owner && !window.TCE_SOLO)) {
      html += '<button class="next-action" type="button" data-go="' + esc(action.href || "/topics") + '">'
        + "<strong>" + esc(action.label || "Choose this week's topics") + "</strong>"
        + "<span>" + esc(action.detail || "") + "</span></button>";
    }

    html += '<div class="counts">';
    html += countCard(counts.waiting, "need a decision", "/topics");
    // 14-Dec (James, new-client test): "0 scripts ready" beside topics marked "Script
    // written". It counts the scripts in this week's list only, so it says so.
    html += countCard(counts.scripts_ready, "scripts ready this week", "/week");
    html += countCard(counts.editing, "being edited", "/library?filter=editing");
    html += countCard(counts.pending_reviews, "changes to review", "/topics");
    html += "</div>";

    // Offered right under the counts, where the waiting is: a script takes
    // minutes and today it finishes on a page he is not looking at.
    html += notifyRow(state.notifyConfig);

    // What the voice agent changed, right where he lands after a call.
    html += voicePanel(voiceItems);
    var progressHtml = newsProgressPanel(newsProgress);

    html += "<h2>This week's recording list</h2>";
    if (!primary.length) {
      html += '<div class="empty"><strong>Nothing chosen yet</strong>'
            + "Pick the topics worth recording and they appear here, in order.</div>";
      html += '<div class="actions"><button class="btn primary" type="button" data-go="/topics">Choose this week\'s topics</button></div>';
    } else {
      html += '<p class="section-hint">' + esc(week.mix || "") + "</p>";
      html += catChips(primary);
      var shownToday = catList(primary, "Nothing in this week's list matches that.");
      if (typeof shownToday === "string") html += shownToday;
      else {
        html += '<div class="card-list">';
        shownToday.forEach(function (item) {
          html += weekCard(item, primary.indexOf(item), false);
        });
        html += "</div>";
      }
      var readyFirst = primary.filter(toFilmNow)[0];
      if (!owner && readyFirst) {
        html += '<div class="actions"><a class="btn primary" href="' + prefix
             + "/record?candidate=" + esc(readyFirst.candidate_id)
             + '">Start recording</a></div>';
      }
    }
    html += "</div>";
    if (progressHtml) html += '<details class="workflow-summary"><summary>Source mix and publication progress</summary>' + progressHtml + '</details>';
    return html;
  }

  /* 17-Dec (Ziv, showing the app to two clients): "on Home you can just press and start
     recording, with a script or without one". The first script ready to film, then the
     camera alone. */
  function clientRecordNow(primary) {
    var first = (primary || []).filter(toFilmNow)[0];
    return '<section class="creator-desk client-record"><p class="record-now">Record a video</p>'
      + (first ? '<h2>' + esc(first.title) + '</h2>' + recordingLength(first)
          + '<a class="creator-primary" href="' + prefix + '/record?candidate=' + encodeURIComponent(first.candidate_id)
          + '"><span aria-hidden="true"></span>Record this script</a>' : "")
      + '<a class="creator-solo' + (first ? "" : " creator-primary") + '" href="' + prefix
      + '/record/solo">Record without a script</a></section>';
  }

  async function renderToday() {
    var view = $("view");
    var owner = !window.TCE_SCOPED;
    var expanded = !!($("productionDetails") && $("productionDetails").open);
    view.innerHTML = owner ? creatorHome() : '<div><div class="page">' + working("Reading your week") + "</div></div>";
    var shell = view.firstElementChild;
    var data;
    try {
      data = await api("/editorial/today");
    } catch (error) {
      if (!shell.isConnected) return;
      if (!owner) throw error;
      paintLoadError({ name: "today" }, error, $("creatorScript"));
      $("creatorDetails").textContent = "Weekly details are unavailable until the connection returns.";
      return;
    }
    if (!shell.isConnected) return;
    state.today = data;
    var counts = data.attention || {};
    if (!owner) {
      await refreshTodayDetails(shell, data, false);
      // 17-Dec: a client who may record without a script starts from Home, with or without one.
      if (window.TCE_SOLO && shell.isConnected) shell.insertAdjacentHTML("afterbegin", clientRecordNow((data.week || {}).primary));
      if (window.TCE_STUDIO_PILOT && shell.isConnected) shell.insertAdjacentHTML("afterbegin", '<a class="btn primary make-entry" href="make" data-go="/make">Make one video</a>');
      if (shell.isConnected) status(counts.waiting + " " + plural(counts.waiting, "idea") + " waiting");
      return;
    }

    var ready = ((data.week || {}).primary || []).filter(toFilmNow);
    /* 1-Dec (QC call), Ziv: "most of the time I go to today and click the record this.
       So it should prioritize in the queue stuff that you need to finalize a video over
       new stuff". A video sent back to be finished comes before any new script, here
       and in the batch. One still being joined to its first part cannot be opened. */
    var unfinished = (data.continuing || []).filter(function (c) { return !c.building; });
    var first = ready[0];
    var slot = $("creatorScript");
    /* 2-Dec (call with Doni), Ziv: "it should tell me, hey, record this now, and it
       should mention somehow that this is a completion of a task I already did ... am
       I recording something from scratch or am I continuing something ... the
       priority is complete stuff". One item, named as finishing or new. */
    if (unfinished.length) {
      var rest = unfinished[0];
      slot.innerHTML = recordNow(true, rest, unfinished.length - 1, ready.length)
        + '<h2>' + esc(rest.title) + '</h2>'
        + recordingLength(rest)
        + (rest.continuity_note ? '<p class="creator-resume">Match the original: ' + esc(rest.continuity_note) + '</p>' : "")
        + (rest.repeat_line ? '<p class="creator-resume">Starts again from: "' + esc(rest.repeat_line) + '"</p>' : "")
        + '<a class="creator-primary" href="' + prefix + '/record?continue='
        + encodeURIComponent(rest.continue_upload_id) + '"><span aria-hidden="true"></span>Finish recording</a>';
      if (unfinished.length + ready.length >= 2) addBatchPicker(slot, unfinished, ready);
    } else if (first) {
      slot.innerHTML = recordNow(false, first, 0, ready.length - 1)
        + '<h2>' + esc(first.title) + '</h2>'
        + recordingLength(first)
        + '<a class="creator-primary" href="' + prefix + '/record?candidate='
        + encodeURIComponent(first.candidate_id) + '"><span aria-hidden="true"></span>Record this script</a>';
      if (ready.length >= 2) addBatchPicker(slot, [], ready);
    } else {
      slot.innerHTML = '<p class="creator-empty">No scripts ready to film.</p>';
      shell.querySelector(".creator-solo").classList.add("creator-primary");
    }
    status("Creator home");
    var details = $("productionDetails");
    var target = $("creatorDetails");
    var loaded = false;
    function showDetails() {
      if (!details.open || loaded) return;
      loaded = true;
      target.innerHTML = working("Reading production details");
      refreshTodayDetails(target, data, true);
    }
    details.addEventListener("toggle", showDetails);
    details.open = expanded || details.open;
    showDetails();
  }

  /* The head of the Record card: "Record this now", then what kind of job it is, so he
     knows before he presses whether he is finishing a video or starting one. */
  function recordNow(finishing, item, moreToFinish, moreNew) {
    var html = '<p class="record-now">Record this now</p>';
    if (finishing && item.full_retake) {
      html += '<p class="task-type task-finish" data-task-type="finish"><b>Finishing a video you started</b>'
        + '<span>You recorded this one before. This time it is a full retake from the top.</span></p>';
    } else if (finishing) {
      var done = [];
      if (item.recorded_s) done.push("the first " + clock(item.recorded_s));
      var day = when(item.first_recorded_at);
      var said = "You already recorded " + (done.length ? done[0] : "the first part")
        + (day ? " on " + day : "") + ".";
      var lines = item.lines_total && item.resume_index && item.resume_index < item.lines_total
        ? " You pick up at line " + (item.resume_index + 1) + " of " + item.lines_total + "." : "";
      html += '<p class="task-type task-finish" data-task-type="finish"><b>Finishing a video you started</b>'
        + '<span>' + esc(said + lines) + '</span></p>';
    } else {
      html += '<p class="task-type task-new" data-task-type="new"><b>New video, from scratch</b>'
        + '<span>Nothing recorded for this one yet. You start at the opening.</span></p>';
    }
    var after = [];
    if (moreToFinish > 0) after.push(moreToFinish + " more to finish");
    if (moreNew > 0) after.push(moreNew + " new " + plural(moreNew, "script"));
    if (after.length) html += '<p class="record-after">After this: ' + esc(after.join(", then ")) + '.</p>';
    return html;
  }

  /* 1-Dec (QC call), Ziv: "Instead of start two videos ... This should say start a batch",
     and Angel asked "can it already include the unfinished videos, the batch? So it will
     be as priority" - "yes". Videos to finish come first, ticked; then new scripts. A
     batch keeps him in the recording page from one video to the next (recording.js). */
  function addBatchPicker(slot, unfinished, ready) {
    var items = unfinished.concat(ready);
    var rows = unfinished.map(function (c) {
      return { id: c.candidate_id, title: c.title, continue: c.continue_upload_id };
    }).concat(ready.map(function (idea) { return { id: idea.candidate_id, title: idea.title }; }));
    var picker = document.createElement("details");
    picker.className = "batch-picker";
    picker.innerHTML = '<summary>Record a batch</summary><fieldset><legend>Choose videos in filming order</legend>'
      + rows.map(function (row, index) {
        return '<label><input type="checkbox" value="' + index + '"' + (index < 2 ? " checked" : "")
          + '><span>' + (row.continue ? '<b class="batch-finish">Finish: </b>' : '<b class="batch-new">New: </b>') + esc(row.title)
          + recordingLength(items[index]) + '</span></label>';
      }).join("") + '</fieldset><button class="creator-primary" type="button">' + batchLabel(Math.min(2, rows.length))
      + '</button><p role="status"></p>';
    slot.appendChild(picker);
    var start = picker.querySelector("button");
    function selected() {
      return Array.from(picker.querySelectorAll("input:checked"), function (input) {
        return rows[Number(input.value)];
      });
    }
    function batchLabel(count) { return count < 2 ? "Choose at least 2 videos" : "Start a batch (" + count + " videos)"; }
    picker.addEventListener("change", function () {
      var count = selected().length;
      start.disabled = count < 2;
      start.textContent = batchLabel(count);
    });
    start.addEventListener("click", function () {
      var items = selected();
      if (items.length < 2) return;
      var id = crypto.randomUUID();
      try { sessionStorage.setItem("tce-batch" + prefix, JSON.stringify({ id: id, items: items })); }
      catch (_) { picker.querySelector('[role="status"]').textContent = "This tab could not keep the batch. You can still record a single script."; return; }
      location.assign(prefix + "/record?batch=" + encodeURIComponent(id) + "&start=1");
    });
  }

  function countCard(value, label, href) {
    var n = value || 0;
    return '<button class="count' + (n ? "" : " is-zero") + '" type="button" data-go="' + esc(href) + '">'
         + "<b>" + n + "</b><span>" + esc(label) + "</span></button>";
  }

  // ------------------------------------------------------ Changes by voice

  /* Everything the voice agent wrote in the last day, newest first, in plain
   * words, each with the one button that takes it back. It applies what he
   * agreed to at once, so this list is the review: nothing it did is hidden. */
  async function voiceActivity() {
    try {
      var data = await api("/editorial/voice/activity?hours=24");
      return (data && data.items) || [];
    } catch (e) {
      return [];  // The page must paint even if this cannot be read.
    }
  }

  function voiceTime(iso) {
    if (!iso) return "";
    // The server's timestamps are UTC without a zone mark.
    var d = new Date(/Z$|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + "Z");
    if (isNaN(d.getTime())) return "";
    return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  }

  function voicePanel(items) {
    if (!items || !items.length) return "";
    var html = '<section class="voice-panel" id="voicePanel" aria-labelledby="voicePanelTitle">';
    html += '<h2 id="voicePanelTitle">Changes by voice</h2>';
    html += '<p class="section-hint">What the voice agent changed in the last 24 hours, newest first. '
         + "Undo takes one back and keeps both versions in the history.</p>";
    html += '<ul class="voice-list">';
    items.forEach(function (item) {
      var done = item.kind === "change" && item.undone;
      html += '<li class="voice-item' + (done ? " is-undone" : "") + '">';
      html += '<div class="voice-text">';
      html += '<span class="voice-meta">' + esc(voiceTime(item.at))
           + (item.title ? " - " + esc(item.title) : "") + "</span>";
      (item.lines || []).forEach(function (line) {
        html += "<p>" + esc(line) + "</p>";
      });
      if (done) html += '<p class="voice-state">Undone.</p>';
      if (item.is_undo) html += '<p class="voice-state">This put an earlier change back.</p>';
      html += "</div>";
      if (item.kind === "change" && item.can_undo && !item.is_undo) {
        html += '<button class="btn quiet voice-btn" type="button" data-voice-undo="'
             + esc(item.id) + '">Undo</button>';
      } else if (item.kind === "decision" && item.can_restore) {
        html += '<button class="btn quiet voice-btn" type="button" data-voice-restore="'
             + esc(item.candidate_id) + '">Restore</button>';
      }
      html += "</li>";
    });
    html += "</ul></section>";
    return html;
  }

  async function undoVoiceChange(button, changeSetId) {
    button.disabled = true;
    button.textContent = "Undoing";
    try {
      var result = await api("/editorial/change-sets/" + encodeURIComponent(changeSetId) + "/undo", {
        method: "POST", body: { by: "ziv" }
      });
      toast(result.said || "Undone.");
      await render();
    } catch (error) {
      button.disabled = false;
      button.textContent = "Undo";
      // A refusal carries the text as it is now; say it rather than a code.
      var current = error.detail && typeof error.detail.current === "string"
        ? ' It now says: "' + error.detail.current + '".' : "";
      toast(error.message + current, true);
    }
  }

  async function restoreVoiceIdea(button, candidateId) {
    button.disabled = true;
    button.textContent = "Restoring";
    try {
      var result = await api("/editorial/topics/" + encodeURIComponent(candidateId) + "/restore", {
        method: "POST", body: { by: "ziv" }
      });
      toast(result.said || "Brought back.");
      await render();
    } catch (error) {
      button.disabled = false;
      button.textContent = "Restore";
      toast(error.message, true);
    }
  }

  // ----------------------------------------------------------------- Topics

  async function topicPages(filter, limit) {
    var loaded = 0;
    var first = null;
    var rows = [];
    var formats = state.lengthFilters.topics.join(",");
    while (loaded < limit) {
      var size = Math.min(200, limit - loaded);
      var page = await api("/editorial/topics?filter=" + encodeURIComponent(filter)
        + "&limit=" + size + "&offset=" + loaded + (formats ? "&video_formats=" + formats : ""));
      if (!first) first = page;
      rows = rows.concat(page.topics || []);
      loaded = rows.length;
      if (!page.has_more || !(page.topics || []).length) break;
    }
    first.topics = rows;
    first.has_more = loaded < first.total;
    return first;
  }

  var topicRead = 0;
  var researchTimer;

  function readingPitch() {
    return document.hidden || document.activeElement.matches("input, textarea, select, [contenteditable=true]") ||
      document.querySelector("dialog[open], [role=dialog]:not([hidden])");
  }

  async function readTopics() {
    var read = ++topicRead;
    var filter = state.topicFilter;
    var results = await Promise.all([
      topicPages(filter, state.topicLimit),
      // His own ideas the checks turned down. A failure here never costs him the list.
      filter === "best"
        ? api("/editorial/turned-down").catch(function () { return { ideas: [] }; })
        : Promise.resolve({ ideas: [] })
    ]);
    if (read !== topicRead || pageKey() !== "topics") return false;
    var counts = results[0].research_counts;
    var previous = state.topics;
    // Follow the last finished pitch only from its progress view. Never pull the
    // creator out of a different list, or hide a failed request that needs a retry.
    if (filter === "improve" && previous && previous.filter === filter && previous.research_counts &&
        previous.research_counts.running && counts && counts.ready && !counts.running && !counts.attention) {
      if (readingPitch() || document.querySelector("#view details[open]")) {
        scheduleResearchRead(previous);
        return false;
      }
      state.topicFilter = "best";
      state.topicLimit = 30;
      var url = new URL(window.location.href);
      if (url.searchParams.get("filter") === "improve") {
        url.searchParams.delete("filter");
        window.history.replaceState(window.history.state, "", url);
      }
      return readTopics();
    }
    state.topics = results[0];
    state.turnedDown = (results[1].ideas || []).filter(function (idea) {
      return !state.lengthFilters.topics.length || state.lengthFilters.topics.indexOf(idea.video_length) >= 0;
    });
    scheduleResearchRead(state.topics);
    return true;
  }

  // Only unfinished jobs need polling. A transient read failure must not stall the queue.
  function scheduleResearchRead(data) {
    clearTimeout(researchTimer);
    if (!data.research_counts || !data.research_counts.running) return;
    researchTimer = setTimeout(async function () {
      if (pageKey() !== "topics" || state.topics !== data) return;
      if (!readingPitch() && !presses.length && !rereading.running) await quietReread();
      if (state.topics === data && pageKey() === "topics") scheduleResearchRead(data);
    }, 2500);
  }

  async function renderTopics() {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Reading the ideas waiting for you") + "</div>";
    if (!(await readTopics())) return;
    view.innerHTML = topicsHtml(state.topics, state.turnedDown);
    state.painted = "topics";
    status(topicsStatus(state.topics));
  }

  function topicsStatus(data) {
    if (data.research_counts) return esc(data.filter_label) + " · " + data.total;
    return data.total + " " + plural(data.total, "idea") + " " + esc(data.filter_label).toLowerCase();
  }

  function topicsHtml(data, turnedDown) {
    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Editorial workspace</p><h1>Topics</h1>';
    if (!data.research_counts) html += '<p class="lede">Decide what is worth your time, or add an idea of your own.</p>';
    html += "</div>";
    // 15-Dec merge (T-29260): an owner workspace already has its own Add my idea under the
    // filters (ideaTools), so the new box shows only where that one does not: one way per screen.
    var ownerTools = (data.filters || []).some(function (f) { return f.key === "builds"; }) && !window.TCE_SCOPED;
    if (!ownerTools) html += ownIdeaHtml();

    var filters = data.filters || [];
    var ownerFilters = filters.some(function (f) { return f.key === "builds"; });
    var activeFilter = data.filter === "code" && ownerFilters ? "builds" : data.filter;
    function chip(f) {
      var info = "";
      var counts = data.research_counts;
      if (f.key === "best" && counts && counts.ready) {
        info += '<span class="research-ready">' + counts.ready + ' improved</span>';
      }
      if (f.key === "improve" && counts) {
        if (!counts.running && !counts.attention) return "";
        if (counts.running) info += '<span>' + counts.running + ' in progress</span>';
        if (counts.attention) info += '<span>' + counts.attention + (counts.attention === 1 ? " needs" : " need") + ' attention</span>';
      }
      return '<button class="chip" type="button" data-filter="' + esc(f.key) + '" aria-pressed="'
           + (f.key === activeFilter ? "true" : "false") + '"><span>' + esc(f.label) + "</span>" + info + "</button>";
    }
    if (ownerFilters) {
      if (!window.TCE_SCOPED) html += ideaTools();
      var origins = { all: true, calls: true, builds: true, news: true };
      html += '<div class="filter-group"><p class="filter-group-label">Where it came from</p>';
      html += '<div class="chips" role="group" aria-label="Where ideas came from">';
      filters.filter(function (f) { return origins[f.key]; }).forEach(function (f) { html += chip(f); });
      html += '</div></div><div class="filter-group"><p class="filter-group-label">Other views</p>';
      html += '<div class="chips" role="group" aria-label="Other topic views">';
      filters.filter(function (f) { return !origins[f.key]; }).forEach(function (f) { html += chip(f); });
      html += "</div></div>";
      html += lengthChips("topics");
    } else {
      html += '<div class="chips" role="group" aria-label="Filter topics">';
      filters.forEach(function (f) { html += chip(f); });
      html += "</div>";
      html += lengthChips("topics");
    }

    if (ownerFilters && data.filter === "improve" && data.total) {
      html += '<p class="section-hint">' + rewriteHint + '</p>';
    }
    var topics = data.topics || [];
    if (!topics.length) {
      if (data.withheld_note) {
        html += '<p class="notice">' + esc(data.withheld_note) + "</p>";
      }
      html += '<div class="empty"><strong>Nothing here</strong>'
            + esc(state.lengthFilters.topics.length
                 ? "No ideas in this view match the selected lengths. Try another length or choose Any length."
                 : data.filter === "best"
                 ? "Everything is decided. The next weekly run collects new evidence."
                 : "No ideas match this filter.") + "</div>";
    } else {
      // The count and what was held back are one line, not a line plus a banner.
      // Both are still said; they just do not cost him the first card.
      html += '<p class="section-hint">' + topics.length + " of " + data.total + " shown"
           + (data.withheld_note ? ". " + esc(data.withheld_note) : "") + "</p>";
      html += '<div class="card-list">';
      topics.forEach(function (topic) { html += topicCard(topic); });
      html += "</div>";
      if (data.has_more) {
        html += '<div class="actions"><button class="btn" type="button" data-topic-more="1">Show more ideas</button></div>';
      }
    }
    if (turnedDown.length) {
      html += "<h2>Your ideas that did not pass</h2>";
      html += '<p class="section-hint">You said these, and the checks turned them down. '
           + "Add one anyway if you still want it: it joins your topics, marked as your call.</p>";
      html += '<div class="card-list">';
      turnedDown.forEach(function (idea) { html += turnedDownCard(idea); });
      html += "</div>";
    }
    return html + "</div>";
  }

  var rewriteHint = "TCE rewrites the pitch and any existing script, then returns the idea to Needs review.";

  function rewriteProgress(topic) {
    var phase = (topic.research || {}).status;
    var message = {
      running: "Checking sources",
      writing: "Rewriting the pitch",
      script: "Rewriting the script",
      script_failed: "Script rewrite stopped",
      failed: "Rewrite stopped"
    }[phase] || "No rewrite saved";
    var retry = phase !== "running" && phase !== "writing" && phase !== "script";
    var html = '<div class="topic-research' + (retry ? " needs-attention" : "") + '"><strong>' + message + '</strong>';
    if (retry) {
      html += '<button class="btn" type="button" data-decide="improve" data-id="' + esc(topic.candidate_id)
        + '">' + (phase === "script_failed" ? "Retry script rewrite" : "Retry rewrite") + '</button>';
    }
    return html + '</div>';
  }

  function topicCard(topic) {
    var revision = !window.TCE_SCOPED && topic.pitch_revision;
    var scriptUpdated = revision && revision.script_updated;
    var improving = !window.TCE_SCOPED && topic.decision === "improve";
    var html = '<article class="card' + (topic.decision === "away" ? " is-dim" : "") + '">';
    if (revision) html += '<span class="research-ready pitch-badge">Improved by AI</span>';
    html += "<h3>" + esc(topic.title) + "</h3>";
    html += videoFacts(topic);
    if ((topic.script_request || {}).pending) {
      html += '<p class="section-hint">' + esc(topic.script_request.sentence || "Script requested.") + '</p>';
    }
    html += suggestedTitle(topic);
    html += solutionIdentity(topic);
    html += '<p class="big-idea">' + esc(topic.big_idea) + "</p>";
    if (revision && (revision.title || revision.lesson)) {
      html += '<details class="pitch-original"><summary>Previous pitch</summary><strong>' + esc(revision.title)
           + '</strong><p>' + esc(revision.lesson) + '</p></details>';
    }
    if (topic.why_this_is_yours) {
      html += '<p class="why">' + esc(topic.why_this_is_yours) + "</p>";
    }
    if (topic.provenance) {
      html += '<span class="source">' + esc(topic.provenance) + "</span>";
    }
    html += sourceIdentity(topic);
    if (topic.timely) html += '<span class="tag is-timely">' + esc(topic.freshness_note) + "</span>";
    if (scriptUpdated) html += '<span class="tag is-ready">Script updated</span>';
    else if (topic.has_script && !improving && !(topic.script_request || {}).pending) {
      html += '<span class="tag is-ready">Script written</span>';
    }
    if (topic.added_anyway) html += '<span class="tag">Added anyway: your call</span>';

    if (topic.decision) {
      if (improving) {
        html += rewriteProgress(topic);
      } else html += '<p class="section-hint">' + esc(topic.set_aside_by_engine
        ? "Set aside by the engine: a newer run replaced it, or its news went stale. Putting it in the week brings it back."
        : decisionSentence(topic.decision)) + "</p>";
      html += '<div class="actions">';
      html += '<button class="btn" type="button" data-open-room="' + esc(topic.candidate_id) + '">Open it</button>';
      if (!window.TCE_SCOPED) {
        /* The owner can move a sorted idea to any of the other three choices. */
        [["this_week", "Good: keep it"], ["improve", "Needs AI work"],
         ["discuss", "Needs my thinking"], ["away", "Bad: ditch it"]].forEach(function (choice) {
          var current = topic.decision === choice[0] || (choice[0] === "discuss" && topic.decision === "later");
          if (current || (choice[0] === "away" && topic.set_aside_by_engine)) return;
          html += '<button class="btn quiet" type="button" data-decide="' + choice[0] + '" data-id="'
               + esc(topic.candidate_id) + '"' + (choice[0] === "improve" ? ' title="' + rewriteHint + '"' : '')
               + '>' + choice[1] + "</button>";
        });
      } else if (topic.decision !== "this_week") {
        html += '<button class="btn quiet" type="button" data-decide="this_week" data-id="'
             + esc(topic.candidate_id) + '">Put in this week</button>';
      }
      html += "</div>";
    } else {
      /* Four decisions. Asking for the script lives in the topic room, after
         the idea is worth pursuing. The owner sorts an idea four ways since
         18-Nov-2026 (T-22744): Good, Needs AI work, Needs my thinking, Bad. */
      html += decideButtons(topic.candidate_id, true, scriptUpdated && revision.packet_id);
    }
    html += "</article>";
    return html;
  }

  /* 15-Dec, James on the new-client test: the chat told him to add a new idea himself,
     and no screen had a way to. This sends his words down the path the voice call uses
     (/editorial/spoken-idea): the same checks decide, and an idea they turn down gets
     its Add anyway right here. Nothing is written or scheduled for him. */
  function ownIdeaHtml() {
    var run = state.ideaRun;
    var draft = state.ideaDraft;
    var checking = !!run && run.state === "checking";
    var html = '<details class="card own-idea" id="ownIdea"' + (run || draft.line || draft.story ? " open" : "") + ">";
    html += "<summary>Add my own idea</summary>";
    // The answer comes first: under the boxes it was behind the bottom bar on a phone.
    html += '<div class="own-idea-said" role="status">' + (run ? ownIdeaSaid(run) : "") + "</div>";
    html += '<label>Your idea in one line<input type="text" id="ownIdeaLine" maxlength="300" value="' + esc(draft.line) + '"></label>';
    html += '<label>What happened, in your own words (you can leave this empty)<textarea id="ownIdeaStory" rows="4" maxlength="4000">'
         + esc(draft.story) + "</textarea></label>";
    html += '<div class="actions"><button class="btn primary" type="button" data-own-idea="1"' + (checking ? " disabled" : "") + ">"
         + (checking ? "Checking it..." : "Add it") + "</button></div>";
    return html + "</details>";
  }

  function ownIdeaSaid(run) {
    var about = "<p>" + esc(run.idea) + "</p>";
    if (run.state === "checking") {
      return about + "<p>Checking your idea. You can leave this page and come back.</p>";
    }
    if (run.state === "saved") {
      return "<p><strong>It is on your list.</strong></p><p>" + esc(run.title || run.idea) + "</p>"
           + '<div class="actions"><button class="btn" type="button" data-open-room="' + esc(run.candidateId) + '">Open it</button></div>';
    }
    if (run.state === "turned_down") {
      return "<p><strong>The check said no to this one.</strong></p>" + about
           + (run.reason ? "<p>" + esc(run.reason) + "</p>" : "")
           + (run.candidateId
              ? '<p>It is your call. You can still add it.</p><div class="actions"><button class="btn" type="button" data-add-anyway="'
                + esc(run.candidateId) + '">Add anyway</button></div>'
              : "");
    }
    if (run.state === "waiting") {
      return about + "<p>The checker is busy right now. Your idea is saved, and the next weekly run reads it.</p>";
    }
    return about + "<p>The check could not finish. Your words are saved. Look in the list before you add it again.</p>";
  }

  async function addOwnIdea() {
    if (state.ideaRun && state.ideaRun.state === "checking") return;
    var line = state.ideaDraft.line.replace(/\s+/g, " ").trim();
    var story = state.ideaDraft.story.trim();
    if (line.length < 3) { toast("Write your idea in one line first.", true); return; }
    var before = state.ideaRun;
    var run = state.ideaRun = { idea: line, state: "checking" };
    repaint();
    var started;
    try {
      started = await api("/editorial/spoken-idea", {
        method: "POST", body: { said: story.length < 3 ? line : story, idea: line, write_script: false, by: "ziv" }
      });
    } catch (error) {
      // What he typed is still in the boxes.
      state.ideaRun = before;
      repaint();
      toast(notThrough(error), true);
      return;
    }
    state.ideaDraft = { line: "", story: "" };
    if ($("ownIdeaLine")) { $("ownIdeaLine").value = ""; $("ownIdeaStory").value = ""; }
    repaint();
    await watchOwnIdea(run, started.run_id);
    if (pageKey() === "topics") { repaint(); quietReread(); }
    else toast(run.state === "saved" ? "Your idea is on your list, in Topics." : "Your idea was checked. The answer is in Topics.");
  }

  async function watchOwnIdea(run, runId) {
    var misses = 0;
    var answer = null;
    while (!answer || answer.state === "running") {
      await waitMs(3000);
      try {
        answer = await api("/editorial/idea-runs/" + encodeURIComponent(runId));
        misses = 0;
      } catch (error) {
        // 404: TCE restarted and lost the progress line, never his words.
        if (error.status === 404 || ++misses > 5) { run.state = "failed"; return; }
      }
    }
    var result = answer.result || {};
    if (answer.state === "done" && result.saved) {
      run.title = result.title;
      run.candidateId = result.candidate_id;
      run.state = "saved";
    } else if (answer.state === "done") {
      var no = (result.rejected || [])[0] || {};
      run.reason = no.reason || "";
      try {
        var kept = ((await api("/editorial/turned-down")).ideas || []).find(function (i) { return i.idea === run.idea; });
        if (kept) { run.candidateId = kept.candidate_id; run.reason = kept.reason || run.reason; }
      } catch (error) { /* the list below still offers it */ }
      run.state = "turned_down";
    } else {
      run.state = answer.state === "waiting" ? "waiting" : "failed";
    }
  }

  document.addEventListener("input", function (event) {
    if (event.target.id === "ownIdeaLine") state.ideaDraft.line = event.target.value;
    if (event.target.id === "ownIdeaStory") state.ideaDraft.story = event.target.value;
  });

  function turnedDownCard(idea) {
    var html = '<article class="card">';
    html += "<h3>" + esc(idea.idea) + "</h3>";
    html += videoFacts(idea, true);
    html += '<p class="why">' + esc(idea.gate ? "Did not pass the " + idea.gate + " check: " : "The checks said: ")
         + esc(idea.reason) + "</p>";
    html += '<div class="actions"><button class="btn" type="button" data-add-anyway="'
         + esc(idea.candidate_id) + '">Add anyway</button></div>';
    html += "</article>";
    return html;
  }

  async function addAnyway(button, id) {
    button.disabled = true;
    button.textContent = "Adding it to your topics...";
    try {
      var r = await api("/editorial/turned-down/" + encodeURIComponent(id) + "/add-anyway", { method: "POST" });
      toast((r.already ? "Already on your topics: " : "Added to your topics, marked as your call: ") + r.title);
      if (state.ideaRun && state.ideaRun.candidateId === id) {
        state.ideaRun.state = "saved";
        state.ideaRun.title = r.title;
      }
      await render();
    } catch (error) {
      button.disabled = false;
      button.textContent = "Add anyway";
      toast(error.message, true);
    }
  }

  /* The undecided idea's buttons. `withRoom` is the list card, which also opens
     the topic room (Discuss, or Open it for the owner); the room itself has none. */
  function decideButtons(id, withRoom, updatedPacket) {
    var owner = !window.TCE_SCOPED;
    var html = '<div class="btn-row">';
    if (owner) {
      html += '<button class="btn primary" type="button" data-decide="this_week" data-id="' + esc(id) + '">Good: keep it</button>';
      html += '<button class="btn" type="button" data-decide="improve" data-id="' + esc(id) + '" title="' + rewriteHint + '">Needs AI work</button>';
      html += '<button class="btn" type="button" data-decide="discuss" data-id="' + esc(id) + '">Needs my thinking</button>';
      html += '<button class="btn quiet" type="button" data-decide="away" data-id="' + esc(id) + '">Bad: ditch it</button>';
      if (withRoom) html += '<button class="btn quiet" type="button" data-open-room="' + esc(id) + '">'
        + (updatedPacket ? "Open the topic" : "Open it") + '</button>';
      if (updatedPacket) html += '<button class="btn quiet" type="button" data-open-script="'
        + esc(updatedPacket) + '" data-full-script>Open the script</button>';
    } else {
      html += '<button class="btn primary" type="button" data-decide="this_week" data-id="' + esc(id) + '">Put in this week</button>';
      if (withRoom) html += '<button class="btn" type="button" data-open-room="' + esc(id) + '">Discuss</button>';
      html += '<button class="btn quiet" type="button" data-decide="later" data-id="' + esc(id) + '">Save for later</button>';
      if (withRoom) html += '<button class="btn quiet" type="button" data-decide="away" data-id="' + esc(id) + '">Put it away</button>';
    }
    return html + "</div>";
  }

  function decisionSentence(decision, hasScript) {
    if (!window.TCE_SCOPED) {
      return {
        this_week: "Good: in this week's list.",
        improve: hasScript ? "TCE will return the updated pitch and script to Needs review."
                           : "TCE will rewrite this pitch and return it to Needs review.",
        discuss: "Needs your thinking. It is under Needs my thinking.",
        later: "Saved for later before the four choices. It waits under Needs my thinking.",
        away: "Bad: ditched. It will not be offered again."
      }[decision] || "";
    }
    return {
      this_week: "In this week's list.",
      discuss: "Marked to think about.",
      later: "Saved for later. It will not be offered again until you ask.",
      away: "Put away. It will not be offered again."
    }[decision] || "";
  }

  // -------------------------------------------------------------- This week

  // Format is independent of where the topic came from. Only the owner's API
  // returns format_targets. Client pages keep their existing recording list.
  // 17-Dec: a client workspace whose ideas carry a planned length (its lane profile) brings
  // its own three names and seconds in its own language. Any other client sees no length.
  var lengths = window.TCE_LENGTHS || {
    short: ["Short", "10–20 sec", "One move. Show the payoff."],
    medium: ["Medium", "30–60 sec", "Teach a rule with an example and a check."],
    regular: ["Regular", "2–3 min", "Tell the story with its evidence and tradeoffs."]
  };
  function noLengths() { return !!window.TCE_SCOPED && !window.TCE_LENGTHS; }

  // Both forms use the same checked idea pipeline as Talk. Their progress
  // survives moving around the workspace while a search is running.
  var ideaRun = { busy: false, message: "", results: [] };

  function ideaStatus() {
    var html = esc(ideaRun.message);
    ideaRun.results.forEach(function (item) {
      if (!item.candidate_id) return;
      var format = lengths[item.video_format];
      html += '<button type="button" class="btn" data-open-room="' + esc(item.candidate_id) + '">'
        + esc(item.title || "Open the topic") + (format ? " · " + format[0] : "") + '</button>';
    });
    return html;
  }

  function ideaTools() {
    var selected = state.lengthFilters.topics;
    var checked = selected.length === 1 ? selected[0] : "";
    var disabled = ideaRun.busy ? " disabled" : "";
    return '<div class="idea-tools"><details name="topic-tool"><summary>Add my idea</summary>'
      + '<form data-idea-mode="add"><label>What should the video teach?'
      + '<textarea name="idea" required minlength="3" maxlength="2000" rows="3"></textarea></label>'
      + '<label>Video length<select name="lengthChoice"><option value="">Let TCE choose</option>'
      + formatOptions(checked) + '</select></label>'
      + '<label class="idea-check"><input type="checkbox" name="script"> Write the script if it passes review</label>'
      + '<button class="btn primary" type="submit"' + disabled + '>Check my idea</button></form></details>'
      + '<details name="topic-tool"><summary>Find new ideas</summary>'
      + '<form data-idea-mode="find"><label>Subject (optional)<input type="text" name="subject" maxlength="200"></label>'
      + '<fieldset><legend>Video lengths</legend>' + Object.keys(lengths).map(function (key) {
        return '<label class="idea-check"><input type="checkbox" name="lengths" value="' + key + '"'
          + (selected.indexOf(key) >= 0 ? ' checked' : '') + '> ' + lengths[key][0] + ' · ' + lengths[key][1] + '</label>';
      }).join("") + '<small>Leave all unchecked for any length.</small></fieldset>'
      + '<button class="btn primary" type="submit"' + disabled + '>Find 3 ideas</button></form></details>'
      + '<div id="ideaStatus" role="status">' + ideaStatus() + '</div></div>';
  }

  function showIdeaProgress(message, busy, results) {
    ideaRun = { message: message, busy: busy, results: results || [] };
    var statusBox = $("ideaStatus");
    if (!statusBox) return;
    statusBox.innerHTML = ideaStatus();
    document.querySelectorAll(".idea-tools [type=submit]").forEach(function (button) { button.disabled = busy; });
  }

  document.addEventListener("submit", async function (event) {
    var form = event.target;
    if (!form.dataset.ideaMode || window.TCE_SCOPED) return;
    event.preventDefault();
    if (ideaRun.busy) return;
    var values = new FormData(form);
    var add = form.dataset.ideaMode === "add";
    var body;
    if (add) {
      var idea = values.get("idea").trim();
      if (idea.length < 3) { toast("Add a few words about your idea.", true); return; }
      body = { idea: idea, said: idea, by: "workspace", write_script: values.has("script") };
      if (values.get("lengthChoice")) body.video_format = values.get("lengthChoice");
    } else {
      body = { type: "any", topic: values.get("subject").trim(), by: "workspace", count: 3,
        days: 21, video_formats: values.getAll("lengths") };
    }
    var progress = add ? "Checking your idea…" : "Searching for three new ideas…";
    showIdeaProgress(progress, true);
    var run;
    try {
      run = await api("/editorial/" + (add ? "spoken-idea" : "idea-research"), { method: "POST", body: body });
      var deadline = Date.now() + 10 * 60 * 1000;
      while (Date.now() < deadline) {
        var update = await api("/editorial/idea-runs/" + encodeURIComponent(run.run_id));
        var result = update.result || {};
        var message = update.said || result.said || update.current_activity;
        if (message && /^[a-z]/.test(message)) message = (add ? "Your idea " : "The search ") + message;
        if (update.state === "waiting") {
          showIdeaProgress(message || "TCE will continue automatically when a writer is free.", false);
          return;
        }
        if (update.state === "done") {
          var rows = add ? (result.saved ? [result] : []) : result.ideas || [];
          showIdeaProgress(message || (rows.length ? "New ideas ready." : "No new ideas passed the checks."), false, rows);
          if (form.isConnected && rows.length) {
            form.reset();
            form.closest("details").open = false;
          }
          if (state.route === "topics") await quietReread();
          return;
        }
        if (update.state === "failed") {
          showIdeaProgress(update.error || message || "The search stopped. Please try again.", false);
          return;
        }
        showIdeaProgress(message || progress, true);
        await waitMs(3000);
      }
      showIdeaProgress("Still working. Check Topics for results later.", false);
    } catch (error) {
      showIdeaProgress(run ? "TCE accepted the request. Check Topics for results later." : error.message, false);
    }
  });

  // A length is independent of source and status. Multi-select works with
  // pagination because Topics filters at the server. The week is already local.
  function lengthChips(page) {
    if (noLengths()) return "";
    var selected = state.lengthFilters[page];
    var html = '<div class="filter-group length-filters"><p class="filter-group-label">Video length</p>'
      + '<div class="chips" role="group" aria-label="Filter by video length">';
    [""].concat(Object.keys(lengths)).forEach(function (key) {
      var active = key ? selected.indexOf(key) >= 0 : !selected.length;
      var label = key ? lengths[key][0] + ' <small>' + lengths[key][1] + '</small>' : 'Any length';
      html += '<button class="chip" type="button" data-length-filter="' + key + '" aria-pressed="' +
        active + '">' + label + '</button>';
    });
    return html + '</div></div>';
  }

  function filterLengths(key) {
    var page = state.route;
    var selected = state.lengthFilters[page];
    if (!selected || noLengths()) return;
    if (!key) selected.length = 0;
    else if (selected.indexOf(key) >= 0) selected.splice(selected.indexOf(key), 1);
    else selected.push(key);
    if (selected.length === Object.keys(lengths).length) selected.length = 0;
    var url = new URL(window.location.href);
    if (selected.length) url.searchParams.set("video_formats", selected.join(","));
    else url.searchParams.delete("video_formats");
    if (page === "topics") {
      state.topicLimit = 30;
      url.searchParams.set("filter", state.topicFilter);
    }
    window.history.replaceState(window.history.state, "", url);
    if (page === "week") repaint();
    else render();
  }

  // Keep the recording queue stored in this tab unchanged. Only the visible
  // label on Today and in the batch picker needs these length details.
  function recordingLength(item) {
    var kind = lengths[item.video_length || item.video_format];
    if (!kind || noLengths()) return "";
    var seconds = item.estimated_seconds || (item.timing || {}).seconds;
    return '<small class="recording-length">' + (item.video_length_suggested ? 'Suggested ' : '')
      + kind[0] + ' · ' + kind[1] + (seconds > 0 ? ' · Script estimate ' + Math.round(seconds) + ' sec' : '')
      + '</small>';
  }

  function lengthControl(item, readOnly) {
    var key = item.video_length || item.video_format;
    var kind = lengths[key];
    if (!kind || noLengths()) return "";
    // A client reads the length; changing it on a written script is the owner's tool.
    if (window.TCE_SCOPED) readOnly = true;
    var summary = (item.video_length_suggested ? '<span>Suggested</span> ' : '')
      + '<strong>' + kind[0] + '</strong> <span>' + kind[1] + '</span>';
    var timing = item.timing || {};
    var seconds = item.estimated_seconds || timing.seconds;
    var estimate = seconds > 0 ? '<span class="video-estimate">Script estimate · ' +
      Math.round(seconds) + ' sec</span>' : '';
    if (readOnly || !item.candidate_id || item.length_locked || item.frozen_reason || item.filmed ||
        item.on_the_way || item.decision === "improve" || (item.script_request || {}).pending) {
      return '<span class="format-note video-length">' + summary + '</span>' + estimate;
    }
    var currentPacket = item.packet_id || (item.script && item.script.packet_id);
    var rewrite = !!(item.has_script || currentPacket);
    return '<details class="length-editor"><summary class="format-note video-length" title="Change video length">'
      + summary + '</summary><div class="length-options">'
      + '<label>Video length <select>' + formatOptions(key) + '</select></label>'
      + '<button type="button" class="btn primary" data-save-length="' + esc(item.candidate_id) + '"'
      + ' data-expect-format="' + esc(item.video_format || "auto") + '"'
      + (currentPacket ? ' data-current-packet="' + esc(currentPacket) + '"' : '')
      + (rewrite ? ' data-resize="1">Rewrite script for this length' : '>Save length') + '</button>'
      + '</div></details>' + estimate;
  }

  // An expanded choice near the foot of a phone must clear the fixed Talk bar.
  document.addEventListener("toggle", function (event) {
    var fold = event.target;
    if (fold.open && fold.matches(".length-editor, .idea-tools details")) {
      fold.scrollIntoView({ block: "nearest" });
    }
  }, true);

  function lengthRow(data) {
    var control = lengthControl(data);
    return control ? '<div class="video-facts">' + control + '</div>' : "";
  }

  async function saveLength(button) {
    var editor = button.closest(".length-editor");
    var select = editor.querySelector("select");
    var candidateId = button.dataset.saveLength;
    var rewrite = !!button.dataset.resize;
    if (button.disabled || !lengths[select.value]) return;
    var old = button.textContent;
    var ask = document.querySelector('[data-ask-script="' + candidateId + '"]');
    if (ask) ask.disabled = true;
    button.disabled = select.disabled = true;
    button.textContent = rewrite ? "Requesting a rewrite…" : "Saving length…";
    try {
      var id = encodeURIComponent(candidateId);
      var result = rewrite
        ? await requestScript(candidateId, select.value, true, button.dataset.currentPacket)
        : await api("/editorial/topics/" + id + "/length", { method: "POST", timeoutMs: 30000, body: {
            video_format: select.value, expect_video_format: button.dataset.expectFormat
          } });
      var message = rewrite ? result.said || "Script rewrite requested." : lengths[select.value][0] + " length saved.";
      toast(message);
      if (!editor.isConnected) return;
      editor.open = false;
      if (rewrite) followScript(candidateId, result, button.dataset.currentPacket);
      await refreshScriptView();
    } catch (error) {
      await handleLengthError(error, button);
    } finally {
      if (ask) ask.disabled = false;
      button.disabled = select.disabled = false;
      button.textContent = old;
    }
  }

  function videoFacts(item, readOnly) {
    var control = lengthControl(item, readOnly);
    if (!control) return "";
    if (window.TCE_SCOPED) return '<div class="video-facts">' + control + '</div>';
    var html = '<div class="video-facts">' + control;

    function badge(label, name) {
      return '<span class="video-detail"><strong>' + label + '</strong>'
        + (name ? ' <span>' + esc(name) + '</span>' : '') + '</span>';
    }
    if (item.trend_based || item.assigned_trend_name) html += badge("Trend", item.assigned_trend_name);
    if (item.assigned_visual_hook_name) html += badge("Visual hook", item.assigned_visual_hook_name);
    else if (item.no_visual_hook) html += badge("No visual hook");
    var idea = item.hook_idea;
    if (idea && idea.text) {
      if (idea.kind === "spoken") {
        html += '<details><summary>' + (idea.selected ? 'Spoken hook' : 'Hook idea') + '</summary>'
             + '<p>' + esc(idea.text) + '</p></details>';
      } else {
        html += badge("Hook idea", idea.text);
      }
    } else if (!item.assigned_visual_hook_name && !item.no_visual_hook) {
      html += '<span class="video-unset">No hook yet</span>';
    }
    return html + '</div>';
  }

  function formatButton(action, text, primary) {
    return '<button type="button" class="btn' + (primary ? ' primary' : '') +
      '" data-formats="' + action + '">' + esc(text) + '</button>';
  }

  function formatPanel(data) {
    if (!data.format_targets || window.TCE_SCOPED) return "";
    var html = '<section class="format-panel" aria-label="Video formats"><h2>Plan by length</h2><div class="format-grid">';
    Object.keys(lengths).forEach(function (key) {
      var list = data.primary.filter(function (r) { return r.video_format === key; });
      var target = data.format_targets[key];
      html += '<div><strong>' + lengths[key][0] + ' <span>' + list.length + ' / ' + target + '</span></strong>'
        + '<small>' + lengths[key][1] + '</small><progress aria-label="' + key + ' planned" max="' + Math.max(target, 1) +
        '" value="' + Math.min(target, list.length) + '"></progress>'
        + '<small>' + list.filter(toFilmNow).length + ' ready · ' + list.filter(function (r) { return r.filmed; }).length + ' filmed</small></div>';
    });
    var other = data.primary.filter(function (r) { return !r.video_format; }).length;
    html += '</div>';
    if (other) html += '<p class="section-hint">' + other + ' in this week’s list without a format. Existing scripts keep their wording.</p>';
    html += '<div class="btn-row">' + formatButton("draft", data.primary_slots === 50 ? "Suggest formats" : "Preview a 50-video week", true)
      + formatButton("results0", "Published results") + '</div><div id="formatReview" aria-live="polite"></div></section>';
    return html;
  }

  function formatOptions(current) {
    return Object.keys(lengths).map(function (key) {
      return '<option value="' + key + '"' + (current === key ? ' selected' : '') + '>' +
        lengths[key][0] + ' · ' + lengths[key][1] + '</option>';
    }).join("");
  }

  function formatNote(item) {
    if (!item.timing || window.TCE_SCOPED) return "";
    var t = item.timing;
    var kind = lengths[item.video_format];
    var text = item.video_length ? "" : (kind ? kind[0] + " · " + kind[1] : "No format set");
    if (t.words != null && !item.video_length) text += (text ? " · " : "") + t.words + " words · about " + Math.round(t.seconds) + " sec";
    var html = text ? '<strong>' + esc(text) + '</strong>' : '';
    if (t.in_range === false) html += '<p class="notice">' + esc(t.guidance) + '</p>';
    if (kind && (t.prep || []).length && !item.filmed && !item.on_the_way) {
      html += '<details><summary>Prepare this video</summary><p>' + esc(item.big_idea) + '</p><ol>' +
        (t.prep || []).map(function (s) { return '<li>' + esc(s) + '</li>'; }).join("") +
        '</ol><small>Estimate at 140 words a minute. Time a read with your demo.</small></details>';
    }
    return html ? '<div class="format-note">' + html + '</div>' : '';
  }

  function showDraft(panel, plan) {
    var html = '<h3>Review your week</h3><p>30 short · 10 medium · 10 regular. Choose the lessons worth filming. Saving sets your weekly goal to 50 in Settings. You can change it there.</p>';
    html += '<div class="format-list">';
    var reserved = state.week.primary.filter(function (r) {
      return !r.video_format && (r.packet_id || r.filmed || r.on_the_way || (r.script_request || {}).pending);
    }).length;
    if (reserved) html += '<p>' + reserved + ' existing videos use regular places in this preview. Their publication results stay unclassified.</p>';
    plan.suggestions.forEach(function (r) {
      html += '<div class="format-pick"><label><input type="checkbox" checked value="' + esc(r.candidate_id) +
        '"><strong>' + esc(r.title) + '</strong></label><small>' + (r.existing ? "Already planned" : "New suggestion") +
        (r.source ? " · " + esc(r.source) : "") + '</small><p>' + esc(r.lesson) + '</p><select aria-label="Length for ' +
        esc(r.title) + '">' + formatOptions(r.format) + '</select><small class="format-why">' + esc(r.reason) + '</small></div>';
    });
    html += '</div>';
    if (!plan.suggestions.length) html += '<p>No new matches. Existing scripts and recordings stay as they are. <a href="topics" data-go="/topics">Review topics</a></p>';
    html += '<div class="format-footer"><div id="formatCount"></div><div class="btn-row">' +
      formatButton("save", "Save selected", true) + formatButton("close", "Cancel") + '</div></div>';
    panel.innerHTML = html;
    panel._plan = plan;
    panel.onchange = function (ev) {
      if (ev.target.tagName === "SELECT") ev.target.nextElementSibling.textContent = lengths[ev.target.value][2];
      updateDraft(panel);
    };
    updateDraft(panel);
  }

  function updateDraft(panel) {
    var choices = {}, counts = {short: 0, medium: 0, regular: 0};
    state.week.primary.forEach(function (r) { if (r.video_format) counts[r.video_format]++; });
    var unclassified = state.week.primary.filter(function (r) {
      return !r.video_format && (r.packet_id || r.filmed || r.on_the_way || (r.script_request || {}).pending);
    }).length;
    counts.regular += unclassified;
    var added = 0;
    panel.querySelectorAll(".format-pick").forEach(function (row, i) {
      var box = row.querySelector("input");
      var select = row.querySelector("select");
      select.disabled = !box.checked;
      if (!box.checked) return;
      var suggestion = panel._plan.suggestions[i];
      if (suggestion.saved) {
        if (suggestion.format === select.value) return;
        counts[suggestion.format]--;
      }
      choices[box.value] = select.value;
      counts[select.value]++;
      if (!panel._plan.suggestions[i].existing) added++;
    });
    var gap = Math.max(0, 50 - state.week.primary.length - added);
    $("formatCount").textContent = counts.short + " short · " + counts.medium + " medium · " +
      counts.regular + " regular · " + gap + " open places";
    var save = panel.querySelector('[data-formats="save"]');
    save.textContent = Object.keys(choices).length ? "Save selections (" + Object.keys(choices).length + ")" :
      state.week.primary_slots === 50 ? "No changes" : "Set goal to 50";
    save.disabled = !Object.keys(choices).length && state.week.primary_slots === 50;
    return choices;
  }

  function showResults(panel, data, ago) {
    var html = '<h3>Week of ' + esc(data.week_start) + '</h3><p><strong>' + data.published_originals +
      ' new originals</strong> · ' + data.platform_posts + ' platform posts</p>' +
      '<p class="section-hint">Israel time. Each original counts the first week it goes out. Cross-posts count in the week they appear.</p>';
    Object.keys(data.formats).forEach(function (key) {
      var group = data.formats[key];
      if (!lengths[key] && !group.platform_posts) return;
      html += '<div class="format-result"><strong>' + (lengths[key] ? lengths[key][0] : "No format set") + '</strong> · ' +
        group.published_originals + ' originals · ' + group.platform_posts + ' posts';
      group.platforms.forEach(function (p) {
        html += '<p>' + esc(p.platform) + ' · ' + p.posts + (p.posts === 1 ? ' post' : ' posts') + '</p>';
        if (!p.metrics.length) html += '<small>No measurements entered yet.</small>';
        p.metrics.forEach(function (m) {
          html += '<small>Average ' + esc(m.metric.replace(/_/g, " ")) + ' ' + esc(m.mean) +
            (m.age_days == null ? "" : " · day " + m.age_days + (m.organic ? " organic" : " paid")) +
            ' · ' + m.samples + ' measured</small>';
        });
      });
      html += '</div>';
    });
    html += '<p class="section-hint">Uses publication receipts and matching observations entered in Studio. Compare the same platform and age.</p>' +
      '<div class="btn-row">' + (ago < 52 ? formatButton("results" + (ago + 1), "Earlier week") : "") +
      (ago ? formatButton("results" + (ago - 1), "Later week") : "") + formatButton("close", "Close") + '</div>';
    panel.innerHTML = html;
  }

  async function handleFormats(target, action) {
    var panel = $("formatReview");
    if (!panel || panel._busy) return;
    if (action === "close") {
      panel.innerHTML = "";
      panel.onchange = null;
      panel._plan = null;
      return;
    }
    var plan = panel._plan;
    var saving = action === "save";
    if (plan && !saving) {
      toast("Save or cancel your selections first.");
      return;
    }
    var old = target.textContent;
    var choices = saving ? updateDraft(panel) : null;
    panel._busy = true;
    target.disabled = true;
    target.textContent = saving ? "Saving selections…" : action === "draft" ? "Checking available topics…" : "Checking publication records…";
    panel.querySelectorAll("input,select").forEach(function (el) { el.disabled = true; });
    try {
      if (saving) {
        var saved = await api("/editorial/format-plan", {method: "POST", body: {
          total: plan.total, week_start: plan.week_start, expected_revision: plan.revision, choices: choices
        }});
        if (!panel.isConnected) return;
        state.week = saved;
        await renderWeek();
        toast("Week saved. Prepare your scripts when you’re ready.");
        return;
      }
      if (action === "draft") {
        var draft = await api("/editorial/format-plan?total=50");
        if (!panel.isConnected) return;
        if (draft.revision !== state.week.revision || draft.week_start !== state.week.week_start) {
          await renderWeek();
          toast("Your week changed. Open the updated suggestions.");
          return;
        }
        showDraft(panel, draft);
      } else {
        var ago = Number(action.slice(7));
        var results = await api("/editorial/format-results?weeks_ago=" + ago);
        if (!panel.isConnected) return;
        showResults(panel, results, ago);
      }
      panel.scrollIntoView({ block: "nearest" });
    } catch (error) {
      if (panel.isConnected) toast(error.message || "Could not read your week.", true);
    } finally {
      target.textContent = old;
      target.disabled = false;
      panel._busy = false;
      if (saving && panel.isConnected) {
        panel.querySelectorAll("input").forEach(function (el) { el.disabled = false; });
        updateDraft(panel);
      }
    }
  }

  async function renderWeek() {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Reading this week's list") + "</div>";
    var loading = view.firstElementChild;
    var data;
    try {
      data = await api("/editorial/weeks/current/lineup");
    } catch (error) {
      if (loading.isConnected) throw error;
      return;
    }
    if (!loading.isConnected || state.route !== "week") return;
    state.week = data;
    state.weekGrowth = null;
    view.innerHTML = weekHtml(data);
    state.painted = "week";
    status(weekStatus(data));
    if (!window.TCE_SCOPED) paintWeekGrowth();
    paintWeekHooks();
    var news = $("weekNewsProgress");
    if (news) {
      api("/news/workflow").catch(function () { return {unavailable: true}; }).then(function (progress) {
        if (news.isConnected) news.innerHTML = newsProgressPanel(progress);
      });
    }
  }

  // Campaign weeks can straddle two calendar weeks. Keep their dates and recording
  // queue separate from the lineup, including when the owner reorders a card.
  function paintWeekGrowth() {
    var box = $("weekGrowth");
    if (!box || window.TCE_SCOPED) return;
    api("/hooks/growth", { retry: false, timeoutMs: 8000 }).then(function (data) {
      if (!box.isConnected || state.route !== "week" || window.TCE_SCOPED) return;
      var slots = data?.report?.schedule?.slots;
      if (!Array.isArray(slots)) return;
      var labels = Object.create(null);
      var ready = [0, 0, 0, 0, 0];
      slots.forEach(function (slot) {
        var week = slot.week;
        var id = data.state?.assignments?.[slot.slot_id]?.candidate_id;
        if (!id || labels[id] || !Number.isInteger(week) || week < 1 || week > 4) return;
        var day = new Date(slot.date + "T00:00:00Z");
        if (isNaN(day.getTime())) return;
        var date = day.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
        var arm = slot.arm === "story" ? "Story" : slot.arm === "curiosity" ? "Curiosity" : "";
        labels[id] = '<a class="tag" href="' + prefix + '/growth#week' + week + '">Instagram week '
          + week + " · " + esc(date) + (arm ? " · " + arm : "") + "</a>";
        if (data.readiness?.[slot.slot_id]?.recordable === true) ready[week]++;
      });
      var next = ready.findIndex(function (count) { return count > 0; });
      var panel = next > 0
        ? '<div class="actions"><a class="btn" href="' + prefix + '/record?growthWeek=' + next
          + '">Record ' + ready[next] + ' Instagram ' + plural(ready[next], "lesson") + '</a>'
          + '<a href="' + prefix + '/growth#week' + next + '">View campaign week ' + next + '</a></div>'
        : "";
      state.weekGrowth = { labels: labels, panel: panel };
      if (panel) box.innerHTML = panel;
      $("view").querySelectorAll("[data-growth-label]").forEach(function (line) {
        line.innerHTML = labels[line.dataset.growthLabel] || "";
      });
    }).catch(function () { /* The ordinary campaign link stays available. */ });
  }

  // A filmed topic stays on the list but its script is used: "ready" counts
  // only what is still to film, and the filmed ones are named apart.
  function weekStatus(data) {
    var primary = data.primary || [];
    var filmed = primary.filter(function (i) { return i.filmed || i.on_the_way; }).length;
    return data.ready_count + " of " + (primary.length - filmed) + " scripts ready"
           + (filmed ? ", " + filmed + " filmed" : "");
  }

  function weekHtml(data) {
    var primary = data.primary || [];
    var reserve = data.reserve || [];

    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Week of ' + esc(data.week_start) + "</p>";
    html += "<h1>This week</h1>";
    // 26-Sep: his number is his usual week, not a wall. Past it is a good week.
    var usual = data.primary_slots;
    var lede = data.over_by > 0
      ? primary.length + " videos this week, " + data.over_by + " more than your usual "
        + usual + ". A good week."
      : primary.length + " of " + usual + " " + plural(usual, "video") + " planned.";
    html += '<p class="lede">' + lede + (data.mix ? " " + esc(data.mix) + "." : "")
         + ' <a href="settings" data-go="/settings">Change how many a week</a></p></div>';
    if (!window.TCE_SCOPED) {
      html += '<div id="weekGrowth" class="week-hooks" aria-live="polite">'
        + (state.weekGrowth?.panel || '<a href="' + prefix + '/growth">Instagram growth and recording briefs</a>') + '</div>';
    }
    html += formatPanel(data);
    if (!window.TCE_SCOPED || window.TCE_STUDIO_PILOT) html += '<div id="weekHooks" class="week-hooks hooks-entry"></div>';

    if (!primary.length && !reserve.length) {
      html += '<div class="empty"><strong>Nothing chosen yet</strong>'
            + "Open Topics and put " + data.primary_slots + " "
            + plural(data.primary_slots, "idea") + " in this week, or more on a good week.</div>";
      html += '<div class="actions"><button class="btn primary" type="button" data-go="/topics">Choose topics</button></div>';
    } else {
      html += "<h2>Record first</h2>";
      html += '<p class="section-hint">The order here is the order you record in.</p>';
      html += catChips(primary.concat(reserve));
      if (data.format_targets || (window.TCE_SCOPED && window.TCE_LENGTHS)) html += lengthChips("week");
      var shownWeek = catList(primary, "Nothing in your list matches that.");
      if (typeof shownWeek === "string") html += shownWeek;
      else {
        html += '<div class="card-list">';
        shownWeek.forEach(function (item) {
          html += weekCard(item, primary.indexOf(item), true, primary.length);
        });
        html += "</div>";
      }

      if (reserve.length) {
        html += "<h2>Possible replacements</h2>";
        html += '<p class="section-hint">Ready to swap in, or add to the week if it is a good one.</p>';
        var shownReserve = catList(reserve, "Nothing here matches that.");
        if (typeof shownReserve === "string") html += shownReserve;
        else {
          html += '<div class="card-list">';
          shownReserve.forEach(function (item) {
            html += weekCard(item, reserve.indexOf(item), true, reserve.length, true);
          });
          html += "</div>";
        }
      }
    }
    if (!window.TCE_SCOPED) {
      html += '<div id="weekNewsProgress" aria-live="polite">' + working("Loading AI news progress") + '</div>';
    }
    return html + "</div>";
  }

  /* A topic he can start filming now: its script is ready and he has not filmed
     it yet. 28-Sep: a filmed topic stays in its week, and must never say
     "Start recording" again. */
  function toFilmNow(item) {
    // 11-Dec (T-28457): nor one recorded whose video is still coming from his phone. The
    // server marked it on_the_way from 10-Dec, but this page never read it: the card said
    // "Record this one" for a walk he had recorded two days before.
    return item.script_state === "ready" && !item.filmed && !item.on_the_way;
  }

  function weekCard(item, index, controls, total, isReserve) {
    var html = '<article class="card week-card">';
    html += '<div class="card-title-row"><span class="rank">' + (item.rank || index + 1) + "</span>";
    html += "<h3>" + esc(item.title) + "</h3></div>";
    if (controls && !window.TCE_SCOPED && item.candidate_id) {
      html += '<span data-growth-label="' + esc(item.candidate_id) + '">'
        + (state.weekGrowth?.labels[item.candidate_id] || "") + '</span>';
    }
    // Older and client payloads still use the weekly assignments endpoint.
    html += videoFacts(item) || '<p class="hook-on hooks-entry" data-hook-on="' + esc(item.candidate_id) + '" hidden></p>';
    html += suggestedTitle(item);
    html += solutionIdentity(item);
    if (item.reason) html += '<p class="why">' + esc(item.reason) + "</p>";
    html += sourceIdentity(item);
    html += formatNote(item);
    /* 28-Sep: a script asked for while his Claude limit was used up waited two
       days, and the card said "No script yet" with "Prepare the script" all
       along. A script on its way says when it comes, and is not offered again. */
    var request = item.script_request || null;
    var coming = !!(request && request.pending);
    if (item.filmed) {
      html += '<span class="tag is-ready">Filmed</span>';
    } else if (item.on_the_way) {
      html += '<span class="tag is-ready">Recorded</span>';
      html += '<p class="section-hint">Its video is still on its way from your phone. Opening TCE on that phone sends it.</p>';
    } else if (request && !item.packet_id) {
      html += '<span class="tag">' + esc(request.label) + "</span>";
      html += '<p class="section-hint">' + esc(request.sentence) + "</p>";
    } else {
      html += '<span class="tag' + (item.script_state === "ready" ? " is-ready" : "") + '">'
           + esc(scriptSentence(item.script_state)) + "</span>";
      /* Review, 28-Sep: a new script on its way over the one he has was not
         shown, so nothing told him that filming this one first keeps the new
         one aside. The server sends one only while it is on its way. */
      if (coming) {
        html += '<span class="tag">' + esc(request.label) + "</span>";
        html += '<p class="section-hint">' + esc(request.sentence) + "</p>";
      }
    }

    /* 30-Nov (T-26676), Ziv: the week showed rows of buttons that all looked the
       same, so he did not know which one to press. Each card now shows ONE main
       button, the next step for that topic; everything else is under "More".
       The More fold stays open through a move (morph keeps an opened details). */
    var id = esc(item.candidate_id);
    var openRoom = '<button class="btn quiet" type="button" data-open-room="' + id + '">Open the topic</button>';
    var openScript = item.packet_id
      ? '<button class="btn quiet" type="button" data-open-script="' + esc(item.packet_id) + '">Open the script</button>'
      : "";
    var main = "";
    var more = [];
    if (isReserve) {
      main = '<button class="btn" type="button" data-slot="primary" data-id="' + id + '">Record it this week</button>';
      more.push(openRoom, openScript);
    } else if (item.filmed || item.on_the_way) {
      // Done: the script is still his to read, but nothing asks him to film it.
      main = openScript ? openScript.replace("btn quiet", "btn") : openRoom.replace("btn quiet", "btn");
      if (openScript) more.push(openRoom);
    } else if (item.packet_id && item.script_state === "ready") {
      main = '<a class="btn primary" href="' + prefix + "/record?candidate=" + id + '">Record this one</a>';
      more.push(openScript, openRoom);
    } else if (!item.packet_id && !coming) {
      main = '<button class="btn primary" type="button" data-ask-script="' + id + '">Prepare the script</button>';
      more.push(openRoom);
    } else {
      main = openRoom.replace("btn quiet", "btn");
      more.push(openScript);
    }
    if (controls) {
      if (index > 0) {
        more.push('<button class="btn quiet" type="button" data-move="first" data-id="' + id + '">Make first</button>');
        more.push('<button class="btn quiet" type="button" data-move="up" data-id="' + id + '">Move up</button>');
      }
      if (index < (total || 1) - 1) {
        more.push('<button class="btn quiet" type="button" data-move="down" data-id="' + id + '">Move down</button>');
      }
      if (!isReserve) {
        more.push('<button class="btn quiet" type="button" data-slot="reserve" data-id="' + id
                  + '">Not this week, keep as a spare</button>');
      }
      more.push('<button class="btn quiet" type="button" data-remove="' + id + '">Take out of the week</button>');
    }
    more = more.filter(Boolean);

    html += '<div class="actions week-actions">' + main;
    if (more.length) {
      html += '<details class="more-actions"><summary>More</summary>'
           + '<div class="more-list">' + more.join("") + "</div></details>";
    }
    html += "</div></article>";
    return html;
  }

  function scriptSentence(scriptState) {
    return {
      none: "No script yet",
      ready: "Script ready",
      draft: "Script being written",
      exported: "Script ready"
    }[scriptState] || ("Script " + scriptState);
  }

  // ------------------------------------------------------------- Hook library

  /* 26-Nov (T-25210): "you choose topics for the week, you choose hooks for the week."
     Every hook here was proved on his own takes first; its preview is that proof clip.
     A pick goes on the video of the week it fits, with the reason in one line, and he
     can move it. Favorites come first. The owner's only, like the Book. */
  var hookBusy = false;

  async function renderHooks() {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Reading the hook library") + "</div>";
    var loading = view.firstElementChild;
    var data;
    try {
      data = await api("/hooks");
    } catch (error) {
      if (loading.isConnected) throw error;
      return;
    }
    if (!loading.isConnected || state.route !== "hooks") return;
    paintHooks(data);
    openStudioCard();
  }


  /* 15-Dec (QC call, Ziv): the Hooks and Trends pages had "way too many types of thingies":
     a combo box, a search, scripted buttons, a ready-to-record list, a second combo box and
     the cards, and a "12" next to a "28". "This could be just four tabs on the top, four
     different activities." Each page now has four tabs; the count sits on its own tab, and a
     link to a card (#recipe-x, #format-x, #my-trend-proofs, #storytelling) opens its tab. */
  function studioTabsHtml(route, tabs) {
    state.studioTab = state.studioTab || {};
    var on = tabs.some(function (t) { return t.key === state.studioTab[route]; }) ? state.studioTab[route] : tabs[0].key;
    return '<div class="studio-tabs" role="tablist" aria-label="' + esc(route === 'hooks' ? 'Hooks' : 'Trends') + '">'
      + tabs.map(function (t) {
        var sel = t.key === on;
        return '<button type="button" role="tab" class="studio-tab" id="studio-tab-' + esc(t.key) + '" data-studio-tab="' + esc(t.key)
          + '" aria-controls="studio-pane-' + esc(t.key) + '" aria-selected="' + sel + '" tabindex="' + (sel ? '0' : '-1') + '">'
          + '<span>' + esc(t.label) + '</span>'
          + (t.count != null ? '<span class="tab-count" data-tab-count>' + esc(String(t.count)) + '</span>' : '')
          + '</button>';
      }).join('') + '</div>';
  }

  function studioPane(key, inner) {
    return '<div class="studio-pane" role="tabpanel" id="studio-pane-' + esc(key) + '" data-studio-pane="' + esc(key)
      + '" aria-labelledby="studio-tab-' + esc(key) + '">' + inner + '</div>';
  }

  // Shows one tab's pane; the others stay in the page (hidden), so polls and links keep working.
  function showStudioTab(key, focus) {
    var tabs = document.querySelectorAll('[data-studio-tab]');
    if (!tabs.length) return;
    if (!document.querySelector('[data-studio-pane="' + key + '"]')) key = tabs[0].getAttribute('data-studio-tab');
    state.studioTab = state.studioTab || {};
    state.studioTab[state.route] = key;
    tabs.forEach(function (b) {
      var on = b.getAttribute('data-studio-tab') === key;
      b.setAttribute('aria-selected', String(on));
      b.tabIndex = on ? 0 : -1;
      if (on && focus) b.focus();
    });
    document.querySelectorAll('[data-studio-pane]').forEach(function (pane) {
      pane.hidden = pane.getAttribute('data-studio-pane') !== key;
    });
    if (key === 'research' && state.route === 'trends') openTrendResearch();
  }

  window.tceShowStudioTab = function (key) { showStudioTab(key); };

  // A tab whose list turned out empty (no storytelling scripts) goes; the count on a tab
  // is the number on its pane, set once that list has loaded.
  window.tceStudioTabCount = function (key, n) {
    var tab = document.querySelector('[data-studio-tab="' + key + '"]');
    if (!tab) return;
    if (!n) {
      var pane = document.querySelector('[data-studio-pane="' + key + '"]');
      var wasOn = tab.getAttribute('aria-selected') === 'true';
      tab.remove();
      if (pane) pane.remove();
      if (wasOn) showStudioTab('');
      return;
    }
    var count = tab.querySelector('[data-tab-count]');
    if (!count) {
      count = document.createElement('span');
      count.className = 'tab-count';
      count.setAttribute('data-tab-count', '');
      tab.append(count);
    }
    count.textContent = String(n);
  };

  document.addEventListener('click', function (event) {
    var tab = event.target.closest('[data-studio-tab]');
    if (tab) showStudioTab(tab.getAttribute('data-studio-tab'));
  });
  document.addEventListener('keydown', function (event) {
    var tab = event.target.closest && event.target.closest('[data-studio-tab]');
    if (!tab || (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft' && event.key !== 'Home' && event.key !== 'End')) return;
    var all = Array.prototype.slice.call(document.querySelectorAll('[data-studio-tab]'));
    var n = all.indexOf(tab);
    // Right to left on a Hebrew page: the arrow keys follow what he sees.
    var forward = document.documentElement.dir === 'rtl' ? 'ArrowLeft' : 'ArrowRight';
    var next = event.key === 'Home' ? 0 : event.key === 'End' ? all.length - 1
      : (n + (event.key === forward ? 1 : -1) + all.length) % all.length;
    event.preventDefault();
    showStudioTab(all[next].getAttribute('data-studio-tab'), true);
  });

  function openStudioCard() {
    var id = window.location.hash.slice(1);
    if (id === 'opening-results') { showStudioTab('research'); return; }
    var card = id && document.getElementById(id);
    if (!card) return;
    var pane = card.closest('[data-studio-pane]');
    if (pane) showStudioTab(pane.getAttribute('data-studio-pane'));
    if (card.classList.contains('owner-proof-index')) {
      card.open = true;
      card.querySelector('summary').focus({preventScroll: true});
      card.scrollIntoView({block: 'start'});
      return;
    }
    if (!card.matches('[data-hook-card],[data-trend-card]')) return;
    if (card.querySelector('.owner-proof-needed')) {
      var filming = card.querySelector('[data-format-filming]');
      if (filming) filming.open = true;
    }
    card.focus({preventScroll: true});
    card.scrollIntoView({block: 'start'});
  }
  window.addEventListener('hashchange', openStudioCard);

  function ownerProofIndex(items, isTrend) {
    var listed = items.filter(function (item) { return item.owner_proof && !window.TCE_SCOPED; });
    if (!listed.length) return '';
    var id = isTrend ? 'my-trend-proofs' : 'my-hook-proofs';
    var title = isTrend ? 'Trend formats on your footage' : 'New hooks on your footage';
    var base = prefix + (isTrend ? '/trends#format-' : '/hooks#recipe-');
    var labels = {verified: 'Ready to compare', partial: 'Partial edit', needs_footage: 'Needs a matching take'};
    return '<details class="owner-proof-index" id="' + id + '"><summary>' + title + '</summary><ul>'
      + listed.map(function (item) {
        return '<li><a href="' + esc(base + encodeURIComponent(item.id)) + '">' + esc(item.name)
          + '</a> <span>' + esc(labels[item.owner_proof.status] || labels.needs_footage) + '</span></li>';
      }).join('') + '</ul></details>';
  }

  function hookAssignments(hook) {
    return Array.isArray(hook.picks) ? hook.picks : (hook.pick ? [hook.pick] : []);
  }

  function paintHooks(data) {
    state.hooks = data;
    var waiting = data.waiting || [];
    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Week of ' + esc(data.week_start) + "</p>";
    html += "<h1>Hooks</h1>";
    html += '<p class="lede">Choose an opening and try it on your clip. <a href="week" data-go="/week">Back to this week</a></p></div>';
    var tabs = [{ key: 'openings', label: 'Openings', count: data.hooks.length }, { key: 'week', label: 'This week' }];
    if (waiting.length) tabs.push({ key: 'waiting', label: 'Not ready yet', count: waiting.length });
    tabs.push({ key: 'research', label: 'Research' });
    html += studioTabsHtml('hooks', tabs);

    // This week: what is picked, and the next video to try one on.
    var week = '<p class="hooks-tally" id="hooksTally">' + esc(hookTally(data)) + "</p>";
    var nextVideo = (data.videos || [])[0];
    var best = data.hooks.find(function (h) {
      return h.id === data.featured_hook_id || (nextVideo && hookAssignments(h).some(function (p) {
        return p.candidate_id === nextVideo.candidate_id;
      }));
    });
    var nextOpening = best && 'make?hook=' + encodeURIComponent(best.id) + (nextVideo ? '&amp;candidate=' + encodeURIComponent(nextVideo.candidate_id) : '');
    if (best) week += '<section class="studio-next"><h2>' + esc(nextVideo ? nextVideo.title : 'Make your first video') + '</h2><p>' + esc(nextVideo ? best.name + '. ' + best.record : 'Start from a recording or one sentence about your topic.') + '</p><a class="btn primary" href="' + nextOpening + '" data-go="/' + nextOpening + '">Try this opening</a></section>';
    if (!data.videos.length) {
      week += '<a class="btn primary" href="make" data-go="/make">Make your first video</a>';
      week += '<div class="empty"><strong>No videos this week yet</strong>'
            + "You can star hooks now. Picking one needs a topic in this week first.</div>";
    }
    // T-26074: trend formats moved to their own Trends page; one line points there.
    if ((data.formats || []).length) {
      week += '<p class="trends-pointer">Whole video trends, like good, better, best, are on their own page now: '
           + '<a href="trends" data-go="/trends">see the trends</a>.</p>';
    }
    html += studioPane('week', week);

    var openings = '<h2 class="hook-grid-title">Visual openings</h2><div class="hook-grid">';
    data.hooks.forEach(function (hook) { openings += hookCard(hook, data); });
    openings += "</div>";
    // 15-Dec QC, Ziv: settings-type items go to Settings. The video color now lives there.
    html += studioPane('openings', openings);
    if (waiting.length) html += studioPane('waiting', hookWaiting(waiting));

    // Research: proofs on his footage, published openings, the weekly study and trending videos.
    var research = ownerProofIndex(data.hooks, false);
    if (!window.TCE_SCOPED) research += '<p><a href="trends#opening-results">Compare published openings</a></p>';
    // T-25711: the trending video studio, looked up only when he asks (YouTube's daily allowance).
    research += '<section class="card hook-trending" aria-labelledby="hookTrendingTitle">'
         + '<h2 id="hookTrendingTitle">Trending this week</h2>'
         + '<p class="hook-trending-lede">The most watched short videos in your field this week, to find new openings.</p>'
         + '<div id="hookTrending"><button type="button" class="btn primary" data-hook-trending="look">Find trending videos</button></div>'
         + "</section>";
    html += studioPane('research', research);
    html += "</div>";
    $("view").innerHTML = html;
    state.painted = "hooks";
    showStudioTab(state.studioTab && state.studioTab.hooks);
    status(hookTally(data));
    startHookClips();
    startOwnerPreviews();
    refreshStudioWriting('hooks', data);
  }

  /* T-26074 (Ziv, 27-Nov-2026): "The trending studio, its goal is to help me understand
     what is the trend, choose it and then later I will talk about it with TCE." So a trend
     card is: a real creator doing it (moving stills, a tap plays the video, a link to the
     original), one sentence on what it is, what to watch for, and two buttons. A yes puts it
     on his big ideas list. No script boxes and no video picking here: that comes later.
     (T-25834 put the pick and the script on this card; they stay in the data, off the page.) */
  var trendBusy = new Map(), trendEpoch=0;
  function ideaList(ideas) {
    var html="";
    html += '<section class="card big-ideas" aria-labelledby="bigIdeasTitle"><h2 id="bigIdeasTitle">Your big ideas</h2>';
    if (ideas.length) {
      html += '<ul class="big-ideas-list">';
      ideas.forEach(function (item) {
        var idea = item.idea || {};
        var line = item.idea_state === "ready"
          ? String(idea.topic || '')
          : item.idea_state === "failed" ? "The idea could not be prepared. You can retry with the same sources."
          : "TCE is working out how you would do it, from your pillars and recent topics.";
        html += '<li data-big-idea="' + esc(item.trend_id) + '" data-idea-state="' + esc(item.idea_state) + '"><strong>'
             + esc(item.trend) + "</strong> <span>" + esc(line) + "</span>";
        if (item.idea_state === 'ready' || item.production) html += '<a class="btn primary" href="make?format=' + encodeURIComponent(item.trend_id) + '">' + (item.production ? 'Continue my video' : 'Make this video') + '</a>';
        if (item.idea_state === 'failed') html += '<button class="btn" data-studio-retry="' + esc(item.trend_id) + '">Retry idea</button>';
        html += '</li>';
      });
      html += "</ul>";
    } else {
      html += '<p class="big-ideas-empty">Nothing yet. Say yes to a trend below and it shows here.</p>';
    }
    html += "</section>";

    return html;
  }
  function trendNote(item) {
    if (!item) return "";
    var link="make?format="+encodeURIComponent(item.trend_id);
    if (item.production || item.idea_state==="ready") return 'Saved · <a class="btn primary" href="'+esc(link)+'">Continue this video</a>';
    if (item.idea_state==="failed") return 'Idea saved. <button class="btn" data-studio-retry="'+esc(item.trend_id)+'">Retry idea</button>';
    return 'Saved · TCE is writing your idea. <a href="'+esc(link)+'">Check progress</a>';
  }
  // Only patch the affected controls. The recording dialog, media player and
  // word editor must remain mounted when other ideas finish.
  function syncTrends(data,target) {
    if(state.route!=="trends")return;
    var current=state.hooks || {};
    var formats=data.formats || [], ideas=data.big_ideas || [];
    if(target){
      formats=(current.formats||[]).map(f=>f.id===target?formats.find(next=>next.id===target)||f:f);
      ideas=(current.big_ideas||[]).filter(i=>i.trend_id!==target).concat(ideas.filter(i=>i.trend_id===target));
    }
    state.hooks={...current,formats,big_ideas:ideas};
    var list=document.querySelector('.big-ideas');
    if(list)list.outerHTML=ideaList(ideas);
    for(const fmt of formats){
      if(target && fmt.id!==target || !target && trendBusy.has(fmt.id))continue;
      var card=document.getElementById('format-'+fmt.id);
      if(!card)continue;
      var controls=card.querySelector('.trend-decide');
      if(!controls)continue;
      var tmp=document.createElement('template');
      tmp.innerHTML=trendCard(fmt);
      var updated=tmp.content.querySelector('.trend-decide');
      if(updated.innerHTML===controls.innerHTML)continue;
      var focus=controls.contains(document.activeElement);
      card.classList.toggle('is-wanted',fmt.decision==='want');
      card.classList.toggle('is-passed',fmt.decision==='pass');
      controls.replaceWith(updated);
      if(focus)updated.querySelector('a,button')?.focus({preventScroll:true});
    }
    refreshStudioWriting('trends',state.hooks);
  }

  async function renderTrends() {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Reading the trends") + "</div>";
    var loading = view.firstElementChild;
    var data;
    try {
      data = await api("/hooks");
    } catch (error) {
      if (loading.isConnected) throw error;
      return;
    }
    if (!loading.isConnected || state.route !== "trends") return;
    paintTrends(data);
    openStudioCard();
  }

  function paintTrends(data) {
    state.hooks = data;
    var list = data.formats || [];
    var ideas = data.big_ideas || [];
    var stories = !window.TCE_SCOPED && !!window.TCEStoryShelf;
    var business = !!window.tceBusinessTrends;
    // data-business-root is the page: the ready list and its results sit on different tabs.
    var html = '<div class="page"' + (business ? ' data-business-root' : '') + '>';
    html += '<div class="page-head"><h1>Trends</h1></div>';
    var tabs = [];
    if (stories) tabs.push({ key: 'story', label: 'Storytelling' });
    if (business) tabs.push({ key: 'ready', label: 'Ready to record' });
    tabs.push({ key: 'classic', label: 'Classic formats', count: list.length });
    tabs.push({ key: 'research', label: 'Research' });
    html += studioTabsHtml('trends', tabs);
    if (stories) html += studioPane('story', '<section id="storytelling" aria-label="Storytelling trends"></section>');
    if (business) html += studioPane('ready', '<section class="card business-trends" data-ready aria-label="Ready to record"><p role="status">Finding three scripts for your business.</p></section>');

    var classic = ideaList(ideas);
    if (!list.length) classic += '<div class="empty"><strong>No trends yet</strong>TCE has none to show you right now.</div>';
    list.forEach(function (fmt) { classic += trendCard(fmt); });
    html += studioPane('classic', classic);

    var research = '<section id="trendResearch" class="studio-research" data-studio-research></section>';
    research += ownerProofIndex(list, true);
    if (business) {
      research += '<details class="card"><summary>Business results</summary><div data-measure></div></details>'
        + '<details class="card"><summary>Weekly creator research</summary><div data-weekly><p role="status">Checking the latest creator observations.</p></div></details>';
    }
    html += studioPane('research', research);
    html += "</div>";
    $("view").innerHTML = html;
    state.painted = "trends";
    var root = document.querySelector('[data-business-root]');
    if (root) window.tceBusinessTrends(root, {api:api,esc:esc,prefix:prefix,scope:data.workspace_scope});
    var shelf = document.getElementById('storytelling');
    if (shelf) window.TCEStoryShelf(shelf, {api:api,esc:esc,prefix:prefix,scope:data.workspace_scope});
    showStudioTab(state.studioTab && state.studioTab.trends);
    startOwnerPreviews();
    refreshStudioWriting('trends', data);
    status(ideas.length ? ideas.length + " " + plural(ideas.length, "trend") + " on your big ideas list" : "Trends");
  }

  // The research studio loads the first time its tab is opened (it reads a lot).
  function openTrendResearch() {
    var research = document.querySelector('[data-studio-research]');
    if (!research || research.hasChildNodes() || !window.TCEStudioResearch) return;
    window.TCEStudioResearch(research, { api: api, esc: esc, go: go, status: status, formats: (state.hooks && state.hooks.formats) || [] });
  }

  var studioPoll = null;
  function refreshStudioWriting(route, data) {
    clearTimeout(studioPoll);
    var waiting = route === 'hooks' ? (data.hooks || []).some(function (h) { return hookAssignments(h).some(function (p) { return p.script && p.script.state === 'writing'; }); }) : (data.big_ideas || []).some(function (i) { return i.idea_state === 'writing'; });
    if (!waiting) return;
    studioPoll = setTimeout(async function check() {
      if (state.route !== route) return;
      if (document.hidden || route==='hooks' && (document.querySelector('[data-story-dialog][open],#storytelling:focus-within,[data-studio-pane="research"]:not([hidden]),[data-owner-comparison]:focus-within,[data-business-root] details[open],[data-business-root] textarea,[data-business-root] [data-business=record]:disabled,[data-business-root] [data-business=refresh]:disabled') || document.activeElement.matches('input,select,textarea') || document.querySelector('details[open] :focus'))) { studioPoll = setTimeout(check, 3500); return; }
      try {
        var revision=trendEpoch;
        var fresh = await api('/hooks', { retry: false });
        if (state.route !== route) return;
        if (route==='trends' && (revision!==trendEpoch || trendBusy.size)) { studioPoll = setTimeout(check, 3500); return; }
        var a = route === 'hooks' ? data.hooks : data.big_ideas;
        var b = route === 'hooks' ? fresh.hooks : fresh.big_ideas;
        if (JSON.stringify(a) === JSON.stringify(b)) { studioPoll = setTimeout(check, 3500); return; }
        if (route === 'hooks') paintHooks(fresh); else syncTrends(fresh);
      } catch (_) { if (state.route === route) studioPoll = setTimeout(check, 6000); }
    }, 3500);
  }

  document.addEventListener('click', async function (event) {
    var b = event.target.closest('[data-studio-retry]'); if (!b || b.disabled) return;
    b.disabled = true; status('Preparing your saved idea again');
    try { await api('/hooks/formats/' + encodeURIComponent(b.dataset.studioRetry) + '/research/retry', {method:'POST',body:{}}); if(state.route === 'trends') syncTrends(await api('/hooks'),b.dataset.studioRetry); }
    catch (e) { b.disabled = false; toast(e.message, true); }
  });

  function formatDrawing(fmt, step) {
    return apiV1 + "/hooks/formats/" + encodeURIComponent(fmt.id) + "/drawing/" + encodeURIComponent(step.id) + ".svg";
  }

  function trendExampleHtml(fmt) {
    var real = (fmt.real || [])[0];
    if (!real) return "";
    var id = esc(fmt.id);
    var html = '<figure class="trend-example">';
    html += '<button type="button" class="trend-play" data-trend-play="' + id + '" aria-label="Play the example video: '
         + esc(real.title) + " by " + esc(real.channel) + '">';
    (real.frames || []).forEach(function (src, i) {
      html += '<img src="' + esc(src) + '" alt="" loading="lazy" style="--i:' + i + '">';
    });
    html += '<span class="trend-play-badge" aria-hidden="true">&#9654; Play</span></button>';
    html += '<figcaption><span class="trend-example-by">Real example: ' + esc(real.channel) + "</span> "
         + '<a href="' + esc(real.url) + '" target="_blank" rel="noopener">Open the original video</a></figcaption>';
    html += "</figure>";
    return html;
  }

  function trendCard(fmt) {
    var id = esc(fmt.id);
    var real = fmt.real || [];
    var decided = fmt.decision;
    var proof = !window.TCE_SCOPED && fmt.owner_proof;
    var hasPair = proof && (proof.status === 'verified' || proof.status === 'partial');
    var html = '<article class="card trend-card' + (hasPair ? ' owner-trend-card' : '') + (decided === "want" ? " is-wanted" : decided === "pass" ? " is-passed" : "")
         + '" data-trend-card="' + id + '" id="format-' + id + '" tabindex="-1">';
    html += '<div class="trend-top">';
    html += hasPair ? ownerComparison(fmt, proof, true) : trendExampleHtml(fmt);
    html += '<div class="trend-head"><h2>' + esc(fmt.name) + "</h2>";
    html += '<p class="trend-what">' + esc(fmt.what) + "</p>";
    var effort = window.tceTrendEffort && window.tceTrendEffort(id);
    if (effort) html += '<p class="business-effort">' + esc(effort) + '</p>';
    if (effort && !effort.startsWith('One take')) html += '<button class="btn quiet" type="button" data-script-instead="' + id + '">Show a one-take alternative</button>';
    html += '<div class="trend-decide" role="group" aria-label="Your choice on ' + esc(fmt.name) + '">';
    if (decided === "want") {
      html += '<p class="trend-said"><span class="tag is-ready">On your big ideas list</span></p>'
           + '<button class="btn quiet" type="button" data-trend-decide="' + id + '" data-choice="">Take it off the list</button>';
    } else if (decided === "pass") {
      html += '<p class="trend-said">You said not for you.</p>'
           + '<button class="btn quiet" type="button" data-trend-decide="' + id + '" data-choice="">Change my mind</button>';
    } else {
      html += '<button class="btn primary" type="button" data-trend-decide="' + id + '" data-choice="want">I want this one</button>'
           + '<button class="btn" type="button" data-trend-decide="' + id + '" data-choice="pass">Not for me</button>';
    }
    html += '<div role="status" style="width:100%;overflow-wrap:anywhere" data-trend-note>'+trendNote((state.hooks?.big_ideas || []).find(i=>i.trend_id===fmt.id))+'</div>';
    html += "</div></div>";
    html += '<div class="trend-about">';
    if (hasPair) {
      html += '<p><strong>' + esc(proof.source_label) + '</strong></p><p>' + esc(proof.observation) + '</p>'
           + '<p><strong>How it was edited</strong><br>' + esc(proof.mechanism) + '</p>'
           + (proof.remaining ? '<p><strong>Still to finish</strong><br>' + esc(proof.remaining) + '</p>' : '');
    }
    if (!hasPair && real[0] && real[0].watch) html += '<p class="trend-line"><strong>In the example: </strong>' + esc(real[0].watch) + "</p>";
    html += '<p class="trend-line"><strong>Why people watch it: </strong>' + esc(fmt.why) + "</p>";
    html += "</div></div>";
    if (hasPair) {
      if (real.length) html += '<details class="format-steps-box"><summary>Creator reference</summary>'
           + trendExampleHtml(fmt) + '<p>' + esc(real[0].watch || '') + '</p></details>';
    } else if (proof) {
      html += '<p class="owner-proof-needed">Needs a matching take</p>';
    }
    if (!hasPair && fmt.studio_example_url) {
      html += '<details class="format-steps-box studio-film"><summary>Watch TCE edit this format</summary>'
           + '<video controls playsinline preload="none" aria-label="' + esc(fmt.name) + ' editing example" src="'
           + esc(apiV1 + '/' + fmt.studio_example_url) + '"></video>'
           + '<p class="trend-line">Studio illustration with original animation and synthetic audio. Your edit uses your recording.</p></details>';
    }
    if (real.length > 1) {
      html += '<p class="trend-more">More real examples: ';
      html += real.slice(1).map(function (r) {
        return '<a href="' + esc(r.url) + '" target="_blank" rel="noopener">' + esc(r.title) + "</a> (" + esc(r.channel) + ")";
      }).join(", ");
      html += "</p>";
    }
    html += '<details class="format-steps-box" data-format-filming><summary>How you would film it, in ' + fmt.steps.length + " steps</summary>";
    html += '<p class="trend-line">' + esc(fmt.edit) + " " + esc(fmt.song) + "</p>";
    // T-29310: what only the edit adds (the interviewer's voice, titles, icons), and
    // that a repeating trend's set goes once per quality. Content from TCE, not UI text.
    if (fmt.post) html += '<p class="trend-line" data-format-post>' + esc(fmt.post) + "</p>";
    if (fmt.repeat) html += '<p class="trend-line" data-format-repeat>' + esc(fmt.repeat) + "</p>";
    html += '<ol class="format-steps">';
    fmt.steps.forEach(function (step) {
      html += '<li class="format-step"><img src="' + esc(formatDrawing(fmt, step)) + '" alt="Drawing: '
           + esc(step.label) + '" loading="lazy"><div><strong>' + esc(step.label) + "</strong><span>"
           + esc(step.does) + "</span>"
           + (step.screen ? '<span class="format-step-screen">On screen: ' + esc(step.screen) + "</span>" : "")
           + "</div></li>";
    });
    html += "</ol></details>";
    html += "</article>";
    return html;
  }

  function ownerComparison(item, proof, isFormat) {
    function choice(text, path, selected) {
      return '<button class="btn quiet" type="button" data-owner-version="' + esc(apiV1 + '/' + path) + '" aria-pressed="'
        + String(selected) + '">' + text + '</button>';
    }
    return '<div class="owner-grid-preview" data-owner-comparison>'
      + '<video controls muted loop playsinline preload="none" aria-label="' + esc(item.name) + '" src="'
      + esc(apiV1 + '/' + proof.edited_url) + '#t=0.01"></video>'
      + '<div class="trend-versions" role="group" aria-label="Choose a version">'
      + choice(isFormat ? 'With this format' : 'With this hook', proof.edited_url, true)
      + choice(isFormat ? 'Original excerpt' : 'Original take', proof.source_url, false) + '</div></div>';
  }

  function showOwnerVersion(button) {
    var comparison = button.closest('[data-owner-comparison]');
    var video = comparison.querySelector('video');
    var source = button.dataset.ownerVersion + '#t=0.01';
    if (video.getAttribute('src') === source) return;
    var playing = !video.paused;
    video.pause();
    video.preload = 'metadata';
    video.src = source;
    if (playing) video.play().catch(function () { /* Native controls remain available. */ });
    comparison.querySelectorAll('[data-owner-version]').forEach(function (item) {
      item.setAttribute('aria-pressed', String(item === button));
    });
  }

  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-owner-version]');
    if (button) showOwnerVersion(button);
  });

  var ownerClipWatch = null;
  function startOwnerPreviews() {
    if (ownerClipWatch) ownerClipWatch.disconnect();
    var videos = document.querySelectorAll('[data-owner-comparison] video');
    if (!videos.length) return;
    var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!('IntersectionObserver' in window)) {
      videos.forEach(function (video) { video.preload = 'metadata'; });
      return;
    }
    ownerClipWatch = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        var video = entry.target;
        if (entry.isIntersecting) {
          var firstView = video.preload === 'none';
          if (firstView) { video.preload = 'metadata'; video.load(); }
          if ((firstView || video.dataset.resume === 'yes') && video.muted && !reducedMotion) {
            video.play().catch(function () { /* The first frame and native Play control remain visible. */ });
          }
          delete video.dataset.resume;
        } else if (!video.paused) {
          video.dataset.resume = 'yes';
          video.pause();
        }
      });
    });
    videos.forEach(function (video) { ownerClipWatch.observe(video); });
  }

  async function trendDecide(id, choice) {
    const card=document.getElementById('format-'+id);
    if(!card || trendBusy.has(id))return;
    const note=card.querySelector('[data-trend-note]');
    const report=s=>{if(note?.isConnected){note.textContent=s;status(s);}};
    const buttons=card.querySelectorAll('[data-trend-decide]');
    const focus=card.contains(document.activeElement);
    buttons.forEach(b=>b.disabled=true);
    const body={choice:choice || null, request_id:window.TCEStudio.operationId()};
    trendBusy.set(id,body);trendEpoch++;
    report(choice==='want'?'Saving your idea. Recording comes after you review the script.':'Saving this choice');
    try {
      const data=await window.TCEStudio.saveIntent(api,'/hooks/formats/'+encodeURIComponent(id)+'/decide',body,report);
      if(!card.isConnected || state.route!=='trends')return;
      const fmt=data.formats?.find(f=>f.id===id);
      if(!fmt || (fmt.decision||null)!==body.choice)throw Error('Your choice changed. Refresh to check it.');
      syncTrends(data,id);
      if(focus && document.activeElement===document.body)card.querySelector('[data-trend-note] a,[data-trend-decide]')?.focus({preventScroll:true});
      status(choice==='want'?'Saved to your big ideas. Check progress on this card.':'Choice saved.');
    } catch(error) {
      report((error.message || 'Could not save.')+' Tap your choice to retry.');
      buttons.forEach(b=>b.disabled=false);
    } finally {trendBusy.delete(id);trendEpoch++;}
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest("[data-trend-decide],[data-trend-play]");
    if (!target || state.route !== "trends") return;
    var d = target.dataset;
    if (d.trendDecide !== undefined) {
      trendDecide(d.trendDecide, d.choice);
      return;
    }
    // The stills become the real video in place, playing, with YouTube's own controls.
    var fmt = (state.hooks && state.hooks.formats || []).filter(function (f) { return f.id === d.trendPlay; })[0];
    var real = fmt && (fmt.real || [])[0];
    if (!real) return;
    var frame = document.createElement("iframe");
    frame.className = "trend-video";
    frame.src = real.embed;
    frame.title = real.title + " by " + real.channel;
    frame.setAttribute("allow", "autoplay; encrypted-media; picture-in-picture; fullscreen");
    frame.setAttribute("allowfullscreen", "");
    target.replaceWith(frame);
  });

  /* T-26074: the format script boxes, the "Show real examples" word search and moving a
     format between videos left the page with the trend card above (T-25834, T-26039). The
     server still keeps a pick and its script for the recording cards. */

  /* T-25711: his color for every hook and headline in the Creatorz edit. Swatches only:
     each stays readable as the editor's 3D letters. */
  function hookStyle(style) {
    if (!style || !style.swatches) return "";
    var current = style.accent || "";
    var named = style.swatches.filter(function (s) { return s.hex === current; })[0];
    var html = '<article class="card hook-style" id="videoColor" aria-labelledby="hookStyleTitle">';
    html += '<h3 id="hookStyleTitle">Video color</h3>';
    html += '<p class="hook-style-now" id="hookStyleNow">' + (named
      ? "Every hook and headline in your Creatorz edits is drawn in " + esc(named.name) + "."
      : "Each video picks its color from its own footage. Choose one to use it on every video.") + "</p>";
    html += '<div class="hook-swatches">';
    style.swatches.forEach(function (s) {
      var on = s.hex === current;
      html += '<button type="button" class="hook-swatch' + (on ? " is-on" : "") + '" data-hook-accent="' + esc(s.hex)
           + '" aria-pressed="' + (on ? "true" : "false") + '"><span class="hook-swatch-dot" style="background:'
           + esc(s.hex) + '"></span>' + esc(s.name) + "</button>";
    });
    html += '<button type="button" class="hook-swatch' + (current ? "" : " is-on") + '" data-hook-accent=""'
         + ' aria-pressed="' + (current ? "false" : "true") + '">From the footage</button>';
    return html + "</div></article>";
  }

  /* T-26418, Ziv: "Show vidoes of those trending". Each trending video shows YouTube's
     own stills in turn, the same as a trend card, and plays in place on a tap. */
  function hookTrendPlayHtml(v) {
    if (!v.embed || !(v.frames || []).length) return "";
    var html = '<button type="button" class="trend-play hook-trend-play" data-hook-trend-play="' + esc(v.video_id)
         + '" aria-label="Play ' + esc(v.title || "the video") + (v.channel ? " by " + esc(v.channel) : "") + '">';
    (v.frames || []).forEach(function (src, i) {
      html += '<img src="' + esc(src) + '" alt="" loading="lazy" style="--i:' + i + '">';
    });
    return html + '<span class="trend-play-badge" aria-hidden="true">&#9654; Play</span></button>';
  }

  function trendingHtml(t) {
    var html = '<p class="hook-trending-said" id="hookTrendingSaid">' + esc(t.said) + "</p>";
    if (t.videos && t.videos.length) {
      html += '<ol class="hook-trending-list">';
      t.videos.forEach(function (v) {
        html += '<li class="hook-trend" data-trend="' + esc(v.video_id) + '">'
             + hookTrendPlayHtml(v)
             + '<a href="' + esc(v.url) + '" target="_blank" rel="noopener">' + esc(v.title || "Untitled") + "</a>"
             + '<span class="hook-trend-meta">' + esc(v.channel) + ", " + esc(Number(v.views).toLocaleString("en-US"))
             + " views, " + esc(Number(v.views_per_hour).toLocaleString("en-US")) + " an hour</span>"
             + (v.considered
               ? '<span class="hook-trend-on">On the list to prove</span>'
               : '<button type="button" class="btn quiet" data-hook-consider="' + esc(v.video_id) + '">Consider as a hook</button>')
             + "</li>";
      });
      html += "</ol>";
      html += '<p class="hook-trending-note">' + esc(t.note) + "</p>";
      html += '<button type="button" class="btn quiet" data-hook-trending="again">Look again</button>';
    }
    if (t.proposals && t.proposals.length) {
      html += '<h3 class="hook-proposals-title">New hooks to prove</h3><ul class="hook-proposals">';
      t.proposals.forEach(function (p) {
        html += "<li>" + esc(p.title) + ": " + esc(p.state) + "</li>";
      });
      html += "</ul>";
    }
    return html;
  }

  async function trendingAction(path, method, sentence) {
    var box = $("hookTrending");
    if (!box || hookBusy) return;
    hookBusy = true;
    status(sentence);
    box.setAttribute("aria-busy", "true");
    try {
      var t = await api(path, { method: method });
      if (state.route !== "hooks" || !$("hookTrending")) return;
      $("hookTrending").innerHTML = trendingHtml(t);
      status(t.said);
    } catch (error) {
      status(error && error.message ? error.message : "That did not load. Try again.");
    } finally {
      hookBusy = false;
      if ($("hookTrending")) $("hookTrending").removeAttribute("aria-busy");
    }
  }

  /* T-25911: the autoplay attribute alone left all ten clips frozen on their first frame in
     a real browser (27 Nov), and a phone saving battery can refuse it too. The page starts
     each clip itself while it is on screen and stops it once scrolled past, so ten clips
     never decode at once. A refused start marks the clip still: its badge says Play,
     and the first touch anywhere on the page starts every clip in view. */
  var hookClipWatch = null;

  function hookClipState(video, moving) {
    var box = video.closest(".hook-clip");
    if (box) box.classList.toggle("is-still", !moving);
  }

  function playHookClip(video) {
    if (!video.isConnected) return;
    video.muted = true;
    var started;
    try { started = video.play(); } catch (error) { hookClipState(video, false); return; }
    if (started && started.then) {
      started.then(function () { hookClipState(video, true); }, function () { hookClipState(video, false); });
    }
  }

  function hookClipOnScreen(video) {
    var r = video.getBoundingClientRect();
    return r.bottom > 0 && r.top < (window.innerHeight || document.documentElement.clientHeight);
  }

  function startHookClips() {
    if (hookClipWatch) { hookClipWatch.disconnect(); hookClipWatch = null; }
    var clips = Array.prototype.slice.call(document.querySelectorAll("video.hook-preview"));
    if (!clips.length) return;
    clips.forEach(function (video) {
      video.defaultMuted = true;
      video.muted = true;
      video.addEventListener("playing", function () { hookClipState(video, true); });
      // A pause the page did not make (the phone stopped it) shows the Play badge too.
      video.addEventListener("pause", function () {
        if (video.dataset.offscreen !== "1") hookClipState(video, false);
      });
    });
    if (!("IntersectionObserver" in window)) { clips.forEach(playHookClip); return; }
    hookClipWatch = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        var video = entry.target;
        if (entry.isIntersecting) { video.dataset.offscreen = ""; playHookClip(video); }
        else if (!video.paused) { video.dataset.offscreen = "1"; video.pause(); }
      });
    }, { threshold: 0 });
    clips.forEach(function (video) { hookClipWatch.observe(video); });
  }

  function wakeStillHookClips() {
    Array.prototype.forEach.call(document.querySelectorAll(".hook-clip.is-still video.hook-preview"), function (video) {
      if (hookClipOnScreen(video)) playHookClip(video);
    });
  }
  document.addEventListener("pointerdown", wakeStillHookClips, { passive: true });

  function hookTally(data) {
    return data.picked + " " + plural(data.picked, "hook") + " picked for this week, "
         + data.favorites + " " + plural(data.favorites, "favorite");
  }

  /* 28-Nov (T-26347): openings not proved yet, so he can see what take each one needs.
     Read only: nothing here can be picked until its proof clip passes and it moves up. */
  function hookWaiting(list) {
    if (!list.length) return "";
    var html = '<section class="card hook-waiting" aria-labelledby="hookWaitingTitle">'
      + '<h2 id="hookWaitingTitle">Not ready yet: ' + list.length + " more " + plural(list.length, "opening") + "</h2>"
      + '<p class="hook-waiting-lede">Each joins the openings above once a proof clip is made from one of your takes and passes the frame check.</p>'
      + '<ul class="hook-waiting-list">';
    list.forEach(function (hook) {
      html += '<li data-hook-waiting="' + esc(hook.id) + '"><h3>' + esc(hook.name) + "</h3>"
        + '<p class="hook-what">' + esc(hook.what) + "</p>"
        + '<p class="hook-record"><strong>On camera: </strong>' + esc(hook.record) + "</p>"
        + '<p class="hook-needs"><strong>Needs: </strong>' + esc(hook.waiting_for) + "</p></li>";
    });
    return html + "</ul></section>";
  }

  function hookCard(hook, data) {
    var id = esc(hook.id);
    var ownerExample = hook.owner_proof && !window.TCE_SCOPED;
    var hasPair = ownerExample && hook.owner_proof.status === 'verified';
    var html = '<article class="card hook-card' + (ownerExample && !hasPair ? ' missing-owner-take' : '') + (hook.pick ? " is-picked" : "") + '" data-hook-card="' + id + '" id="recipe-' + id + '" tabindex="-1">';
    // T-25911: the example on the left loops on its own on a phone. #t=0.6 paints a real
    // frame while it waits (a dark box read as nothing there), and startHookClips() plays it
    // as it scrolls into view; a phone that refuses gets a Play badge, not a still.
    if (hasPair) html += ownerComparison(hook, hook.owner_proof, false);
    else if (!ownerExample) html += '<div class="hook-clip" data-hook-clip="' + id + '">'
         + '<video class="hook-preview" src="' + esc(apiV1 + "/" + (window.TCE_SCOPED ? "hooks/" + encodeURIComponent(hook.id) + "/demo" : hook.preview_url)) + '?v=pinwheel2#t=0.6"'
         + ' muted loop playsinline autoplay preload="auto" aria-label="Moving example of '
         + esc(hook.name) + '"></video>'
         + '<span class="hook-clip-play" aria-hidden="true">&#9654; Play</span></div>';
    html += '<div class="hook-body"><div class="card-title-row"><h3>' + esc(hook.name) + "</h3>";
    html += '<button class="star' + (hook.favorite ? " is-on" : "") + '" type="button" data-hook-fav="' + id
         + '" aria-pressed="' + (hook.favorite ? "true" : "false") + '" aria-label="'
         + (hook.favorite ? "Remove from favorites" : "Add to favorites") + '">'
         + (hook.favorite ? "&#9733;" : "&#9734;") + "</button></div>";
    html += '<p class="hook-what">' + esc(hook.what) + "</p>";
    if (hasPair) html += '<p><strong>Your footage</strong> · ' + esc(hook.owner_proof.source_label)
         + '</p><p>' + esc(hook.owner_proof.observation) + '</p>';
    else if (ownerExample) html += '<p class="owner-proof-needed">Needs a matching take</p>';
    if (!ownerExample && !window.TCE_SCOPED && hook.has_example_footage) {
      html += '<details class="format-steps-box studio-film"><summary>Watch TCE edit the practice clip</summary>'
           + '<video controls playsinline preload="none" aria-label="' + esc(hook.name) + ' practice example" src="'
           + esc(apiV1 + '/hooks/' + encodeURIComponent(hook.id) + '/demo?v=pinwheel2') + '"></video></details>';
    }
    html += '<p class="hook-record"><strong>On camera: </strong>' + esc(hook.record) + "</p>";
    if (hook.pick) {
      hookAssignments(hook).forEach(function (pick) {
        var cid = pick.candidate_id || "";
        html += '<div class="hook-assignment"><p class="hook-placed"><span class="tag is-ready">This week</span> '
             + (pick.title ? "On “" + esc(pick.title) + "”. " : "") + esc(pick.why) + "</p>";
        if (pick.script && pick.script.detail) {
          html += '<p class="hook-script" data-hook-script="' + esc(pick.script.state || "") + '">'
               + '<strong>Script: </strong>' + esc(pick.script.detail) + "</p>";
        }
        html += '<a class="btn" href="make?hook=' + encodeURIComponent(id) + (cid ? '&amp;candidate=' + encodeURIComponent(cid) : '') + '">Open my video</a>';
        if (data.videos.length && (!cid || data.videos.some(function (v) { return v.candidate_id === cid; }))) {
          html += '<label class="hook-move"><span>Move to another video</span><select data-hook-move="' + id + '" data-from="' + esc(cid) + '">';
          if (!cid) html += '<option selected disabled value="">Choose a video</option>';
          data.videos.forEach(function (video) {
            html += '<option value="' + esc(video.candidate_id) + '"'
                 + (video.candidate_id === cid ? " selected" : "") + ">"
                 + esc(video.title) + "</option>";
          });
          html += "</select></label>";
        }
        html += '<div class="actions"><button class="btn quiet" type="button" data-hook-unpick="' + id
             + '" data-candidate="' + esc(cid) + '">Remove from this video</button></div></div>';
      });
    } else {
      html += '<a class="btn" href="make?hook=' + encodeURIComponent(id) + '">Try on my clip</a>';
      html += '<div class="actions"><button class="btn primary" type="button" data-hook-pick="' + id + '"'
           + (data.videos.length ? "" : " disabled") + ">Use it this week</button></div>";
    }
    return html + "</div></article>";
  }

  async function hookAction(path, method, body, sentence) {
    if (hookBusy) return;
    hookBusy = true;
    status(sentence);
    try {
      var data = method==="POST" && path.endsWith('/pick') ? await window.TCEStudio.saveIntent(api,path,body,status)
        : await api(path, { method: method, body: body });
      if (state.route !== "hooks") return;
      if (data && data.hooks) paintHooks(data);
      else await renderHooks();
    } catch (error) {
      status(error && error.message ? error.message : "That did not save. Try again.");
    } finally {
      hookBusy = false;
    }
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest("[data-hook-fav],[data-hook-pick],[data-hook-unpick],[data-hook-trending],[data-hook-consider],[data-hook-trend-play]");
    if (!target || state.route !== "hooks") return;
    var d = target.dataset;
    if (d.hookTrendPlay !== undefined) {
      var li = target.closest(".hook-trend");
      var link = li && li.querySelector("a");
      var frame = document.createElement("iframe");
      frame.className = "trend-video hook-trend-video";
      frame.src = "https://www.youtube-nocookie.com/embed/" + encodeURIComponent(d.hookTrendPlay) + "?autoplay=1&playsinline=1&rel=0";
      frame.title = link ? link.textContent : "Trending video";
      frame.setAttribute("allow", "autoplay; encrypted-media; picture-in-picture; fullscreen");
      frame.setAttribute("allowfullscreen", "");
      target.replaceWith(frame);
      return;
    }
    if (d.hookTrending !== undefined) {
      trendingAction("/hooks/trending" + (d.hookTrending === "again" ? "?again=1" : ""), "GET",
                     "Looking up this week's trending short videos on YouTube");
      return;
    }
    if (d.hookConsider !== undefined) {
      trendingAction("/hooks/trending/" + encodeURIComponent(d.hookConsider) + "/consider", "POST",
                     "Putting it on the list of new hooks to prove");
      return;
    }
    if (d.hookFav !== undefined) {
      var on = target.getAttribute("aria-pressed") !== "true";
      hookAction("/hooks/" + encodeURIComponent(d.hookFav) + "/favorite", "POST", { on: on },
                 on ? "Adding to your favorites" : "Taking it out of your favorites");
    } else if (d.hookPick !== undefined) {
      hookAction("/hooks/" + encodeURIComponent(d.hookPick) + "/pick", "POST", {},
                 "Finding the video this hook fits best");
    } else if (d.hookUnpick !== undefined) {
      hookAction("/hooks/" + encodeURIComponent(d.hookUnpick) + "/pick" + (d.candidate != null ? "?candidate_id=" + encodeURIComponent(d.candidate) : ""), "DELETE", undefined,
                 "Taking it out of this week");
    }
  });

  /* 15-Dec QC: the video color is chosen on Settings. Saved at once, like before. */
  document.addEventListener("click", async function (event) {
    var swatch = event.target.closest("[data-hook-accent]");
    if (!swatch || state.route !== "settings" || hookBusy) return;
    var accent = swatch.dataset.hookAccent || null;
    hookBusy = true;
    status(accent ? "Saving your color" : "Each video will pick its color from its footage");
    try {
      var data = await api("/hooks/style", { method: "POST", body: { accent: accent } });
      state.hookStyle = data.style;
      if (state.route === "settings") paintSettings();
      toast(accent ? "Saved. Your next edits use this color." : "Saved. Each video picks its color from its footage.");
    } catch (error) {
      toast(error && error.message ? error.message : "That did not save. Try again.", true);
    } finally {
      hookBusy = false;
    }
  });

  document.addEventListener("change", function (event) {
    var select = event.target.closest("[data-hook-move]");
    if (!select || state.route !== "hooks") return;
    hookAction("/hooks/" + encodeURIComponent(select.dataset.hookMove) + "/pick", "POST",
               { candidate_id: select.value, move_from: select.dataset.from ?? null }, "Moving the hook to that video");
  });

  /* This week: how many hooks are picked, a way into the library, and on each video
     the hook it opens with. Read after the week is drawn, so a slow read never holds
     the list; a failed read leaves the week exactly as it was. */
  function paintWeekHooks() {
    var box = $("weekHooks");
    if (!box) return;
    api("/hooks", { retry: false }).then(function (data) {
      if (!box.isConnected) return;
      var names = {};
      data.hooks.forEach(function (hook) {
        hookAssignments(hook).forEach(function (pick) {
          if (pick.candidate_id) (names[pick.candidate_id] = names[pick.candidate_id] || []).push(hook.name);
        });
      });
      var formatNames = {};  // T-25834: the trend format on each video
      (data.formats || []).forEach(function (fmt) {
        if (fmt.pick && fmt.pick.candidate_id) {
          (formatNames[fmt.pick.candidate_id] = formatNames[fmt.pick.candidate_id] || []).push(fmt.name);
        }
      });
      // T-26676: a link, not one more button that looks like every card's buttons.
      box.innerHTML = '<h2>Hooks for this week</h2><p class="section-hint">'
        + esc(hookTally(data)) + ". " + data.proved + " visual openings to choose from. "
        + '<a href="hooks" data-go="/hooks">Choose hooks</a></p>';
      Array.prototype.forEach.call(document.querySelectorAll("[data-hook-on]"), function (line) {
        var list = names[line.dataset.hookOn];
        var shapes = formatNames[line.dataset.hookOn];
        if (!list && !shapes) return;
        line.textContent = [list ? "Opens with: " + list.join(", ") : "", shapes ? "Format: " + shapes.join(", ") : ""]
          .filter(Boolean).join(". ");
        line.hidden = false;
      });
    }).catch(function () { /* the week stands without it */ });
  }

  // ------------------------------------------------------------- Topic room

  /* 23-Nov (F13): the topic and what the voice call changed on it are read at the same
     time, not one after the other. Each keeps its own answer to a failure, as before: a
     topic that cannot be read is the page's error at once (the voice read is not waited
     for), and voice activity that cannot be read is an empty panel (voiceActivity). The
     page is drawn once, when both are in, exactly as it was. */
  async function readRoom(candidateId) {
    var both = await Promise.all([
      api("/editorial/topics/" + encodeURIComponent(candidateId) + "/room"),
      voiceActivity()
    ]);
    var data = both[0];
    state.room = data;
    state.roomVoice = both[1].filter(function (item) {
      return item.candidate_id === data.candidate_id;
    });
  }

  async function renderRoom(candidateId) {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Opening the topic") + "</div>";
    await readRoom(candidateId);
    view.innerHTML = roomHtml(state.room, state.roomVoice);
    state.painted = "room:" + candidateId;
    status(roomStatus(state.room));
    paintRoomHook(candidateId);
  }

  /* T-26074 (Ziv, 27-Nov): "when I actually go into a specific video then I should have an
     option add a visual hook if it doesn't have an assigned hook and then I can choose for
     that specific video ... choosing a hook on a specific script before I record that
     actually does make some sense to me." Read after the topic is drawn, so a slow read
     never holds the page; a failed read leaves the topic exactly as it was. Owner only. */
  var roomHookOpen = false;

  function paintRoomHook(candidateId, data) {
    var box = $("roomHook");
    if (!box || (window.TCE_SCOPED && !window.TCE_STUDIO_PILOT)) return;
    var read = data ? Promise.resolve(data) : api("/hooks", { retry: false });
    read.then(function (lib) {
      if (!box.isConnected) return;
      state.roomHooks = lib;
      var inWeek = (lib.videos || []).some(function (v) { return v.candidate_id === candidateId; });
      var on = (lib.hooks || []).map(function (h) {
        var pick = hookAssignments(h).find(function (p) { return p.candidate_id === candidateId; });
        return pick && Object.assign({}, h, {pick: pick});
      }).filter(Boolean);
      var html = "<h2>Visual hook</h2>";
      if (on.length) {
        on.forEach(function (hook) {
          html += '<p class="room-hook-on"><span class="tag is-ready">Opens with</span> <strong>' + esc(hook.name)
               + "</strong>. " + esc(hook.what) + "</p>";
          if (hook.pick.script && hook.pick.script.detail) {
            html += '<p class="section-hint" data-room-hook-script="' + esc(hook.pick.script.state || "") + '">'
                 + esc(hook.pick.script.detail) + "</p>";
          }
        });
      } else if (inWeek) {
        html += '<p class="section-hint">No visual hook on this video yet. Choose one before you record and '
             + "TCE writes the opening line for it.</p>";
      } else {
        html += '<p class="section-hint">Visual hooks go on this week\'s videos. Put this topic in this week first, '
             + "then add one here.</p>";
      }
      if (inWeek) {
        html += '<div class="actions"><button class="btn' + (on.length ? "" : " primary") + '" type="button" data-room-hook-open="1"'
             + ' aria-expanded="' + (roomHookOpen ? "true" : "false") + '">'
             + (on.length ? "Change the visual hook" : "Add a visual hook") + "</button></div>";
        if (roomHookOpen) {
          html += '<ul class="room-hook-list" aria-label="Visual hooks to choose from">';
          (lib.hooks || []).forEach(function (hook) {
            var here = on.some(function (h) { return h.id === hook.id; });
            html += '<li class="room-hook-item"><div><strong>' + esc(hook.name) + (hook.favorite ? " &#9733;" : "")
                 + "</strong><span>" + esc(hook.what) + "</span></div>"
                 + (here ? '<span class="tag is-ready">On this video</span>'
                         : '<button class="btn" type="button" data-room-hook-pick="' + esc(hook.id) + '">Use this one</button>')
                 + "</li>";
          });
          html += "</ul>";
          html += '<p class="section-hint"><a href="hooks" data-go="/hooks">See every hook play on the Hooks page</a></p>';
        }
      }
      box.innerHTML = html;
      box.hidden = false;
    }).catch(function () { /* the topic stands without it */ });
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest("[data-room-hook-open],[data-room-hook-pick]");
    if (!target || state.route !== "room" || !state.room) return;
    var candidateId = state.room.candidate_id;
    if (target.dataset.roomHookOpen !== undefined) {
      roomHookOpen = !roomHookOpen;
      paintRoomHook(candidateId, state.roomHooks);
      return;
    }
    if (hookBusy) return;
    hookBusy = true;
    status("Putting the hook on this video and writing its opening");
    window.TCEStudio.saveIntent(api,"/hooks/" + encodeURIComponent(target.dataset.roomHookPick) + "/pick",
        {candidate_id:candidateId},status)
      .then(function (data) {
        roomHookOpen = false;
        if (state.route === "room" && state.room && state.room.candidate_id === candidateId) paintRoomHook(candidateId, data);
        status("Hook added. TCE is writing the opening line for it.");
      })
      .catch(function (error) { status(error && error.message ? error.message : "That did not save. Try again."); })
      .then(function () { hookBusy = false; });
  });

  function roomStatus(data) { return "Version " + ((data.brief || {}).version || 1); }

  function roomHtml(data, voiceItems) {
    var brief = data.brief || {};
    var blocks = brief.blocks || [];

    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Topic</p>';
    html += "<h1>" + esc(data.title) + "</h1>";
    html += suggestedTitle(data);
    html += solutionIdentity(data);
    if (data.provenance) html += '<p class="lede">' + esc(data.provenance) + "</p>";
    html += "</div>";
    if (data.suggested_title && data.suggested_title !== data.title) {
      html += '<div class="actions"><button class="btn" type="button" data-title-review="1">Review suggested title</button></div>';
    }

    html += pairTabs("topic", data.candidate_id, data.script ? data.script.packet_id : null);
    html += lengthRow(data);
    if (!window.TCE_SCOPED && data.candidate_id) html += '<p><a href="' + prefix + '/growth?topic=' + esc(data.candidate_id) + '">Instagram openings and shot list</a></p>';
    html += voicePanel(voiceItems);

    html += sourceIdentity(data);
    if (data.timely) html += '<span class="tag is-timely">Timely</span>';
    html += '<span class="tag">Version ' + (brief.version || 1) + "</span>";

    if (data.decision) {
      html += '<p class="section-hint">' + esc(decisionSentence(data.decision, data.script)) + "</p>";
    } else {
      html += decideButtons(data.candidate_id, false);
    }

    html += "<h2>The thinking</h2>";
    html += '<p class="section-hint">Change any block yourself. Every change is shown as a before and after before it is kept, and every version stays in the history.</p>';
    blocks.forEach(function (block) { html += briefBlock(block); });

    html += "<h2>The script</h2>";
    if (data.script) {
      html += '<p class="section-hint">Version ' + data.script.version + ", " + esc(data.script.status) + ".</p>";
      // A new script on its way over this one says so, and what filming first does.
      if (data.script_request && data.script_request.pending) {
        html += '<p class="section-hint">' + esc(data.script_request.sentence) + "</p>";
      }
      // Recording lives in the bar at the bottom of the screen, one tap from
      // here. This is for reading and changing the words, which is a different
      // errand.
      html += '<div class="actions"><button class="btn" type="button" data-open-script="'
           + esc(data.script.packet_id) + '">Read and change the script</button></div>';
    } else {
      html += '<p class="section-hint">' + esc(data.script_note) + "</p>";
      // A script already on its way saves itself; asking again changes nothing.
      if (!(data.script_request && data.script_request.pending)) {
        html += '<div class="actions"><button class="btn primary" type="button" data-ask-script="'
             + esc(data.candidate_id) + '">Prepare the script</button></div>';
      }
    }

    // T-26074: the video's own visual hook, filled in by paintRoomHook (owner only).
    html += '<section class="room-hook hooks-entry" id="roomHook" aria-live="polite" hidden></section>';

    if ((data.history || []).length > 1) {
      html += "<h2>History</h2>";
      html += '<div class="card-list">';
      data.history.slice().reverse().forEach(function (entry) {
        html += '<article class="card' + (entry.is_current ? "" : " is-dim") + '">';
        html += "<h3>Version " + entry.version + (entry.is_current ? " (current)" : "") + "</h3>";
        html += '<p class="big-idea">' + esc(entry.note || originSentence(entry.origin)) + "</p>";
        html += '<span class="source">' + esc(when(entry.created_at)) + "</span>";
        if (!entry.is_current) {
          html += '<div class="actions"><button class="btn quiet" type="button" data-restore="'
               + entry.version + '">Go back to this version</button></div>';
        }
        html += "</article>";
      });
      html += "</div>";
    }

    return html + "</div>";
  }

  function originSentence(origin) {
    return {
      seed: "Arranged from the idea as the engine proposed it.",
      change_set: "Changed by you.",
      manual: "Written by you.",
      undo: "Restored from an earlier version."
    }[origin] || "";
  }

  /* One switcher, on both screens. They are two views of the same idea - the
     thinking and the words - and moving between them was a button that read like
     leaving the page. */
  function pairTabs(active, candidateId, packetId) {
    if (!candidateId) return "";
    var html = '<div class="chips" role="group" aria-label="This idea">';
    html += '<button class="chip" type="button" data-open-room="' + esc(candidateId)
         + '" aria-pressed="' + (active === "topic" ? "true" : "false") + '">The topic</button>';
    if (packetId) {
      html += '<button class="chip" type="button" data-open-script="' + esc(packetId)
           + '" aria-pressed="' + (active === "script" ? "true" : "false") + '">The script</button>';
    } else {
      html += '<button class="chip" type="button" disabled '
           + 'title="No script yet">The script</button>';
    }
    return html + "</div>";
  }

  var BLOCK_LABELS = {
    topic: "Topic", audience: "Who it helps", big_idea: "The point",
    why_now: "Why now", why_this_is_yours: "Why this is yours",
    distinctive_perspective: "Your angle", evidence: "What it rests on",
    claims_to_avoid: "Claims to avoid", takeaway: "What they should take away",
    cta: "What to ask for"
  };

  function briefBlock(block) {
    var html = '<section class="block" data-field="' + esc(block.field) + '">';
    html += "<h4>" + esc(BLOCK_LABELS[block.field] || block.field) + "</h4>";
    if (block.written) {
      html += "<p>" + esc(block.value) + "</p>";
    } else {
      html += '<p class="unwritten">Nothing written yet.</p>';
    }
    html += '<div class="block-actions">';
    html += '<button class="icon-btn" type="button" data-edit="' + esc(block.field)
         + '" aria-label="Edit ' + esc(BLOCK_LABELS[block.field] || block.field)
         + '" title="Edit">&#9998;</button>';
    html += '<button class="btn quiet" type="button" data-rewrite="' + esc(block.field) + '">Ask for a rewrite</button>';
    html += "</div></section>";
    return html;
  }

  /* Edit in place. This was a window.prompt, which on a phone is a cramped
     single-line box over a greyed page - the worst possible surface for the
     paragraph he is actually rewriting. Now the block turns into a textarea
     sized to its own content, and Save writes a new version directly.

     No diff sheet for his own typing: the diff exists so an assistant cannot
     change his words without showing him, and he is looking at the words he
     just typed. History and restore are untouched. */
  function openInlineEdit(field) {
    var section = document.querySelector('.block[data-field="' + field + '"]');
    if (!section || section.dataset.editing === "1") return;
    var block = (state.room.brief.blocks || []).filter(function (b) {
      return b.field === field;
    })[0];
    if (!block) return;

    section.dataset.editing = "1";
    var label = BLOCK_LABELS[field] || field;
    var current = block.value || "";
    var body = section.querySelector("p");
    var actions = section.querySelector(".block-actions");
    if (body) body.hidden = true;
    if (actions) actions.hidden = true;

    var editor = document.createElement("div");
    editor.className = "block-editor";
    editor.innerHTML =
      '<textarea class="block-input" aria-label="' + esc(label) + '"></textarea>'
      + '<div class="block-actions">'
      + '<button class="btn primary" type="button" data-save="1">Save</button>'
      + '<button class="btn quiet" type="button" data-cancel="1">Cancel</button>'
      + "</div>";
    section.appendChild(editor);

    var input = editor.querySelector(".block-input");
    input.value = current;
    // Grow to the text rather than making him scroll a three-line window.
    var grow = function () {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight + 4, 400) + "px";
    };
    input.addEventListener("input", grow);
    grow();
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);

    var close = function () {
      editor.remove();
      if (body) body.hidden = false;
      if (actions) actions.hidden = false;
      delete section.dataset.editing;
    };

    editor.querySelector("[data-cancel]").addEventListener("click", close);
    editor.querySelector("[data-save]").addEventListener("click", async function () {
      var next = input.value;
      if (next === current) { close(); return; }
      var save = editor.querySelector("[data-save]");
      save.disabled = true;
      save.textContent = "Saving";
      try {
        var result = await api("/editorial/topics/" + state.room.candidate_id + "/brief", {
          method: "POST",
          body: { field: field, value: next, base_version: state.room.brief.version }
        });
        state.room = result.room;
        toast("Saved as version " + result.version + ". The old one is in History.");
        await render();
      } catch (error) {
        save.disabled = false;
        save.textContent = "Save";
        toast(error.message, true);
        if (error.status === 409) await render();
      }
    });
  }

  /* Quick rewrites are the same conversation, with the instruction written for
   * him and the field named precisely. No second backend path: whatever comes
   * back is a proposal, reviewed exactly like one he typed himself. */
  var QUICK_ACTIONS = [
    ["practical", "Make it more practical"],
    ["plain", "Make it less corporate"],
    ["me", "Make it sound more like me"],
    ["shorter", "Make it shorter"],
    ["opinion", "Make it more opinionated"],
    ["coaching", "Tie it harder to coaching"],
    ["nosell", "Take the sales angle out"]
  ];

  var QUICK_INSTRUCTIONS = {
    practical: "more practical: say what to actually do, not what to understand",
    plain: "less corporate: plain words a coach would say out loud",
    me: "more like me: direct, opinionated, no hedging, no consultant vocabulary",
    shorter: "shorter: same point, fewer words, nothing padded",
    opinion: "more opinionated: take a clear position instead of presenting options",
    coaching: "tied harder to coaching: make the cost to their clients explicit",
    nosell: "with the sales angle removed: teach the point, do not pitch"
  };

  async function openRewrite(field) {
    var label = BLOCK_LABELS[field] || field;
    state.talkMode = "propose";
    var sheet = $("talkSheet");
    $("talkTitle").textContent = "Ask for a rewrite";
    $("talkContext").textContent = label;
    $("talkBody").innerHTML = working("Opening the conversation");
    sheet.hidden = false;

    try {
      state.thread = await api("/editorial/threads", {
        method: "POST",
        body: { context_type: "topic", context_id: state.room.candidate_id,
                label: state.room.title }
      });
    } catch (error) {
      $("talkBody").innerHTML = '<p class="notice is-bad">' + esc(error.message) + "</p>";
      return;
    }

    // Quick actions replace the mode row: in here the mode is not a choice, it
    // is the whole point, so offering Discuss would only be a way to get nothing.
    var foot = sheet.querySelector(".sheet-foot");
    var chips = '<div class="chips">' + QUICK_ACTIONS.map(function (a) {
      return '<button class="chip" type="button" data-quick="' + a[0] + '">' + esc(a[1]) + "</button>";
    }).join("") + "</div>";
    foot.innerHTML = chips
      + '<textarea id="talkInput" rows="2" placeholder="Or say exactly what you want changed..."></textarea>'
      + '<div class="talk-controls">'
      + '<button class="btn quiet" id="speakBtn" type="button" aria-pressed="false">Read aloud</button>'
      + '<button class="btn primary" id="talkSend" type="button">Ask for it</button>'
      + '</div>';

    foot.querySelectorAll("[data-quick]").forEach(function (chip) {
      chip.addEventListener("click", function () {
        sendRewrite(field, label, QUICK_INSTRUCTIONS[chip.dataset.quick]);
      });
    });
    $("talkSend").addEventListener("click", function () {
      var custom = $("talkInput").value.trim();
      if (!custom) { toast("Pick one, or say what you want changed."); return; }
      sendRewrite(field, label, custom);
    });
    bindVoiceControls(foot);

    renderTalk();
  }

  async function sendRewrite(field, label, instruction) {
    // The field key is named explicitly so the model cannot drift onto another
    // block, and `changes.propose` refuses it if it does anyway.
    var text = 'Rewrite the "' + label + '" block (field key `' + field + '`) to be '
             + instruction + ". Propose a change to that field only.";
    $("talkBody").innerHTML = working("Asking for a rewrite of " + label.toLowerCase());
    try {
      var result = await api("/editorial/threads/" + state.thread.thread_id + "/messages", {
        method: "POST", body: { text: text, mode: "propose" }
      });
      state.thread.messages = (state.thread.messages || []).concat(result.messages);
      renderTalk();
      startTalkPoll();
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* Editing a block does not write it. It builds a proposal, shows the
   * before and after, and waits. Same contract the assistant will use, so the
   * review sheet is proven by hand before anything speaks into it. */
  async function openChange(field) {
    var block = (state.room.brief.blocks || []).filter(function (b) { return b.field === field; })[0];
    if (!block) return;
    var label = BLOCK_LABELS[field] || field;
    var current = block.value || "";
    var next = window.prompt("Change: " + label + "\n\nWrite the new wording. Nothing is saved until you accept it.", current);
    if (next === null) return;
    if (next === current) { toast("That is what it already says."); return; }

    try {
      var proposal = await api("/editorial/change-sets", {
        method: "POST",
        body: {
          target_type: "candidate_brief",
          target_id: state.room.candidate_id,
          base_version: state.room.brief.version,
          summary: "Change " + label.toLowerCase(),
          origin: "quick_action",
          operations: [{ op: "set_field", field: field, after: next }]
        }
      });
      showProposal(proposal, label);
    } catch (error) {
      toast(error.message, true);
    }
  }

  function showProposal(proposal, label) {
    state.pending = proposal;
    var sheet = $("talkSheet");
    $("talkTitle").textContent = "Proposed change";
    $("talkContext").textContent = proposal.summary || label || "";
    var body = $("talkBody");

    var html = "";
    if (!(proposal.validation || {}).ok) {
      ((proposal.validation || {}).issues || []).forEach(function (issue) {
        html += '<p class="notice is-bad">' + esc(issue.message) + "</p>";
      });
    }
    (proposal.operations || []).forEach(function (op) {
      html += '<div class="op">';
      html += '<div class="diff">';
      html += '<div class="diff-half diff-before"><h5>Before</h5><p>'
           + (op.before === null || op.before === undefined || op.before === ""
              ? '<span class="unwritten">Nothing written yet.</span>'
              : esc(op.before)) + "</p></div>";
      html += '<div class="diff-half diff-after"><h5>After</h5><p>' + esc(op.after) + "</p></div>";
      html += "</div>";
      if (op.rationale) html += '<p class="diff-why">' + esc(op.rationale) + "</p>";
      html += "</div>";
    });
    body.innerHTML = html;

    // The review sheet is a decision, not a conversation.
    sheet.querySelector(".sheet-foot").innerHTML =
        '<div class="btn-row">'
      + '<button class="btn primary" type="button" id="acceptChange">Use the new version</button>'
      + '<button class="btn quiet" type="button" id="rejectChange">Keep what I have</button>'
      + "</div>";
    $("acceptChange").addEventListener("click", acceptPending);
    $("rejectChange").addEventListener("click", rejectPending);
    sheet.hidden = false;
  }

  function reviewSuggestedTitle() {
    var room = state.room;
    if (!room || !room.suggested_title || room.suggested_title === room.title) return;
    var sheet = $("talkSheet");
    $("talkTitle").textContent = "Suggested title";
    $("talkContext").textContent = "Review the wording before changing this idea.";
    $("talkBody").innerHTML = '<div class="diff">'
      + '<div class="diff-half diff-before"><h5>Current title</h5><p>' + esc(room.title) + '</p></div>'
      + '<div class="diff-half diff-after"><h5>Suggested title</h5><p>' + esc(room.suggested_title) + '</p></div>'
      + '</div><p class="section-hint">Your script, decisions and recording order stay as they are.</p>';
    sheet.querySelector(".sheet-foot").innerHTML = '<div class="btn-row">'
      + '<button class="btn primary" type="button" id="acceptSuggestedTitle">Use this title</button>'
      + '<button class="btn quiet" type="button" id="keepSuggestedTitle">Keep current title</button></div>';
    $("keepSuggestedTitle").addEventListener("click", closeSheet);
    $("acceptSuggestedTitle").addEventListener("click", async function () {
      var button = $("acceptSuggestedTitle");
      button.disabled = true;
      button.textContent = "Saving the title";
      try {
        await api("/editorial/topics/" + encodeURIComponent(room.candidate_id)
          + "/suggested-title/accept", {
          method: "POST",
          body: { expected_title: room.title, suggested_title: room.suggested_title }
        });
        closeSheet();
        toast("Title saved.");
        await render();
      } catch (error) {
        button.disabled = false;
        button.textContent = "Use this title";
        toast(error.message, true);
        if (error.status === 409) { closeSheet(); await render(); }
      }
    });
    sheet.hidden = false;
  }

  async function acceptPending() {
    if (!state.pending) return;
    var button = $("acceptChange");
    button.disabled = true;
    button.textContent = "Saving the new version";
    try {
      await api("/editorial/change-sets/" + state.pending.id + "/apply", { method: "POST", body: {} });
      closeSheet();
      toast("Saved. The previous version is in the history.");
      await render();
      showCurrentScript();
    } catch (error) {
      button.disabled = false;
      button.textContent = "Use the new version";
      // A conflict is the one error worth keeping the sheet open for.
      toast(error.message, true);
      if (error.status === 409) { closeSheet(); await render(); showCurrentScript(); }
    }
  }

  /* An accepted script edit is a new version with its own address. The page used
     to stay on the version it opened, so the next edit was made on the old text
     and is now refused as a conflict (review, 28-Sep-2026). Move to the current
     version instead; History still opens the old ones. */
  function showCurrentScript() {
    var route = parse();
    if (route.name !== "workshop" || !state.workshop) return;
    var versions = state.workshop.versions || [];
    for (var i = 0; i < versions.length; i++) {
      if (versions[i].status === "superseded") continue;
      if (versions[i].packet_id !== route.id) go("/scripts/" + versions[i].packet_id, true);
      return;
    }
  }

  async function rejectPending() {
    if (!state.pending) return;
    try { await api("/editorial/change-sets/" + state.pending.id + "/reject", { method: "POST" }); }
    catch (error) { /* Turning it down must always succeed from his side. */ }
    closeSheet();
    toast("Kept what you had.");
  }

  function closeSheet() {
    var sheet = $("talkSheet");
    if (window.speechSynthesis) { try { window.speechSynthesis.cancel(); } catch (e) { /**/ } }
    sheet.hidden = true;
    state.pending = null;
    state.thread = null;
    if (state.talkTimer) { clearInterval(state.talkTimer); state.talkTimer = null; }
  }

  // ----------------------------------------------------------- conversation

  /* The assistant runs on the desktop worker at roughly one job a minute, so
   * every turn is: store it, show it as thinking, poll. There is no spinner in
   * here without a sentence attached to it. */

  function restoreTalkFooter() {
    var foot = $("talkSheet").querySelector(".sheet-foot");
    foot.innerHTML = TALK_FOOTER;
    var draftKey = "tce-talk-draft:" + (state.talkContext ? state.talkContext.type + ":" + state.talkContext.id : "general");
    var draftInput = foot.querySelector("#talkInput");
    if (draftInput) {
      try { draftInput.value = localStorage.getItem(draftKey) || ""; } catch (e) { /**/ }
      draftInput.dataset.draftKey = draftKey;
      draftInput.addEventListener("input", function () { try { localStorage.setItem(draftKey, draftInput.value); } catch (e) { /**/ } });
    }
    foot.querySelectorAll("[data-mode]").forEach(function (chip) {
      chip.setAttribute("aria-pressed", chip.dataset.mode === state.talkMode ? "true" : "false");
      chip.addEventListener("click", function () {
        state.talkMode = chip.dataset.mode;
        foot.querySelectorAll("[data-mode]").forEach(function (c) {
          c.setAttribute("aria-pressed", c.dataset.mode === state.talkMode ? "true" : "false");
        });
      });
    });
    var send = foot.querySelector("#talkSend");
    if (send) send.addEventListener("click", sendTalk);
    bindVoiceControls(foot);
  }

  /* The footer markup is rebuilt whenever the sheet changes purpose, so the
     read-aloud control is bound from one place rather than once at boot.
     Dictation is gone: talking is the voice call now (voiceCallUrl). */
  function bindVoiceControls(foot) {
    var speaker = foot.querySelector("#speakBtn");
    if (speaker) {
      var on = false;
      try { on = localStorage.getItem("tce-speak-replies") === "1"; } catch (e) { /**/ }
      speaker.setAttribute("aria-pressed", on ? "true" : "false");
      speaker.addEventListener("click", toggleSpeakReplies);
    }
  }

  async function openTalk() {
    var context = state.talkContext;
    if (!context) return;
    var sheet = $("talkSheet");
    $("talkTitle").textContent = "Talk about this";
    $("talkContext").textContent = context.label || "";
    $("talkBody").innerHTML = working("Opening the conversation");
    restoreTalkFooter();
    sheet.hidden = false;
    try {
      state.thread = await api("/editorial/threads", {
        method: "POST",
        body: { context_type: context.type, context_id: context.id, label: context.label }
      });
      state.talkMode = state.thread.last_mode === "propose" ? "propose" : "discuss";
      restoreTalkFooter();
      renderTalk();
      if (state.thread.pending) startTalkPoll();
    } catch (error) {
      $("talkBody").innerHTML = '<p class="notice is-bad">' + esc(error.message) + "</p>";
    }
  }

  function renderTalk() {
    var body = $("talkBody");
    var messages = (state.thread && state.thread.messages) || [];
    if (!messages.length) {
      var isRoom = state.talkContext && state.talkContext.type === "room";
      var opener = isRoom
        ? "Talk about the ideas as a set, before you pick one. Which of these is "
          + "actually strongest? Is the mix wrong? Does any of this say what I "
          + "really do? Nothing here changes a topic."
        : "Think out loud. In Discuss nothing changes, whatever you ask for.";
      body.innerHTML = '<div class="empty"><strong>'
        + (isRoom ? "Talk it through first" : "Nothing said yet") + "</strong>"
        + esc(opener) + "</div>";
      return;
    }
    var html = "";
    messages.forEach(function (m) {
      var who = m.role === "editor" ? "You" : "TCE";
      html += '<div class="msg is-' + esc(m.role)
           + (m.status === "queued" ? " is-queued" : "") + '">';
      html += '<div class="who">' + esc(who) + "</div>";
      html += '<div class="bubble">';
      if (m.status === "queued") {
        html += esc(m.status_detail || "Thinking about this.");
      } else if (m.status === "failed") {
        html += esc(m.status_detail || "That turn did not finish.");
      } else {
        html += esc(m.text);
      }
      html += "</div>";
      if (m.change_set_id) {
        html += '<div class="actions"><button class="btn primary" type="button" '
             + 'data-review="' + esc(m.change_set_id) + '">Review the change</button></div>';
      }
      html += "</div>";
    });
    body.innerHTML = html;
    body.scrollTop = body.scrollHeight;
  }

  /* 23-Nov (F13): the reply is looked for 1 s after he sends, then 2 s, then every 4 s
     (what it always was), and again 1 s after anything in the thread changes. While a
     reply is being written it never waits longer than 4 s; it stops when the reply
     lands, or after five minutes, as before. */
  var TALK_POLL_MS = [1000, 2000, 4000];

  function startTalkPoll() {
    if (state.talkTimer) clearInterval(state.talkTimer);
    var started = Date.now();
    var token = state.talkPoll = {};   // a newer start (another send) replaces this one
    var step = 0;
    var seen = JSON.stringify(state.thread);
    function next() {
      state.talkTimer = setTimeout(beat, TALK_POLL_MS[Math.min(step, TALK_POLL_MS.length - 1)]);
      step += 1;
    }
    async function beat() {
      if (state.talkPoll !== token) return;
      if (!state.thread || $("talkSheet").hidden) { state.talkTimer = null; return; }
      try {
        var fresh = await api("/editorial/threads/" + state.thread.thread_id);
        if (state.talkPoll !== token || !state.thread) return;
        var wasPending = state.thread.pending;
        state.thread = fresh;
        renderTalk();
        var now = JSON.stringify(fresh);
        if (now !== seen) { seen = now; step = 0; }
        if (!fresh.pending) {
          state.talkTimer = null;
          if (wasPending) {
            var last = (fresh.messages || []).filter(function (m) {
              return m.role === "assistant" && m.status === "complete";
            }).pop();
            if (last) speak(last.text);
          }
          return;
        }
      } catch (error) { /* a dropped poll is not worth a toast; the next one retries */ }
      // Five minutes is well past the worker's usual minute. Stop guessing and
      // let the row say what it says.
      if (Date.now() - started > 300000) { state.talkTimer = null; return; }
      next();
    }
    next();
  }

  async function sendTalk() {
    var input = $("talkInput");
    var text = input && input.value.trim();
    if (!text) { toast("Say something first."); return; }
    var send = $("talkSend");
    if (send) { send.disabled = true; send.textContent = "Sending"; }
    try {
      var result = await api("/editorial/threads/" + state.thread.thread_id + "/messages", {
        method: "POST", body: { text: text, mode: state.talkMode }
      });
      if (input.value.trim() === text) {
        input.value = "";
        try { if (input.dataset.draftKey) localStorage.removeItem(input.dataset.draftKey); } catch (e) { /**/ }
      }
      state.thread.messages = (state.thread.messages || []).concat(result.messages);
      renderTalk();
      startTalkPoll();
    } catch (error) {
      toast(error.message, true);
    } finally {
      if (send) { send.disabled = false; send.textContent = "Send"; }
    }
  }

  // ------------------------------------------------------------------ voice

  /* Talking used to be dictation into the typed box. That path is gone: the
   * Talk button opens a real voice call (voiceCallUrl), where an agent hears
   * him, applies what he agrees to and says what it did. Typed chat stays, and
   * replies can still be read out loud. */

  /* Say the reply out loud. Browser speech, so it costs nothing and needs no
   * key. Off unless he turned it on, because a phone that starts talking in a
   * quiet room is a worse surprise than a silent one. */
  function speak(text) {
    if (!window.speechSynthesis) return;
    var on = false;
    try { on = localStorage.getItem("tce-speak-replies") === "1"; } catch (e) { /**/ }
    if (!on || !text) return;
    try {
      window.speechSynthesis.cancel();
      var utterance = new SpeechSynthesisUtterance(text);
      utterance.rate = 1.05;
      window.speechSynthesis.speak(utterance);
    } catch (e) { /* never let speech break the page */ }
  }

  function toggleSpeakReplies() {
    var on = false;
    try {
      on = localStorage.getItem("tce-speak-replies") === "1";
      localStorage.setItem("tce-speak-replies", on ? "0" : "1");
    } catch (e) { /**/ }
    if (on && window.speechSynthesis) window.speechSynthesis.cancel();
    toast(on ? "Replies stay silent." : "Replies will be read out loud.");
    var btn = $("speakBtn");
    if (btn) btn.setAttribute("aria-pressed", on ? "false" : "true");
  }

  async function reviewFromThread(changeSetId) {
    try {
      var proposal = await api("/editorial/change-sets/" + changeSetId);
      if (proposal.state !== "proposed") {
        toast("That one is already " + proposal.state + ".");
        return;
      }
      showProposal(proposal, proposal.summary);
    } catch (error) {
      toast(error.message, true);
    }
  }

  // -------------------------------------------------------- Script workshop

  async function renderWorkshop(packetId) {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Opening the script") + "</div>";
    var data = await api("/editorial/packets/" + encodeURIComponent(packetId) + "/workshop");
    state.workshop = data;

    var tabs = [
      { key: "outline", label: "Outline" },
      { key: "script", label: "Full script" },
      { key: "openings", label: "Openings" },
      { key: "posts", label: "Post versions" }
    ];

    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Script workshop</p>';
    html += "<h1>Version " + data.version + "</h1>";
    html += '<p class="lede">' + esc(data.outline.length) + " " + plural(data.outline.length, "point")
         + ", " + data.script.length + " " + plural(data.script.length, "line") + ".</p></div>";

    html += pairTabs("script", data.candidate_id, data.packet_id);
    html += lengthRow(data);
    if (data.script_request && data.script_request.pending) {
      html += '<p class="section-hint">' + esc(data.script_request.sentence) + '</p>';
    }

    if (data.frozen_reason) html += '<p class="notice">' + esc(data.frozen_reason) + "</p>";
    if ((data.public_safety || {}).status === "issues") {
      html += '<p class="notice is-bad">This version has '
           + (data.public_safety.issues || []).length + " flagged "
           + plural((data.public_safety.issues || []).length, "line") + ". Check before recording.</p>";
    }

    html += '<div class="chips" role="group" aria-label="Parts of the script">';
    tabs.forEach(function (tab) {
      html += '<button class="chip" type="button" data-wtab="' + tab.key + '" aria-pressed="'
           + (state.workshopTab === tab.key ? "true" : "false") + '">' + esc(tab.label) + "</button>";
    });
    html += "</div>";

    if (state.workshopTab === "outline") {
      html += listBlocks(data.outline, "Point");
    } else if (state.workshopTab === "script") {
      html += listBlocks(data.script, "Line");
    } else if (state.workshopTab === "openings") {
      var openings = data.openings || {};
      html += '<p class="section-hint">Three at a time. Asking for more re-ranks them rather than making the list longer.</p>';
      (openings.shown || []).forEach(function (hook, index) {
        var inUse = hook.id === openings.selected_hook_id;
        html += '<section class="block' + (inUse ? " is-current" : "") + '">';
        html += "<h4>" + (hook.opening_style ? esc(hook.opening_style) + " / " : "")
             + (index === 0 ? "Recommended" : "Option " + (index + 1))
             + (inUse ? " &middot; in use" : "") + "</h4>";
        html += "<p>" + esc(hook.text || hook.line || "") + "</p>";
        if (hook.question || hook.viewer_question) {
          html += '<p class="diff-why">' + esc(hook.question || hook.viewer_question) + "</p>";
        }
        // Choosing was the whole point of the tab and there was no way to do it.
        html += '<div class="block-actions">';
        if (inUse) {
          html += '<span class="tag is-ready">This is the one you open with</span>';
        } else if (data.frozen_reason) {
          html += '<span class="tag">Locked: this script has been recorded</span>';
        } else {
          html += '<button class="btn primary" type="button" data-choose-hook="'
               + esc(hook.id) + '">Use this opening</button>';
        }
        html += "</div></section>";
      });
      if (!(openings.shown || []).length) {
        html += '<div class="empty"><strong>No openings yet</strong>They are written with the script.</div>';
      } else if (!data.frozen_reason) {
        html += '<div class="actions"><button class="btn quiet" type="button" '
             + 'data-more-hooks="1">Ask for different openings</button></div>';
      }
    } else {
      var posts = data.posts || {};
      html += '<section class="block"><h4>Facebook</h4><p>'
           + (posts.facebook ? esc(posts.facebook) : '<span class="unwritten">Not written.</span>') + "</p></section>";
      html += '<section class="block"><h4>LinkedIn</h4><p>'
           + (posts.linkedin ? esc(posts.linkedin) : '<span class="unwritten">Not written.</span>') + "</p></section>";
    }

    html += '<div class="actions" style="margin-top:22px">';
    html += '<button class="btn" type="button" data-open-room="' + esc(data.candidate_id) + '">Open the topic</button>';
    html += "</div></div>";
    view.innerHTML = html;
    status("Script version " + data.version);
  }

  function listBlocks(items, label) {
    if (!items.length) {
      return '<div class="empty"><strong>Nothing here yet</strong>This part of the script has not been written.</div>';
    }
    var html = "";
    items.forEach(function (text, index) {
      html += '<section class="block"><h4>' + esc(label) + " " + (index + 1) + "</h4><p>"
           + esc(text) + "</p></section>";
    });
    return html;
  }

  // --------------------------------------------------------------- Settings

  /* 26-Sep: "I need a setting page that allows me to promote more than 3 videos a
     week (choose how many videos)". One number: his usual week. Going past it on a
     good week is always allowed, so the page says that too. */
  async function renderSettings() {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Reading your settings") + "</div>";
    var data = await api("/editorial/settings");
    state.settings = data;
    try { state.notifyConfig = await api("/editorial/notifications/config"); }
    catch (e) { state.notifyConfig = null; }
    // 8-Dec (T-28067): only workspaces with Hootsuite switched on get {enabled: true}.
    if (/\/hootsuite\/?$/.test(window.location.pathname)) {
      view.innerHTML = '<div class="page">' + working("Reading your Hootsuite connection") + "</div>";
    }
    state.hootsuite = null;
    if (!window.TCE_SCOPED || window.TCE_HOOTSUITE) {
      try { state.hootsuite = await api("/hootsuite/status"); }
      catch (e) { state.hootsuite = null; }
    }
    // 15-Dec QC: the video color moved here from the Hooks page. Logins without the
    // studios get no color card (the read is refused), the rest of Settings is unchanged.
    try { state.hookStyle = (await api("/hooks/style", { retry: false })).style; }
    catch (e) { state.hookStyle = null; }
    state.videosDraft = data.videos_per_week;
    paintSettings();
    hootsuiteArrival();
  }

  /* 8-Dec (T-28067): "we will share with you a page to connect ... they will feed
     Hootsuite". The owner of the Hootsuite account signs in once on Hootsuite's own page;
     the connection serves everyone on this login. Never shows a token (the server has
     none to give). */
  var HS_SAID = {
    connected: ["Hootsuite is connected.", false],
    cancelled: ["Nothing was connected: Allow was not tapped on Hootsuite's page.", true],
    expired: ["That sign-in had expired or was already used. Tap Connect Hootsuite again.", true],
    failed: ["Hootsuite did not finish the connection. Tap Connect Hootsuite again.", true]
  };

  function hootsuiteCard(h) {
    var html = '<article class="card" id="hootsuite"><h3>Hootsuite</h3>';
    if (h.flash) html += '<p class="notice' + (h.flash[1] ? " is-bad" : " is-good") + '" role="status">' + esc(h.flash[0]) + "</p>";
    if (!h.connected && h.status !== "needs_reconnect") {
      html += '<p class="big-idea">Connect your Hootsuite once, and TCE can put the videos you approve '
           + "into it at the time you choose.</p>";
      html += '<p class="section-hint">The person who owns the Hootsuite account signs in on Hootsuite\'s own '
           + "page and taps Allow. TCE never sees the Hootsuite password, and Disconnect here ends it at any time.</p>";
      html += '<div class="actions"><button class="btn primary" type="button" data-hs-connect>Connect Hootsuite</button></div>';
      return html + "</article>";
    }
    var who = h.member || {};
    var since = h.connected_at ? new Date(h.connected_at).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "";
    if (h.status === "needs_reconnect") {
      var problem = (h.problem || "Hootsuite stopped accepting this connection").replace(/[.\s]+$/, "");
      html += '<p class="notice is-bad">' + esc(problem) + ". Connect again to keep scheduling.</p>";
      html += '<div class="actions"><button class="btn primary" type="button" data-hs-connect>Connect Hootsuite again</button>'
           + '<button class="btn quiet" type="button" data-hs-disconnect>Disconnect</button></div>';
      return html + "</article>";
    }
    html += '<p class="big-idea">Connected as <strong>' + esc(who.name || who.email || "your Hootsuite account") + "</strong>"
         + (who.name && who.email ? " (" + esc(who.email) + ")" : "") + (since ? ", since " + esc(since) : "") + ".</p>";
    var profiles = h.profiles || [];
    if (profiles.length) {
      html += '<p class="section-hint">The social profiles in this Hootsuite:</p><ul class="hs-profiles">';
      profiles.forEach(function (p) {
        html += "<li><strong>" + esc(p.network) + "</strong>" + (p.username ? " " + esc(p.username) : "") + "</li>";
      });
      html += "</ul>";
    } else {
      html += '<p class="section-hint">Hootsuite lists no social profiles on this account yet.</p>';
    }
    if (h.note) html += '<p class="source">' + esc(h.note) + "</p>";
    html += '<p class="section-hint">Scheduling from TCE switches on once we have confirmed which of these profiles '
         + "each video goes to. Until then, Download and copy on each video work as before.</p>";
    html += '<div class="actions"><button class="btn quiet" type="button" data-hs-disconnect>Disconnect Hootsuite</button></div>';
    return html + "</article>";
  }

  // Back from Hootsuite (/hootsuite?hs=...): say what happened, once. The card is the
  // first on the page, so no scrolling (a jump hid its notice under the sticky header).
  function hootsuiteArrival() {
    if (!/\/hootsuite\/?$/.test(window.location.pathname)) return;
    var said = new URLSearchParams(window.location.search).get("hs");
    if (said && HS_SAID[said] && state.hootsuite) {
      state.hootsuite.flash = HS_SAID[said];
      window.history.replaceState(history.state, "", window.location.pathname);
      paintSettings();
    }
  }

  async function hootsuiteConnect(button) {
    button.disabled = true;
    button.textContent = "Opening Hootsuite's sign-in page...";
    try {
      var got = await api("/hootsuite/connect", { method: "POST" });
      window.location.href = got.url;
    } catch (error) {
      button.disabled = false;
      button.textContent = "Connect Hootsuite";
      toast(error.message, true);
    }
  }

  async function hootsuiteDisconnect(button) {
    if (!window.confirm("Disconnect Hootsuite? TCE stops scheduling into it until someone connects it again.")) return;
    button.disabled = true;
    button.textContent = "Disconnecting...";
    try {
      state.hootsuite = await api("/hootsuite/disconnect", { method: "POST" });
      state.hootsuite.flash = ["Hootsuite is disconnected. TCE no longer holds its sign-in.", false];
      paintSettings();
    } catch (error) {
      button.disabled = false;
      button.textContent = "Disconnect Hootsuite";
      toast(error.message, true);
    }
  }

  function paintSettings() {
    var data = state.settings, n = state.videosDraft;
    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Editorial workspace</p><h1>Settings</h1></div>';
    if (state.hootsuite && state.hootsuite.enabled) html += hootsuiteCard(state.hootsuite);
    html += '<article class="card"><h3>Videos a week</h3>';
    html += '<p class="big-idea">How many videos you usually record in a week. Each new week '
         + "starts with this many places, and this week changes too.</p>";
    html += '<div class="stepper">'
         + '<button class="btn" type="button" data-videos-step="-1" aria-label="One fewer"'
         + (n <= data.min ? " disabled" : "") + ">&#8722;</button>"
         + '<span class="count" id="videosCount" aria-live="polite">' + n + "</span>"
         + '<button class="btn" type="button" data-videos-step="1" aria-label="One more"'
         + (n >= data.max ? " disabled" : "") + ">+</button></div>";
    html += '<p class="section-hint">Had a good week? Put more in the week anyway. This number '
         + "is your usual week, not a limit.</p>";
    html += '<div class="actions"><button class="btn primary" type="button" data-save-settings'
         + (n === data.videos_per_week ? " disabled" : "") + ">Save " + n + " a week</button>"
         + '<button class="btn quiet" type="button" data-go="/week">Open this week</button></div>';
    html += "</article>";
    // 26-Sep: "I want to build an audience without asking anyone for anything."
    html += '<article class="card"><h3>How your posts read</h3>';
    html += '<p class="big-idea">Every post TCE writes for you follows this, in your words. '
         + "Change it any time; the next posts follow the new version.</p>";
    // 14-Dec (James, new-client test): a new client found "No call to action, ever..."
    // already in the box and read it as someone else's words. Until he saves his own,
    // the box is empty and one line says which rule the posts follow meanwhile. What the
    // posts follow is unchanged: an empty save still means the starting rule.
    var startingRules = !data.post_rules || data.post_rules === data.post_rules_default;
    if (startingRules) {
      html += '<p class="section-hint">Until you write your own, your posts follow our starting rule: '
           + "no call to action. They never ask the reader for anything.</p>";
    }
    html += '<label class="pub-field"><span>Your post rules</span><textarea rows="6" id="postRules" placeholder="'
         + esc("For example: short and friendly, no hashtags, end with a question.") + '">'
         + esc(startingRules ? "" : data.post_rules) + "</textarea></label>";
    html += '<div class="actions"><button class="btn primary" type="button" data-save-rules>Save the rules</button></div>';
    html += "</article>";
    if (state.hookStyle) html += hookStyle(state.hookStyle);
    html += '<article class="card"><h3>Notifications</h3>' + (notifyRow(state.notifyConfig)
         || '<p class="section-hint">Notifications are not available on this device.</p>') + "</article>";
    html += "</div>";
    $("view").innerHTML = html;
    status(data.videos_per_week + " " + plural(data.videos_per_week, "video") + " a week");
  }

  async function saveRules() {
    try {
      state.settings = await api("/editorial/settings", {
        method: "PUT", body: { post_rules: $("postRules").value }
      });
      toast("Saved. The next posts follow these rules.");
      paintSettings();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function saveSettings() {
    try {
      state.settings = await api("/editorial/settings", {
        method: "PUT", body: { videos_per_week: state.videosDraft }
      });
      toast("Saved. Your week is now " + state.settings.videos_per_week + " "
            + plural(state.settings.videos_per_week, "video") + ".");
      paintSettings();
    } catch (error) {
      toast(error.message, true);
    }
  }

  // ---------------------------------------------------------------- Library

  async function renderLibrary() {
    state.libraryStale = false;
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Reading what you have recorded") + "</div>";
    await readLibrary();
    view.innerHTML = libraryHtml(state.library, state.libraryTally);
    state.painted = "library";
    // 16-Oct: back from his yes on the notes sheet, that video's card is in sight.
    var focus = state.libraryFocus;
    state.libraryFocus = null;
    var mine = focus && view.querySelector('article.card[data-upload="' + focus + '"]');
    if (mine) mine.scrollIntoView({ block: "start" });
    var items = libraryShown(state.library);
    status(libraryStatus(items));
    scheduleLibraryPoll(items);
    scheduleTopPosts();
    // Drawn by a card action that still waits on its own: a press on its way stays (B8).
    if (presses.length) repaint();
  }

  async function readLibrary() {
    var data = await api("/production/library?filter=" + encodeURIComponent(state.libraryFilter));
    // 1-Dec (QC call): the four steps and how many videos are on each, up front.
    // Counted over every video not archived, whichever list he is looking at.
    var counts = await libraryCounts(data);
    state.library = data;
    state.libraryTally = counts;
  }

  function libraryShown(data) { return data.items || []; }

  function libraryStatus(items) { return items.length + " " + plural(items.length, "recording"); }

  function libraryHtml(data, counts) {
    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Editorial workspace</p><h1>Library</h1>';
    html += '<p class="lede">' + esc(LIBRARY_LEDE[data.filter] || LIBRARY_LEDE.all) + "</p>";
    html += '<p class="lede">' + esc(JENNIFER_WHO) + "</p>";
    if (!window.TCE_SCOPED) html += '<p><a href="' + prefix + '/growth">Instagram growth and results</a></p>';
    // 3-Oct: Jennifer checks every edit and learns from his notes; her rules have a page.
    html += '<p class="lede"><a href="library/rules" data-go="/library/rules">Jennifer\'s rules</a>'
          + ": what she learned from your notes, and applies to every next video.</p></div>";

    html += topPostsHtml(data.top_posts);
    html += '<div class="chips" role="group" aria-label="Filter recordings">';
    (data.filters || []).forEach(function (f) {
      html += '<button class="chip" type="button" data-libfilter="' + esc(f.key) + '" aria-pressed="'
           + (f.key === data.filter ? "true" : "false") + '">' + esc(f.label) + "</button>";
    });
    html += "</div>";

    html += libraryCountsHtml(counts, data.filter);
    html += continuingHtml(data.continuing || []);
    var items = libraryShown(data);
    if (!items.length && STAGE_EMPTY[data.filter]) {
      html += '<div class="empty"><strong>None right now</strong>' + esc(STAGE_EMPTY[data.filter]) + "</div>";
    } else if (!items.length && data.filter === "todo") {
      html += '<div class="empty"><strong>Nothing waiting on you</strong>'
            + "Everything you recorded has gone out. Published videos are under Published.</div>";
    } else if (!items.length && data.filter === "archived") {
      html += '<div class="empty"><strong>Nothing archived</strong>'
            + "A recording you archive, or choose not to edit after a talk, waits here.</div>";
    } else if (!items.length && data.filter === "published") {
      html += '<div class="empty"><strong>Nothing published yet</strong>'
            + "A video moves here once one of its posts goes out or is scheduled.</div>";
    } else if (!items.length) {
      html += '<div class="empty"><strong>Nothing recorded yet</strong>'
            + "Recordings appear here as soon as the studio finishes uploading them.</div>";
    } else {
      html += '<div class="card-list">';
      items.forEach(function (item) { html += libraryCard(item); });
      html += "</div>";
    }
    return html + "</div>";
  }

  /* 17-Dec (Angel): "a stats of the 3 posts with the most engagement and views as the top
     most card, and it should refresh whenever that top 3 changes." The server ranks every
     published video by views plus likes, comments and shares (editorial.top_posts); the
     page asks again every TOP_POSTS_EVERY and draws the card again when the three or their
     numbers changed. */
  var TOP_POSTS_EVERY = 120000;

  function topPostsHtml(top) {
    var posts = (top && top.posts) || [];
    var html = '<section class="top-posts" aria-label="Top 3 videos" data-top-key="' + esc((top && top.key) || "") + '">'
      + '<h2>Top 3 videos</h2>'
      + '<p class="section-hint">Your published videos with the most views and engagement (likes, comments and shares), '
      + 'on every platform TCE reads. It changes by itself when the top 3 changes.</p>';
    if (!posts.length) {
      return html + '<p class="source">No numbers yet. Once a published video\'s numbers are read, the three doing best show here.</p></section>';
    }
    html += '<ol class="top-posts-list">';
    posts.forEach(function (p) {
      html += '<li><span class="top-place" aria-hidden="true">' + esc(p.place) + "</span>"
        + '<span class="top-body"><strong class="top-title">' + esc(p.title) + "</strong>"
        + '<span class="pub-numbers">' + statsLine({ views: p.views, likes: p.likes, comments: p.comments, shares: p.shares }) + "</span>"
        + (p.read_on ? ' <span class="source">(read ' + esc(p.read_on) + ")</span>" : "")
        + "</span></li>";
    });
    return html + "</ol></section>";
  }

  function scheduleTopPosts() {
    clearTimeout(state.topPostsPoll);
    state.topPostsPoll = setTimeout(pollTopPosts, TOP_POSTS_EVERY);
  }
  async function pollTopPosts() {
    var card = document.querySelector(".top-posts");
    if (!card || !document.querySelector("[data-libfilter]")) return;  // the Library is no longer open
    var top;
    try { top = await api("/production/library/top-posts"); }
    catch (error) { scheduleTopPosts(); return; }
    var before = JSON.stringify((state.library || {}).top_posts || null);
    if (JSON.stringify(top) !== before) {
      if (state.library) state.library.top_posts = top;
      var now = document.querySelector(".top-posts");
      if (now) now.outerHTML = topPostsHtml(top);
    }
    scheduleTopPosts();
  }

  /* 25-Nov: videos sent back to be finished are out of every list; this strip says
     where they went, and "Take it back" returns one sent by mistake. */
  function continuingHtml(rows) {
    if (!rows.length) return "";
    var html = '<section class="continuing" aria-label="Sent back to finish recording">'
      + '<h2>Sent back to finish recording</h2>'
      + '<p class="section-hint">Waiting in the studio under "To continue recording". Completed recordings return here for review.</p><ul>';
    rows.forEach(function (r) {
      html += '<li><strong>' + esc(r.title) + "</strong>"
        + (r.state === "recording" ? " <span class=\"tag\">Recording the rest now</span>" : "")
        + (r.continuity_note ? '<span class="continuing-line">Match the original: ' + esc(r.continuity_note) + "</span>" : "")
        + (r.repeat_line ? '<span class="continuing-line">Starts again from: "' + esc(r.repeat_line) + '"</span>'
                         : '<span class="continuing-line">' + (r.full_retake ? "Full retake from the top" : "Starts again from the top of the script") + "</span>")
        + (r.state === "waiting"
          ? '<button class="btn quiet" type="button" data-take-back="' + esc(r.upload_id) + '">Take it back</button>'
          : "")
        + "</li>";
    });
    return html + "</ul></section>";
  }

  /* 25-Nov: the confirm panel. Every line of the script, the one we read as the last
     he said already chosen; a tap on another changes it. "Nothing yet" starts him at
     the top. */
  function showLibraryForm(button, form) {
    var menu = button.closest(".card-more");
    if (menu) menu.open = false;
    button.closest(".card").querySelector(".player").before(form);
  }

  async function sendBackOpen(button) {
    var card = button.closest(".card");
    if (!card || card.querySelector(".send-back-form")) return;
    var uploadId = button.dataset.sendBack;
    var data;
    try {
      data = await api("/production/recordings/" + encodeURIComponent(uploadId) + "/send-back");
    } catch (error) { toast(error.message, true); return; }
    var chosen = data.last_said_index;
    var name = "sb-" + uploadId;
    var form = document.createElement("div");
    form.className = "send-back-form";
    var html = '<p class="send-back-lead">' + (data.detected
      ? "They stopped after the line marked below. Tap another line if that is wrong."
      : "There is no transcript to read yet, so tap the last line they said.") + "</p><ol class=\"send-back-lines\">";
    html += '<li><label><input type="radio" name="' + esc(name) + '" value="-1"' + (chosen < 0 ? " checked" : "")
      + "> <em>Nothing yet: start from the top</em></label></li>";
    (data.lines || []).forEach(function (line, i) {
      html += '<li><label><input type="radio" name="' + esc(name) + '" value="' + i + '"' + (i === chosen ? " checked" : "")
        + "> " + esc(line) + "</label></li>";
    });
    html += "</ol><p class=\"section-hint\">They will start by saying the chosen line again, then record the rest. Jennifer joins both parts into one video.</p>"
      + '<label class="send-back-note">Appearance to match <span class="source">(optional)</span>'
      + '<textarea data-continuity-note maxlength="500" rows="2" placeholder="For example, clean-shaven and wearing a blue shirt"></textarea></label>'
      + '<label><input type="checkbox" data-full-retake> Record the whole video again and use only the new take</label>'
      + '<div class="actions"><button class="btn primary" type="button" data-send-back-confirm="' + esc(uploadId) + '">Send it back</button>'
      + '<button class="btn quiet" type="button" data-send-back-cancel>Cancel</button></div>';
    form.innerHTML = html;
    showLibraryForm(button, form);
    form.querySelector("[data-full-retake]").addEventListener("change", function (event) {
      form.querySelector(".send-back-lines").hidden = event.target.checked;
      form.querySelector(".send-back-lead").hidden = event.target.checked;
      form.querySelector(".section-hint").hidden = event.target.checked;
    });
    var picked = form.querySelector("input[type=radio]:checked");
    if (picked) picked.closest("li").scrollIntoView({ block: "nearest" });
  }

  async function sendBackConfirm(button) {
    var form = button.closest(".send-back-form");
    var picked = form && form.querySelector("input[type=radio]:checked");
    if (!picked) { toast("Tap the last line they said.", true); return; }
    button.disabled = true;
    try {
      await api("/production/recordings/" + encodeURIComponent(button.dataset.sendBackConfirm) + "/send-back", {
        method: "POST", body: {
          last_said_index: Number(picked.value),
          continuity_note: form.querySelector("[data-continuity-note]").value.trim(),
          full_retake: form.querySelector("[data-full-retake]").checked
        }
      });
      toast('Sent back. It is in the studio under "To continue recording".');
      await refreshLibrary();
    } catch (error) {
      button.disabled = false;
      toast(error.message, true);
    }
  }

  async function takeBack(uploadId) {
    try {
      await api("/production/recordings/" + encodeURIComponent(uploadId) + "/take-back", { method: "POST" });
      toast("Taken back. It is in the Library again, as it was.");
      await refreshLibrary();
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* 28-Sep: the Library opens on what still needs pushing through; what went out
     has its own chip. The line under the heading says which list this is. */
  var LIBRARY_LEDE = {
    todo: "What still needs you: recorded, being edited, or waiting to go out.",
    published: "Videos that have gone out, or are scheduled to.",
    all: "Everything you have recorded, and what happened to it.",
    // 4-Oct: a talk he chose to archive after Stop lands here, unedited.
    archived: "Recordings you set aside. Nothing here is edited or posted. Edit this now starts the edit of one that was never edited.",
    // 1-Dec (QC call): one line per step of the pipeline, in his words.
    newly_recorded: "Everything you recorded that you have not watched yet. Watch the edit: if it is fine it moves to Pending publishing.",
    pending_editing: "Videos you asked to change. When the change is made they move to Pending publishing.",
    pending_publishing: "Watched and ready. Post or schedule them. To change one, ask Jennifer and it goes back to Pending editing.",
    // 15-Dec: kept apart from the four steps until the video is fixed.
    errors: "Videos that failed, or whose video file is missing. Each card says what happened. They stay here until the video is fixed."
  };
  /* 14-Dec (James, new-client test): "Talk to Jennifer", "What Jennifer changed", but
     nothing said who she is. One line, on every Library list. */
  var JENNIFER_WHO = "Jennifer is your AI video editor. She edits each recording for you; watch it here and tell her what to change.";
  var STAGE_EMPTY = {
    newly_recorded: "Nothing new to watch.",
    pending_editing: "No change is being made.",
    pending_publishing: "Nothing is waiting to go out.",
    errors: "No video has an error."
  };

  /* TCE edits by itself now (25-Sep), so a card changes while he looks at it. While
     anything is being edited, re-read quietly every 8 s and redraw only when
     something changed and no video is playing. */
  var LIBRARY_LIVE = ["transcribing", "transcribed", "proofreading", "planned", "rendering", "checking"];
  function libraryBusy(items) {
    var now = Date.now();
    return items.some(function (i) {
      // 9-Nov: the server's word first, so a finished or failed write stops the re-reads.
      var said = !(i.publishing || []).length && postsWriting(i);
      var writing = said && said.state === "writing";
      return LIBRARY_LIVE.indexOf(i.status) >= 0
        || (i.last_request && i.last_request.state === "in_progress")
        // 1-Oct: his notes being made into a new version.
        || (i.notes_made && NOTES_WORKING.indexOf(i.notes_made.state) >= 0)
        || writing
        || (i.publishing || []).some(function (p) { return p.status === "posting" || p.status === "revising"; });
    });
  }
  function scheduleLibraryPoll(items) {
    clearTimeout(state.libraryPoll);
    if (libraryBusy(items)) state.libraryPoll = setTimeout(pollLibrary, 8000);
  }
  async function pollLibrary() {
    if (!document.querySelector("[data-libfilter]")) return;  // the Library is no longer open
    var before = JSON.stringify((state.library || {}).items || []);
    var data;
    try { data = await api("/production/library?filter=" + encodeURIComponent(state.libraryFilter)); }
    catch (error) { state.libraryPoll = setTimeout(pollLibrary, 8000); return; }
    var playing = document.querySelector(".player:not([hidden])");
    var typing = document.activeElement && document.activeElement.closest
      && document.activeElement.closest(".publish, .rename-form, .send-back-form");
    if (JSON.stringify(data.items || []) !== before && !playing && !typing) {
      // 23-Nov (B8): drawn in place, so a card he just pressed keeps its answer.
      var counts = await libraryCounts(data);
      state.library = data;
      state.libraryTally = counts;
      state.libraryStale = false;
      if (!repaint()) { renderLibrary(); return; }
      scheduleLibraryPoll(libraryShown(data));
      return;
    }
    scheduleLibraryPoll(data.items || []);
  }

  /* 1-Dec (QC call): "being edited / unedited / unreviewed" confused a new user, and
     "I need to know how many were published." Four steps instead, left to right; every
     video he has not archived is on exactly one, decided by TCE (library.library_stage):
     Newly recorded until he watches it, Pending editing while a change he asked for is
     made, Pending publishing once it is watched and done, Published once a post is out
     or scheduled (and never back). Each step is a list of its own: tap it to see them. */
  var COUNT_KINDS = ["newly_recorded", "pending_editing", "pending_publishing", "published"];
  var STAGE_LABELS = {
    newly_recorded: "Newly recorded", pending_editing: "Pending editing",
    pending_publishing: "Pending publishing", published: "Published"
  };
  /* 15-Dec: a video that failed or lost its file is not on any of the four steps. It
     has a tile of its own beside them (library.ERROR_STAGE), with no arrow. */
  var ERROR_KIND = "errors";
  var ERROR_LABEL = "Videos with an error";
  async function libraryCounts(data) {
    var said = data.counts;
    if (said && COUNT_KINDS.every(function (k) { return typeof said[k] === "number"; })) {
      var told = {};
      COUNT_KINDS.forEach(function (k) { told[k] = said[k]; });
      told[ERROR_KIND] = typeof said[ERROR_KIND] === "number" ? said[ERROR_KIND] : 0;
      return told;
    }
    // Counts that are not all there: what this list shows, by each card's own step.
    var out = {};
    COUNT_KINDS.forEach(function (k) { out[k] = 0; });
    out[ERROR_KIND] = 0;
    (data.items || []).forEach(function (i) {
      if (!i.archived && Object.prototype.hasOwnProperty.call(out, i.stage)) out[i.stage] += 1;
    });
    return out;
  }
  function libraryCountsHtml(c, filter) {
    var html = '<ol class="count-strip pipeline" aria-label="Where your videos are">';
    COUNT_KINDS.forEach(function (kind, n) {
      var on = filter === kind;
      html += '<li><button class="count-tile stage-' + kind + '" type="button" data-libfilter="'
           + (on ? "todo" : kind) + '" aria-pressed="' + (on ? "true" : "false") + '">'
           + "<strong>" + (c[kind] || 0) + "</strong><span>" + STAGE_LABELS[kind] + "</span></button>"
           + (n < COUNT_KINDS.length - 1 ? '<span class="pipeline-arrow" aria-hidden="true">\u2192</span>' : "")
           + "</li>";
    });
    html += "</ol>";
    var onErr = filter === ERROR_KIND;
    html += '<div class="count-strip error-strip"><button class="count-tile stage-errors" type="button" data-libfilter="'
         + (onErr ? "todo" : ERROR_KIND) + '" aria-pressed="' + (onErr ? "true" : "false") + '">'
         + "<strong>" + (c[ERROR_KIND] || 0) + "</strong><span>" + ERROR_LABEL + "</span></button></div>";
    return html;
  }

  /* 1-Dec (QC call): the card's icon buttons. Each has its name for the screen reader
     (aria-label) and on hover (title). The icons are drawn in the text colour. */
  var ICONS = {
    download: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false"><path d="M12 3v12m0 0l-5-5m5 5l5-5M4 19h16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    rerecord: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false"><path d="M4 12a8 8 0 1 0 2.4-5.7M4 4v4h4" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/><circle cx="12" cy="12" r="3" fill="currentColor"/></svg>',
    archive: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false"><path d="M3 5h18v4H3zM5 9v10h14V9M10 13h4" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    more: '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false"><circle cx="12" cy="5" r="2" fill="currentColor"/><circle cx="12" cy="12" r="2" fill="currentColor"/><circle cx="12" cy="19" r="2" fill="currentColor"/></svg>'
  };
  // What goes behind the more menu: the secondary things, in the order the server sends them.
  var MORE_ACTIONS = ["watch_raw", "request_edit", "rename", "edit_again", "check_again", "send_back"];
  function iconLink(href, icon, label, download) {
    return '<a class="icon-btn" href="' + href + '"' + (download ? " download" : "")
         + ' aria-label="' + esc(label) + '" title="' + esc(label) + '">' + ICONS[icon] + "</a>";
  }
  function iconButton(attr, uploadId, icon, label) {
    return '<button class="icon-btn" type="button" ' + attr + '="' + esc(uploadId) + '" aria-label="'
         + esc(label) + '" title="' + esc(label) + '">' + ICONS[icon] + "</button>";
  }

  /* 11-Dec: a scheduled video sits under Published. The card says the day it went out,
     or, while its time has not come, that it is scheduled and for when. Ziv's library
     (the owner's) names its zone, so his dates and times are Israel time on any computer;
     every other workspace reads the browser's own clock. */
  function publishDateHtml(item) {
    var zone = pubZone();
    var inZone = zone ? { timeZone: zone } : {};
    function at(iso) {
      var d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z");
      return isNaN(d.getTime()) ? "" : d;
    }
    if (item.publish_state === "published") {
      var out = item.published_on ? at(item.published_on) : "";
      return '<p class="pub-date"><span class="tag is-ready">Published'
        + (out ? " " + esc(out.toLocaleDateString(undefined,
            Object.assign({ year: "numeric", month: "short", day: "numeric" }, inZone))) : "")
        + "</span></p>";
    }
    if (item.publish_state === "scheduled") {
      var next = item.scheduled_for ? at(item.scheduled_for) : "";
      return '<p class="pub-date"><span class="tag">Scheduled'
        + (next ? " for " + esc(next.toLocaleString(undefined, Object.assign({ year: "numeric", month: "short",
            day: "numeric", hour: "numeric", minute: "2-digit" }, inZone))) + (zone ? " Israel time" : "") : "")
        + "</span></p>";
    }
    return "";
  }

  function libraryCard(item) {
    var html = '<article class="card" data-upload="' + esc(item.upload_id) + '">';
    html += "<h3>" + esc(item.title) + "</h3>";
    if (!window.TCE_SCOPED && item.candidate_id) html += '<p><a href="' + prefix + '/growth?topic=' + esc(item.candidate_id) + '&amp;upload=' + esc(item.upload_id) + '">Companion drafts and reusable footage</a></p>';
    // 3-Oct: a voice call with an agent he filmed says so, and with whom.
    if (item.source === "agent_talk") {
      html += '<span class="tag is-talk">' + esc(item.source_label || "Agent talk")
           + (item.agent ? " with " + esc(item.agent) : "") + "</span> ";
    }
    // 12-Oct: a take he recorded with no script.
    if (item.source === "solo_take") {
      html += '<span class="tag is-talk">' + esc(item.source_label || "Recording") + "</span> ";
    }
    // The edit is what he comes here for: say so on the card (25-Sep).
    if (item.has_edit) html += '<span class="tag is-ready">Edited video</span> ';
    html += notesMadeTag(item.notes_made);
    html += '<span class="source">' + esc(when(item.recorded_at))
         + (item.duration_s ? " &middot; " + clock(item.duration_s) : "") + "</span>";
    html += publishDateHtml(item);
    // 15-Dec (QC): on a published video, all below this sits in its Editing fold.
    var headEnd = html.length;
    html += '<p class="big-idea">' + esc(item.state_sentence) + "</p>";
    if (item.source_line) html += '<p class="source">' + esc(item.source_line) + "</p>";
    html += checkHtml(item);
    (item.issues || []).forEach(function (issue) {
      html += '<p class="notice is-bad">' + esc(issue) + "</p>";
    });
    // 18-Oct (T-13905): what the editor changed on its own is one tap away, not in the way.
    var foldHead = '<details class="card-fold"><summary>What Jennifer changed</summary>';
    html += foldHead;
    // What the subscription changed on its own, and what it did with his last
    // request (25-Sep: TCE edits by itself). Nothing changes unseen.
    (item.proofread || []).forEach(function (fix) {
      html += '<p class="notice">Proofread fixed: \u201c' + esc(fix.heard) + '\u201d \u2192 \u201c'
           + esc(fix.replacement || "(removed)") + '\u201d</p>';
    });
    if (item.review_note) html += '<p class="notice">' + esc(item.review_note) + "</p>";
    // 30-Sep: the phone cut the end of a word ("cou" for "course"). No cut can bring it
    // back, so he hears it here first, with where it is in the edit.
    var cutShort = item.phone_cut || [];
    if (cutShort.length) {
      html += '<p class="notice is-bad"><strong>Your phone cut ' + (cutShort.length === 1 ? "a word" : cutShort.length + " words")
           + ' short:</strong> ' + cutShort.map(function (c) {
             return "\u201c" + esc(c.text) + "\u201d at " + esc(clock(c.edit_s || 0));
           }).join(", ")
           + '. Say the line again, or ask Jennifer to patch it.</p>';
    }
    // 28-Sep: what the editor took out (lines said twice, talk to the dogs), so
    // nothing disappears unseen. Bringing one back is an editing request.
    var removed = item.removed || [];
    if (removed.length) {
      html += '<details class="removed"><summary>Took out ' + removed.length + " "
           + plural(removed.length, "thing") + "</summary><ul>";
      removed.forEach(function (r) {
        html += "<li><span class=\"source\">" + esc(clock(r.start || 0)) + "</span> \u201c"
             + esc(r.text) + "\u201d <span class=\"source\">" + esc(r.why || r.reason || "") + "</span></li>";
      });
      html += '</ul><p class="source">Ask Jennifer to bring a line back.</p></details>';
    }
    if (html.slice(-foldHead.length) === foldHead) html = html.slice(0, -foldHead.length);
    else html += "</details>";
    // 1-Oct: the last notes he gave in the notes sheet, every one with what came of it.
    var made = item.notes_made;
    if (made) html += notesMadeHtml(made, item);
    // Notes given in the sheet that wait for his "make it" (the sheet was closed).
    if (item.waiting_notes) {
      html += '<button class="btn primary waiting-notes" type="button" data-talk-edit="' + esc(item.upload_id) + '">'
           + esc(noteWord(item.waiting_notes)) + " waiting - Make the new version</button>";
    }
    var last = item.last_request;
    // A note of those sittings is already in the list above.
    if (last && made && last.session_id && last.session_id === made.session_id) last = null;
    if (last) {
      var res = last.result || {};
      var says = last.state === "done" ? (res.reply || "Done.")
               : last.state === "needs_you" ? (res.question || res.reply || "Needs you.")
               : (res.status || "Working on it.");
      html += '<p class="notice' + (last.state === "needs_you" ? " is-bad" : "") + '"><strong>'
           + (last.state === "done" ? "Your request is done" : last.state === "needs_you" ? "Needs you"
              : "Working on your request") + ':</strong> ' + esc(says)
           + ' <span class="source">(you asked: ' + esc(last.request) + ')</span>'
           + reviewClipLink(item.upload_id, res.delivery) + '</p>';
    }

    // Only actions with a real destination. The server already decided which.
    /* 1-Dec (QC call): "simplify, dumb it down". The main things stay buttons; Download,
       Record it again and Archive are icons (named for the screen reader and on hover);
       the rest (the original, rename, edit again, ask for a check again, send back) sit
       behind the card's more menu. */
    var hasEdit = !!item.has_edit;
    var mainHtml = "", moreHtml = "", icons = "";
    (item.actions || []).forEach(function (action) {
      var buf = "";
      // Watch plays it here; Download saves it. They used to be one link, so
      // every Watch downloaded the file ("have a download button do that",
      // 23-Sep). The server serves inline with byte ranges so the player seeks.
      if (action.key === "watch_raw" || action.key === "watch_edit") {
        var file = apiV1 + "/production/uploads/" + esc(item.upload_id)
                 + (action.key === "watch_edit" ? "/edited" : "/video");
        // 28-Sep: the phone plays the light 720p copy; the full edit is the download.
        // 30-Sep: the render's own id on the address, so a new edit never plays from
        // pieces of the old one the phone kept.
        var query = [];
        if (action.key === "watch_edit" && item.has_preview) query.push("preview=1");
        if (action.key === "watch_edit" && item.render_ref) query.push("v=" + encodeURIComponent(item.render_ref));
        var play = file + (query.length ? "?" + query.join("&") : "");
        // 1-Dec: playing the edit a few seconds is what moves it out of Newly recorded.
        buf += '<button class="btn' + (action.key === "watch_edit" ? " primary" : "")
             + '" type="button" data-watch="' + play + '"'
             + (action.key === "watch_edit" ? ' data-speed="' + esc(String(item.speed || 1)) + '"' : "")
             + (action.key === "watch_edit"
                 ? ' data-watched-upload="' + esc(item.upload_id) + '"'
                   + (item.render_ref ? ' data-review-upload="' + esc(item.upload_id) + '" data-review-ref="' + esc(item.render_ref) + '"' : "")
                 : "") + '>' + esc(action.label) + "</button>";
        // 1-Dec: "Download the edit and download - what's the difference? Dumb it down."
        // One Download icon, for the video he would post (the edit when there is one);
        // the original's download is in the more menu with Watch the original.
        if (action.key === "watch_edit" || !hasEdit) {
          icons += iconLink(file + "?download=1", "download", "Download the video", true);
        } else {
          buf += '<a class="btn quiet" href="' + file + '?download=1" download>Download the original</a>';
        }
      } else if (action.key === "captions") {
        buf += '<a class="btn quiet" href="' + apiV1 + "/production/uploads/" + esc(item.upload_id) + '/captions.srt">' + esc(action.label) + "</a>";
      } else if (action.key === "talk_edit") {
        // 1-Oct: the notes sheet, at /library/<id>/talk.
        buf += '<button class="btn" type="button" data-talk-edit="' + esc(item.upload_id) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "talk_hold") {
        // 18-Oct (T-13809): no edit to give notes on yet, so the call on this video (she
        // can settle the hold by voice).
        buf += (!talkOn() ? "" : '<a class="btn" href="' + esc(voiceCallUrl("video:" + item.upload_id)) + '">'
             + esc(action.label) + "</a>");
      } else if (action.key === "keep_mine" || action.key === "use_script") {
        buf += '<button class="btn primary" type="button" data-settle-hold="' + esc(item.upload_id)
             + '" data-choice="' + action.key + '">' + esc(action.label) + "</button>";
      } else if (action.key === "request_edit") {
        buf += '<button class="btn" type="button" data-edit-request="' + esc(item.upload_id) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "rename") {
        // 12-Oct: "Recording, 12 Oct" until he names it.
        buf += '<button class="btn quiet" type="button" data-rename="' + esc(item.upload_id)
             + '" data-title="' + esc(item.title) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "edit_now") {
        // 4-Oct: never edited, archived by his choice after Stop or brought back. One tap edits it.
        buf += '<button class="btn primary" type="button" data-edit-now="' + esc(item.upload_id) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "style") {
        // 10-Nov: Pill or Creatorz, for this one video. The one it is now is lit and does nothing,
        // except Creatorz after his pictures changed (11-Nov): one tap makes it again with them.
        buf += '<div class="style-pick" role="group" aria-label="Video style"><span class="style-pick-label">Style</span>'
             + [["pill", "Pill"], ["creatorz", "Creatorz"]].map(function (s) {
                 var on = action.current === s[0];
                 // Review, 11-Nov: after the pictures changed, Creatorz reads as an action, not a pressed toggle.
                 // 7-Dec: or Creatorz was chosen but could not be made, so this edit is Pill.
                 var again = s[0] === "creatorz" && ((on && action.stale) || (!on && action.missed));
                 if (again) {
                   return '<button class="btn primary" type="button" data-style-pick="' + esc(item.upload_id)
                        + '" data-style="creatorz">Creatorz again</button>';
                 }
                 return '<button class="btn' + (on ? " primary" : " quiet") + '" type="button" aria-pressed="' + on + '"'
                      + (on ? "" : ' data-style-pick="' + esc(item.upload_id) + '" data-style="' + s[0] + '"') + ">" + s[1] + "</button>";
               }).join("") + "</div>";
        if (action.missed && action.current !== "creatorz") {
          buf += '<p class="style-pick-note">This edit is Pill: Creatorz could not be made (' + esc(action.missed) + ").</p>";
        }
        // Keep the current selection still. Only the paid path needs a cost confirmation.
        if (action.backdrop && (action.current === "creatorz" || action.backdrop.local)) {
          buf += '<div class="style-pick" role="group" aria-label="Backgrounds"><span class="style-pick-label">Backgrounds</span>'
               + [["off", "Real"], ["on", "New places"]].map(function (b) {
                   var lit = (b[0] === "on") === !!action.backdrop.on;
                   return '<button class="btn' + (lit ? " primary" : " quiet") + '" type="button" aria-pressed="' + lit + '"'
                        + (lit ? "" : ' data-backdrop-pick="' + esc(item.upload_id) + '" data-backdrop="' + b[0]
                           + '" data-about="' + esc(String(action.backdrop.about_usd)) + '" data-max="' + esc(String(action.backdrop.max_usd)) + '"')
                        + ">" + b[1] + "</button>";
                 }).join("") + "</div>";
          // 19-Nov: this video's place in the live test of new backgrounds (his presses still win).
          var done = action.backdrop.delivery;
          if (done) {
            buf += '<p class="style-pick-note">New places on ' + esc(String(done.changed)) + ' of '
                 + esc(String(done.total)) + ' scene groups. '
                 + (done.ranges || []).map(function (range) {
                     return esc(String(range.start)) + 's to ' + esc(String(range.end)) + 's'
                          + (range.shots ? ' (' + esc(String(range.shots)) + (range.shots === 1 ? ' shot)' : ' shots)') : '');
                   }).join(', ') + (done.ranges && done.ranges.length ? '. ' : '')
                 + (done.note ? esc(done.note) : (done.local && done.changed ? 'Pause the edit and ask Jennifer to redo one background.' : '')) + '</p>';
          }
          var test = action.backdrop.trial;
          if (test) {
            buf += '<p class="style-pick-note">Live test: video ' + esc(String(test.slot)) + " of " + esc(String(test.of))
                 + (test.arm === "new" ? ", made with new places" : ", kept with its real backgrounds") + ".</p>";
          }
        }
        buf += picturesBlock(item.upload_id, action.pictures || []);
      } else if (action.key === "edit_again") {
        buf += '<button class="btn quiet" type="button" data-edit-again="' + esc(item.upload_id) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "send_back") {
        // 25-Nov: a take he stopped partway through goes back to the studio's "To
        // continue recording" tab. The tap opens the script with the line we read as
        // the last one he said; nothing is sent until the team confirms it.
        buf += '<button class="btn quiet" type="button" data-send-back="' + esc(item.upload_id) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "check_again") {
        // 3-Oct: Jennifer's check, on demand.
        buf += '<button class="btn quiet" type="button" data-check-again="' + esc(item.upload_id) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "release_hold") {
        buf += '<button class="btn" type="button" data-release-hold="' + esc(item.upload_id) + '">' + esc(action.label) + "</button>";
      } else if (action.key === "re_record" && item.candidate_id) {
        // To this topic, not to the list: the studio lists only what is left to
        // film, so a topic he filmed is reached by name (28-Sep review).
        icons += iconLink(prefix + "/record?candidate=" + esc(item.candidate_id), "rerecord", action.label, false);
      }
      if (MORE_ACTIONS.indexOf(action.key) >= 0 && (action.key !== "watch_raw" || hasEdit)) moreHtml += buf;
      else mainHtml += buf;
    });
    // 27-Sep: "need to be able to archive". Kept on the server; Archived brings it back.
    if (!item.archived) icons += iconButton("data-archive", item.upload_id, "archive", "Archive");
    html += '<div class="actions">' + mainHtml;
    if (icons || moreHtml) {
      html += '<div class="card-icons">' + icons;
      if (moreHtml) {
        html += '<details class="card-more"><summary class="icon-btn" aria-label="More" title="More">'
             + ICONS.more + '</summary><div class="card-more-menu">' + moreHtml + "</div></details>";
      }
      html += "</div>";
    }
    if (item.archived) {
      html += '<div class="actions"><button class="btn" type="button" data-unarchive="' + esc(item.upload_id) + '">Bring it back</button></div>';
    }
    html += "</div>";
    var player = '<div class="player" hidden></div>';
    /* 15-Dec (QC call, Ziv): "the view of published videos is a little bit overwhelming...
       editing, click, open, click, close; publishing, click, close it; and then stats, open by
       default on published ones, and stats are not showing until you publish it." Editing
       stays reachable (a re-edit and re-upload is normal), it is only folded away. */
    if (item.stage === "published" && !item.archived) {
      var body = html.slice(headEnd);
      html = html.slice(0, headEnd) + publishedStats(item)
           + '<details class="stage-fold"><summary>Editing</summary>' + body + "</details>" + player;
      if (item.has_edit) {
        html += coverBlock(item);
        html += '<details class="stage-fold"><summary>Publishing</summary>' + publishSection(item) + "</details>";
      }
    } else {
      html += player;
      if (item.has_edit && !item.archived) html += coverBlock(item) + publishSection(item);
    }
    html += "</article>";
    return html;
  }

  /* 15-Dec QC (Ziv): "the cover / featured image should show a visual or topic hook for
     every video"; 17-Dec: "they need to vary". The cover is drawn the first time the fold
     opens, then kept; Another style draws the next one. Kept in state so a repaint of
     the Library shows it again without asking. */
  state.covers = state.covers || {};

  function coverBlock(item) {
    var id = String(item.upload_id);
    return '<details class="stage-fold cover-fold" data-cover="' + esc(id) + '"><summary>Cover</summary>'
         + '<div class="cover-body" data-cover-body>' + coverInner(id, state.covers[id]) + "</div></details>";
  }

  function coverInner(id, c) {
    if (!c) return '<p class="source">Drawn when you open this, from the edit and its topic.</p>';
    if (c.busy) return '<p class="source">' + esc(c.busy) + "</p>";
    if (c.error) return '<p class="notice is-bad">' + esc(c.error) + "</p>";
    var src = apiV1 + "/" + c.url;
    var html = '<div class="cover-row"><img class="cover-img" src="' + esc(src) + '" alt="Cover: ' + esc(c.name) + '" width="180" height="320" loading="lazy">'
             + '<div class="cover-side"><p><strong>' + esc(c.name) + "</strong></p>"
             + '<p class="source">Each new cover uses a different style from your last ones.</p>'
             + '<div class="actions"><button class="btn" type="button" data-cover-again="' + esc(id) + '">Another style</button>'
             + '<a class="btn quiet" href="' + esc(src + "&download=1") + '">Download</a></div></div></div>';
    return html;
  }

  function paintCover(id) {
    document.querySelectorAll('[data-cover="' + id + '"] [data-cover-body]').forEach(function (box) {
      box.innerHTML = coverInner(id, state.covers[id]);
    });
  }

  async function loadCover(id, again) {
    var had = state.covers[id];
    state.covers[id] = { busy: again ? "Drawing another style" : "Drawing the cover" };
    paintCover(id);
    try {
      state.covers[id] = await api("/production/uploads/" + encodeURIComponent(id) + "/cover",
                                   again ? { method: "POST", body: {} } : undefined);
    } catch (error) {
      state.covers[id] = had && !had.busy && !had.error ? had : { error: (error && error.message) || "The cover could not be drawn." };
      if (had) toast((error && error.message) || "The cover could not be drawn.", true);
    }
    paintCover(id);
  }

  document.addEventListener("toggle", function (event) {
    var fold = event.target;
    if (!fold.matches || !fold.matches("details[data-cover]") || !fold.open) return;
    var id = fold.dataset.cover;
    if (!state.covers[id] || state.covers[id].error) loadCover(id, false);
  }, true);

  document.addEventListener("click", function (event) {
    var again = event.target.closest("[data-cover-again]");
    if (!again) return;
    loadCover(again.dataset.coverAgain, true);
  });

  // The numbers TCE has for a published video, per platform: where it is, its link, and
  // Instagram's own numbers once the weekly view report has read them.
  /* 15-Dec QC (Ziv): "views/stats per platform". YouTube's and Facebook's own numbers,
     read by the server every few hours (production.post_stats). */
  function statsLine(n) {
    var parts = [];
    [["views", "view", "views"], ["likes", "like", "likes"], ["comments", "comment", "comments"],
     ["shares", "share", "shares"]].forEach(function (k) {
      if (n[k[0]] === null || n[k[0]] === undefined) return;
      parts.push("<span>" + esc(Number(n[k[0]]).toLocaleString("en-US") + " " + (n[k[0]] === 1 ? k[1] : k[2])) + "</span>");
    });
    return parts.length ? parts.join(" · ") : "<span>No numbers given yet</span>";
  }

  function publishedStats(item) {
    var posts = (item.publishing || []).filter(function (p) {
      return p.status === "posted" || p.status === "scheduled";
    });
    var html = '<section class="pub-stats" aria-label="Stats"><h4>Stats</h4>';
    if (!posts.length) {
      html += '<p class="source">Posted outside TCE, so there are no numbers to read here yet.</p>';
      return html + "</section>";
    }
    html += '<ul class="pub-stats-list">';
    posts.forEach(function (p) {
      var name = String(p.label || p.platform).split(" ")[0];
      html += "<li><strong>" + esc(name) + "</strong> ";
      if (p.status === "scheduled") {
        html += '<span class="source">Goes out ' + esc(p.scheduled_for ? pubWhenText(p.scheduled_for) : "soon") + "</span>";
      } else if (p.platform === "instagram" && item.instagram_result) {
        var ig = item.instagram_result;
        html += '<span>' + esc(ig.reach) + " people saw it. " + esc(ig.skip_rate) + " of 100 left in the first 3 seconds."
             + (ig.avg_watch_s ? " " + esc(ig.avg_watch_s) + " seconds watched on average." : "")
             + ' <span class="source">(read ' + esc(ig.observed_on) + ")</span></span>";
      } else if (p.stats) {
        html += '<span class="pub-numbers">' + statsLine(p.stats) + ' <span class="source">(read ' + esc(p.stats.read_on) + ")</span></span>";
      } else if (p.platform === "linkedin") {
        html += '<span class="source">Posted. LinkedIn does not share its numbers with TCE.</span>';
      } else {
        html += '<span class="source">Posted. Its numbers are not read yet.</span>';
      }
      if (p.status === "posted" && p.url) {
        html += ' <a href="' + esc(p.url) + '" target="_blank" rel="noopener">See it &#8599;</a>';
      }
      html += "</li>";
    });
    return html + "</ul></section>";
  }

  /* 26-Sep: "I want tce to be able to do the full publishing and to show me the post
     in the library". The four posts, written from what he says in the edit, each
     editable; his tap posts or schedules them; a posted one links to the live post. */
  var PUB_FIELDS = {
    instagram: [["caption", "Caption", 9]],
    facebook: [["message", "Post", 10]],
    youtube: [["title", "Title", 1], ["description", "Description", 5], ["tags", "Tags (comma separated)", 1]],
    linkedin: [["message", "Post", 10], ["hashtags", "Hashtags (comma separated)", 1]],
    // A client workspace's fourth platform (5-Oct); owners never have one.
    tiktok: [["caption", "Caption", 4]]
  };
  var PUB_STATUS = { draft: "Ready to post", posting: "Posting now", scheduled: "Scheduled",
                     posted: "Posted", failed: "Did not go out", revising: "Being changed" };

  /* 9-Nov: "when I come back to the TCE library, no copy was made and the write post
     button available again." Where a write stands comes from the server
     (item.posts_writing), so leaving and coming back keeps it; a write that did not
     happen says why above the button instead of quietly offering it again. */
  function postsWriting(item) {
    var said = item.posts_writing;
    if (said && said.state) return said;
    var tapped = state.pubWriting && state.pubWriting[item.upload_id];
    return tapped && Date.now() - tapped < 10 * 60000 ? { state: "writing", detail: null } : null;
  }

  // 9-Dec: the owner's library (Ziv) schedules on his clock, Israel, whoever's computer
  // picks the time. The server names the zone only for his workspace; every other one
  // keeps the browser's clock, as before.
  function pubZone() { return (state.library && state.library.schedule_timezone) || null; }
  function zoneOffsetMs(date, zone) {
    var parts = {};
    new Intl.DateTimeFormat("en-US", { timeZone: zone, hourCycle: "h23", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(date).forEach(function (x) { parts[x.type] = x.value; });
    var asUtc = Date.UTC(+parts.year, +parts.month - 1, +parts.day, +parts.hour % 24, +parts.minute, +parts.second);
    return asUtc - Math.floor(date.getTime() / 1000) * 1000;
  }
  // "2026-12-10T10:00" read as that wall time in `zone` -> the real instant.
  function zoneWallToUtc(wall, zone) {
    var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(wall);
    var guess = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
    var first = guess - zoneOffsetMs(new Date(guess), zone);
    return new Date(guess - zoneOffsetMs(new Date(first), zone));  // right across a clock change
  }
  function pubWhenText(iso) {
    var d = new Date(iso + "Z");
    return pubZone() ? d.toLocaleString(undefined, { timeZone: pubZone() }) + " Israel time" : d.toLocaleString();
  }

  function publishSection(item) {
    if (state.library && state.library.post_by_hand) return handPostSection(item);
    var pubs = item.publishing || [];
    var id = esc(item.upload_id);
    var html = '<section class="publish" data-pub-upload="' + id + '"><h4>Publish</h4>';
    if (!pubs.length) {
      var said = postsWriting(item);
      if (said && said.state === "writing") {
        html += '<p class="notice">Writing the Instagram, Facebook, YouTube and LinkedIn posts from what you say in this video, on your subscription. This card fills in when they are ready.</p>';
      } else {
        if (said && said.detail) html += '<p class="notice is-bad">' + esc(said.detail) + "</p>";
        html += '<p class="section-hint">TCE writes the four posts from what you say in the edit. You read them, change anything, then post.</p>'
          + '<div class="actions"><button class="btn primary" type="button" data-pub-draft="' + id + '">Write the posts</button></div>';
      }
      return html + "</section>";
    }
    // 18-Oct (T-13905): one tab per post; only the open one shows. The others stay in the
    // page, hidden, so ticking, posting and copying read every post as before.
    html += '<div class="pub-tabs" role="tablist">';
    pubs.forEach(function (p, n) {
      html += '<button class="chip" type="button" role="tab" data-pubtab="' + esc(p.platform) + '" aria-pressed="'
           + (n === 0 ? "true" : "false") + '">' + esc(p.label.split(" ")[0]) + "</button>";
    });
    html += "</div>";
    pubs.forEach(function (p, n) {
      var done = p.status === "posted" || p.status === "scheduled" || p.status === "posting"
        || p.status === "revising";
      html += '<div class="pub-platform" data-platform="' + esc(p.platform) + '"' + (n === 0 ? "" : " hidden") + ">";
      html += '<div class="pub-head"><label class="pub-pick"><input type="checkbox" data-pub-pick="' + esc(p.platform) + '"'
           + (done ? " disabled" : " checked") + "> <strong>" + esc(p.label) + "</strong></label>"
           + '<span class="tag' + (p.status === "posted" ? " is-ready" : p.status === "failed" ? " is-timely" : "") + '">'
           + esc(PUB_STATUS[p.status] || p.status) + "</span></div>";
      if (p.status === "posted" && p.url) {
        html += '<p><a class="btn quiet" href="' + esc(p.url) + '" target="_blank" rel="noopener">See it on '
             + esc(p.label.split(" ")[0]) + " &#8599;</a></p>";
      }
      // 15-Dec: Instagram's own numbers, read once a week with the view report.
      if (p.platform === "instagram" && p.status === "posted" && item.instagram_result) {
        var ig = item.instagram_result;
        html += '<p class="ig-result"><strong>' + esc(ig.skip_rate) + " of 100 people left in the first 3 seconds.</strong>"
             + (ig.avg_watch_s ? " They watched " + esc(ig.avg_watch_s) + " seconds on average." : "")
             + " " + esc(ig.reach) + " people saw it (read " + esc(ig.observed_on) + ").</p>";
      }
      if (p.status === "scheduled" && p.scheduled_for) {
        html += '<p class="source">Goes out ' + esc(pubWhenText(p.scheduled_for)) + "</p>";
      }
      if (p.detail && p.status !== "posted") html += '<p class="source">' + esc(p.detail) + "</p>";
      var first = (PUB_FIELDS[p.platform] || [])[0];
      var preview = first ? p.copy[first[0]] : "";
      if (Array.isArray(preview)) preview = preview.join(", ");
      if (preview) html += '<p class="pub-preview">' + esc(String(preview).slice(0, 160)) + (String(preview).length > 160 ? "\u2026" : "") + "</p>";
      // The words themselves stay out of sight until he asks for them.
      html += '<details class="pub-words"><summary>Edit the words</summary>';
      (PUB_FIELDS[p.platform] || []).forEach(function (f) {
        var value = p.copy[f[0]];
        if (Array.isArray(value)) value = value.join(", ");
        html += '<label class="pub-field"><span>' + esc(f[1]) + "</span>";
        html += f[2] > 1
          ? '<textarea rows="' + f[2] + '" data-pub-field="' + f[0] + '"' + (done ? " readonly" : "") + ">" + esc(value || "") + "</textarea>"
          : '<input type="text" data-pub-field="' + f[0] + '" value="' + esc(value || "") + '"' + (done ? " readonly" : "") + ">";
        html += "</label>";
      });
      html += "</details>";
      // Every post gets Jennifer, on the same notes sheet the video card uses.
      html += '<div class="actions"><button class="btn" type="button" data-talk-edit="' + id + '">Talk to Jennifer about this post</button></div>';
      html += "</div>";
    });
    var open = pubs.some(function (p) { return p.status === "draft" || p.status === "failed"; });
    if (open) {
      // 26-Sep: "I need a way to request a change to the posts".
      html += '<label class="pub-field"><span>Ask for a change to the posts</span>'
           + '<textarea rows="2" class="pub-change" placeholder="For example: shorter, and start with the 9 a.m. line"></textarea></label>'
           + '<div class="actions"><button class="btn" type="button" data-pub-revise="' + id + '">Change the posts</button>'
           + '<a class="btn quiet" href="settings" data-go="/settings">How your posts read</a></div>';
      html += '<div class="actions pub-actions">'
           + '<button class="btn primary" type="button" data-pub-post="' + id + '">Post the ticked ones now</button>'
           + '<input type="datetime-local" class="pub-when" aria-label="When to post' + (pubZone() ? " (Israel time)" : "") + '">'
           + (pubZone() ? '<span class="source">Israel time</span>' : "")
           + '<button class="btn" type="button" data-pub-schedule="' + id + '">Schedule the ticked ones</button>'
           + '<button class="btn quiet" type="button" data-pub-draft="' + id + '">Write them again</button></div>';
    }
    return html + "</section>";
  }

  function pickPubTab(button) {
    var section = button.closest("[data-pub-upload]");
    var which = button.getAttribute("data-pubtab");
    section.querySelectorAll("[data-pubtab]").forEach(function (b) {
      b.setAttribute("aria-pressed", b === button ? "true" : "false");
    });
    section.querySelectorAll(".pub-platform").forEach(function (box) {
      box.hidden = box.getAttribute("data-platform") !== which;
    });
  }

  /* 5-Oct (Ziv): "Publishing optional: he downloads the finished video and the post copy
     and posts himself." A client's card: the finished video to download, and each
     platform's post to copy (as it reads on screen, so his own edits go with it). No
     Post, no Schedule: TCE never posts for a client (the server refuses it too). */
  var HAND_STATUS = { draft: "Ready to copy", failed: "Ready to copy", revising: "Being changed" };
  /* 9-Dec (T-28067): a client whose own Hootsuite is connected, with a profile confirmed
     for this person and platform (state.library.hootsuite = {platform: "profile (network)"}).
     Those posts get a tick and "Schedule in Hootsuite" at a time he picks; Hootsuite posts
     them then. Every other post stays Download and Copy. */
  var HS_STATUS = { draft: "Ready to schedule", failed: "Did not go out", posting: "Booking in Hootsuite",
                    scheduled: "Scheduled in Hootsuite", posted: "Posted", revising: "Being changed" };

  function handPostSection(item) {
    var pubs = item.publishing || [];
    var id = esc(item.upload_id);
    var file = apiV1 + "/production/uploads/" + id + "/edited";
    var hs = (state.library && state.library.hootsuite) || {};
    var html = '<section class="publish" data-pub-upload="' + id + '"' + (Object.keys(hs).length ? " data-hootsuite" : "")
             + '><h4>Your video and posts</h4>';
    html += '<p class="section-hint">' + esc(state.library.post_by_hand) + "</p>";
    html += '<div class="actions"><a class="btn primary" href="' + file + '?download=1" download>Download</a></div>';
    if (!pubs.length) {
      var said = postsWriting(item);
      if (said && said.state === "writing") {
        html += '<p class="notice">Writing your posts. This card fills in when they are ready.</p>';
      } else {
        if (said && said.detail) html += '<p class="notice is-bad">' + esc(said.detail) + "</p>";
        html += '<div class="actions"><button class="btn" type="button" data-pub-draft="' + id + '">Write the posts</button></div>';
      }
      return html + "</section>";
    }
    pubs.forEach(function (p) {
      var booked = hs[p.platform];
      var open = p.status === "draft" || p.status === "failed";
      var busy = p.status === "revising" || (booked && !open);
      html += '<div class="pub-platform" data-platform="' + esc(p.platform) + '">';
      html += '<div class="pub-head">'
           + (booked && open
              ? '<label class="pub-pick"><input type="checkbox" data-pub-pick="' + esc(p.platform) + '" checked> <strong>'
                + esc(p.label) + "</strong></label>"
              : "<strong>" + esc(p.label) + "</strong>")
           + '<span class="tag' + (p.status === "posted" ? " is-ready" : booked && p.status === "failed" ? " is-timely" : "") + '">'
           + esc((booked ? HS_STATUS[p.status] : HAND_STATUS[p.status]) || PUB_STATUS[p.status] || p.status) + "</span></div>";
      if (booked && open) html += '<p class="source">Goes to your Hootsuite: ' + esc(booked) + "</p>";
      if (p.status === "scheduled" && p.scheduled_for) {
        html += '<p class="source">Goes out ' + esc(new Date(p.scheduled_for + "Z").toLocaleString()) + "</p>";
      }
      if (p.status === "posted" && p.url) {
        html += '<p><a class="btn quiet" href="' + esc(p.url) + '" target="_blank" rel="noopener">See it on '
             + esc(p.label.split(" ")[0]) + " &#8599;</a></p>";
      }
      if (p.detail) html += '<p class="source">' + esc(p.detail) + "</p>";
      (PUB_FIELDS[p.platform] || []).forEach(function (f) {
        var value = p.copy[f[0]];
        if (Array.isArray(value)) value = value.join(", ");
        html += '<label class="pub-field"><span>' + esc(f[1]) + "</span>";
        html += f[2] > 1
          ? '<textarea rows="' + f[2] + '" data-pub-field="' + f[0] + '"' + (busy ? " readonly" : "") + ">" + esc(value || "") + "</textarea>"
          : '<input type="text" data-pub-field="' + f[0] + '" value="' + esc(value || "") + '"' + (busy ? " readonly" : "") + ">";
        html += "</label>";
      });
      html += '<div class="actions"><button class="btn" type="button" data-pub-copy="' + esc(p.platform) + '">Copy</button></div>';
      html += "</div>";
    });
    if (pubs.some(function (p) { return p.status === "draft" || p.status === "failed"; })) {
      html += '<label class="pub-field"><span>Ask for a change to the posts</span>'
           + '<textarea rows="2" class="pub-change" placeholder="For example: shorter, and open with the question"></textarea></label>'
           + '<div class="actions"><button class="btn" type="button" data-pub-revise="' + id + '">Change the posts</button>'
           + '<button class="btn quiet" type="button" data-pub-draft="' + id + '">Write them again</button></div>';
    }
    if (pubs.some(function (p) { return hs[p.platform] && (p.status === "draft" || p.status === "failed"); })) {
      html += '<label class="pub-field"><span>When Hootsuite posts it (at least 20 minutes from now)</span>'
           + '<input type="datetime-local" class="pub-when" aria-label="When Hootsuite posts it"></label>'
           + '<div class="actions pub-actions"><button class="btn primary" type="button" data-pub-schedule="' + id
           + '">Schedule in Hootsuite</button></div>';
    }
    return html + "</section>";
  }

  // What one platform's post reads on screen, field after field, ready to paste.
  function handCopyText(section, platform) {
    var box = section.querySelector('.pub-platform[data-platform="' + platform + '"]');
    var parts = [];
    box.querySelectorAll("[data-pub-field]").forEach(function (el) {
      var v = (el.value || "").trim();
      if (v) parts.push(v);
    });
    return parts.join("\n\n");
  }

  async function copyPost(button) {
    var section = button.closest("[data-pub-upload]");
    var text = handCopyText(section, button.getAttribute("data-pub-copy"));
    var ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch (e) {
      // An older phone browser: the classic way.
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { ok = document.execCommand("copy"); } catch (e2) { ok = false; }
      ta.remove();
    }
    if (!ok) { toast("Could not copy. Select the text and copy it yourself.", true); return; }
    button.textContent = "Copied";
    toast("Copied. Paste it in the app.");
    setTimeout(function () { if (button.isConnected) button.textContent = "Copy"; }, 2500);
  }

  function publishFields(section, platform) {
    var box = section.querySelector('.pub-platform[data-platform="' + platform + '"]');
    var out = {};
    box.querySelectorAll("[data-pub-field]").forEach(function (el) {
      var key = el.getAttribute("data-pub-field");
      out[key] = (key === "tags" || key === "hashtags")
        ? el.value.split(",").map(function (t) { return t.trim(); }).filter(Boolean)
        : el.value;
    });
    return out;
  }

  function publishStart(uploadId, schedule) {
    var section = document.querySelector('[data-pub-upload="' + uploadId + '"]');
    var picked = [].slice.call(section.querySelectorAll("[data-pub-pick]:checked"))
      .map(function (el) { return el.getAttribute("data-pub-pick"); });
    if (!picked.length) { toast("Tick at least one place to post.", true); return; }
    var at = null;
    if (schedule) {
      var when = section.querySelector(".pub-when").value;
      if (!when) { toast("Choose when to post first.", true); return; }
      at = pubZone() ? zoneWallToUtc(when, pubZone()).toISOString() : new Date(when).toISOString();
    }
    var names = picked.map(function (p) { return p.charAt(0).toUpperCase() + p.slice(1); }).join(", ");
    var into = section.hasAttribute("data-hootsuite") ? "Schedule this video in your Hootsuite for " : "Schedule this video on ";
    if (!window.confirm((schedule ? into : "Post this video now on ") + names + "?")) return;
    // The words as they read on screen now, before the card is locked.
    var fields = picked.map(function (p) { return publishFields(section, p); });
    // 23-Nov (B8): the button says it is posting at once. Each post says it went out only
    // when TCE's own read says so, platform by platform, as before.
    press({
      page: "library", card: "u" + uploadId,
      busy: { selector: schedule ? "[data-pub-schedule]" : "[data-pub-post]", label: schedule ? "Scheduling" : "Posting" },
      send: async function () {
        // Save what he changed first: the post goes out exactly as it reads on screen.
        for (var i = 0; i < picked.length; i++) {
          await api("/production/uploads/" + encodeURIComponent(uploadId) + "/publishing/" + picked[i], {
            method: "PUT", body: { fields: fields[i] }
          });
        }
        return api("/production/uploads/" + encodeURIComponent(uploadId) + "/publishing/publish", {
          method: "POST", body: { platforms: picked, at: at }
        });
      },
      done: function () {
        toast(schedule ? "Scheduling. The card shows each one as it is booked." : "Posting. The card shows each link as it goes live.");
      }
    });
  }

  /* 3-Oct: what Jennifer found when she checked this edit. A pass shows "Checked by
     Jennifer" with its numbers; a hold shows her one line as the thing that needs him
     (the card's own sentence already says it, so here are only the other findings);
     while she checks, the card's sentence is her live step. */
  function checkHtml(item) {
    var c = item.qc;
    if (!c || c.state === "checking") return "";
    if (c.state === "held") {
      var more = (c.problems || []).slice(1);
      var held = '<p class="notice is-bad"><strong>' + esc(c.label || "Jennifer is holding this") + ".</strong> "
               + "Give her a note to fix it, or let it through if it is fine as it is.</p>";
      if (more.length) {
        held += '<details class="removed"><summary>' + more.length + " more " + plural(more.length, "thing")
              + " she found</summary><ul>";
        more.forEach(function (p) { held += "<li>" + esc(p) + "</li>"; });
        held += "</ul></details>";
      }
      return held;
    }
    var good = c.state === "passed" || c.state === "fixed";
    return '<p class="notice' + (good ? " is-good" : "") + '">' + esc(c.line || c.label || "") + "</p>";
  }

  async function checkAgain(uploadId) {
    try {
      await api("/production/uploads/" + encodeURIComponent(uploadId) + "/check", { method: "POST" });
      toast("Jennifer is checking this edit. The card shows each thing she checks as she goes.");
      await refreshLibrary();
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* 18-Oct (T-13809): his answer to a cut the meaning check blocked. */
  async function settleHold(uploadId, choice) {
    var question = choice === "keep_mine"
      ? "Keep what you said? The video is edited as planned."
      : "Use the script line? The line that differs from the script is cut out, and the video is edited.";
    if (!window.confirm(question)) return;
    try {
      await api("/production/uploads/" + encodeURIComponent(uploadId) + "/meaning-hold",
        { method: "POST", body: { choice: choice } });
      toast("Done. The edit is being made now.");
      await refreshLibrary();
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* 26-Oct: his reply to one note that needs him. It goes the way every note goes: a
     sitting on the edit, a note pinned at the same moment, her read-back, then his yes. */
  async function replyToNote(button) {
    var d = button.dataset;
    var box = document.querySelector('[data-note-reply-text="' + d.noteReply + '"]');
    var text = box ? box.value.trim() : "";
    if (!text) { toast("Write your reply to Jennifer first.", true); return; }
    button.disabled = true;
    button.textContent = "Sending to Jennifer";
    try {
      var sitting = await api("/production/recordings/" + encodeURIComponent(d.upload) + "/talk", { method: "POST" });
      var sid = sitting.session_id;
      var pinned = await api("/production/talk/" + sid + "/notes", {
        method: "POST", body: { edit_s: parseFloat(d.at) || 0, render_ref: sitting.render_ref || null }
      });
      var said = String(d.said || "").trim();
      await api("/production/talk/" + sid + "/notes/" + pinned.note_id, {
        method: "PATCH",
        body: { heard: (said ? 'About my earlier note "' + said + '": ' : "") + text }
      });
      var preview = await api("/production/talk/" + sid + "/submit");
      await api("/production/talk/" + sid + "/submit", { method: "POST", body: { check: preview.check } });
      toast("Sent. Jennifer is on it.");
      await refreshLibrary();
    } catch (error) {
      button.disabled = false;
      button.textContent = "Send to Jennifer";
      toast(error.message || "That reply could not be sent. Your words are still in the box.", true);
    }
  }

  async function releaseHold(uploadId) {
    if (!window.confirm("Let this video through as it is? Jennifer's finding stays on its record.")) return;
    try {
      await api("/production/uploads/" + encodeURIComponent(uploadId) + "/check/release", { method: "POST" });
      toast("Let through. The video is ready, and its posts are being written.");
      await refreshLibrary();
    } catch (error) {
      toast(error.message, true);
    }
  }

  // ------------------------------------------------- Jennifer's rules (3-Oct)

  /* "Every note to Jennifer becomes a rule applied to every next video; a Jennifer's
     rules page lists each rule with its source video; he can delete any rule."
     Delete switches the rule off on the server (the row is kept there). */
  async function renderRules() {
    var view = $("view");
    view.innerHTML = '<div class="page">' + working("Reading the rules Jennifer learned from your notes") + "</div>";
    var data = await api("/production/editor-rules");
    var rules = data.rules || [];
    var html = '<div class="page">';
    html += '<div class="page-head"><p class="kicker">Library</p><h1>Jennifer\'s rules</h1>';
    html += '<p class="lede">Each rule came from a note you gave on a video. Jennifer applies them to every '
          + "next video, when she edits it and when she checks it. Delete one and she stops using it.</p></div>";
    html += styleExamplesHtml(data.style_examples || []);
    if (rules.length) html += "<h2>Rules from your notes</h2>";
    if (!rules.length) {
      html += '<div class="empty"><strong>No rules yet</strong>'
            + "When a note you give Jennifer on a video is about more than that one video, it shows up here.</div>";
    } else {
      html += '<div class="card-list">';
      rules.forEach(function (r) {
        html += '<article class="card rule-card">';
        html += "<h3>" + esc(r.text) + "</h3>";
        var used = r.times_applied
          ? "Applied on " + r.times_applied + " " + plural(r.times_applied, "video")
          : "Not applied on a video yet";
        html += '<p class="source">' + esc(used) + (r.created_at ? " &middot; learned " + esc(when(r.created_at)) : "") + "</p>";
        if (r.in_use === false) {
          // 3-Oct review: older than the newest rules that fit in what she reads.
          html += '<p class="source">Not used right now: Jennifer reads only the newest rules that fit, '
                + "and this one is older. Delete a rule you no longer need to bring it back.</p>";
        }
        if (r.source_note) {
          html += '<p class="source">From your note: &#8220;' + esc(r.source_note) + "&#8221;</p>";
        }
        html += '<div class="actions">';
        if (r.source_upload_id && r.source_has_edit) {
          // One link, one destination: that video's own notes sheet, not the list.
          html += '<button class="btn" type="button" data-go="/library/' + esc(r.source_upload_id) + '/talk">'
                + "Open the video it came from: " + esc(r.source_title || "untitled") + "</button>";
        } else if (r.source_title) {
          html += '<span class="source">From the video: ' + esc(r.source_title) + "</span>";
        } else {
          html += '<span class="source">The video it came from is no longer in your Library.</span>';
        }
        html += '<button class="btn quiet" type="button" data-rule-delete="' + esc(r.id) + '">Delete this rule</button>';
        html += "</div></article>";
      });
      html += "</div>";
    }
    html += '<div class="actions"><button class="btn" type="button" data-go="/library">Back to the Library</button></div>';
    html += "</div>";
    view.innerHTML = html;
    status(rules.length + " " + plural(rules.length, "rule"));
  }

  /* 8-Dec (T-28115): the reels he chose for Jennifer to edit like. Each says what she saw,
     what she takes from it into the look of his next videos, and what her edit cannot make
     yet, so nothing he sent is silently dropped. Read only: they live in TCE's code. */
  function styleExamplesHtml(examples) {
    if (!examples.length) return "";
    var html = '<section class="style-examples"><h2>Your style examples</h2>';
    html += '<p class="lede">The ' + examples.length + " " + plural(examples.length, "reel")
          + " you sent for Jennifer to edit like. She follows them in the text, cards and sounds of every "
          + "next video edited in the Creatorz style. A Pill video keeps its plain captions.</p>";
    html += '<div class="card-list">';
    examples.forEach(function (e) {
      html += '<article class="card rule-card style-card">';
      html += "<h3>" + esc(e.title) + "</h3>";
      if (e.sent) html += '<p class="source">You sent it ' + esc(when(e.sent)) + "</p>";
      html += '<p class="big-idea">' + esc(e.seen) + "</p>";
      if ((e.lessons || []).length) {
        html += '<p class="why">What Jennifer takes from it</p><ul>';
        e.lessons.forEach(function (l) { html += "<li>" + esc(l) + "</li>"; });
        html += "</ul>";
      }
      if ((e.not_yet || []).length) {
        html += '<p class="why">Not in her toolbox yet</p><ul>';
        e.not_yet.forEach(function (l) { html += "<li>" + esc(l) + "</li>"; });
        html += "</ul>";
      }
      if (e.url) {
        html += '<div class="actions"><a class="btn quiet" href="' + esc(e.url)
              + '" target="_blank" rel="noopener noreferrer">Watch the reel</a></div>';
      }
      html += "</article>";
    });
    html += "</div></section>";
    return html;
  }

  async function deleteRule(ruleId) {
    if (!window.confirm("Delete this rule? Jennifer stops applying it from the next video on.")) return;
    try {
      await api("/production/editor-rules/" + encodeURIComponent(ruleId), { method: "DELETE" });
      toast("Deleted. Jennifer no longer applies that rule.");
      await renderRules();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function editAgain(uploadId) {
    if (!window.confirm("Edit this video again with the tight cut and the new captions? The current edit is replaced when the new one is ready.")) return;
    try {
      await api("/production/uploads/" + encodeURIComponent(uploadId) + "/auto-edit", { method: "POST" });
      toast("Editing it again. The card shows each step as it happens.");
      renderLibrary();
    } catch (error) {
      toast(error.message, true);
    }
  }

  // 11-Nov: pictures for the Creatorz writer, on the card that shows the Style picker. Each has
  // a short note saying what it shows; the writer cuts away to it when he talks about that.
  var PICTURES_MAX = 8;
  var picturesOpen = {};

  function picturesBlock(uploadId, pictures) {
    var open = !!picturesOpen[uploadId];
    var html = '<div class="pictures-pick"><button class="btn quiet" type="button" aria-expanded="' + open + '"'
             + ' data-pictures-toggle="' + esc(uploadId) + '">'
             + (pictures.length ? "Pictures (" + pictures.length + ")" : "Pictures") + "</button>";
    html += '<div class="pictures-panel"' + (open ? "" : " hidden") + ">";
    pictures.forEach(function (p) {
      var src = apiV1 + "/production/uploads/" + encodeURIComponent(uploadId) + "/pictures/" + encodeURIComponent(p.id);
      html += '<div class="picture-row"><img class="picture-thumb" src="' + esc(src) + '" alt="" loading="lazy">'
            + '<span class="picture-note" translate="no">' + esc(p.note) + "</span>"
            + '<button class="btn quiet" type="button" data-picture-remove="' + esc(uploadId) + '" data-picture="' + esc(p.id) + '">Remove</button></div>';
    });
    if (pictureBusy[uploadId]) {
      // Review, 11-Nov: a big upload on a phone outlasts the toast; the card keeps saying it.
      html += '<button class="btn" type="button" disabled aria-busy="true">Adding the picture...</button>';
    } else if (pictures.length < PICTURES_MAX) {
      html += '<button class="btn" type="button" data-picture-add="' + esc(uploadId) + '">Add a picture</button>';
    }
    return html + "</div></div>";
  }

  // One upload or removal per video at a time, and one hidden file input for the page.
  var pictureBusy = {};
  var pictureInput = null;

  function askPictureNote() {
    var asked = "";
    for (;;) {
      var note = window.prompt("What does this picture show? One short line.", asked);
      if (note === null) return null;
      note = note.trim();
      if (note && note.length <= 120) return note;
      toast("Say what the picture shows in one short line, up to 120 characters", true);
      asked = note;
    }
  }

  function showAdding(uploadId) {
    var add = document.querySelector('[data-picture-add="' + uploadId + '"]');
    if (add) add.outerHTML = '<button class="btn" type="button" disabled aria-busy="true">Adding the picture...</button>';
  }

  function togglePictures(button) {
    var uploadId = button.dataset.picturesToggle;
    picturesOpen[uploadId] = !picturesOpen[uploadId];
    button.setAttribute("aria-expanded", String(picturesOpen[uploadId]));
    var panel = button.parentNode.querySelector(".pictures-panel");
    if (panel) panel.hidden = !picturesOpen[uploadId];
  }

  function addPicture(uploadId) {
    if (pictureBusy[uploadId]) return;
    if (!pictureInput) {
      pictureInput = document.createElement("input");
      pictureInput.type = "file";
      pictureInput.accept = "image/png,image/jpeg,image/webp";
      pictureInput.className = "picture-input";
      document.body.appendChild(pictureInput);
      pictureInput.addEventListener("change", function () {
        var file = pictureInput.files && pictureInput.files[0];
        var forId = pictureInput.dataset.uploadId;
        pictureInput.value = "";
        if (file && forId) sendPicture(forId, file);
      });
    }
    pictureInput.dataset.uploadId = uploadId;
    pictureInput.value = "";
    pictureInput.click();
  }

  async function sendPicture(uploadId, file) {
    if (pictureBusy[uploadId]) return;
    var note = askPictureNote();
    if (note === null) return;
    var form = new FormData();
    form.append("file", file);
    form.append("note", note);
    pictureBusy[uploadId] = true;
    showAdding(uploadId);
    toast("Adding the picture");
    try {
      var response = await fetch(apiV1 + "/production/uploads/" + encodeURIComponent(uploadId) + "/pictures", {
        method: "POST", credentials: "same-origin", body: form
      });
      if (!response.ok) {
        var payload = null;
        try { payload = await response.json(); } catch (e) { payload = null; }
        throw new Error(errorText(payload, response.status));
      }
      picturesOpen[uploadId] = true;
      toast("Picture added. Make the Creatorz version again to use it.");
    } catch (error) {
      toast(error.message, true);
    } finally {
      delete pictureBusy[uploadId];
      renderLibrary();
    }
  }

  async function removePicture(uploadId, pictureId) {
    if (pictureBusy[uploadId]) return;
    if (!window.confirm("Remove this picture?")) return;
    if (pictureBusy[uploadId]) return;
    pictureBusy[uploadId] = true;
    try {
      await api("/production/uploads/" + encodeURIComponent(uploadId) + "/pictures/" + encodeURIComponent(pictureId), { method: "DELETE" });
      picturesOpen[uploadId] = true;
      toast("Picture removed. Make the Creatorz version again to leave it out.");
    } catch (error) {
      toast(error.message, true);
    } finally {
      delete pictureBusy[uploadId];
      renderLibrary();
    }
  }

  // 23-Nov (B8): the style he picked is lit at once; TCE's refusal puts the old one back.
  function pickStyle(uploadId, style) {
    var name = style === "creatorz" ? "Creatorz" : "Pill";
    var wait = style === "creatorz" ? "It takes about 10 minutes." : "It takes a few minutes.";
    if (!window.confirm("Make this video in " + name + " style? " + wait + " The current edit is replaced when the new one is ready.")) return;
    press({
      page: "library", card: "u" + uploadId,
      show: function (s) { styleUpload(s, uploadId, style); },
      send: function () {
        return api("/production/uploads/" + encodeURIComponent(uploadId) + "/style", { method: "POST", body: { style: style } });
      },
      done: function () { toast("Making the " + name + " version. The card shows each step as it happens."); }
    });
  }

  // 18-Nov: every other scene of this video redrawn in another part of the village. It costs
  // real money, so the question names the amount before anything starts.
  // 23-Nov (B8): the button says it is starting, never that it is drawing: the spend caps and
  // the owner's switch on the server decide, and a refusal is said in their own words.
  function pickBackdrop(uploadId, choice, about, max) {
    var on = choice === "on";
    var ask = on && Number(max) === 0
      ? "Use local scenery on about half the scenes? Your voice and movement stay in the edit."
      : on
      ? "Show other parts of the village behind you in about half the scenes, a few at a time? A paid video model draws them: about $"
        + Number(about).toFixed(2) + " for this video, never more than $" + Number(max).toFixed(2)
        + ". It adds about 10 minutes. The current edit is replaced when the new one is ready."
      : "Go back to the real backgrounds in this video? It takes about 10 minutes and costs nothing.";
    if (Number(max) !== 0 && !window.confirm(ask)) return;
    press({
      page: "library", card: "u" + uploadId,
      busy: { selector: '[data-backdrop-pick][data-backdrop="' + choice + '"]', label: "Starting" },
      send: function () {
        return api("/production/uploads/" + encodeURIComponent(uploadId) + "/backdrop", { method: "POST", body: { on: on } });
      },
      done: function () {
        toast(on ? "Making it with new backgrounds. The card shows each scene as it is drawn."
                 : "Making it with the real backgrounds. The card shows each step as it happens.");
      }
    });
  }

  // 4-Oct review: one tap, one edit. A second tap while the first is on its way does
  // nothing here (its card is locked, B8), and the server answers a repeat with the edit
  // already running. The card says the edit started only once TCE said so.
  function editNow(uploadId) {
    press({
      page: "library", card: "u" + uploadId,
      busy: { selector: '[data-edit-now="' + uploadId + '"]', label: "Starting" },
      send: function () {
        return api("/production/uploads/" + encodeURIComponent(uploadId) + "/auto-edit", { method: "POST" });
      },
      done: function (row) {
        var fromArchive = String((row && row.status_detail) || "").indexOf("Taken out of Archived") === 0;
        toast(fromArchive
          ? "Editing it now. It left Archived: find it under Still to do, where the card shows each step."
          : "Editing it now. The card shows each step as it happens.");
      }
    });
  }

  /* 12-Oct: name a take recorded with no script. The box opens in the card, under its
     buttons; Save sends it, and the Library draws the new name. */
  function renameOpen(button) {
    var card = button.closest(".card");
    if (!card || card.querySelector(".rename-form")) return;
    var form = document.createElement("div");
    form.className = "rename-form";
    form.innerHTML = '<label>New name <input type="text" maxlength="120" class="rename-input"></label>'
      + '<button class="btn primary" type="button" data-rename-save="' + esc(button.dataset.rename) + '">Save</button>';
    showLibraryForm(button, form);
    var input = form.querySelector(".rename-input");
    input.value = button.dataset.title || "";
    input.focus();
    input.select();
  }

  // 23-Nov (B8): the new name is on the card at once; a refusal puts the old one back and
  // opens the box again with what he typed.
  function renameSave(button) {
    var form = button.closest(".rename-form");
    var title = ((form && form.querySelector(".rename-input")) || {}).value || "";
    if (title.trim().length < 2) { toast("Give it a name of at least two letters.", true); return; }
    var uploadId = button.dataset.renameSave;
    var wanted = title.trim();
    var op = {
      page: "library", card: "u" + uploadId,
      show: function (s) { titleUpload(s, uploadId, wanted); },
      send: function () {
        return api("/production/recordings/" + encodeURIComponent(uploadId) + "/title", {
          method: "POST", body: { title: wanted }
        });
      },
      done: function (row) {
        op.show = function (s) { titleUpload(s, uploadId, row.title); };
        toast("Renamed to " + row.title + ".");
      },
      fail: function (error) {
        toast(notThrough(error), true);
        var again = document.querySelector('[data-rename="' + uploadId + '"]');
        if (!again) return;
        renameOpen(again);
        var box = again.closest(".card").querySelector(".rename-input");
        if (box) box.value = wanted;
      }
    };
    if (press(op) && form) form.remove();
  }

  // 23-Nov (B8): the card leaves the list at once and comes back if TCE refuses.
  function archiveRecording(uploadId, archived) {
    press({
      page: "library", card: "u" + uploadId,
      show: function (s) { dropUpload(s, uploadId); },
      send: function () {
        return api("/production/recordings/" + encodeURIComponent(uploadId) + "/archive", {
          method: "POST", body: { archived: archived }
        });
      },
      done: function () {
        toast(archived ? "Archived. It is under the Archived filter, and nothing was deleted."
                       : "Back in your Library.");
      }
    });
  }

  async function publishRevise(uploadId) {
    var section = document.querySelector('[data-pub-upload="' + uploadId + '"]');
    var text = (section.querySelector(".pub-change") || {}).value || "";
    if (text.trim().length < 2) { toast("Say what should change first.", true); return; }
    try {
      await api("/production/uploads/" + encodeURIComponent(uploadId) + "/publishing/revise", {
        method: "POST", body: { request: text.trim() }
      });
      toast("Changing the posts on your subscription. This card updates when they are ready.");
      renderLibrary();
    } catch (error) {
      toast(error.message, true);
    }
  }

  // 23-Nov (B8): the button says it is asking at once; "writing" shows once TCE took it.
  function publishDraft(uploadId) {
    press({
      page: "library", card: "u" + uploadId,
      busy: { selector: '[data-pub-draft="' + uploadId + '"]', label: "Asking for the posts" },
      send: function () {
        return api("/production/uploads/" + encodeURIComponent(uploadId) + "/publishing/draft", { method: "POST" });
      },
      done: function () {
        state.pubWriting = state.pubWriting || {};
        state.pubWriting[uploadId] = Date.now();
        toast("Writing the posts on your subscription. This card fills in when they are ready.");
      }
    });
  }

  /* The player opens inside the card it belongs to, under its buttons: one
     video at a time, and Close (or tapping Watch again) puts it away. */
  function reviewMetrics(summary, box) {
    var counts = summary.notes || {};
    var average = summary.corrective_per_video == null ? "No reviewed videos yet" :
      summary.corrective_per_video + (summary.corrective_per_video === 1 ? " corrective note per reviewed video" : " corrective notes per reviewed video");
    function count(value, one, many) {
      var n = Number(value || 0);
      return n + " " + (n === 1 ? one : many);
    }
    box.innerHTML = "<p>" + esc(average) + ". " + count(counts.corrective, "distinct corrective note", "distinct corrective notes")
      + ", including " + count(counts.meaning_changing, "meaning-changing mistake", "meaning-changing mistakes") + ". "
      + count(counts.creative, "creative request", "creative requests") + " and "
      + count(counts.unclassified, "unclassified note", "unclassified notes") + ".</p>"
      + "<p>Proposed decision after 20 reviews: at least 18 accepted as delivered, zero meaning-changing cuts or captions, "
      + "and completed audio, caption and playback checks on every video counted as ready. Unclassified notes and changes "
      + "without a note leave the severity unknown. " + count(summary.unexplained_changes, "reviewed video has", "reviewed videos have")
      + " a changes decision without a linked note.</p>"
      + "<p>If those conditions hold, the reviewer may sample one in five and review every flagged edit. "
      + "A severe miss would return that format to full review.</p>";
    if (!(summary.videos || []).length) return;
    var list = document.createElement("ul");
    summary.videos.forEach(function (video) {
      var li = document.createElement("li");
      li.textContent = video.title + ": " + video.corrective + " corrective (" + video.meaning_changing
        + " meaning-changing), " + video.creative + " creative, " + video.unclassified + " unclassified.";
      list.appendChild(li);
    });
    box.appendChild(list);
  }

  function mountNoteClasses(details, uid, onSaved) {
    var list = details.querySelector(".review-notes-list");
    var base = "/production/recordings/" + encodeURIComponent(uid) + "/cut-review-notes";
    var options = [["unclassified", "Unclassified"], ["corrective", "Correction that keeps the meaning"],
      ["meaning_change", "Meaning-changing cut or caption"], ["creative", "Creative request"]];
    var generation = 0;
    details.addEventListener("toggle", async function () {
      var current = ++generation;
      if (!details.open) return;
      list.textContent = "Reading your submitted notes…";
      try {
        var data = await api(base);
        if (current !== generation || !details.open) return;
        list.textContent = data.items.length ? "" : "No submitted review notes for this video.";
        data.items.forEach(function (note) {
          var field = document.createElement("div");
          var label = document.createElement("label");
          var text = document.createElement("span");
          var select = document.createElement("select");
          var feedback = document.createElement("span");
          text.textContent = note.request;
          text.style.display = "block";
          feedback.setAttribute("role", "status");
          options.forEach(function (pair) { select.add(new Option(pair[1], pair[0])); });
          select.value = note.classification;
          select.addEventListener("change", async function () {
            select.disabled = true;
            feedback.textContent = " Saving…";
            try {
              var response = await api(base + "/" + encodeURIComponent(note.id), {
                method: "PATCH", body: {classification: select.value}
              });
              note.classification = response.classification;
              feedback.textContent = " Saved.";
              onSaved(response.trial);
            } catch (error) {
              select.value = note.classification;
              feedback.textContent = " " + error.message;
            } finally { select.disabled = false; }
          });
          label.append(text, select);
          field.append(label, feedback);
          list.appendChild(field);
        });
      } catch (error) { if (current === generation) list.textContent = error.message; }
    });
  }

  async function addCutReview(container, video, uid, ref) {
    if (!uid || !ref) return;
    var status;
    try { status = await api("/production/cut-reviews"); } catch (error) { return; }
    if (!status.enabled || !container.contains(video) || video.dataset.reviewRef !== ref) return;
    var panel = document.createElement("div");
    panel.className = "cut-review";
    panel.innerHTML = '<div class="actions"><button class="btn" data-verdict="accepted" type="button">Accept this edit</button>'
      + '<button class="btn quiet" data-verdict="changes" type="button">Needs changes</button></div>'
      + '<p class="source" role="status"></p>'
      + '<details class="review-trial"><summary>Evidence for reducing review</summary><div></div></details>'
      + '<details class="review-note-classes"><summary>Classify your notes on this video</summary>'
      + '<div class="review-notes-list"></div></details>';
    var line = panel.querySelector("p");
    function trial(summary) {
      return "Angel’s first-cut reviews: " + summary.reviewed + " of " + summary.target
        + " reviewed, " + summary.accepted + " accepted as delivered, "
        + summary.reopened_after_done + " linked follow-ups after a completed fix, "
        + summary.incomplete_checks + " with incomplete quality checks.";
    }
    function refreshTrial(summary, message) {
      line.textContent = (message || "") + trial(summary);
      reviewMetrics(summary, panel.querySelector(".review-trial div"));
    }
    refreshTrial(status.trial);
    mountNoteClasses(panel.querySelector(".review-note-classes"), uid, function (summary) {
      refreshTrial(summary, "Classification saved. ");
    });
    panel.addEventListener("click", async function (event) {
      var choice = event.target.closest("[data-verdict]");
      if (!choice || panel.dataset.saving) return;
      panel.dataset.saving = "1";
      line.textContent = "Saving your review for this version…";
      try {
        var saved = await api("/production/recordings/" + encodeURIComponent(uid) + "/cut-review", {
          method: "POST", body: {render_ref: ref, outcome: choice.dataset.verdict}
        });
        refreshTrial(saved.trial, "Review saved. ");
        if (choice.dataset.verdict === "changes" && !state.notesSheet) openNotesSheet(uid);
      } catch (error) { line.textContent = error.message; }
      finally { delete panel.dataset.saving; }
    });
    video.insertAdjacentElement("afterend", panel);
  }

  function toggleWatch(button) {
    var card = button.closest("article");
    var box = card && card.querySelector(".player");
    if (!box) return;
    var menu = button.closest(".card-more");
    if (menu) menu.open = false;
    var src = button.getAttribute("data-watch");
    if (!box.hidden && box.getAttribute("data-src") === src) { putPlayerAway(box); return; }
    document.querySelectorAll(".player").forEach(function (other) { if (other !== box) closePlayer(other); });
    box.setAttribute("data-src", src);
    box.innerHTML = '<video controls playsinline preload="metadata" src="' + src + '"></video>'
                  + '<button class="btn quiet" type="button" data-watch-close>Close</button>';
    box.hidden = false;
    var video = box.querySelector("video");
    playAtSpeed(video, button.getAttribute("data-speed") || 1);
    video.dataset.reviewRef = button.dataset.reviewRef || "";
    trackWatchedCut(video, button.dataset.reviewUpload);
    markWatched(video, button.dataset.watchedUpload);
    addCutReview(box, video, button.dataset.reviewUpload, button.dataset.reviewRef);
    video.play().catch(function () { /* the controls are there to press */ });
    box.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  function closePlayer(box) {
    var video = box.querySelector("video");
    if (video) { video.pause(); video.removeAttribute("src"); video.load(); }
    box.innerHTML = "";
    box.hidden = true;
    box.removeAttribute("data-src");
  }
  // He put the player away himself: a change made while it played is drawn now (refreshLibrary).
  function putPlayerAway(box) {
    closePlayer(box);
    if (state.libraryStale && parse().name === "library") renderLibrary();
  }

  async function chooseHook(hookId) {
    try {
      // Choosing writes a new immutable script version, the same as any other
      // change to the words. The workshop reloads onto it.
      var packet = await api(
        "/editorial/packets/" + state.workshop.packet_id + "/choose-hook",
        { method: "POST", body: { hook_id: hookId } }
      );
      toast("That is your opening now. Saved as version " + packet.version + ".");
      go("/scripts/" + packet.id, true);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function askMoreHooks() {
    try {
      await api("/editorial/packets/" + state.workshop.packet_id + "/more-hooks",
                { method: "POST" });
      toast("Asked. New openings are being written; it takes a few minutes.");
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* 1-Dec (QC call): "as soon as I watched it at least once" a video leaves Newly
     recorded. Watched means the edit really played: 5 seconds of it, or to its end for a
     shorter one. A tap that only opens the player, or a seek, is not watching. Told to
     TCE once per video per page; TCE keeps the first time and ignores the rest. */
  var WATCHED_AFTER_S = 5;
  function markWatched(video, uid) {
    if (!uid || !video || state.watchedSent[uid]) return;
    var played = 0, last = null;
    function tell() {
      if (state.watchedSent[uid]) return;
      state.watchedSent[uid] = true;
      video.removeEventListener("timeupdate", onTime);
      video.removeEventListener("ended", tell);
      api("/production/recordings/" + encodeURIComponent(uid) + "/watched", { method: "POST" })
        .then(function () { state.libraryStale = true; })
        .catch(function () { state.watchedSent[uid] = false; });
    }
    function onTime() {
      var now = video.currentTime;
      // Only time that passed while playing counts, not a jump along the bar.
      if (last !== null && !video.paused && now > last && now - last < 1.5) played += now - last;
      last = now;
      var enough = Math.min(WATCHED_AFTER_S, (video.duration || WATCHED_AFTER_S) * 0.9);
      if (played >= enough) tell();
    }
    video.addEventListener("timeupdate", onTime);
    video.addEventListener("seeking", function () { last = null; });
    video.addEventListener("ended", tell);
  }

  function trackWatchedCut(video, uid) {
    if (!uid || !video.dataset.reviewRef) return;
    var ref = video.dataset.reviewRef;
    video.addEventListener("playing", function () {
      if (video.dataset.reviewRef === ref) state.watchedCutRefs[uid] = ref;
    }, {once:true});
  }

  async function askEditRequest(uploadId) {
    var watchedRef = state.watchedCutRefs[uploadId] || null;
    var text = window.prompt("What should change about this video?\n\nSay it the way you would say it to Jennifer, your video editor.");
    if (text === null || !text.trim()) return;
    try {
      var saved = await api("/production/recordings/" + encodeURIComponent(uploadId) + "/edit-requests", {
        method: "POST",
        body: { request: text.trim(), scope: "whole", render_ref: watchedRef }
      });
      // 30-Sep: while he is giving notes on this video, a typed request waits with them.
      toast(saved && saved.joined_sitting
        ? "Added to the notes you are giving on this video. It is made with them when you tap Make the new version."
        : "Asked. TCE is making the change now on your subscription; this card updates as it goes.");
      // 1-Oct (design step 5): never by redrawing the page under a video he is watching.
      await refreshLibrary();
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* After a change made from a card: the Library is drawn again, unless a video is
     playing in one of its cards. Redrawing would take that player away mid-watch
     (it used to: "Request an editing change" called render()), so the redraw waits
     until he puts the player away. */
  async function refreshLibrary() {
    if (document.querySelector(".player:not([hidden])")) {
      state.libraryStale = true;
      clearTimeout(state.libraryPoll);
      state.libraryPoll = setTimeout(pollLibrary, 8000);
      return;
    }
    state.libraryStale = false;
    await renderLibrary();
  }

  // ------------------------------------------- Talk to the editor (1-Oct)

  /* The notes sheet, at /library/<id>/talk (plans/30-Sep-26-talk-to-the-editor.md,
   * section 1, build step 5). He watches the edit, pauses, says or types what is
   * wrong, and plays on. Each note is pinned to the paused second, and nothing
   * changes until he taps Make the new version and says yes to the read-back; then
   * one job reads every note and the video renders once.
   *
   * The sheet lives outside #view, so drawing a page never touches its player:
   * opening it again for the same video changes nothing, and only its own close,
   * Escape or Back takes the player away. The talking half is talk-voice.js
   * (TceTalkVoice), started when the sheet opens: it draws the hold bar and the
   * notes, and reads the sitting every few seconds. This part owns the video,
   * typing, Make the new version, and closing. */

  var NOTE_WAITING = ["listening", "held"];
  var NOTES_WORKING = ["thinking", "rendering"];
  var NOTES_RETRY_MS = 5000;   // the video is being edited: try opening the notes again
  var NOTES_SAY_MS = 9000;     // how long a sentence of the sheet's own stays

  function noteWord(n) { return n + " " + plural(n, "note"); }

  // 0:38, the way the pins say it (whole seconds, never rounded up).
  function atClock(seconds) {
    var total = Math.floor(Math.max(0, Number(seconds) || 0));
    return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
  }

  // Notes that go to the editor at "make it": waiting, with his words or a reading.
  function readyNotes(sitting) {
    return ((sitting && sitting.notes) || []).filter(function (n) {
      return NOTE_WAITING.indexOf(n.state) >= 0
        && (String(n.request || "").trim() || String(n.understood || "").trim());
    });
  }

  /* The card's account of the last notes made into a new version: the batch's own
     step while it runs, then every note with what came of it. */
  /* 16-Oct: the card says at a glance where his last notes are, under its title, so
     he never has to open it to know whether Jennifer has them. */
  function notesMadeTag(made) {
    if (!made) return "";
    var notes = made.notes || [];
    if (NOTES_WORKING.indexOf(made.state) >= 0) {
      return '<span class="tag is-talk" data-notes-tag="working">Jennifer is on your '
           + esc(noteWord(notes.length)) + "</span> ";
    }
    var needs = notes.filter(function (n) { return n.state === "needs_you" && !n.undone; }).length;
    if (needs) {
      return '<span class="tag is-timely" data-notes-tag="needs">' + needs
           + (needs === 1 ? " note needs" : " notes need") + " you</span> ";
    }
    return "";
  }

  function notesMadeHtml(made, item) {
    var notes = made.notes || [];
    if (NOTES_WORKING.indexOf(made.state) >= 0) {
      return '<p class="notice"><strong>Making the new version from your ' + esc(noteWord(notes.length))
           + ":</strong> " + esc(made.status || item.state_sentence || "Jennifer is reading them.") + "</p>";
    }
    var needs = notes.filter(function (n) { return n.state === "needs_you"; }).length;
    var html = '<details class="removed notes-made"' + (needs ? " open" : "") + "><summary>Your last "
             + esc(noteWord(notes.length)) + (needs ? ": " + needs + (needs === 1 ? " needs" : " need") + " you" : "")
             + "</summary>";
    if (made.status) html += '<p class="source">' + esc(made.status) + "</p>";
    html += "<ul>";
    notes.forEach(function (n) {
      var said = String(n.said || "").trim() || n.understood || "";
      var outcome = n.undone ? ["Put back", "The version from before these notes was put back."]
        : n.state === "needs_you" ? ["Needs you", n.question || n.reply || "Jennifer has a question."]
        : n.state === "done" ? ["Done", n.reply || "Done."]
        : null;
      html += '<li><span class="source">' + esc(n.where) + "</span>&#8220;" + esc(said) + "&#8221;";
      if (outcome) html += "<br><strong>" + outcome[0] + ":</strong> " + esc(outcome[1]);
      if (!n.undone && item) html += reviewClipLink(item.upload_id, n.delivery);
      // 26-Oct: a note that needs him gets his answer right here, to Jennifer, at its moment.
      if (n.state === "needs_you" && !n.undone && n.id && item && item.upload_id) {
        html += '<div class="note-reply"><textarea rows="2" style="width:100%;margin-top:6px" data-note-reply-text="' + esc(n.id)
             + '" placeholder="Reply to Jennifer about this note"></textarea>'
             + '<button class="btn" type="button" data-note-reply="' + esc(n.id)
             + '" data-upload="' + esc(item.upload_id) + '" data-at="' + esc(String(n.edit_s || 0))
             + '" data-said="' + esc(said) + '">Send to Jennifer</button></div>';
      }
      // 3-Oct: what Jennifer took from this note for the next videos.
      if (n.learned && n.learned.line && !n.undone) {
        html += '<br><span class="source">' + esc(n.learned.line) + "</span>";
      }
      html += "</li>";
    });
    return html + "</ul></details>";
  }

  // The card's "Talk to the editor" (or "3 notes waiting"): the sheet gets its own address.
  function reviewClipLink(uploadId, receipt) {
    if (!receipt || receipt.state !== "needs_review" || !receipt.clip || !receipt.render_ref || !uploadId) return "";
    var start = receipt.clip.start_s, end = receipt.clip.end_s;
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return "";
    var url = apiV1 + "/production/uploads/" + encodeURIComponent(uploadId) + "/edited?review_ref="
            + encodeURIComponent(receipt.render_ref) + "#t=" + start + "," + end;
    return ' <a class="btn quiet" target="_blank" rel="noopener" href="' + esc(url) + '">Watch this moment</a>';
  }

  function openNotesFromCard(uploadId) {
    window.history.pushState({ notesFrom: "library" }, "", prefix + "/library/" + uploadId + "/talk");
    render();
  }

  async function renderNotesRoute(uploadId) {
    // The Library stays under the sheet: closing it lands on this video's card.
    if (!document.querySelector("[data-libfilter]")) {
      try { await renderLibrary(); }
      catch (error) {
        $("view").innerHTML = '<div class="page"><div class="empty"><strong>Could not open the Library</strong>'
          + esc(error.message) + "</div></div>";
      }
    }
    openNotesSheet(uploadId);
  }

  function openNotesSheet(uploadId) {
    var open = state.notesSheet;
    // Never built twice: a page drawn again must not take the player away mid-sitting.
    if (open && open.uploadId === uploadId) return;
    if (open) closeNotesSheet();
    // One video at a time: a player open in a card stops.
    document.querySelectorAll(".player").forEach(function (box) { if (!box.hidden) closePlayer(box); });
    var sheet = {
      uploadId: uploadId, sitting: null, talk: null, video: null,
      typed: null,       // {saving}: the typed note being written
      readBack: null,    // {text, check, count}: waiting for his yes
      busy: false, retry: null, sayTimer: null, noteCount: 0
    };
    state.notesSheet = sheet;
    $("notesContext").textContent = libraryTitle(uploadId);
    if (!$("notesContext").textContent) {
      // Opened from a link, on a list that does not show this video: ask for its name.
      api("/production/library?filter=all").then(function (data) {
        var item = (data.items || []).filter(function (i) { return i.upload_id === uploadId; })[0];
        if (item && state.notesSheet === sheet) $("notesContext").textContent = item.title;
      }).catch(function () { /* the title is a nicety */ });
    }
    var body = $("notesBody");
    body.className = "notes-body is-message";
    body.innerHTML = working("Opening your notes on this video");
    $("notesFoot").innerHTML = "";
    $("notesFoot").hidden = true;
    $("notesSheet").hidden = false;
    document.body.classList.add("notes-open");
    openSitting(sheet);
  }

  function libraryTitle(uploadId) {
    var items = (state.library && state.library.items) || [];
    var item = items.filter(function (i) { return i.upload_id === uploadId; })[0];
    return item ? item.title : "";
  }

  // A sentence in place of the sheet: why the notes did not open, or what they wait for.
  function notesMessage(sheet, title, text, step) {
    if (state.notesSheet !== sheet) return;
    var body = $("notesBody");
    body.className = "notes-body is-message";
    body.innerHTML = '<div class="empty"><strong>' + esc(title) + "</strong>" + esc(text) + "</div>"
      + (step ? working(step) : "")
      + '<div class="actions"><button class="btn" type="button" data-ns-leave>Back to the Library</button></div>';
  }

  async function openSitting(sheet) {
    clearTimeout(sheet.retry);
    var payload;
    try {
      payload = await api("/production/recordings/" + encodeURIComponent(sheet.uploadId) + "/talk", { method: "POST" });
    } catch (error) {
      if (state.notesSheet !== sheet) return;
      if (error.status === 409 && (error.detail || {}).code === "busy") {
        // 3-second rule: what is editing the video right now, and that the notes follow it.
        notesMessage(sheet, "Your notes open when this is done", error.message,
          "Checking again every few seconds");
        sheet.retry = setTimeout(function () { openSitting(sheet); }, NOTES_RETRY_MS);
        return;
      }
      notesMessage(sheet, "Your notes did not open", error.message);
      return;
    }
    if (state.notesSheet !== sheet) {
      // Closed while it opened. An empty sitting closes again; one with notes stays (409).
      api("/production/talk/" + payload.session_id + "/close", { method: "POST" }).catch(function () {});
      return;
    }
    buildNotesSheet(sheet, payload);
  }

  function buildNotesSheet(sheet, payload) {
    sheet.sitting = payload;
    var body = $("notesBody");
    body.className = "notes-body";
    /* Native fullscreen hides every button of the sheet, and picture in picture takes
       the video out of it, so both are off. playsinline keeps it in the page. */
    body.innerHTML =
        '<video class="ns-player" controls playsinline webkit-playsinline controlslist="nofullscreen"'
      + ' disablepictureinpicture preload="metadata"></video>'
      + '<div class="ns-notes">'
      + '<p class="notice ns-message" role="status" hidden></p>'
      + '<div class="ns-panel ns-readback" hidden></div>'
      + '<div class="ns-panel ns-typed" hidden></div>'
      + '<ol class="ns-list" aria-label="Your notes on this video"></ol>'
      + "</div>";
    var foot = $("notesFoot");
    foot.hidden = false;
    foot.innerHTML = '<div class="ns-talk"></div><div class="ns-make-row"></div>';
    sheet.video = body.querySelector(".ns-player");
    setNotesVideo(sheet, payload.file_url, payload.speed);
    // 1-Dec: watching the edit here is watching it too (Newly recorded -> the next step).
    if (payload.file_url) markWatched(sheet.video, payload.upload_id);
    // The typed note says the second it will be pinned to, as the player moves.
    ["pause", "seeked", "timeupdate"].forEach(function (type) {
      sheet.video.addEventListener(type, function () { if (sheet.typed) paintTypedSecond(sheet); });
    });
    startTalking(sheet, payload);
    paintMake(sheet);
    /* 1-Oct final review: an earlier re-edit's cut waits for his eyes, so no new version
       can be made from notes yet. He hears it now, not first at Make. */
    if (payload.blocked) notesSay(sheet, payload.blocked, true);
  }

  // The hold bar and the notes list: talk-voice.js, on this sitting.
  function startTalking(sheet, payload) {
    var root = $("notesFoot").querySelector(".ns-talk");
    var list = $("notesBody").querySelector(".ns-list");
    if (!window.TceTalkVoice) {
      root.innerHTML = '<p class="notice is-bad">Hold to talk did not load on this page. Reload it to talk; '
        + "Type still saves a note.</p>";
      return;
    }
    sheet.noteCount = (payload.notes || []).filter(function (n) { return n.state !== "rejected"; }).length;
    sheet.talk = window.TceTalkVoice.open({
      // Hands-free unless ?hold=1 asks for the hold-to-talk button (Ziv, 3-Oct-2026).
      handsFree: !/[?&]hold=1(&|$)/.test(window.location.search) && window.__tceHoldToTalk !== true,
      root: root,
      video: sheet.video,
      sitting: payload,
      notes: list,
      api: api,
      // 5-Oct (Ziv): a client's own login has no mic; its notes are typed. 29-Oct: one
      // with its own call seat (Connie) talks, to that seat.
      typedOnly: !talkOn(),
      seat: voiceSeat(),
      onSitting: function (p) { if (state.notesSheet === sheet) tookSitting(sheet, p); },
      onStale: function (ref, p) { if (state.notesSheet === sheet) newRender(sheet, p); }
    });
  }

  // Every fresh read of the sitting: the Make button, and the newest note in sight.
  function tookSitting(sheet, p) {
    var was = sheet.sitting ? sheet.sitting.state : null;
    sheet.sitting = p;
    var count = (p.notes || []).filter(function (n) { return n.state !== "rejected"; }).length;
    var region = $("notesBody").querySelector(".ns-notes");
    if (NOTES_WORKING.indexOf(was) >= 0 && (p.state === "done" || p.state === "needs_you")) {
      // Made: the bar says so, and each note says what was done. The notes start at the first.
      var box = region && region.querySelector(".ns-message");
      if (box) box.hidden = true;
      if (region) region.scrollTop = 0;
    } else if (count > sheet.noteCount && region) {
      // The newest note is the last one: bring it into the notes strip.
      region.scrollTop = region.scrollHeight;
    }
    sheet.noteCount = count;
    if (sheet.readBack && p.state !== "open") hideReadBack(sheet);
    paintMake(sheet);
  }

  /* The sitting is on another render: its own new version, or the video was edited
     again under the sheet (the pins moved with it). The player loads that file. */
  function newRender(sheet, p) {
    setNotesVideo(sheet, p.file_url);
    // Its own new version needs no sentence here: the bar says it was made.
    if (p.state === "done" || p.state === "needs_you") return;
    notesSay(sheet, "The video was edited again, so the new version is in the player now. Your notes moved with it.");
  }

  // The address carries the render's id, so a new render never plays from the old one's cached pieces.
  /* T-27469 (Ziv, 3-Dec): an edit plays at its speed, 1.25x unless a note chose another.
     The file stays on the recording's clock, so the second a note is pinned to is the
     same second Jennifer reads; only the playing is faster. The voice keeps its pitch. */
  function playAtSpeed(video, speed) {
    var rate = Number(speed);
    if (!video || !(rate >= 0.5 && rate <= 2)) rate = 1;
    if (!video) return;
    video.dataset.speed = String(rate);
    video.defaultPlaybackRate = rate;
    video.playbackRate = rate;
    if ("preservesPitch" in video) video.preservesPitch = true;
    if (!video.dataset.speedHooked) {
      video.dataset.speedHooked = "1";
      // A new source resets the rate in some browsers; put it back once it loads.
      video.addEventListener("loadedmetadata", function () {
        var r = Number(video.dataset.speed) || 1;
        video.defaultPlaybackRate = r;
        video.playbackRate = r;
      });
    }
  }

  function setNotesVideo(sheet, url, speed) {
    var video = sheet.video;
    if (!video) return;
    playAtSpeed(video, speed);
    if (!url) { notesSay(sheet, "There is no edited file to play yet.", true); return; }
    var src = url.indexOf("/api/") === 0 ? prefix + url : url;
    if (video.getAttribute("src") === src) return;
    if (!video.paused) video.pause();
    video.setAttribute("src", src);
    var oldReview = video.parentNode.querySelector(".cut-review");
    if (oldReview) oldReview.remove();
    video.dataset.reviewRef = new URL(src, window.location.href).searchParams.get("v") || "";
    trackWatchedCut(video, sheet.uploadId);
    addCutReview(video.parentNode, video, sheet.uploadId, video.dataset.reviewRef);
    video.load();
  }

  // A sentence of the sheet's own, at the top of the notes (never a toast over the bar).
  function notesSay(sheet, text, bad) {
    if (state.notesSheet !== sheet) return;
    var box = $("notesBody").querySelector(".ns-message");
    if (!box) return;
    box.textContent = text;
    box.classList.toggle("is-bad", Boolean(bad));
    box.hidden = false;
    var region = box.closest(".ns-notes");
    if (region) region.scrollTop = 0;
    clearTimeout(sheet.sayTimer);
    sheet.sayTimer = setTimeout(function () { box.hidden = true; }, NOTES_SAY_MS);
  }

  // Typing or the read-back needs room: the video gives some up until it is done.
  function roomForNotes(sheet) {
    $("notesBody").classList.toggle("is-writing", Boolean(sheet.typed || sheet.readBack));
  }

  /* The bar's second row. Taking notes: Type, and Make the new version (N notes).
     Read back: Not yet, and Yes, make it. Being made: what it is doing is the status
     line above it. Made: give notes on the new version. A fixed height, so the hold
     button above never moves whatever this says. */
  function paintMake(sheet) {
    var row = $("notesFoot").querySelector(".ns-make-row");
    if (!row) return;
    var p = sheet.sitting || {};
    var html, one = false;
    if (p.state === "open") {
      if (sheet.readBack) {
        html = '<button class="btn quiet" type="button" data-ns-not-yet>Not yet</button>'
             + '<button class="btn primary" type="button" data-ns-confirm' + (sheet.busy ? " disabled" : "") + ">"
             + (sheet.busy ? "Starting the new version" : "Yes, make it (" + noteWord(sheet.readBack.count) + ")")
             + "</button>";
      } else {
        var n = readyNotes(p).length;
        html = '<button class="btn" type="button" data-ns-type aria-label="Type a note at the paused second"'
             + ' aria-pressed="' + (sheet.typed ? "true" : "false") + '">Type</button>'
             + '<button class="btn primary" type="button" data-ns-make' + (n && !sheet.busy ? "" : " disabled") + ">"
             + (sheet.busy ? "Reading your notes back"
                : n ? "Make the new version (" + noteWord(n) + ")"
                : "Make the new version (no notes yet)")
             + "</button>";
      }
    } else if (NOTES_WORKING.indexOf(p.state) >= 0) {
      var making = ((p.result || {}).notes || []).length;
      html = '<button class="btn primary" type="button" disabled>Making the new version'
           + (making ? " (" + noteWord(making) + ")" : "") + "</button>";
      one = true;
    } else {
      html = '<button class="btn primary" type="button" data-ns-again>'
           + (p.state === "closed" ? "Open the notes again" : "Give notes on the new version") + "</button>";
      one = true;
    }
    row.classList.toggle("is-one", one);
    if (row.innerHTML !== html) row.innerHTML = html;
  }

  function onNotesClick(event) {
    var sheet = state.notesSheet;
    var target = event.target.closest && event.target.closest(
      "[data-ns-type],[data-ns-save],[data-ns-cancel],[data-ns-make],[data-ns-confirm],"
      + "[data-ns-not-yet],[data-ns-again],[data-ns-leave]");
    if (!target || !sheet) return;
    var d = target.dataset;
    if (d.nsLeave !== undefined) { leaveNotesSheet(); return; }
    if (d.nsType !== undefined) { if (sheet.typed) cancelTyped(sheet); else startTyped(sheet); return; }
    if (d.nsSave !== undefined) { saveTyped(sheet); return; }
    if (d.nsCancel !== undefined) { cancelTyped(sheet); return; }
    if (d.nsMake !== undefined) { askReadBack(sheet); return; }
    if (d.nsConfirm !== undefined) { confirmMake(sheet); return; }
    if (d.nsNotYet !== undefined) { hideReadBack(sheet); paintMake(sheet); return; }
    if (d.nsAgain !== undefined) { notesAgain(sheet); return; }
  }

  // ---- typing: a note pinned to the second the player is paused on

  function startTyped(sheet) {
    if (!sheet.sitting || sheet.sitting.state !== "open") return;
    if (sheet.video && !sheet.video.paused) sheet.video.pause();
    hideReadBack(sheet);
    sheet.typed = { saving: false };
    var panel = $("notesBody").querySelector(".ns-typed");
    panel.innerHTML =
        '<label class="ns-typed-label" for="nsTyped">Your note at <span data-ns-at></span></label>'
      + '<textarea id="nsTyped" rows="3" placeholder="What is wrong at this moment? For example: cut the second basically."></textarea>'
      + '<div class="btn-row"><button class="btn quiet" type="button" data-ns-cancel>Cancel</button>'
      + '<button class="btn primary" type="button" data-ns-save>Save the note at <span data-ns-at></span></button></div>';
    panel.hidden = false;
    paintTypedSecond(sheet);
    roomForNotes(sheet);
    paintMake(sheet);
    var region = panel.closest(".ns-notes");
    if (region) region.scrollTop = 0;
    var box = $("nsTyped");
    if (box) box.focus();
  }

  function typedSecond(sheet) { return sheet.video ? Number(sheet.video.currentTime) || 0 : 0; }

  function paintTypedSecond(sheet) {
    if (!sheet.typed || sheet.typed.saving) return;
    var at = atClock(typedSecond(sheet));
    $("notesBody").querySelectorAll(".ns-typed [data-ns-at]").forEach(function (el) {
      if (el.textContent !== at) el.textContent = at;
    });
  }

  function cancelTyped(sheet) {
    sheet.typed = null;
    var panel = $("notesBody").querySelector(".ns-typed");
    if (panel) { panel.hidden = true; panel.innerHTML = ""; }
    roomForNotes(sheet);
    paintMake(sheet);
  }

  async function saveTyped(sheet) {
    if (!sheet.typed || sheet.typed.saving) return;
    var box = $("nsTyped");
    var text = box ? box.value.trim() : "";
    if (!text) { notesSay(sheet, "Write what is wrong at this moment first.", true); return; }
    // The note goes where the player is paused, and the player stays paused there.
    if (sheet.video && !sheet.video.paused) sheet.video.pause();
    var t = typedSecond(sheet);
    var save = $("notesBody").querySelector("[data-ns-save]");
    sheet.typed.saving = true;
    if (save) { save.disabled = true; save.textContent = "Saving the note at " + atClock(t); }
    var sid = sheet.sitting.session_id;
    var ref = sheet.talk ? sheet.talk.renderRef : sheet.sitting.render_ref;
    var pinned = null;
    try {
      pinned = await api("/production/talk/" + sid + "/notes", {
        method: "POST", body: { edit_s: Math.round(t * 100) / 100, render_ref: ref || null }
      });
      await api("/production/talk/" + sid + "/notes/" + pinned.note_id, {
        method: "PATCH", body: { heard: text }
      });
    } catch (error) {
      if (pinned) {
        // The words did not land: the empty pin is taken back, and his words stay in the box.
        api("/production/talk/" + sid + "/notes/" + pinned.note_id, { method: "PATCH", body: { drop: true } })
          .catch(function () { /* it reads "listening" until the next try */ });
      }
      if (state.notesSheet !== sheet || !sheet.typed) return;
      sheet.typed.saving = false;
      if (save) { save.disabled = false; save.innerHTML = "Save the note at <span data-ns-at></span>"; }
      paintTypedSecond(sheet);
      if (error.status === 409 && (error.detail || {}).code === "stale_render") {
        await reopenNotes(sheet);
        notesSay(sheet, "The video was edited again, so the new version is in the player now. "
          + "Your words are still in the box: pause where they belong and save again.", true);
      } else {
        notesSay(sheet, error.message || "That note could not be saved. Your words are still in the box.", true);
      }
      return;
    }
    if (state.notesSheet !== sheet) return;
    cancelTyped(sheet);
    notesSay(sheet, "Saved your note at " + (pinned.clock || atClock(t)) + ".");
    if (sheet.talk) sheet.talk.refresh();
  }

  /* The video was edited under the notes: opening them again moves the sitting and its
     notes onto the new render, and the next read of it loads that file in the player. */
  async function reopenNotes(sheet) {
    try {
      await api("/production/recordings/" + encodeURIComponent(sheet.uploadId) + "/talk", { method: "POST" });
    } catch (error) {
      notesSay(sheet, error.message, true);
      return;
    }
    if (sheet.talk) await sheet.talk.refresh();
  }

  // ---- Make the new version: read back, then his yes with the read-back's check code

  async function askReadBack(sheet) {
    if (sheet.busy || !sheet.sitting) return;
    if (sheet.video && !sheet.video.paused) sheet.video.pause();
    sheet.busy = true;
    paintMake(sheet);
    try {
      var preview = await api("/production/talk/" + sheet.sitting.session_id + "/submit");
      if (state.notesSheet !== sheet) return;
      showReadBack(sheet, preview.read_back, preview.check, preview.count, false);
    } catch (error) {
      if (state.notesSheet !== sheet) return;
      await makeRefused(sheet, error);
    } finally {
      sheet.busy = false;
      paintMake(sheet);
    }
  }

  function showReadBack(sheet, text, check, count, changed) {
    if (sheet.typed && !sheet.typed.saving) cancelTyped(sheet);
    sheet.readBack = { text: text, check: check, count: count };
    // The read-back is the news now: an older sentence would push it out of sight.
    var said = $("notesBody").querySelector(".ns-message");
    if (said) said.hidden = true;
    var panel = $("notesBody").querySelector(".ns-readback");
    panel.innerHTML = "<h3>" + (changed ? "Your notes changed, so here they are again"
                                        : "Make the new version from these notes?") + "</h3>"
      + "<p>" + esc(text) + "</p>"
      + '<p class="source">Nothing changes until you tap Yes. Then Jennifer reads every note, '
      + "and the video renders once.</p>";
    panel.hidden = false;
    roomForNotes(sheet);
    var region = panel.closest(".ns-notes");
    if (region) region.scrollTop = 0;
  }

  function hideReadBack(sheet) {
    sheet.readBack = null;
    var panel = $("notesBody").querySelector(".ns-readback");
    if (panel) { panel.hidden = true; panel.innerHTML = ""; }
    roomForNotes(sheet);
  }

  async function confirmMake(sheet) {
    if (!sheet.readBack || sheet.busy) return;
    sheet.busy = true;
    paintMake(sheet);
    try {
      var payload = await api("/production/talk/" + sheet.sitting.session_id + "/submit", {
        method: "POST", body: { check: sheet.readBack.check }
      });
      if (state.notesSheet !== sheet) return;
      hideReadBack(sheet);
      sheet.sitting = payload;
      /* 16-Oct: after his yes there is nothing left to do here, and a sheet with a
         greyed button left him unsure his notes had gone. Back to the Library at once:
         the call ends with the sheet (nothing more is said while the notes are made, and
         Live bills every minute), and this video's card, in sight, says Jennifer is on
         his notes and shows each step until the new version is ready. */
      state.libraryFocus = sheet.uploadId;
      leaveNotesSheet();
      return;
    } catch (error) {
      if (state.notesSheet !== sheet) return;
      var d = error.detail || {};
      if (error.status === 409 && d.code === "changed" && d.check && d.read_back) {
        // A note came, went or was re-said since the read-back: he hears the new one.
        var n = parseInt(String(d.read_back), 10);
        showReadBack(sheet, d.read_back, d.check, isNaN(n) ? sheet.readBack.count : n, true);
      } else {
        hideReadBack(sheet);
        await makeRefused(sheet, error);
      }
    } finally {
      sheet.busy = false;
      paintMake(sheet);
    }
  }

  async function makeRefused(sheet, error) {
    var code = (error.detail || {}).code;
    if (error.status === 409 && code === "stale_render") {
      await reopenNotes(sheet);
      notesSay(sheet, "The video was edited again after these notes. They moved to the new version, "
        + "which is in the player now: check them, then make the new version.", true);
      return;
    }
    if (error.status === 409 && code === "no_notes") {
      notesSay(sheet, "There are no notes with words yet. Hold to talk, or tap Type.", true);
      return;
    }
    notesSay(sheet, error.message, true);
    if (sheet.talk) sheet.talk.refresh();
  }

  // The notes were made: a fresh sitting on the version he has now.
  async function notesAgain(sheet) {
    if (sheet.busy) return;
    sheet.busy = true;
    var old = sheet.talk;
    sheet.talk = null;
    if (old) old.close();
    var root = $("notesFoot").querySelector(".ns-talk");
    root.innerHTML = working("Opening new notes on this version");
    try {
      var payload = await api("/production/recordings/" + encodeURIComponent(sheet.uploadId) + "/talk", { method: "POST" });
      if (state.notesSheet !== sheet) return;
      sheet.sitting = payload;
      setNotesVideo(sheet, payload.file_url, payload.speed);
      root.innerHTML = "";
      startTalking(sheet, payload);
    } catch (error) {
      if (state.notesSheet !== sheet) return;
      root.innerHTML = '<p class="notice is-bad">' + esc(error.message) + "</p>";
    } finally {
      sheet.busy = false;
      paintMake(sheet);
    }
  }

  // ---- closing: every note stays on the server

  function closeNotesSheet() {
    var sheet = state.notesSheet;
    if (!sheet) return;
    state.notesSheet = null;
    clearTimeout(sheet.retry);
    clearTimeout(sheet.sayTimer);
    var talk = sheet.talk;
    sheet.talk = null;
    // The call ends once his last words have landed on their note (talk-voice.js).
    var ended = talk ? talk.close() : null;
    if (sheet.video) {
      try { sheet.video.pause(); sheet.video.removeAttribute("src"); sheet.video.load(); }
      catch (e) { /* already gone */ }
    }
    $("notesSheet").hidden = true;
    $("notesBody").innerHTML = "";
    $("notesFoot").innerHTML = "";
    document.body.classList.remove("notes-open");
    var sid = sheet.sitting && sheet.sitting.session_id;
    if (!sid) return;
    /* A sitting with nothing waiting closes, so nothing joins it and its hold on the
       video lapses at once. One with notes waiting stays open (the route answers 409),
       and its card says "N notes waiting - Make the new version". */
    Promise.resolve(ended).then(function () {
      return api("/production/talk/" + sid + "/close", { method: "POST" });
    }).catch(function () { /* notes wait in it: it stays open, as it should */ });
  }

  function leaveNotesSheet() {
    var fromLibrary = window.history.state && window.history.state.notesFrom === "library";
    closeNotesSheet();
    // Back to the Library he came from, so Back does not open the sheet again.
    if (fromLibrary) window.history.back();
    else go("/library", true);
  }

  // ---------------------------------------------------------- notifications

  /* Why this is a button he presses and not something that happens on load: a
   * permission prompt he did not ask for gets denied once and then the browser
   * never asks again. It is offered where the waiting actually hurts - Today,
   * under the counts - and it says plainly when it cannot work. */

  function base64ToUint8(base64) {
    var padded = (base64 + "=".repeat((4 - base64.length % 4) % 4))
      .replace(/-/g, "+").replace(/_/g, "/");
    var raw = atob(padded);
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  // iOS delivers web push only to a site added to the Home Screen. Saying so is
  // the difference between a feature that looks broken and one he can turn on.
  function iosNeedsInstall() {
    var ios = /iPad|iPhone|iPod/.test(navigator.userAgent)
      || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    var installed = window.matchMedia("(display-mode: standalone)").matches
      || window.navigator.standalone === true;
    return ios && !installed;
  }

  function notifyState() {
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      return { can: false, why: "This browser cannot do notifications." };
    }
    if (iosNeedsInstall()) {
      return {
        can: false,
        why: "On iPhone, add this page to your Home Screen first (Share, then Add to "
           + "Home Screen). Notifications only work from there."
      };
    }
    if (Notification.permission === "denied") {
      return { can: false, why: "Notifications are blocked in your browser settings." };
    }
    return { can: true, why: "" };
  }

  async function enableNotifications() {
    var status = notifyState();
    if (!status.can) { toast(status.why, true); return; }
    try {
      var config = await api("/editorial/notifications/config");
      if (!config.available || !config.public_key) {
        toast(config.reason || "Push is not configured on the server.", true);
        return;
      }
      var permission = await Notification.requestPermission();
      if (permission !== "granted") { toast("Left off."); return; }

      var registration = await navigator.serviceWorker.register(
        prefix + "/workspace-sw.js", { scope: prefix + "/" }
      );
      await navigator.serviceWorker.ready;
      var existing = await registration.pushManager.getSubscription();
      var subscription = existing || await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: base64ToUint8(config.public_key)
      });
      var json = subscription.toJSON();
      await api("/editorial/notifications/subscribe", {
        method: "POST",
        body: {
          endpoint: json.endpoint,
          p256dh: json.keys.p256dh,
          auth: json.keys.auth,
          user_agent: navigator.userAgent
        }
      });
      toast("On. You will get a buzz when a script or an edit is ready.");
      await render();
    } catch (error) {
      toast("Could not turn them on: " + error.message, true);
    }
  }

  async function disableNotifications() {
    try {
      var registration = await navigator.serviceWorker.getRegistration(prefix + "/");
      var subscription = registration && await registration.pushManager.getSubscription();
      if (subscription) {
        await api("/editorial/notifications/unsubscribe", {
          method: "POST", body: { endpoint: subscription.endpoint }
        });
        await subscription.unsubscribe();
      }
      toast("Off.");
      await render();
    } catch (error) {
      toast(error.message, true);
    }
  }

  function notifyRow(config) {
    if (!config) return "";
    var status = notifyState();
    if (config.subscribed) {
      return '<p class="section-hint">Notifications are on for this device. '
           + '<button class="btn quiet" type="button" data-notify="off" '
           + 'style="min-height:38px;margin-left:6px">Turn off</button></p>';
    }
    if (!status.can) {
      return '<p class="notice">' + esc(status.why) + "</p>";
    }
    if (!config.available) return "";
    // 27-Sep: new topics found after he hangs up reach him here, not only scripts.
    return '<div class="actions"><button class="btn primary" type="button" data-notify="on">'
         + "Turn on notifications on this phone</button></div>"
         + '<p class="section-hint">New topics you asked for, scripts and edits: a buzz when each is ready.</p>';
  }

  // ------------------------------------------------ a press answers at once (B8)

  /* 23-Nov (B8): a press on a topic, the week or a Library card used to wait for TCE,
   * then wipe the page and draw it again under his finger. Now the card answers at
   * once, the request goes exactly as before, and TCE stays the judge:
   *
   *   - The page is drawn from what TCE last said, with the presses still on their way
   *     laid over it (`show`). A press TCE refuses, or that gets no answer, is taken
   *     off: its card is back where it was, as it was, and one sentence says so.
   *   - One request at a time, in the order he pressed. A card whose request is out is
   *     locked, so nothing is sent twice; every other card stays usable.
   *   - When the last one has settled, one quiet re-read draws the page again in
   *     place: only what changed is touched, so nothing jumps and focus stays.
   *   - A paid or public step (new backgrounds, posting) only says it is starting
   *     until TCE answers; what it did comes from TCE's own read.
   */
  var presses = [];                   // in press order, until a read after their answer
  var pressLine = Promise.resolve();  // one request at a time
  var landings = 0;                   // answers so far, so a read knows which ones it saw
  var rereading = { running: false, again: false };
  var UNDO_MS = 9000;
  var NO_ANSWER = "No answer from TCE, so this is shown as it was. The page checks again in a moment.";

  // The page a press belongs to. The notes sheet sits over the Library.
  function pageKey() {
    var route = parse();
    if (route.name === "room") return "room:" + route.id;
    return route.name === "talk" ? "library" : route.name;
  }

  function notThrough(error) {
    // A request that got no answer may still have landed: the re-read says which.
    if (error.network || error.status === 502 || error.status === 504) return NO_ANSWER;
    return "That did not go through: " + error.message;
  }

  // What the page last read: a redraw starts from it. Null until the page is drawn.
  function screenOf(page) {
    if (!page || state.painted !== page) return null;
    if (page === "topics") return { data: state.topics, turnedDown: state.turnedDown || [] };
    if (page === "week") return { data: state.week };
    if (page === "library") return { data: state.library, counts: state.libraryTally };
    return { data: state.room, voice: state.roomVoice || [] };
  }

  function screenHtml(page, s) {
    if (page === "topics") return topicsHtml(s.data, s.turnedDown);
    if (page === "week") return weekHtml(s.data);
    if (page === "library") return libraryHtml(s.data, s.counts);
    return roomHtml(s.data, s.voice);
  }

  function screenStatus(page, s) {
    if (page === "topics") return topicsStatus(s.data);
    if (page === "week") return weekStatus(s.data);
    if (page === "library") return libraryStatus(libraryShown(s.data));
    return roomStatus(s.data);
  }

  async function readScreen(page) {
    if (page === "topics") return readTopics();
    if (page === "library") return readLibrary();
    if (page.indexOf("room:") === 0) return readRoom(page.slice(5));
    var week = await api("/editorial/weeks/current/lineup");
    // A move answered while this read was out is newer than it.
    if (!state.week || !(week.revision < state.week.revision)) state.week = week;
  }

  /* Draws the page from its last read with the presses laid over it, in place.
     False when this page is not drawn (it is loading, or he left it). */
  function repaint() {
    var page = pageKey();
    var base = screenOf(page);
    if (!base) return false;
    var s = JSON.parse(JSON.stringify(base));
    presses.forEach(function (p) { if (p.page === page && p.show) p.show(s); });
    patchView(screenHtml(page, s));
    status(screenStatus(page, s));
    presses.forEach(function (p) { if (p.page === page && !p.unlocked) lockCard(p); });
    return true;
  }

  // The card a press locks: a Library card by its video, a topic's card by the topic
  // (in the topic room, its decision buttons).
  function pressRegion(card) {
    var view = $("view");
    var id = card.slice(1);
    if (card.charAt(0) === "u") return view.querySelector('article[data-upload="' + id + '"]');
    if (card.charAt(0) !== "t") return null;
    var open = view.querySelector('article [data-open-room="' + id + '"]');
    if (open) return open.closest("article");
    var decision = view.querySelector('[data-decide][data-id="' + id + '"]');
    return decision ? decision.closest(".btn-row") : null;
  }

  function lockCard(p) {
    var region = pressRegion(p.card);
    if (!region) return;
    region.setAttribute("aria-busy", "true");
    region.querySelectorAll("button, input, select, textarea").forEach(function (c) { c.disabled = true; });
    var pressed = p.busy && region.querySelector(p.busy.selector);
    if (!pressed) return;
    pressed.textContent = p.busy.label;
    pressed.classList.add("is-busy");
  }

  function press(op) {
    op.page = op.page || pageKey();
    if (presses.some(function (p) { return p.card === op.card && p.page === op.page; })) return false;
    presses.push(op);
    repaint();
    pressLine = pressLine.then(function () { return sendPress(op); }).catch(function (error) {
      if (window.console) console.error(error);
    });
    return true;
  }

  async function sendPress(op) {
    var answer;
    try {
      answer = await op.send();
    } catch (error) {
      presses.splice(presses.indexOf(op), 1);
      repaint();
      if (op.fail) op.fail(error); else toast(notThrough(error), true);
      settled();
      return;
    }
    op.landed = ++landings;
    if (op.done) op.done(answer);
    // An answer that is the whole page as TCE has it now needs no read to let go.
    if (op.final) presses.splice(presses.indexOf(op), 1);
    repaint();
    settled();
  }

  function settled() {
    if (!presses.some(function (p) { return !p.landed; })) quietReread();
  }

  /* After the last press settles: the page read again and drawn in place. The presses
     TCE answered before the read began are in it now; one answered while it was out
     stays laid over until the next read. A read that fails keeps what TCE answered on
     screen and lets the cards go; the next press or visit reads again. */
  async function quietReread() {
    if (rereading.running) { rereading.again = true; return; }
    rereading.running = true;
    try {
      do {
        rereading.again = false;
        var page = pageKey();
        var seen = landings;
        var read = false;
        if (screenOf(page)) {
          try { await readScreen(page); read = true; } catch (error) { read = false; }
        }
        presses = presses.filter(function (p) {
          if (!p.landed || p.landed > seen) return true;
          if (read || p.page !== page) return false;
          p.unlocked = true;
          return true;
        });
        repaint();
        if (read && page === "library") scheduleLibraryPoll(libraryShown(state.library));
      } while (rereading.again);
    } finally {
      rereading.running = false;
    }
  }

  /* Makes the page equal to `html` while keeping every node that did not change: no
     wipe, so the scroll, the focus, an open player and a fold he opened all stay. A
     card is matched by what it is about, so one leaving never turns into another. */
  function patchView(html) {
    var view = $("view");
    var fresh = document.createElement("div");
    fresh.innerHTML = html;
    // A name he is typing is not part of any read: it stays under its own button.
    var typing = Array.prototype.map.call(view.querySelectorAll(".rename-form, .send-back-form"), function (form) {
      var rename = form.querySelector("[data-rename-save]");
      var key = rename ? "rename" : "send-back";
      var id = rename ? rename.dataset.renameSave : form.querySelector("[data-send-back-confirm]").dataset.sendBackConfirm;
      var had = form.contains(document.activeElement) ? document.activeElement : null;
      form.remove();
      return { form: form, key: key, id: id, focus: had };
    });
    morphChildren(view, fresh);
    typing.forEach(function (t) {
      var button = t.id && view.querySelector('[data-' + t.key + '="' + t.id + '"]');
      if (!button) return;
      showLibraryForm(button, t.form);
      if (t.focus) t.focus.focus();
    });
  }

  function cardKey(node) {
    if (!node || node.nodeType !== 1) return null;
    if (node.id) return "#" + node.id;
    if (node.nodeName !== "ARTICLE") return null;
    if (node.getAttribute("data-upload")) return "u" + node.getAttribute("data-upload");
    var about = node.querySelector("[data-open-room], [data-add-anyway]");
    if (!about) return null;
    return about.hasAttribute("data-open-room") ? "t" + about.getAttribute("data-open-room")
                                                : "a" + about.getAttribute("data-add-anyway");
  }

  function morph(live, fresh) {
    if (live.nodeType !== 1) {
      if (live.nodeValue !== fresh.nodeValue) live.nodeValue = fresh.nodeValue;
      return;
    }
    if (live.isEqualNode(fresh)) return;
    // A player he opened, and the news line that fills itself, belong to no read.
    if (live.classList.contains("player") || live.id === "weekNewsProgress") return;
    if (attrNames(live) !== attrNames(fresh)) {
      // Written again in the fresh order, so the page is exactly what a fresh render is.
      Array.prototype.slice.call(live.attributes).forEach(function (a) {
        if (!userOpen(live, a.name)) live.removeAttribute(a.name);
      });
    }
    Array.prototype.forEach.call(fresh.attributes, function (a) {
      if (live.getAttribute(a.name) !== a.value) live.setAttribute(a.name, a.value);
    });
    morphChildren(live, fresh);
  }

  function shape(node) {
    return node.nodeName + (node.nodeType === 1 ? "." + node.getAttribute("class") : "");
  }

  // A fold he opened stays open: it is his, not the read's.
  function userOpen(el, name) { return name === "open" && el.nodeName === "DETAILS"; }

  function attrNames(el) {
    return Array.prototype.filter.call(el.attributes, function (a) { return !userOpen(el, a.name); })
      .map(function (a) { return a.name; }).join(" ");
  }

  function morphChildren(live, fresh) {
    var old = Array.prototype.slice.call(live.childNodes);
    var byKey = Object.create(null);
    old.forEach(function (n) { var k = cardKey(n); if (k) byKey[k] = n; });
    var taken = [];
    var at = 0;
    var next = Array.prototype.slice.call(fresh.childNodes).map(function (n) {
      var key = cardKey(n);
      var match = null;
      if (key) {
        match = byKey[key] || null;
        delete byKey[key];
      } else {
        // The next unclaimed node of the same kind: a section that went away is skipped,
        // not turned into the one after it.
        for (var j = at; j < old.length; j++) {
          if (cardKey(old[j]) || taken.indexOf(old[j]) >= 0 || shape(old[j]) !== shape(n)) continue;
          match = old[j];
          at = j + 1;
          break;
        }
      }
      if (!match) return n;
      taken.push(match);
      morph(match, n);
      return match;
    });
    old.forEach(function (n) { if (next.indexOf(n) < 0) live.removeChild(n); });
    next.forEach(function (n, i) { if (live.childNodes[i] !== n) live.insertBefore(n, live.childNodes[i] || null); });
  }

  // ------------------------------------------------- what each press shows (B8)

  // Where a decided idea goes, as far as the page can tell before TCE answers. TCE's own
  // filter (inbox._matches) decides, and the read after the press shows its answer.
  function leavesTopics(filter, decision) {
    if (filter === "later" || filter === "away" || filter === "improve") return decision !== filter;
    var filed = decision === "away" || decision === "later" || decision === "improve";
    if (!window.TCE_SCOPED) {
      if (filter === "discuss") return decision !== "discuss" && decision !== "later";
      return ["all", "calls", "builds", "code", "news"].indexOf(filter) < 0;
    }
    var lanes = (window.TCE_LANE_TABS || []).map(function (t) { return t[0]; });
    if (lanes.indexOf(filter) >= 0 || ["calls", "code", "news"].indexOf(filter) >= 0) return filed;
    return filed || decision === "this_week";
  }

  function dropTopic(s, candidateId) {
    var before = (s.data.topics || []).length;
    s.data.topics = (s.data.topics || []).filter(function (t) { return t.candidate_id !== candidateId; });
    if (s.data.topics.length < before) s.data.total = Math.max(0, (s.data.total || 0) - 1);
  }

  function decidedTopic(s, candidateId, decision) {
    if (!Array.isArray(s.data.topics)) { s.data.decision = decision; return; }  // the topic room
    s.data.topics.forEach(function (t) {
      if (t.candidate_id !== candidateId) return;
      t.decision = decision;
      if (decision === "improve") {
        t.research = { status: t.research && t.research.status === "script_failed" ? "script" : "running" };
        delete t.pitch_revision;
      }
      t.set_aside_by_engine = false;
    });
  }

  // The week as it reads after one move, the way lineup.apply_move makes it. TCE's
  // answer to the move takes its place the moment it lands.
  function movedWeek(week, move) {
    var lists = { primary: week.primary || [], reserve: week.reserve || [] };
    var slot = null;
    var at = -1;
    ["primary", "reserve"].forEach(function (name) {
      lists[name].forEach(function (item, i) {
        if (item.candidate_id === move.candidate_id) { slot = name; at = i; }
      });
    });
    if (!slot) return week;
    var list = lists[slot];
    var item = list[at];
    if (move.action === "remove") {
      list.splice(at, 1);
    } else if (move.action === "slot") {
      if (move.slot !== slot && lists[move.slot]) {
        list.splice(at, 1);
        item.slot = move.slot;
        lists[move.slot].push(item);
      }
    } else {
      var to = move.action === "first" ? 0
             : move.action === "up" ? Math.max(0, at - 1)
             : move.action === "down" ? Math.min(list.length - 1, at + 1) : at;
      list.splice(to, 0, list.splice(at, 1)[0]);
    }
    ["primary", "reserve"].forEach(function (name) {
      lists[name].forEach(function (i, n) { i.rank = n + 1; });
    });
    week.primary = lists.primary;
    week.reserve = lists.reserve;
    week.over_by = Math.max(0, week.primary.length - (week.primary_slots || 0));
    week.ready_count = week.primary.filter(toFilmNow).length;
    return week;
  }

  function findUpload(s, uploadId) {
    return (s.data.items || []).filter(function (i) { return i.upload_id === uploadId; })[0] || null;
  }

  function dropUpload(s, uploadId) {
    var before = (s.data.items || []).length;
    s.data.items = (s.data.items || []).filter(function (i) { return i.upload_id !== uploadId; });
    if (s.data.items.length < before) s.data.total = Math.max(0, (s.data.total || 0) - 1);
  }

  function titleUpload(s, uploadId, title) {
    var item = findUpload(s, uploadId);
    if (item) item.title = title;
  }

  function styleUpload(s, uploadId, style) {
    var item = findUpload(s, uploadId);
    ((item && item.actions) || []).forEach(function (a) {
      if (a.key !== "style") return;
      a.current = style;
      a.stale = false;
    });
  }

  // ----------------------------------------------------------------- events

  /* 23-Nov (B8): the card leaves the list at once, or, where it stays, says "Saving"
     until TCE answers. TCE's answer carries the id of this one write, and its own undo
     takes exactly that write back. */
  function decide(candidateId, decision) {
    var page = pageKey();
    var hasScript = decision === "improve" && (page === "topics"
      ? state.topics.topics.some(function (t) { return t.candidate_id === candidateId && t.has_script; })
      : state.room && state.room.script);
    var leaves = page === "topics" && leavesTopics(state.topics && state.topics.filter, decision);
    var op = {
      page: page, card: "t" + candidateId,
      busy: leaves ? null : { selector: '[data-decide="' + decision + '"]', label: "Saving" },
      show: leaves ? function (s) { dropTopic(s, candidateId); } : null,
      send: function () {
        return api("/editorial/topics/" + encodeURIComponent(candidateId) + "/decide", {
          method: "POST", body: { decision: decision }
        });
      },
      done: function (result) {
        if (!leaves) op.show = function (s) { decidedTopic(s, candidateId, result.decision); };
        var said = decision === "this_week" && result.placed
          ? (result.placed.slot === "reserve"
            ? "In the reserve list."
            : "In this week's list at number " + result.placed.rank + ".")
          : decisionSentence(decision, hasScript);
        // 15-Dec-2026: choosing it starts its script; say so, so he knows it is coming.
        if (result.script_started) said += " Its script is being written now.";
        // No change id: the write changed nothing, so there is nothing to take back.
        if (result.change_id) offerUndo(toast(said, false, UNDO_MS), candidateId, result.change_id);
        else toast(said);
      }
    };
    press(op);
  }

  function offerUndo(node, candidateId, changeId) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "btn toast-undo";
    button.setAttribute("data-undo-decision", candidateId);
    button.setAttribute("data-change-id", changeId);
    button.textContent = "Undo";
    node.classList.add("has-undo");
    node.appendChild(button);
  }

  // His Undo on the decision he just made: TCE's undo of that one write. The topic comes
  // back where TCE puts it, on the read after; a refusal says why in TCE's words.
  function undoDecision(button) {
    var candidateId = button.getAttribute("data-undo-decision");
    var changeId = button.getAttribute("data-change-id");
    var sent = press({
      card: "x" + changeId,
      send: function () {
        return api("/editorial/topics/" + encodeURIComponent(candidateId) + "/undo-decision", {
          method: "POST", body: { change_id: changeId, by: "ziv" }
        });
      },
      done: function (result) { toast(result.said || "Undone."); }
    });
    if (!sent) return;
    button.disabled = true;
    button.textContent = "Undoing";
  }

  /* 23-Nov (B8): the card moves at once. Moves go one after another, each against the
     week TCE answered the one before with, so quick presses all land in order. */
  function moveItem(candidateId, action, slot) {
    var move = { candidate_id: candidateId, action: action };
    if (slot) move.slot = slot;
    var op = {
      page: "week", card: "t" + candidateId,
      show: function (s) { s.data = movedWeek(s.data, move); },
      send: async function () {
        var body = { move: move, expected_revision: state.week ? state.week.revision : null };
        try {
          return await api("/editorial/weeks/current/lineup", { method: "PATCH", body: body });
        } catch (error) {
          // Changed somewhere else: the moves after this one go against the week as it is.
          if (error.status === 409) {
            try { state.week = await api("/editorial/weeks/current/lineup"); } catch (e) { /* the re-read tries again */ }
          }
          throw error;
        }
      },
      // TCE's answer is the week as it is now, with this move in it.
      final: true,
      done: function (week) { state.week = week; }
    };
    press(op);
  }

  async function refreshScriptView() {
    if (state.route === "workshop" || state.route === "today") await render();
    else if (!presses.some(function (p) { return !p.landed; })) await quietReread();
  }

  async function handleLengthError(error, button) {
    if (!button.isConnected) return;
    var uncertain = error.network || RETRY_STATUS[error.status];
    toast(uncertain ? "No confirmation from TCE. Checking for changes before you retry." : error.message, true);
    // A lost response can follow a successful write. Only repeat the read.
    if (uncertain || error.status === 409) await refreshScriptView();
  }

  async function followScript(candidateId, request, previousPacket) {
    if (!request || request.status !== "running" || window.TCE_SCOPED) return;
    var path = location.pathname;
    var deadline = Date.now() + 10 * 60 * 1000;
    while (location.pathname === path && Date.now() < deadline) {
      await waitMs(7000);
      if (location.pathname !== path) return;
      if (document.hidden) continue;
      var report;
      try {
        report = await api("/editorial/candidates/" + encodeURIComponent(candidateId) + "/packet-status");
      } catch (_) { continue; }
      if (location.pathname !== path) return;
      var job = report.job || {};
      if (job.state === "done") {
        var id = job.packet_id || (job.result || {}).packet_id || (report.durable || {}).packet_id;
        if (previousPacket && id === previousPacket) continue;
        if (state.route === "workshop" && id && state.workshop.packet_id === previousPacket) {
          state.workshopTab = "script";
          go("/scripts/" + encodeURIComponent(id), true);
        } else await refreshScriptView();
        toast("Your new script is ready.");
        return;
      }
      if (job.state === "failed" || job.state === "interrupted" || job.state === "waiting") {
        await refreshScriptView();
        toast(job.current_activity || "Check this topic for the latest script status.", job.state !== "waiting");
        return;
      }
    }
    if (location.pathname === path) toast("No finished script yet. Check the topic for updates.");
  }

  function requestScript(candidateId, format, replace, currentPacket) {
    var options = { method: "POST", timeoutMs: 30000 };
    if (format) options.body = { video_format: format, replace: !!replace };
    else if (!window.TCE_SCOPED) options.body = { replace: false };
    if (replace && currentPacket) options.body.expected_packet_id = currentPacket;
    return api("/editorial/candidates/" + encodeURIComponent(candidateId) + "/packet", options);
  }

  async function askForScript(candidateId, button) {
    var editor = button.closest("article, .page").querySelector(".length-editor");
    var select = editor && editor.querySelector("select");
    var save = editor && editor.querySelector("button");
    if (button.disabled) return;
    button.disabled = true;
    if (editor) select.disabled = save.disabled = true;
    var original = button.textContent;
    button.textContent = "Requesting the script…";
    try {
      var asked = await requestScript(candidateId, select && select.value, false);
      // The server says when it comes: "a few minutes" was wrong for two days
      // while his Claude limit was used up (28-Sep).
      var said = (asked && asked.said) || "Script requested. TCE will update this topic when it is ready.";
      toast(said);
      // The button is done: it becomes what was said, in place, so the list
      // does not jump back to the top on his phone.
      document.querySelectorAll('[data-ask-script="' + candidateId + '"]').forEach(function (button) {
        var note = document.createElement("p");
        note.className = "section-hint";
        note.textContent = said;
        button.replaceWith(note);
      });
      // 23-Nov (B8): the page's own read learns it too, so a redraw in place after
      // another press does not offer the button again.
      if (editor) editor.open = false;
      followScript(candidateId, asked);
      await refreshScriptView();
    } catch (error) {
      await handleLengthError(error, button);
    } finally {
      button.textContent = original;
      button.disabled = false;
      if (editor) select.disabled = save.disabled = false;
    }
  }

  /* Every clickable data-attribute, in one list, with the selector DERIVED from
     it. It used to be a hand-written selector string beside a hand-written set
     of branches, and the two drifted: `rewrite`, `review` and `notify` had
     branches but were missing from the string, so "Ask for a rewrite", "Review
     the change" and the notifications toggle were silently dead. Nothing threw,
     nothing logged - the click simply matched nothing. Adding an action here is
     now the only step. It drifted again on 8-Oct (check-again, release-hold,
     rule-delete), so tests/unit/test_workspace_click_actions.py now fails on
     any branch below whose action is missing from this list. */
  var CLICK_ACTIONS = [
    "formats", "length-filter", "save-length",
    "go", "filter", "catfilter", "libfilter", "decide", "open-room", "open-script", "full-script", "move",
    "slot", "remove", "ask-script", "change", "edit", "restore", "wtab",
    "edit-request", "review", "rewrite", "notify", "choose-hook", "more-hooks",
    "watch", "watch-close", "voice-undo", "voice-restore",
    "videos-step", "save-settings", "pub-draft", "pub-post", "pub-schedule", "pub-revise", "pub-copy",
    "save-rules", "archive", "unarchive", "edit-again", "talk-edit", "edit-now",
    "check-again", "release-hold", "settle-hold", "note-reply", "rule-delete",
    "rename", "rename-save", "add-anyway", "own-idea", "pubtab", "topic-more", "title-review", "style-pick",
    "pictures-toggle", "picture-add", "picture-remove", "retry-view", "backdrop-pick",
    "undo-decision", "send-back", "send-back-confirm", "send-back-cancel", "take-back",
    "hs-connect", "hs-disconnect"
  ];
  var CLICK_SELECTOR = CLICK_ACTIONS.map(function (name) {
    return "[data-" + name + "]";
  }).join(",");

  document.addEventListener("click", function (event) {
    var target = event.target.closest(CLICK_SELECTOR);
    if (!target) return;
    var d = target.dataset;

    if (d.go !== undefined) { event.preventDefault(); go(d.go); return; }
    if (d.formats !== undefined) { handleFormats(target, d.formats); return; }
    if (d.lengthFilter !== undefined) { filterLengths(d.lengthFilter); return; }
    if (d.saveLength !== undefined) { saveLength(target); return; }
    if (d.retryView !== undefined) { render(); return; }
    if (d.videosStep !== undefined) {
      var s = state.settings;
      state.videosDraft = Math.max(s.min, Math.min(s.max, state.videosDraft + Number(d.videosStep)));
      paintSettings();
      return;
    }
    if (d.saveSettings !== undefined) { saveSettings(); return; }
    if (d.pubDraft !== undefined) { publishDraft(d.pubDraft); return; }
    if (d.pubPost !== undefined) { publishStart(d.pubPost, false); return; }
    if (d.pubSchedule !== undefined) { publishStart(d.pubSchedule, true); return; }
    if (d.pubRevise !== undefined) { publishRevise(d.pubRevise); return; }
    if (d.pubCopy !== undefined) { copyPost(target); return; }
    if (d.saveRules !== undefined) { saveRules(); return; }
    if (d.hsConnect !== undefined) { hootsuiteConnect(target); return; }
    if (d.hsDisconnect !== undefined) { hootsuiteDisconnect(target); return; }
    if (d.sendBackConfirm !== undefined) { sendBackConfirm(target); return; }
    if (d.sendBackCancel !== undefined) { var f = target.closest(".send-back-form"); if (f) f.remove(); return; }
    if (d.sendBack !== undefined) { sendBackOpen(target); return; }
    if (d.takeBack !== undefined) { takeBack(d.takeBack); return; }
    if (d.archive !== undefined) { archiveRecording(d.archive, true); return; }
    if (d.unarchive !== undefined) { archiveRecording(d.unarchive, false); return; }
    if (d.stylePick !== undefined) { pickStyle(d.stylePick, d.style); return; }
    if (d.backdropPick !== undefined) { pickBackdrop(d.backdropPick, d.backdrop, d.about, d.max); return; }
    if (d.picturesToggle !== undefined) { togglePictures(target); return; }
    if (d.pictureAdd !== undefined) { addPicture(d.pictureAdd); return; }
    if (d.pictureRemove !== undefined) { removePicture(d.pictureRemove, d.picture); return; }
    if (d.editAgain !== undefined) { editAgain(d.editAgain); return; }
    if (d.editNow !== undefined) { editNow(d.editNow); return; }
    if (d.renameSave !== undefined) { renameSave(target); return; }
    if (d.rename !== undefined) { renameOpen(target); return; }
    if (d.checkAgain !== undefined) { checkAgain(d.checkAgain); return; }
    if (d.releaseHold !== undefined) { releaseHold(d.releaseHold); return; }
    if (d.noteReply !== undefined) { replyToNote(target); return; }
    if (d.settleHold !== undefined) { settleHold(d.settleHold, d.choice); return; }
    if (d.ruleDelete !== undefined) { deleteRule(d.ruleDelete); return; }
    if (d.catfilter !== undefined) { state.catFilter = d.catfilter; render(); return; }
    if (d.filter !== undefined) {
      state.topicFilter = d.filter;
      state.topicLimit = 30;
      var filterUrl = new URL(window.location.href);
      filterUrl.searchParams.set("filter", d.filter);
      window.history.replaceState(window.history.state, "", filterUrl);
      render();
      return;
    }
    if (d.topicMore !== undefined) { state.topicLimit += 30; render(); return; }
    if (d.titleReview !== undefined) { reviewSuggestedTitle(); return; }
    // 1-Dec: a step of the pipeline is a filter too; tapping the lit one goes back to Still to do.
    if (d.libfilter !== undefined) { state.libraryFilter = d.libfilter; render(); return; }
    if (d.pubtab !== undefined) { pickPubTab(target); return; }
    if (d.wtab !== undefined) { state.workshopTab = d.wtab; render(); return; }
    if (d.decide !== undefined) { decide(d.id, d.decide); return; }
    if (d.undoDecision !== undefined) { undoDecision(target); return; }
    if (d.addAnyway !== undefined) { addAnyway(target, d.addAnyway); return; }
    if (d.ownIdea !== undefined) { addOwnIdea(); return; }
    if (d.openRoom !== undefined) { go("/topics/" + d.openRoom); return; }
    if (d.openScript !== undefined) {
      if (d.fullScript !== undefined) state.workshopTab = "script";
      go("/scripts/" + d.openScript);
      return;
    }
    if (d.move !== undefined) { moveItem(d.id, d.move); return; }
    if (d.slot !== undefined) { moveItem(d.id, "slot", d.slot); return; }
    if (d.remove !== undefined) { moveItem(d.remove, "remove"); return; }
    if (d.askScript !== undefined) { askForScript(d.askScript, target); return; }
    if (d.edit !== undefined) { openInlineEdit(d.edit); return; }
    if (d.change !== undefined) { openChange(d.change); return; }
    if (d.restore !== undefined) { restore(parseInt(d.restore, 10)); return; }
    if (d.editRequest !== undefined) { askEditRequest(d.editRequest); return; }
    if (d.watch !== undefined) { toggleWatch(target); return; }
    if (d.watchClose !== undefined) { putPlayerAway(target.closest(".player")); return; }
    if (d.talkEdit !== undefined) { openNotesFromCard(d.talkEdit); return; }
    if (d.review !== undefined) { reviewFromThread(d.review); return; }
    if (d.chooseHook !== undefined) { chooseHook(d.chooseHook); return; }
    if (d.moreHooks !== undefined) { askMoreHooks(); return; }
    if (d.rewrite !== undefined) { openRewrite(d.rewrite); return; }
    if (d.voiceUndo !== undefined) { undoVoiceChange(target, d.voiceUndo); return; }
    if (d.voiceRestore !== undefined) { restoreVoiceIdea(target, d.voiceRestore); return; }
    if (d.notify !== undefined) {
      if (d.notify === "on") enableNotifications(); else disableNotifications();
      return;
    }
  });


  async function restore(version) {
    try {
      await api("/editorial/versions/candidate_brief/" + state.room.candidate_id + "/restore", {
        method: "POST", body: { to_version: version }
      });
      toast("Restored. It is saved as a new version, so nothing was lost.");
      await render();
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* The nav ships absolute hrefs so the markup reads plainly, but this page is
   * served at BOTH /today and /tce/today (bot.kivimedia.co mounts the whole app
   * under /tce). The in-app routes survive because `go()` prepends the prefix;
   * Record does not, because it is a real navigation to another page and is
   * deliberately not intercepted. Without this it landed on
   * bot.kivimedia.co/record, which is the KM BOT app and a 404. */
  Array.prototype.forEach.call($("bottomNav").querySelectorAll("a"), function (a) {
    a.setAttribute("href", prefix + a.getAttribute("href"));
  });

  // Bottom nav uses real links, so a long press can open one in a new tab. Only
  // the in-app routes are intercepted; /record is a different page on purpose.
  $("bottomNav").addEventListener("click", function (event) {
    var link = event.target.closest("a");
    // 9-Nov: the Book is a page of its own too.
    if (!link || link.dataset.route === "record" || link.dataset.route === "book") return;
    event.preventDefault();
    // From the route, not the href: the href now carries the prefix and `go`
    // adds it again. The four in-app routes are named exactly like their paths.
    go("/" + link.dataset.route);
  });

  /* Closing is not deciding. A proposal he walks away from stays `proposed` and
   * shows up in Today's "changes to review", which is what he wants: only the
   * explicit "Keep what I have" turns one down. */
  $("talkClose").addEventListener("click", closeSheet);

  // Escape closes the sheet. An outside tap does not: there is a decision in it.
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    if (!$("talkSheet").hidden) { closeSheet(); return; }
    var notes = state.notesSheet;
    if (!notes) return;
    // In the typed note, Escape puts the note away first, not the whole sheet.
    if (notes.typed && document.activeElement && document.activeElement.id === "nsTyped") {
      cancelTyped(notes);
      return;
    }
    leaveNotesSheet();
  });

  // The notes sheet's own close. Its notes stay on the server, and the card says so.
  $("notesClose").addEventListener("click", leaveNotesSheet);
  $("notesSheet").addEventListener("click", onNotesClick);

  var READER_SIZES = ["normal", "large", "largest"];
  /* A step each way that stops at the ends: the old single button cycled, so
     one tap past "largest" threw the page back to the smallest. */
  function stepReader(delta) {
    var current = READER_SIZES.indexOf(document.body.dataset.reader || "normal");
    var next = Math.max(0, Math.min(READER_SIZES.length - 1, (current < 0 ? 0 : current) + delta));
    document.body.dataset.reader = READER_SIZES[next];
    // The buttons left the header on 29-Sep; the saved size still applies.
    if ($("readerSmaller")) $("readerSmaller").disabled = next === 0;
    if ($("readerBigger")) $("readerBigger").disabled = next === READER_SIZES.length - 1;
    try { localStorage.setItem("tce-workspace-reader", READER_SIZES[next]); } catch (e) { /* private mode */ }
  }

  window.addEventListener("popstate", function () { takeFilterFromUrl(); render(); });

  // ------------------------------------------------------------------ boot

  /* The voice call. It belongs to KM BOT, on the same host as /tce, so the path
   * is absolute and never takes this page's /tce prefix (the same reason the
   * nav's Record link is handled apart). `context` is "week" or "topic:<id>".
   * `return` is where the call page's "Back to TCE" should land. Change the
   * call's address here and nowhere else. */
  function voiceCallUrl(context) {
    var here = window.location.pathname + window.location.search;
    return "/voice?seat=" + voiceSeat() + "&context=" + (context || "week")
      + "&return=" + encodeURIComponent(here);
  }

  /* 29-Oct (Ziv, Connie: "all talk to features on tce need to work for her!"): a client
   * login whose workspace has its own call seat gets every Talk button, on its own host,
   * opening that seat (dashboard.py injects TCE_VOICE_SEAT). A client login without one
   * has no mic, as before. The owner's seat is tce. */
  function voiceSeat() { return window.TCE_VOICE_SEAT || "tce"; }
  function talkOn() { return !window.TCE_SCOPED || Boolean(window.TCE_VOICE_SEAT); }

  /* The button appears only where there is a specific thing to discuss, and its
   * label names that thing. A conversation that does not know what is on screen
   * is a general chat window, which is the thing this deliberately is not. */
  function setTalkContext(route) {
    if (route.name === "room" && state.room) {
      state.talkContext = {
        type: "topic", id: route.id, label: state.room.title,
        action: "Talk about this topic", voice: "topic:" + route.id
      };
    } else if (route.name === "workshop" && state.workshop) {
      state.talkContext = {
        type: "packet", id: route.id,
        label: "Script version " + state.workshop.version,
        action: "Talk about this script",
        // The call is about the idea; the agent opens its current script.
        voice: state.workshop.candidate_id ? "topic:" + state.workshop.candidate_id : "week"
      };
    } else if (route.name === "week") {
      state.talkContext = {
        type: "week", id: null, label: "This week's list",
        action: "Talk about this week", voice: "week"
      };
    } else if (route.name === "topics" || route.name === "today") {
      /* The editorial room: the whole week and everything still waiting, before
         he has picked anything. This is the conversation he wants FIRST - which
         one is strongest, is the mix wrong, none of these says what I do - and
         it was reachable but unnamed, so it read as just another "talk about
         this" and he could not tell it was the cross-topic one. */
      state.talkContext = {
        type: "room", id: null, label: "All your ideas and this week",
        action: "Talk about the whole week", voice: "week"
      };
    } else {
      state.talkContext = null;
    }
    /* The bar carries the thing he most wants to do here, not just Talk.
       Recording was four taps from a topic he had already chosen; when a script
       is ready it is now one, from wherever he happens to be. */
    /* The header microphone: the same call as the bar's Talk button, or the
       week when this page has nothing specific to talk about. */
    /* 18-Oct (T-13809): on a video's notes sheet the header microphone is a call about
       that video (Jennifer), not the weekly content call. */
    $("talkHeader").href = voiceCallUrl(route.name === "talk" && route.id
      ? "video:" + route.id
      : (state.talkContext ? state.talkContext.voice : "week"));
    var record = recordTarget(route);
    var inDesk = route.name === "today" && !window.TCE_SCOPED;
    if (inDesk) {
      $("actionBar").replaceChildren();
      record = null;
    }
    var bar = inDesk ? $("todayConversation") : $("actionBar");
    if (!bar) return;
    bar.innerHTML = "";
    if (record) {
      bar.insertAdjacentHTML("beforeend",
        '<a class="bar-btn is-record" href="' + esc(record.href) + '">'
        + esc(record.label) + "</a>");
    }
    if (state.talkContext) {
      /* Talk is a real call now: a link to the voice page, same tab, so the
         browser's Back and the call page's own way back both land here. Typed
         chat stays one tap away beside it for when talking out loud is wrong. */
      bar.insertAdjacentHTML("beforeend",
        /* 5-Oct: a client's own login has no voice call (KM BOT's /voice is outside
           its fence); typing to the editor stays. 29-Oct: unless it has its own seat. */
        (!talkOn() ? "" : '<a class="bar-btn is-talk" id="talkFab" href="'
        + esc(voiceCallUrl(state.talkContext.voice)) + '">'
        + esc(state.talkContext.action) + "</a>")
        + '<button class="bar-btn is-type" type="button" id="typeFab"'
        + ' aria-label="Type instead of talking">Type</button>');
      $("typeFab").addEventListener("click", openTalk);
    }
    var show = !!(record || state.talkContext);
    bar.hidden = !show;
    bar.classList.toggle("is-split", !!(record && state.talkContext));
    // The bar is fixed, so the page has to reserve its height or the last card
    // sits underneath it.
    document.body.classList.toggle("has-talk", show && !inDesk);
  }

  /* Where "Start recording" should go from this page, or null when there is
     nothing ready to record. Deep links into the studio so he lands on the idea
     rather than on the list he already chose from. */
  function recordTarget(route) {
    if (route.name === "room" && state.room && state.room.script
        && ["ready", "exported"].indexOf(state.room.script.status) !== -1) {
      return { href: prefix + "/record?candidate=" + state.room.candidate_id,
               label: "Start recording" };
    }
    if (route.name === "workshop" && state.workshop
        && ["ready", "exported"].indexOf(state.workshop.status) !== -1) {
      return { href: prefix + "/record?candidate=" + state.workshop.candidate_id,
               label: "Start recording" };
    }
    /* T-26676: not on This week. Every card there has its own main button, and a
       second green record button in the bar was one more look-alike to choose from. */
    var first = firstReadyThisWeek();
    if (route.name === "today" && first) {
      return { href: prefix + "/record?candidate=" + first.candidate_id,
               label: "Start recording" };
    }
    return null;
  }

  function firstReadyThisWeek() {
    var week = (state.route === "today" && state.today) ? state.today.week : state.week;
    if (!week) return null;
    return (week.primary || []).filter(toFilmNow)[0] || null;
  }

  /* A page that could not load because the connection dropped (or TCE was
   * restarting) tries again by itself: when the phone says it is back online,
   * when he comes back to the tab, and every AUTO_RETRY_MS while he is looking.
   * It stops the moment he goes somewhere else. */
  var AUTO_RETRY_MS = 15000;
  var autoRetry = null;

  function stopAutoRetry() {
    if (!autoRetry) return;
    window.removeEventListener("online", autoRetry.fire);
    document.removeEventListener("visibilitychange", autoRetry.fire);
    window.removeEventListener("pageshow", autoRetry.fire);
    clearInterval(autoRetry.timer);
    autoRetry = null;
  }

  function armAutoRetry() {
    stopAutoRetry();
    var href = window.location.href;
    var fire = function () {
      if (document.visibilityState === "hidden") return;
      if (window.location.href !== href || !document.querySelector("[data-retry-view]")) {
        stopAutoRetry();
        return;
      }
      stopAutoRetry();
      render();
    };
    autoRetry = { fire: fire, timer: setInterval(fire, AUTO_RETRY_MS) };
    window.addEventListener("online", fire);
    document.addEventListener("visibilitychange", fire);
    window.addEventListener("pageshow", fire);
  }

  function paintLoadError(route, error, target) {
    var passing = !!error.network || !!RETRY_STATUS[error.status];
    var head = error.network ? "No connection to TCE" : "Could not open this";
    var body = error.network
      ? "The connection dropped while this page was loading. It tries again by itself as soon as the connection is back."
      : error.message;
    var html = '<div class="page"><div class="empty load-error"><strong>' + esc(head) + "</strong>"
      + esc(body) + '</div><div class="actions">'
      + '<button class="btn primary" type="button" data-retry-view>Try again</button>';
    if (route.name !== "today") html += '<button class="btn" type="button" data-go="/today">Back to Today</button>';
    (target || $("view")).innerHTML = html + "</div></div>";
    status(passing ? "Trying again by itself" : "Could not load");
    if (passing) armAutoRetry();
  }

  async function render() {
    stopAutoRetry();
    var route = parse();
    // The notes sheet belongs to its own address: any other page puts it away, and
    // its notes stay on the server. On its own address nothing here touches it.
    if (route.name !== "talk") closeNotesSheet();
    state.route = route.name;
    // Drawn again from a fresh read: nothing is redrawn over it until it is (B8). The
    // notes sheet opens over a Library already drawn.
    if (!(route.name === "talk" && document.querySelector("[data-libfilter]"))) state.painted = null;
    setChrome(route);
    $("actionBar").hidden = true;
    document.body.classList.remove("has-talk");
    try {
      if (route.name === "today") await renderToday();
      else if (route.name === "topics") await renderTopics();
      else if (route.name === "week") await renderWeek();
      else if (route.name === "make") await window.TCEStudio.make($("view"), { api: api, go: go, esc: esc, status: status, prefix: prefix });
      else if (route.name === "hooks") await renderHooks();
      else if (route.name === "trends") await renderTrends();
      else if (route.name === "library") await renderLibrary();
      else if (route.name === "rules") await renderRules();
      else if (route.name === "settings") await renderSettings();
      else if (route.name === "room") await renderRoom(route.id);
      else if (route.name === "workshop") await renderWorkshop(route.id);
      else if (route.name === "talk") await renderNotesRoute(route.id);
      if (state.route !== route.name) return;
      if (route.name === "room") $("pageTitle").textContent = "Topic";
      setTalkContext(route);
      // A press still on its way to TCE stays on the page it was made on (B8).
      if (presses.length) repaint();
    } catch (error) {
      paintLoadError(route, error);
    }
  }

  try {
    var saved = localStorage.getItem("tce-workspace-reader");
    if (saved) document.body.dataset.reader = saved;
  } catch (e) { /* private mode */ }
  // After the restore, or the saved size would be overwritten with "normal".
  stepReader(0);

  TALK_FOOTER = $("talkSheet").querySelector(".sheet-foot").innerHTML;

  takeFilterFromUrl();
  render();
})();
