// Pure helpers for the hook chooser. They live outside the studio closure so the
// unit tests can load them in Node without a DOM; nothing here touches the page.
/* A Hebrew workspace reads one sentence per line (5-Oct): he films walk and talk,
   one sentence at a time, so each sentence of a point or a phrase is its own line.
   Any other language keeps the item whole, exactly as before. */
// Recording choices show saved assignments only. A recommended effect and a
// spoken opening are both different from an assigned visual hook.
function recordingFacts(idea) {
  const names = (saved, items) => [...new Set([saved, ...(Array.isArray(items) ? items : [])
    .filter(item => item?.id).map(item => item.name)]
    .filter(name => typeof name === "string" && name.trim()).map(name => name.trim()))];
  const hooks = names(idea.assigned_visual_hook_name, idea.visual_hooks);
  const trends = names(idea.assigned_trend_name, idea.trend_formats);
  // 17-Dec: a client whose ideas carry a planned length has her own names and seconds.
  const own = typeof window !== "undefined" && window.TCE_LENGTHS;
  const [length, range] = own ? own[idea.video_length] || ["", ""] :
    idea.video_length === "short" ? ["Super short", "10–20 sec"] :
    idea.video_length === "medium" ? ["Medium", "30–60 sec"] : ["Regular", "2–3 min"];
  const estimate = Math.round(idea.estimated_seconds || idea.timing?.seconds || 0);
  // Visual hooks are not on in that workspace, so "none assigned" is not news to her.
  const status = hooks.length || trends.length || (own && !window.TCE_STUDIO_PILOT) ? "" :
    idea.no_visual_hook ? "No visual hook" : "No hook assigned";
  return { length, range, estimate, hooks, trends, status };
}

function initialReaderMode(idea, preference) {
  const script = Array.isArray(idea?.script_phrases) && idea.script_phrases.some(line => String(line || "").trim());
  if (!script) return "points";
  if (idea.continue_upload_id || !idea.bullets?.length) return "script";
  return preference === "points" ? "points" : "script";
}

function readerSentences(text, lang) {
  const value = String(text || "");
  if (lang !== "he") return [value];
  const parts = value.split(/(?<=[.!?\u2026]["'\u201d\u05f4)]?)\s+/u)
    .map((part) => part.trim()).filter(Boolean);
  return parts.length ? parts : [value];
}

function payoffPhrase(phrases, phraseId) {
  const list = Array.isArray(phrases) ? phrases : [];
  const index = Number(String(phraseId || "").slice(1)) - 1;
  return Number.isInteger(index) && index >= 0 && index < list.length ? list[index] : "";
}

/* T-25711: the visual hook picked for this video in the hook library, as the
   recording screen shows it before he presses record. Pure, so it is tested
   without a browser. */
function visualHookModel(payload, apiV1 = "/api/v1") {
  const hooks = Array.isArray(payload?.hooks) ? payload.hooks.filter((hook) => hook && hook.id) : [];
  if (!hooks.length) return { show: false, hooks: [] };
  const first = hooks[0];
  const coach = (Array.isArray(first.coach) && first.coach.length ? first.coach : [first.record])
    .filter((line) => typeof line === "string" && line.trim());
  const others = hooks.slice(1).map((hook) => hook.name).filter(Boolean);
  return {
    show: true,
    hooks,
    title: first.name,
    what: others.length ? `${first.what} Also picked for this video: ${others.join(", ")}.` : first.what,
    coach: coach.slice(0, 3),
    clip: first.owner_proof && !(typeof window !== "undefined" && window.TCE_SCOPED)
      ? (first.owner_proof.edited_url ? apiV1 + "/" + first.owner_proof.edited_url : null)
      : `${apiV1}/hooks/${encodeURIComponent(first.id)}/${typeof window !== "undefined" && window.TCE_SCOPED ? "demo?v=pinwheel2" : "preview"}`,
    tip: `Visual hook: ${first.name}. ${coach[0] || ""}`.trim(),
    number: visualHookNumberModel(first.number),
    // 1-Dec (QC call): "like a fancy restaurant: point at a dish, send it back, get another".
    menu: (Array.isArray(first.menu) ? first.menu : []).filter((item) => item && item.id && item.name).slice(0, 3),
  };
}

/* T-28433 (10-Dec call): "I expect TCE to suggest a hook on every single video that
   I do ... unless I already said which hook, or if I asked for no hooks." The visual
   hook TCE recommends for a video that has none, or his "no visual hook" on it.
   Pure, so it is tested without a browser. */
function visualHookOfferModel(idea, apiV1 = "/api/v1") {
  const hooks = Array.isArray(idea?.visual_hooks) ? idea.visual_hooks.filter((hook) => hook && hook.id) : [];
  if (hooks.length) return { show: false, off: false };
  if (idea?.no_visual_hook) {
    return { show: false, off: true, lineText: "No visual hook on this video", lineButton: "Offer me one" };
  }
  const offer = idea?.visual_hook_offer;
  if (!offer || !offer.id || !offer.name) return { show: false, off: false };
  const scoped = typeof window !== "undefined" && window.TCE_SCOPED;
  return {
    show: true,
    off: false,
    id: offer.id,
    name: offer.name,
    what: offer.what || "",
    why: offer.why || "",
    clip: `${apiV1}/hooks/${encodeURIComponent(offer.id)}/${scoped ? "demo?v=pinwheel2" : "preview"}`,
    others: (Array.isArray(offer.others) ? offer.others : []).filter((item) => item && item.id && item.name).slice(0, 2),
  };
}

/* T-28929 (13-Dec): "No hook assigned" on the list opens a picker, not the recording:
   the hook TCE recommends for this video first, then every hook in the library.
   Pure, so it is tested without a browser. */
function hookPickerModel(idea, library, apiV1 = "/api/v1") {
  const offer = visualHookOfferModel(idea, apiV1);
  const top = offer.show ? { id: offer.id, name: offer.name, what: offer.what, why: offer.why, clip: offer.clip } : null;
  const seen = new Set(top ? [top.id] : []);
  const rest = [];
  for (const hook of Array.isArray(library) ? library : []) {
    if (!hook || !hook.id || !hook.name || seen.has(hook.id)) continue;
    seen.add(hook.id);
    rest.push({ id: hook.id, name: hook.name, what: hook.what || "" });
  }
  return { title: String(idea?.title || ""), top, library: rest };
}

/* 1-Dec (QC call): the number a number hook shows comes from the script ("we
   recommend the number is X, it's in the script, would you like to change it?"),
   he can type another, and with no number that fits it says so and offers a
   rewrite or another hook. Never his fingers. Pure, so it is tested in Node. */
function visualHookNumberModel(number) {
  if (!number || typeof number !== "object") return null;
  const value = String(number.value || "");
  return {
    value,
    recommended: String(number.recommended || ""),
    say: String(number.say || ""),
    source: number.source || "none",
    missing: !value,
    attention: Boolean(number.needs_attention),
    // A rewrite is offered whenever the opening itself does not say the number.
    offerRewrite: !number.in_opening || (number.source === "owner" && value !== number.recommended),
    // Back to the script's number, when he typed his own over it.
    offerReset: number.source === "owner",
    badge: value ? `Number: ${value}` : "No number yet",
  };
}

/* T-25834: the trend format on this video, as step cards before he records: one
   card per step with its drawing, the line to say (when the script is written) or
   what the line does, what the edit shows there, and two or three lines on camera.
   Pure, so it is tested without a browser. */
function trendFormatModel(payload, apiV1 = "/api/v1") {
  const list = Array.isArray(payload?.formats) ? payload.formats.filter((f) => f && f.id && Array.isArray(f.steps)) : [];
  if (!list.length || !list[0].steps.length) return { show: false, steps: [] };
  const fmt = list[0];
  const written = fmt.script_state === "ready" || fmt.script_state === "approved";
  const steps = fmt.steps.map((step, index) => ({
    id: step.id,
    kicker: `${fmt.name}, step ${index + 1} of ${fmt.steps.length}`,
    title: step.label,
    say: written && step.say ? step.say : step.does,
    guide: !(written && step.say),
    screen: step.screen ? `On screen: ${step.screen}` : "",
    coach: (Array.isArray(step.coach) ? step.coach : []).filter((line) => typeof line === "string" && line.trim()).slice(0, 3),
    drawing: `${apiV1}/hooks/formats/${encodeURIComponent(fmt.id)}/drawing/${encodeURIComponent(step.id)}.svg`,
  }));
  return { show: true, id: fmt.id, title: fmt.name, written, steps };
}

/* T-29311 (15-Dec-2026, Ziv): practice mode is for trend videos only, and it shows
   what that trend needs from him on camera (where to stand, where to look, what to
   do with his hands). One cue per step of the trend: the line to say, or what the
   line does before its script is written, with the step's own on-camera lines.
   Then the whole script, as he will read it on Record. A video with no trend gets
   no cues, so no practice button. Pure, so it is tested without a browser. */
function trendRehearsalCues(model, phrases) {
  if (!model || !model.show || !Array.isArray(model.steps)) return [];
  const text = (value) => String(value || "").trim();
  const cues = model.steps.map((step) => {
    const say = text(step.say);
    const coach = (Array.isArray(step.coach) ? step.coach : []).map(text).filter(Boolean);
    return {
      title: text(step.title),
      lines: !step.guide && say ? [say] : [],
      guide: step.guide ? say : "",
      coach,
    };
  }).filter((cue) => cue.lines.length || cue.guide || cue.coach.length);
  if (!cues.length) return [];
  const spoken = (Array.isArray(phrases) ? phrases : []).map(text).filter(Boolean);
  const whole = spoken.length ? spoken : cues.flatMap((cue) => cue.lines);
  if (whole.length) {
    cues.push({ title: "The whole script", lines: whole, guide: "", coach: [],
      note: "Read it once from start to finish, then close this and press Record.", final: true });
  }
  return cues;
}

function hookChooserModel(idea, context = {}) {
  const options = Array.isArray(idea?.hook_options) ? idea.hook_options : [];
  const phrases = Array.isArray(idea?.script_phrases) ? idea.script_phrases : [];
  const currentId = idea?.selected_hook_id || options[0]?.id || null;
  const sessionStatus = context.sessionStatus || idea?.active_session_status || null;
  const clipCount = Number(context.clipCount || 0);
  // A take set with clips is bound to this exact packet version: the opening is
  // frozen for it. A draft session (opened, nothing recorded) does not lock.
  const locked = Boolean(context.recorderActive) || clipCount > 0
    || ["recording", "finalizing"].includes(sessionStatus);
  const show = idea?.packet_format === "v2" && options.length >= 2 && !locked;
  // An opening he picked himself for this video (T-27290) is the recommended
  // one from then on; otherwise the first one written is.
  const ownIndex = options.findIndex((hook) => hook && hook.chosen_by === "owner");
  const recommendedIndex = ownIndex >= 0 ? ownIndex : 0;
  return {
    show,
    locked,
    currentId,
    reason: locked ? `Opening locked: this take set has clips on v${idea?.packet_version ?? "?"}.` : "",
    options: options.map((hook, index) => ({
      id: hook.id,
      text: hook.text,
      question: hook.question,
      rationale: hook.rationale,
      style: hook.opening_style,
      // Each opening carries its own whole script (T-24293); its payoff is a line of that one.
      payoff: hook.script && Array.isArray(hook.script.script_phrases) && hook.id !== currentId
        ? payoffPhrase(hook.script.script_phrases, hook.script.payoff_phrase_id)
        : payoffPhrase(phrases, hook.payoff_phrase_id),
      rank: index + 1,
      recommended: index === recommendedIndex,
      ownPick: index === ownIndex,
      // A line he wrote himself (T-27344), not one of the suggested ones.
      own: hook.written_by === "owner",
      current: hook.id === currentId,
    })),
  };
}

// What picking an opening does (T-24293): the whole script is written for it.
const HOOK_HINT = "Pick how it opens. The whole script, points and lines, is written to follow from that opening.";
// T-27290: asked on every Record press; the recommended (current) opening is first.
const OPENING_ASK_HINT = "The recommended opening is ready. Record with it, or pick another and the whole script follows it.";

function packetToIdea(idea, packet) {
  // The choose-hook response is packet_to_json (id/version); the queue speaks
  // packet_id/packet_version. The new version has no session of its own yet.
  return {
    ...idea,
    packet_id: packet.id,
    packet_version: packet.version,
    bullets: packet.bullets || [],
    script_phrases: packet.script_phrases || [],
    hook_options: packet.hook_options || [],
    selected_hook_id: packet.selected_hook_id,
    beats: packet.beats || [],
    interviewer_prompt: packet.interviewer_prompt ?? idea.interviewer_prompt ?? null,
    packet_format: packet.packet_format || idea.packet_format,
    active_session_id: null,
    active_session_status: null,
    // The new version's own verdict. A chosen opening is scanned like any other
    // change, so a choice can come back a draft; dropping these let the studio
    // open a take set on a flagged script (28-Sep review).
    packet_status: packet.status ?? null,
    public_safety: packet.public_safety ?? null,
  };
}

// What the scan flagged, in his words: where the line is and what is wrong with it.
const FLAG_WORDS = {
  absolute_guarantee: "makes a promise",
  participant_name: "names someone from a call",
  email: "has an email address",
  phone: "has a phone number",
  money: "names an amount of money",
  revenue_percentage: "gives a revenue percentage",
  customer_quote: "quotes a customer",
  credential: "looks like a password or key",
  token_url: "has a private link",
};

function flaggedLines(safety) {
  const issues = Array.isArray(safety?.issues) ? safety.issues : [];
  const places = { facebook_post: "Facebook post", linkedin_post: "LinkedIn post", interviewer_prompt: "Interviewer prompt" };
  const lines = new Map();
  issues.forEach((issue) => {
    const field = String(issue?.field || "");
    const at = /^(script_phrases|bullets)\[(\d+)\]$/.exec(field);
    const where = at ? `${at[1] === "bullets" ? "Point" : "Line"} ${Number(at[2]) + 1}` : places[field] || field || "The script";
    const what = FLAG_WORDS[issue?.kind] || String(issue?.kind || "was flagged").replace(/_/g, " ");
    const words = String(issue?.match || "").trim();
    // One promise can match twice ("every time", "guaranteed"): he reads it once.
    const key = `${where} ${what}`;
    if (!lines.has(key)) lines.set(key, words ? `${key}: "${words}"` : key);
  });
  return [...lines.values()];
}

// The studio records only what the recording list and Today would offer: a version
// the scan passed (ready) or one already exported. An idea from the list carries no
// status of its own, because the list only ever holds ready scripts.
function ideaVerdict(idea) {
  const status = idea?.packet_status || null;
  const recordable = !status || status === "ready" || status === "exported";
  if (recordable) return { recordable, status, lines: [], summary: "" };
  const version = `Script version ${idea?.packet_version ?? "?"}`;
  const lines = flaggedLines(idea?.public_safety);
  let summary = `${version} is not ready to record: the safety check did not pass it.`;
  if (status === "superseded") summary = `${version} was replaced by a newer version, so it is not the one to record.`;
  else if (lines.length) summary = `${version} is not ready to record. The check flagged ${lines.length === 1 ? "this line" : `these ${lines.length} lines`}:`;
  return { recordable, status, lines, summary };
}

// The studio's list after a new version: in place when it can be recorded, gone
// when it cannot (it has left /recording-queue and Today too), back when fixed.
function rebindIdeas(ideas, next) {
  const list = Array.isArray(ideas) ? ideas : [];
  if (!ideaVerdict(next).recordable) return list.filter((item) => item.candidate_id !== next.candidate_id);
  if (!list.some((item) => item.candidate_id === next.candidate_id)) return [...list, next];
  return list.map((item) => (item.candidate_id === next.candidate_id ? next : item));
}

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  /* Shared with the editorial workspace, which can hold the microphone for
     voice on a different page. Set while a clip is being captured, cleared the
     moment the recorder is released, and cleared on unload so a crashed tab
     cannot leave voice locked out forever. */
  const CAMERA_FLAG = "tce-camera-active";
  const cameraFlag = (on) => {
    try {
      if (on) localStorage.setItem(CAMERA_FLAG, String(Date.now()));
      else localStorage.removeItem(CAMERA_FLAG);
    } catch { /* private mode */ }
  };
  const pathPrefix = window.location.pathname.startsWith("/tce/") ? "/tce" : "";
  const apiV1 = `${pathPrefix}/api/v1`;
  // A campaign link works in a new tab. Keep Today's batch and its saves separate.
  const weekParam = new URLSearchParams(location.search).get("growthWeek");
  const growthWeek = !window.TCE_SCOPED && /^[1-4]$/.test(weekParam) ? weekParam : "";
  const batchKey = "tce-batch" + pathPrefix + (growthWeek ? "-growth-" + growthWeek : "");
  const batch = growthWeek ? { id: "", items: [] } : readBatch();
  let growthRead = 0;
  let growthNote = "Checking this week's Instagram scripts";
  let batchQueueReady = false;

  function readBatch() {
    const id = new URLSearchParams(location.search).get("batch");
    if (!id || window.TCE_SCOPED) return null;
    try {
      const plan = JSON.parse(sessionStorage.getItem(batchKey));
      return plan?.id === id && Array.isArray(plan.items) && plan.items.length >= 2
        && plan.items.every(item => item && typeof item.id === "string" && typeof item.title === "string") ? plan : null;
    } catch { return null; }
  }

  function keepBatch() {
    try { sessionStorage.setItem(batchKey, JSON.stringify(batch)); }
    catch { showNotice("Batch progress is available while this page stays open."); }
    renderBatch();
  }

  /* 1-Dec (QC call): a batch item may be a video sent back to be finished
     (`item.continue`, its upload id), found in the "To continue recording" list, or a
     new script, found in the ready list. */
  function batchMatch(item, idea) {
    if (!idea) return false;
    return item.continue ? idea.continue_upload_id === item.continue
      : idea.candidate_id === item.id && !idea.continue_upload_id;
  }

  function batchIdea(item) {
    const pool = item.continue ? state.continueItems : state.ideas;
    return pool.find(idea => batchMatch(item, idea) && idea.active_session_status !== "finalizing");
  }

  /* The next video of the batch. 1-Dec (QC call), Ziv: "start a batch should literally
     not get out of the camera mode, record mode, recording page". It no longer waits
     for the take before it to be saved: that save carries on in the background
     (recording-resume.js), and the list below says when it lands. */
  function batchNextItem() {
    return batchQueueReady && batch.items.find(item => !item.saved && !item.session && batchIdea(item));
  }

  function renderBatch() {
    if (!batch) return;
    if (growthWeek && (!batchQueueReady || !batch.items.length)) {
      $("batchPanel").hidden = false;
      $("batchProgress").textContent = growthNote;
      $("batchList").replaceChildren();
      $("batchNext").hidden = true;
      $("batchRefresh").hidden = false;
      $("batchEnd").textContent = "Back to Today";
      return;
    }
    const saved = batch.items.filter(item => item.saved).length;
    const pending = batch.items.find(item => item.session && !item.saved);
    const next = batchNextItem();
    $("batchPanel").hidden = false;
    $("finishNext").hidden = true;
    document.querySelectorAll(".finish-next-more").forEach(extra => extra.remove());
    $("finishStatusClose").hidden = !!pending;
    $("batchProgress").textContent = `${saved} of ${batch.items.length} videos saved`;
    $("batchEnd").textContent = saved === batch.items.length ? "Done" : "Finish here";
    $("batchList").replaceChildren(...batch.items.map(item => {
      const li = document.createElement("li");
      const status = item.saved ? "Saved" : item.session ? "Awaiting save" : item.reason ||
        (batchQueueReady && !batchIdea(item) ? "Currently unavailable" : "");
      li.textContent = item.title + (status ? " · " + status : "");
      if (batchQueueReady && !status) addRecordingFacts(li, batchIdea(item));
      return li;
    }));
    const button = $("batchNext");
    $("batchRefresh").hidden = !!(next || pending || saved === batch.items.length);
    if (growthWeek && batch.items.some(item => item.reason)) $("batchRefresh").hidden = false;
    button.hidden = !next;
    if (next) {
      button.textContent = "Record next: " + next.title;
      button.onclick = () => chooseIdea(batchIdea(next));
    }
  }
  const PAGE_LANG = document.documentElement.lang === "he" ? "he" : "en";
  const state = {
    ideas: [], idea: null, session: null, stream: null, recorder: null, clip: null,
    // 25-Nov: videos he stopped partway through, sent back to be finished, and which
    // list the queue shows ("ready" or "continue").
    continueItems: [], queueTab: "ready", continueScrolled: null,
    mode: "points", sequence: 0, startedAt: 0, activeStartedAt: 0, activeMs: 0,
    timerId: null, pendingWrites: [], pendingSync: new Map(), takeMarkers: [],
    wakeLock: null, pendingIdea: null, textSize: 1, wpm: 130,
    sessionPending: null, sessionPendingFor: null,
    rawStream: null, cameraReport: null,
    // Clips that were stopped and are still sending their last pieces. Finish
    // waits for every one of them before it builds the video.
    finalizing: new Set(), cameraSource: null, unfinished: [],
    // Pieces the phone would not keep (a private tab), held here until the server has them.
    memoryPieces: new Map(), warnedNoPhoneCopy: false,
  };
  // 19-Nov-2026: H.264 first, VP9 last. Every phone encodes H.264 in hardware; the old order
  // took VP9 on Chrome AND on iPhone Safari (iOS 26), and its only H.264 entry
  // ("video/mp4;codecs=h264,aac") is one Chrome refuses, so H.264 was never chosen. His walks
  // ran 13 to 25 pictures a second; which step loses them is measured per clip (phoneReport).
  // Same order in recording-solo.js and book.js (test_recorder_codec_order).
  const supportedMime = [
    "video/mp4;codecs=avc1,mp4a.40.2", "video/mp4;codecs=avc1", "video/mp4;codecs=h264,aac",
    "video/webm;codecs=h264,opus", "video/webm;codecs=vp8,opus", "video/webm", "video/mp4",
    "video/webm;codecs=vp9,opus",
  ].find((value) => window.MediaRecorder && MediaRecorder.isTypeSupported(value));

  function setStudioMode(active) {
    document.body.classList.toggle("in-studio", Boolean(active));
    // The nav is hidden in the studio and the house changes meaning with it.
    if (typeof paintHomeButton === "function") paintHomeButton();
  }

  // While the camera runs the screen is video on top and the words below: the
  // header, the title and the idle bar go, and Pause, Stop and Finish stay on the
  // right of the video. Defined long ago and never called until 22-Sep.
  function setRecordingChrome(active) {
    const view = document.getElementById("studioView");
    if (view) view.classList.toggle("is-recording", Boolean(active));
    document.body.classList.toggle("rec-live", Boolean(active));
    // A new take always starts unpaused, and the screen reflows: the Aa panel closes.
    document.body.classList.remove("rec-paused");
    closeReaderSettings();
    paintControls();
    if (state.idea && state.mode === "points") renderReader();
  }

  /* 22-Nov (T-24294), his words: "we only need, like, one button on the bottom
     right, and it's a record button. If I click on it, it changes to ... one for
     pause ... one for finish". The bar says which buttons this moment needs, and
     recording.css shows only those, on the right: "idle" is Record alone (nothing
     kept yet, so Finish would have nothing to send), "live" is Pause, Stop and
     Finish, "between" is Record and Finish once a take is kept or still on its way. */
  function controlsPhase() {
    if (state.recorder && state.recorder.state !== "inactive") return "live";
    const session = state.session;
    if (!session) return "idle";
    const kept = (session.clips || []).some((clip) => clip.status === "ready")
      || state.finalizing.size > 0
      || (state.unfinished || []).some((entry) => entry.session.id === session.id);
    return kept ? "between" : "idle";
  }

  function paintControls() {
    const bar = document.querySelector("#studioView .controls");
    if (bar) bar.dataset.phase = controlsPhase();
  }

  /* T-25711: the hook he picked for this video in the hook library. The studio
     has room for one line (its name and a How to film it button); the clip and two
     or three lines on where to stand, hands and body, and when to move get their
     own screen, shown once before the first take of that video and on the button.
     Nothing shows when no hook is picked or the page is a client's. */
  function visualHookSeenKey(candidateId, hookId) {
    return `tce-visual-hook-seen-${candidateId}-${hookId}`;
  }

  function openVisualHookSheet() {
    const sheet = $("visualHookSheet");
    if (!state.visualHook) return;
    sheet.hidden = false;
    const clip = $("visualHookClip");
    clip.hidden = !state.visualHook.clip;
    if (state.visualHook.clip) {
      if (clip.getAttribute("src") !== state.visualHook.clip) clip.src = state.visualHook.clip;
      clip.play().catch(() => {});
    } else {
      clip.removeAttribute("src");
      clip.load();
    }
    $("visualHookReady").focus({ preventScroll: true });
  }

  function closeVisualHookSheet() {
    const sheet = $("visualHookSheet");
    sheet.hidden = true;
    $("visualHookClip").pause();
    if (state.idea && state.visualHook) {
      try { localStorage.setItem(visualHookSeenKey(state.idea.candidate_id, state.visualHook.hooks[0].id), "1"); } catch { /* private mode */ }
    }
  }

  function trigger(idea) {
    const hook=idea?.visual_hooks?.[0];
    if(!["punch-in","freeze-stamp","bw-to-color","background-jump"].includes(hook?.id))return null;
    const first=String(idea.script_phrases?.[0]||"").split(/\s+/).map(word=>word.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu,"")).filter(Boolean);
    let i=first.slice(0,8).findIndex(w=>w.length>=4);
    if(hook.id==="punch-in" && !hook.inputs?.keyword){
      const filler=new Set("what when which would have your that this everything anything something knew about could should really with from here there these".split(" "));
      const focus=first.slice(0,8).findIndex(w=>w.length>=4 && !filler.has(w.toLowerCase()));
      if(focus>=0)i=focus;
    }
    if(i<0)i=0;
    if(hook.id==="bw-to-color" && i===0 && first.length>1)i=1;
    const word=hook.inputs?.keyword || first[i];
    return word?{word,n:Number(hook.inputs?.keyword_occurrence)||(!hook.inputs?.keyword && i===1 && first[0].toLowerCase()===word.toLowerCase()?2:1)}:null;
  }
  function markTrigger(line,idea) {
    const selected=trigger(idea);
    if(!selected)return;
    const nodes=document.createTreeWalker(line,NodeFilter.SHOW_TEXT);
    let remaining=selected.n;
    for(let n=nodes.nextNode();n;n=nodes.nextNode()){
      if(n.parentElement.closest(".reader-index,button"))continue;
      for(const match of n.data.matchAll(/\S+/g)){
        const word=match[0].replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu,"");
        if(word.toLowerCase()!==selected.word.toLowerCase() || --remaining)continue;
        const mark=document.createElement("mark");
        mark.style.cssText="background:#cdf690;color:#133c36;font-weight:800;border-radius:5px";
        mark.textContent=match[0];
        const target=n.splitText(match.index);
        target.splitText(match[0].length);
        target.replaceWith(mark);
        return;
      }
    }
  }

  function paintVisualHook(idea) {
    paintHookOffer(idea);
    const box = $("visualHook");
    const tip = $("cameraHookTip");
    if (!window.TCE_SCOPED && box && box.parentElement) {
      let brief = document.getElementById("growthBriefLink");
      if (!brief) {
        brief = document.createElement("a");
        brief.id = "growthBriefLink";
        brief.textContent = "Review Instagram shots before recording";
        brief.style.cssText = "display:block;padding:12px 0;color:inherit;text-decoration:underline";
        box.before(brief);
      }
      brief.style.display = idea?.candidate_id ? "block" : "none";
      if (idea?.candidate_id) brief.href = "growth?topic=" + encodeURIComponent(idea.candidate_id);
    }
    state.visualHook = null;
    box.hidden = true;
    tip.hidden = true;
    $("visualHookSheet").hidden = true;
    $("visualHookClip").pause();
    if (!idea?.candidate_id || (window.TCE_SCOPED && !window.TCE_STUDIO_PILOT)) return;
    const asked = idea.candidate_id;
    // The recording list carries the hooks picked for each video (no second request).
    const model = visualHookModel({ hooks: idea.visual_hooks }, apiV1);
    if (!model.show) return;
    state.visualHook = model;
    $("visualHookTitle").textContent = model.title;
    $("visualHookSheetTitle").textContent = model.title;
    $("visualHookWhat").textContent = model.what;
    $("visualHookCoach").replaceChildren(...model.coach.map((line) => {
      const item = document.createElement("li");
      item.textContent = line;
      return item;
    }));
    const stress=trigger(idea);
    if(stress){
      const hint="Stress “"+stress.word+"”"+(stress.n>1?" on occurrence "+stress.n:"")+" in the first four seconds.";
      model.tip=hint+" "+model.tip;
      $("visualHookWhat").textContent=hint+" "+model.what;
    }
    tip.textContent = model.tip;
    tip.hidden = false;
    box.hidden = false;
    const live = state.recorder && state.recorder.state !== "inactive";
    paintVisualHookNumber(model.number, model.hooks[0].script);
    paintVisualHookMenu(model, live);
    let seen = false;
    try { seen = localStorage.getItem(visualHookSeenKey(asked, model.hooks[0].id)) === "1"; } catch { /* private mode */ }
    // A number hook with no number in its opening asks him once more, even if seen.
    if ((model.number?.attention || (!seen && model.number && !model.hooks[0]?.ready_read)) && !live) openVisualHookSheet();
  }

  /* 1-Dec (QC call): "we recommend the number is X, it's in the script, would you
     like to change it?" The number is the system's, shown and editable here. */
  function paintVisualHookNumber(number, script) {
    const box = $("visualHookNumber");
    const badge = $("visualHookBadge");
    box.hidden = !number;
    badge.hidden = !number;
    $("visualHookNumberState").textContent = number && script?.state === "kept" ? script.detail || "" : "";
    if (!number) return;
    badge.textContent = number.badge;
    badge.classList.toggle("is-missing", number.missing);
    $("visualHookNumberSay").textContent = number.say;
    $("visualHookNumberInput").value = number.value;
    $("visualHookNumberReset").hidden = !number.offerReset;
    $("visualHookRewrite").hidden = !number.offerRewrite;
    $("visualHookSwapTitle").textContent = number.missing
      ? "Are you sure you want the number hook on this one? Maybe one of these"
      : "Swap it for another hook";
  }

  function paintVisualHookMenu(model, live) {
    const list = $("visualHookSwapList");
    list.replaceChildren(...model.menu.map((item) => {
      const card = document.createElement("article");
      card.className = "visual-hook-swap-item";
      const name = document.createElement("strong");
      name.textContent = item.name;
      const why = document.createElement("span");
      why.textContent = item.why || item.what || "";
      const use = document.createElement("button");
      use.type = "button";
      use.className = "visual-hook-how";
      use.textContent = "Use this hook";
      use.disabled = Boolean(live);
      use.addEventListener("click", () => swapVisualHook(item, use));
      card.append(name, why, use);
      return card;
    }));
    $("visualHookSwap").hidden = !model.menu.length;
    $("visualHookSwapOpen").hidden = !model.menu.length || Boolean(live);
  }

  async function hooksApi(path, body) {
    return answer(await fetch(`${apiV1}/hooks${path}`, {
      method: "POST", credentials: "same-origin", signal: AbortSignal.timeout(30000),
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }));
  }

  // 16-Dec (T-29653): a TCE release restarts the server for about 20 seconds, and
  // the web server answers 502, 503 or 504 meanwhile. That is a pause, not his
  // failure: the hook page keeps waiting instead of showing "Request failed with 502".
  const RESTART_CODES = new Set([502, 503, 504]);
  const RESTART_WAIT_MS = Number(window.__tceRestartWaitMs) || 90000;
  const restarting = (error) => !error?.status || RESTART_CODES.has(error.status);

  async function throughRestart(read, onWait) {
    const started = Date.now();
    for (;;) {
      try {
        return await read();
      } catch (error) {
        if (error?.name === "AbortError" || !restarting(error) || Date.now() - started > RESTART_WAIT_MS) throw error;
        onWait?.();
        await new Promise((resolve) => setTimeout(resolve, 2000));
      }
    }
  }

  // Picking a hook while TCE restarts: the press may have landed before the restart.
  // Wait for the server, look, and send the press again only when it did not land.
  async function pickHook(hookId, body, status) {
    const waiting = () => { if (status) status.textContent = "TCE is updating. Still putting the hook on, one moment."; };
    const request_id = body.request_id || (crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"));
    const payload = { ...body, request_id };
    const started = Date.now();
    for (;;) {
      try {
        await hooksApi(`/${encodeURIComponent(hookId)}/pick`, payload);
        return request_id;
      } catch (error) {
        if (!restarting(error) || !body.candidate_id || Date.now()-started>RESTART_WAIT_MS) throw error;
        waiting();
        const result = await throughRestart(async () => answer(await fetch(apiV1+"/hooks/for/"+encodeURIComponent(body.candidate_id), { credentials:"same-origin", signal:AbortSignal.timeout(30000) })), waiting);
        const found = result.hooks?.find(item => item.id===hookId);
        if (found?.request_id===request_id) return request_id;
        if (Date.now()-started>RESTART_WAIT_MS) throw new Error("TCE is still reconnecting. Check your saved choice before retrying.");
        await new Promise(resolve=>setTimeout(resolve,1000));
      }
    }
  }

  function checkOpening(pick, request, seconds) {
    if (!pick || (request && pick.request_id!==request)) throw new Error("Your saved opening changed. Reload to review it before recording.");
    if (["fitted","kept"].includes(pick.script?.state)) return true;
    if (pick.script?.state!=="writing") throw new Error(pick.script?.detail || "The script is unavailable. Retry this opening.");
    if (seconds>=600) throw new Error("The writer is still working. Reload to check the saved choice.");
    return false;
  }

  // Both changing the effect and rewriting a line may produce a new packet.
  // Keep the active recorder on the packet the writer actually saved.
  async function refreshFittedOpening(idea, hookId, status, request) {
    const started = Date.now();
    const waiting = () => { status.textContent = "TCE is updating. Still checking your opening, one moment."; };
    while (state.idea === idea) {
      const result = await throughRestart(async () => answer(await fetch(`${apiV1}/hooks/for/${encodeURIComponent(idea.candidate_id)}`, { credentials: "same-origin",signal:AbortSignal.timeout(30000) })), waiting);
      const pick = result.hooks?.find((item) => item.id === hookId);
      if (state.idea !== idea) return;
      if (!pick) throw new Error("The opening changed elsewhere. Refresh to see the current one.");
      const script = pick.script;
      if (checkOpening(pick,request,(Date.now()-started)/1000)) {
        const data = await throughRestart(() => api(`/recording-queue?candidate=${encodeURIComponent(idea.candidate_id)}`), waiting);
        if (state.idea !== idea) return;
        const fresh = data.ideas?.find((row) => row.candidate_id === idea.candidate_id);
        if (!fresh) throw new Error("This video has left the recording queue.");
        const locked = hookChooserModel(idea, {
          sessionStatus: state.session?.status, clipCount: boundClipCount(),
          recorderActive: Boolean(state.recorder && state.recorder.state !== "inactive"),
        }).locked;
        if (locked && fresh.packet_id !== idea.packet_id) {
          status.textContent = "Your current take keeps its script. The new opening is ready for a new take.";
          return;
        }
        if (fresh.packet_id !== idea.packet_id) state.session = null;
        Object.assign(idea, fresh);
        state.ideas = rebindIdeas(state.ideas, idea);
        refreshBatchOffers(data.ideas);
        renderQueue();
        paintVisualHook(idea);
        const verdict = ideaVerdict(idea);
        if (!verdict.recordable) { showFlagged(idea, verdict); return; }
        renderHookPanel(idea);
        renderBeats();
        setMode(state.mode);
        showNotice(script?.detail || "The opening is ready.", 6500);
        return;
      }
      const seconds = Math.round((Date.now() - started) / 1000);
      status.textContent = `Checking the source and writing the opening (${seconds}s).`;
      if (seconds >= 600) throw new Error("The writer is still working. Your current take is saved.");
      await new Promise((resolve) => setTimeout(resolve, 3000));
    }
  }

  async function saveVisualHookNumber(body, button) {
    const idea = state.idea;
    const hook = idea?.visual_hooks?.[0];
    if (!idea || !hook) return;
    const status = $("visualHookNumberState");
    button.disabled = true;
    status.textContent = body.action === "rewrite" ? "Asking TCE to rewrite the opening" : "Saving";
    try {
      const data = await hooksApi(`/${encodeURIComponent(hook.id)}/number`, { candidate_id: idea.candidate_id, ...body });
      if (state.idea !== idea || state.visualHook?.hooks[0]?.id !== hook.id) return;
      hook.number = data.number;
      state.visualHook.number = visualHookNumberModel(data.number);
      paintVisualHookNumber(state.visualHook.number);
      status.textContent = data.detail || "Saved. The edit puts this number on the screen.";
      if (data.rewriting) await refreshFittedOpening(idea, hook.id, status);
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }

  // Point at a dish, send it back, get another: the hook changes on this video and
  // the opening is rewritten for it, the same as moving it in the Hook Studio.
  async function swapVisualHook(item, button) {
    const idea = state.idea;
    if (!idea || (state.recorder && state.recorder.state !== "inactive")) return;
    button.disabled = true;
    button.textContent = "Switching";
    try {
      const request=await pickHook(item.id, { candidate_id: idea.candidate_id }, button);
      await refreshFittedOpening(idea, item.id, button, request);
    } catch (error) {
      button.disabled = false;
      button.textContent = "Use this hook";
      showNotice(error.message);
    }
  }

  /* T-28433 (10-Dec call): visual hooks are the default. A video with none gets the
     one TCE recommends on the opening step, before he records, with a sheet for its
     clip, why and two others. His "no visual hook" shows there too, with the way back.
     Nothing is added to the studio heading: its height belongs to the script. */
  function hookOfferAllowed(idea) {
    return Boolean(idea?.candidate_id) && !(window.TCE_SCOPED && !window.TCE_STUDIO_PILOT);
  }

  function paintHookOffer(idea) {
    const model = hookOfferAllowed(idea) ? visualHookOfferModel(idea, apiV1) : { show: false, off: false };
    state.hookOffer = model.show ? model : null;
    if (!model.show) closeHookOfferSheet();
    return model;
  }

  function paintOpeningPreview(idea, offer) {
    const preview = $("openingPreview");
    const clip = $("openingPreviewClip");
    clearTimeout(paintOpeningPreview.timer);
    const active = visualHookModel({hooks: idea?.visual_hooks}, apiV1);
    const id = active.show ? active.hooks[0].id : offer?.id;
    const url = active.clip || offer?.clip;
    preview.hidden = !id || !url || (window.TCE_SCOPED && !window.TCE_STUDIO_PILOT);
    clip.pause();
    clip.removeAttribute("src");
    clip.load();
    if (preview.hidden) return;
    $("openingPreviewName").textContent = active.title || offer.name;
    $("openingPreviewStatus").textContent = "Example of the first 3 seconds";
    $("openingPreviewPlay").textContent = "Play preview";
    clip.onerror = () => {
      if (!clip.hasAttribute("src")) return;
      const demo = apiV1 + "/hooks/" + encodeURIComponent(id) + "/demo";
      if (clip.getAttribute("src") !== demo) {
        clip.src = demo;
        $("openingPreviewStatus").textContent = "Practice example";
        clip.play().catch(() => {});
      } else {
        $("openingPreviewStatus").textContent = "This example is unavailable. You can still read your script.";
        $("openingPreviewPlay").hidden = true;
      }
    };
    clip.ontimeupdate = () => {
      if (clip.currentTime >= 3 && !clip.paused) clip.pause();
    };
    clip.onpause = clip.onended = () => {
      clearTimeout(paintOpeningPreview.timer);
      clip.hidden = true;
      $("openingPreviewPlay").textContent = "Replay preview";
    };
    clip.onplaying = () => {
      clearTimeout(paintOpeningPreview.timer);
      paintOpeningPreview.timer = setTimeout(() => clip.pause(), 3000);
      $("openingPreviewPlay").textContent = "Pause preview";
    };
    $("openingPreviewPlay").hidden = false;
    $("openingPreviewPlay").onclick = () => {
      if (!clip.paused) { clip.pause(); return; }
      if (!clip.hasAttribute("src")) clip.src = url;
      clip.hidden = false;
      clip.currentTime = 0;
      clip.play().catch(() => {});
    };
    clip.hidden = true;
  }

  function paintHookViewOffer(idea) {
    const box = $("hookViewVisual");
    const model = paintHookOffer(idea);
    paintOpeningPreview(idea, model);
    box.hidden = !model.show && !model.off;
    const settings = $("visualSettings");
    settings.hidden = box.hidden;
    settings.querySelector("summary").textContent = model.off ? model.lineText : "Change the visual";
    settings.open = model.off;
    $("hookViewVisualState").textContent = "";
    if (box.hidden) return;
    $("hookViewVisualLabel").textContent = model.off ? "Visual hook" : "Visual hook, recommended";
    $("hookViewVisualName").textContent = model.off ? model.lineText : model.name;
    $("hookViewVisualWhy").textContent = model.off ? "" : [model.what, model.why].filter(Boolean).join(" ");
    $("hookViewVisualUse").textContent = model.off ? model.lineButton : "Use this hook";
    $("hookViewVisualMore").hidden = model.off;
    $("hookViewVisualNone").hidden = model.off;
    for (const id of ["hookViewVisualUse", "hookViewVisualMore", "hookViewVisualNone"]) $(id).disabled = false;
  }

  function openHookOfferSheet() {
    const model = state.hookOffer;
    if (!model) return;
    $("hookOfferTitle").textContent = model.name;
    $("hookOfferWhat").textContent = model.what;
    $("hookOfferWhy").textContent = model.why;
    $("hookOfferState").textContent = "";
    $("openingPreviewClip").pause();
    const clip = $("hookOfferClip");
    if (clip.getAttribute("src") !== model.clip) clip.src = model.clip;
    clip.play().catch(() => { /* a muted loop; the still frame is enough */ });
    const list = $("hookOfferList");
    list.replaceChildren(...model.others.map((item) => {
      const card = document.createElement("div");
      card.className = "visual-hook-swap-item";
      const name = document.createElement("strong");
      name.textContent = item.name;
      const why = document.createElement("span");
      why.textContent = [item.what, item.why].filter(Boolean).join(" ");
      const use = document.createElement("button");
      use.type = "button";
      use.className = "visual-hook-how";
      use.textContent = "Use this hook";
      use.addEventListener("click", () => useOfferedHook(item.id, use, $("hookOfferState")));
      card.append(name, why, use);
      return card;
    }));
    $("hookOfferOthers").hidden = !model.others.length;
    for (const id of ["hookOfferUse", "hookOfferNone", "hookOfferLater"]) $(id).disabled = false;
    $("hookOfferSheet").hidden = false;
    $("hookOfferUse").focus({ preventScroll: true });
  }

  function closeHookOfferSheet() {
    $("hookOfferSheet").hidden = true;
    $("hookOfferClip").pause();
  }

  // His yes to a recommended hook (or one of the others) is the same pick as the
  // Hook Studio and the swap menu: the hook goes on this video and the opening is
  // rewritten for it.
  function offeredInputs(idea, hookId) {
    const offer = idea.visual_hook_offer;
    const selected = [offer, ...(offer?.others || [])].find(item => item?.id === hookId);
    const comment = selected?.inputs?.comment;
    return hookId === "comment-answer" && comment ? { inputs: { comment } } : {};
  }

  async function useOfferedHook(hookId, button, status) {
    const idea = state.idea;
    if (!idea || (state.recorder && state.recorder.state !== "inactive")) return;
    const label = button.textContent;
    const busy = lockOpeningChoices();
    button.textContent = "Switching";
    status.textContent = "";
    try {
      const request=await pickHook(hookId, { candidate_id: idea.candidate_id, ...offeredInputs(idea, hookId) }, status);
      if (state.idea !== idea) return;
      // He has just seen it here: its own coaching sheet does not open over him again.
      try { localStorage.setItem(visualHookSeenKey(idea.candidate_id, hookId), "1"); } catch { /* private mode */ }
      closeHookOfferSheet();
      const onStep = !$("hookView").hidden;
      if (onStep) {
        for (const id of ["hookViewVisualUse", "hookViewVisualMore", "hookViewVisualNone"]) $(id).disabled = true;
        $("hookViewVisualName").textContent = `${state.hookOffer?.id === hookId ? state.hookOffer.name : "Your pick"}: on this video`;
      }
      await refreshFittedOpening(idea, hookId, onStep ? $("hookViewVisualState") : status, request);
      if (onStep && state.idea === idea && !$("hookView").hidden) repaintOpenings(idea);
    } catch (error) {
      if (state.idea === idea) status.textContent = error.message;
    } finally {
      button.textContent = label;
      unlockOpeningChoices(busy);
    }
  }

  // "No visual hook on this video" (off) or taking that back ("Offer me one").
  async function setNoVisualHook(off, button, status) {
    const idea = state.idea;
    if (!idea) return;
    const busy = lockOpeningChoices();
    status.textContent = "";
    try {
      await hooksApi(`/no-visual/${encodeURIComponent(idea.candidate_id)}`, { off });
      if (off) {
        idea.no_visual_hook = true;
        idea.visual_hook_offer = null;
      } else {
        const data = await api(`/recording-queue?candidate=${encodeURIComponent(idea.candidate_id)}`);
        const fresh = data.ideas?.find((row) => row.candidate_id === idea.candidate_id);
        idea.no_visual_hook = false;
        idea.visual_hook_offer = fresh?.visual_hook_offer || null;
      }
      if (state.idea !== idea) return;
      closeHookOfferSheet();
      repaintOpenings(idea);
    } catch (error) {
      if (state.idea === idea) status.textContent = error.message;
    } finally {
      unlockOpeningChoices(busy);
    }
  }

  $("hookOfferUse").addEventListener("click", (event) => {
    if (state.hookOffer) useOfferedHook(state.hookOffer.id, event.currentTarget, $("hookOfferState"));
  });
  $("hookOfferNone").addEventListener("click", (event) => setNoVisualHook(true, event.currentTarget, $("hookOfferState")));
  $("hookOfferLater").addEventListener("click", () => closeHookOfferSheet());
  $("hookViewVisualUse").addEventListener("click", (event) => {
    const model = state.idea ? visualHookOfferModel(state.idea, apiV1) : null;
    if (model?.show) useOfferedHook(model.id, event.currentTarget, $("hookViewVisualState"));
    else if (model?.off) setNoVisualHook(false, event.currentTarget, $("hookViewVisualState"));
  });
  $("hookViewVisualMore").addEventListener("click", () => {
    paintHookOffer(state.idea);
    openHookOfferSheet();
  });
  $("hookViewVisualNone").addEventListener("click", (event) => setNoVisualHook(true, event.currentTarget, $("hookViewVisualState")));

  /* T-28929 (13-Dec): a video on the list with no hook. Tapping its "No hook assigned"
     label opens this picker: the recommended hook first, then the hook library. His
     pick goes on that video the same way as the Hook Studio (the opening is rewritten
     for it), and the list shows the hook. Nothing here opens the recording. */
  function hookPickerAllowed(idea) {
    return !idea.outsideWeek && hookOfferAllowed(idea) && !idea.on_the_way && !idea.active_session_id
      && !idea.continue_upload_id && idea.active_session_status !== "finalizing";
  }

  let hookLibrary = null;
  async function libraryHooks() {
    if (hookLibrary) return hookLibrary;
    const data = await answer(await fetch(`${apiV1}/hooks`, { credentials: "same-origin" }));
    hookLibrary = Array.isArray(data.hooks) ? data.hooks : [];
    return hookLibrary;
  }

  function hookPickCard(item, recommended) {
    const card = document.createElement("div");
    card.className = "visual-hook-swap-item";
    const name = document.createElement("strong");
    name.textContent = item.name;
    const why = document.createElement("span");
    why.textContent = [item.what, item.why].filter(Boolean).join(" ");
    const use = document.createElement("button");
    use.type = "button";
    use.className = recommended ? "visual-hook-ready" : "visual-hook-how";
    use.textContent = "Use this hook";
    use.addEventListener("click", () => pickHookFromList(item, use));
    card.append(name, why, use);
    return card;
  }

  function paintHookPicker(idea, library) {
    const model = hookPickerModel(idea, library, apiV1);
    $("hookPickTitle").textContent = model.title;
    const clip = $("hookPickClip");
    $("hookPickRecommended").hidden = !model.top;
    $("hookPickTop").replaceChildren(...(model.top ? [hookPickCard(model.top, true)] : []));
    if (model.top && clip.getAttribute("src") !== model.top.clip) {
      clip.hidden = false;
      clip.onerror = () => { clip.hidden = true; };
      clip.src = model.top.clip;
      clip.play().catch(() => { /* a muted loop; the still frame is enough */ });
    }
    $("hookPickLibrary").hidden = !model.library.length;
    $("hookPickList").replaceChildren(...model.library.map((item) => hookPickCard(item, false)));
  }

  async function openHookPicker(idea) {
    if (state.recorder && state.recorder.state !== "inactive") return;
    state.pickIdea = idea;
    const clip = $("hookPickClip");
    clip.pause();
    clip.removeAttribute("src");
    $("hookPickState").textContent = "Loading the hook library";
    paintHookPicker(idea, hookLibrary || []);
    $("hookPickSheet").hidden = false;
    $("hookPickClose").focus({ preventScroll: true });
    try {
      const library = await libraryHooks();
      if (state.pickIdea !== idea) return;
      $("hookPickState").textContent = "";
      paintHookPicker(idea, library);
    } catch (error) {
      if (state.pickIdea === idea) $("hookPickState").textContent = `Could not load the hook library: ${error.message}`;
    }
  }

  function closeHookPicker() {
    state.pickIdea = null;
    $("hookPickSheet").hidden = true;
    $("hookPickClip").pause();
  }

  async function pickHookFromList(item, button) {
    const idea = state.pickIdea;
    if (!idea) return;
    const buttons = [...$("hookPickSheet").querySelectorAll(".visual-hook-swap-item button")];
    buttons.forEach((each) => { each.disabled = true; });
    const status = $("hookPickState");
    const label = button.textContent;
    button.textContent = "Putting it on this video";
    status.textContent = `Putting ${item.name} on this video`;
    const started = Date.now();
    try {
      const request=await pickHook(item.id, { candidate_id: idea.candidate_id, ...offeredInputs(idea, item.id) }, status);
      // The opening is rewritten for the hook, as in the Hook Studio; wait for it so
      // the video he opens next already has its new first line.
      while (state.pickIdea === idea) {
        const result = await throughRestart(async () => answer(await fetch(`${apiV1}/hooks/for/${encodeURIComponent(idea.candidate_id)}`, { credentials: "same-origin",signal:AbortSignal.timeout(30000) })),
          () => { status.textContent = "TCE is updating. Still checking your opening, one moment."; });
        const pick = result.hooks?.find((hook) => hook.id === item.id);
        const seconds = Math.round((Date.now() - started) / 1000);
        if (checkOpening(pick, request, seconds)) break;
        status.textContent = `${item.name} is on this video. Writing the opening for it (${seconds}s).`;
        await new Promise((resolve) => setTimeout(resolve, 3000));
      }
      if (state.pickIdea !== idea) return;
      closeHookPicker();
      await loadQueue();
      showNotice(`${item.name} is on this video. Tap the video to record it.`, 6500);
    } catch (error) {
      if (state.pickIdea === idea) {
        status.textContent = error.message;
        buttons.forEach((each) => { each.disabled = false; });
        button.textContent = label;
      }
    }
  }

  $("hookPickClose").addEventListener("click", () => closeHookPicker());
  $("hookPickSheet").addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeHookPicker();
  });

  function formatSeenKey(candidateId, formatId) {
    return `tce-format-seen-${candidateId}-${formatId}`;
  }

  function showFormatStep(index) {
    const model = state.trendFormat;
    if (!model) return;
    const at = Math.max(0, Math.min(index, model.steps.length - 1));
    const step = model.steps[at];
    state.trendFormatStep = at;
    $("formatSheetKicker").textContent = step.kicker;
    $("formatSheetTitle").textContent = step.title;
    const drawing = $("formatStepDrawing");
    if (drawing.getAttribute("src") !== step.drawing) drawing.src = step.drawing;
    drawing.alt = `Drawing: ${step.title}`;
    const say = $("formatStepSay");
    say.textContent = step.guide ? step.say : `Say: ${step.say}`;
    say.classList.toggle("is-guide", step.guide);
    $("formatStepScreen").textContent = step.screen;
    $("formatStepCoach").replaceChildren(...step.coach.map((line) => {
      const item = document.createElement("li");
      item.textContent = line;
      return item;
    }));
    $("formatStepBack").disabled = at === 0;
    $("formatStepNext").textContent = at === model.steps.length - 1 ? "Ready to record" : "Next step";
  }

  function openFormatSheet() {
    if (!state.trendFormat) return;
    $("formatSheet").hidden = false;
    showFormatStep(0);
    $("formatStepNext").focus({ preventScroll: true });
  }

  function closeFormatSheet() {
    $("formatSheet").hidden = true;
    if (state.idea && state.trendFormat) {
      try { localStorage.setItem(formatSeenKey(state.idea.candidate_id, state.trendFormat.id), "1"); } catch { /* private mode */ }
    }
  }

  function paintTrendFormat(idea) {
    const box = $("trendFormat");
    state.trendFormat = null;
    box.hidden = true;
    $("formatSheet").hidden = true;
    if (!idea?.candidate_id || (window.TCE_SCOPED && !window.TCE_STUDIO_PILOT)) return;
    const model = trendFormatModel({ formats: idea.trend_formats }, apiV1);
    if (!model.show) return;
    state.trendFormat = model;
    $("trendFormatTitle").textContent = model.title;
    box.hidden = false;
    let seen = false;
    try { seen = localStorage.getItem(formatSeenKey(idea.candidate_id, model.id)) === "1"; } catch { /* private mode */ }
    const live = state.recorder && state.recorder.state !== "inactive";
    // the hook's own screen comes first when both are new; the format's waits for its button
    if (!seen && !live && $("visualHookSheet").hidden) openFormatSheet();
  }

  /* 14-Dec: rehearse before recording, with nothing asked of the camera or saved,
     and never while a take is running. T-29311: trend videos only, one cue per step
     of the trend (trendRehearsalCues). */
  function showRehearsal(at) {
    const cues = state.rehearsal || [];
    if (!cues.length) return;
    const index = Math.max(0, Math.min(at, cues.length - 1));
    const cue = cues[index];
    const steps = cues.filter((each) => !each.final).length;
    const hasFinal = cues.length > steps;
    state.rehearsalStep = index;
    $("rehearseKicker").textContent = cameraLive() ? "Rehearsal · Nothing is recorded" : "Rehearsal · Camera and microphone off";
    $("rehearseTitle").textContent = cue.title;
    $("rehearseProgress").max = cues.length;
    $("rehearseProgress").value = index + 1;
    $("rehearseMode").textContent = cue.final ? "Say it all · In order" : `Say this aloud · Cue ${index + 1} of ${steps}`;
    const words = cue.lines.map((line) => {
      const p = document.createElement("p");
      const quote = document.createElement("q");
      quote.textContent = line;
      p.appendChild(quote);
      return p;
    });
    if (cue.guide) {
      // Before the trend's script is written: what this line does, in his own words.
      const p = document.createElement("p");
      p.className = "rehearse-guide";
      p.textContent = cue.guide;
      words.push(p);
    }
    $("rehearseCue").replaceChildren(...words);
    $("rehearseCoachBox").hidden = !cue.coach.length;
    $("rehearseCoach").replaceChildren(...cue.coach.map((line) => {
      const item = document.createElement("li");
      item.textContent = line;
      return item;
    }));
    $("rehearseNote").textContent = cue.note || "";
    $("rehearseBack").disabled = index === 0;
    $("rehearseNext").textContent = index === cues.length - 1 ? "Done"
      : hasFinal && index === cues.length - 2 ? "See the whole script" : "Next cue";
    $("rehearseSheet").scrollTop = 0;
  }

  function openRehearsal() {
    if (!state.idea || (state.recorder && state.recorder.state !== "inactive")) return;
    state.rehearsal = trendRehearsalCues(state.trendFormat, state.idea.script_phrases);
    if (!state.rehearsal.length) return;
    $("rehearseSheet").hidden = false;
    showRehearsal(0);
    $("rehearseNext").focus({ preventScroll: true });
  }

  function closeRehearsal() {
    $("rehearseSheet").hidden = true;
    $("rehearseOpen")?.focus({ preventScroll: true });
  }

  $("rehearseClose").addEventListener("click", () => closeRehearsal());
  $("rehearseBack").addEventListener("click", () => showRehearsal((state.rehearsalStep || 0) - 1));
  $("rehearseNext").addEventListener("click", () => {
    if ((state.rehearsalStep || 0) >= (state.rehearsal || []).length - 1) closeRehearsal();
    else showRehearsal((state.rehearsalStep || 0) + 1);
  });
  $("rehearseSheet").addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeRehearsal();
  });

  $("trendFormatHow").addEventListener("click", () => openFormatSheet());
  $("formatStepBack").addEventListener("click", () => showFormatStep((state.trendFormatStep || 0) - 1));
  $("formatStepNext").addEventListener("click", () => {
    const model = state.trendFormat;
    if (!model) return;
    if ((state.trendFormatStep || 0) >= model.steps.length - 1) closeFormatSheet();
    else showFormatStep((state.trendFormatStep || 0) + 1);
  });

  $("visualHookHow").addEventListener("click", () => openVisualHookSheet());
  $("visualHookReady").addEventListener("click", () => closeVisualHookSheet());
  $("visualHookSwapOpen").addEventListener("click", () => {
    openVisualHookSheet();
    $("visualHookSwap").scrollIntoView({ block: "start", behavior: "smooth" });
  });
  $("visualHookNumberForm").addEventListener("submit", (event) => {
    event.preventDefault();
    saveVisualHookNumber({ action: "set", number: $("visualHookNumberInput").value.trim() || null }, $("visualHookNumberSave"));
  });
  $("visualHookNumberReset").addEventListener("click", (event) =>
    saveVisualHookNumber({ action: "set", number: null }, event.currentTarget));
  $("visualHookRewrite").addEventListener("click", (event) =>
    saveVisualHookNumber({ action: "rewrite" }, event.currentTarget));

  function showNotice(message, timeout = 4200) {
    const notice = $("notice");
    notice.textContent = message;
    notice.hidden = false;
    clearTimeout(showNotice.timer);
    showNotice.timer = setTimeout(() => { notice.hidden = true; }, timeout);
  }

  async function api(path, options = {}) {
    // 10-Dec (T-28457): a piece the connection swallows (no answer, no error) is given
    // up on after timeoutMs and sent again, instead of holding the take for good.
    const { timeoutMs = 90000, ...rest } = options;
    const controller = timeoutMs && window.AbortController ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
    try {
      return await answer(await fetch(`${apiV1}/production${path}`, {
        credentials: "same-origin",
        ...rest,
        ...(controller ? { signal: controller.signal } : {}),
        headers: { ...(rest.body instanceof Blob ? {} : { "Content-Type": "application/json" }), ...(rest.headers || {}) },
      }));
    } catch (error) {
      if (error && error.name === "AbortError") throw new Error("No answer from the server");
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  // Long enough for a 3-second piece (2 to 4 MB) on a weak phone signal.
  const PIECE_TIMEOUT_MS = Number(window.__tceSendTimeoutMs) || 120000;

  async function answer(response) {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail=data.detail;
      const text=Array.isArray(detail)?detail.map(d=>[d?.loc?.at(-1), d?.msg].filter(Boolean).join(" · ")).join(". "):
        (typeof detail==="string"?detail:detail?.message||detail?.detail);
      const fallback=[502,503,504].includes(response.status)?"TCE is restarting. Check your saved progress in a moment.":"Could not complete this step. Try again.";
      throw Object.assign(new Error(typeof text==="string" && text?text:fallback), {status:response.status});
    }
    return data;
  }

  /* The page itself asked for the script list before this file arrived
     (recording.html). Its answer is used once, for the same list; anything that
     went wrong with it is simply asked again. */
  function earlyOrAsk(path) {
    const early = window.TCE_EARLY_QUEUE;
    window.TCE_EARLY_QUEUE = null;
    if (!early || early.path !== path) return api(path);
    return early.response.then(answer).catch(() => api(path));
  }

  /* 26-Oct (Angel's QA of Connie's app, iPhone Safari in a private tab): the phone
     refused to store a recorded piece, and a piece was only sent once it was stored,
     so not one reached the server, and Stop died waiting on the refused store: Record
     stayed greyed, Pause and Stop did nothing. The copy on the phone is a safety net,
     never a gate: a store that refuses, or does not answer in time, fails fast, and
     the piece is sent from memory (keepPiece). */
  const STORE_WAIT_MS = 5000;

  function storeAnswer(promise) {
    return Promise.race([promise, new Promise((resolve, reject) => {
      setTimeout(() => reject(new Error("The phone's storage did not answer")), STORE_WAIT_MS);
    })]);
  }

  function openDb() {
    return storeAnswer(new Promise((resolve, reject) => {
      const request = indexedDB.open("tce-recording-v1", 1);
      request.onupgradeneeded = () => {
        const db = request.result;
        const store = db.createObjectStore("chunks", { keyPath: "key" });
        store.createIndex("clip", "clipId", { unique: false });
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    }));
  }

  async function idbPut(record) {
    const db = await openDb();
    return storeAnswer(new Promise((resolve, reject) => {
      const tx = db.transaction("chunks", "readwrite");
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error || new Error("The phone's storage refused the piece"));
      tx.objectStore("chunks").put(record);
    }));
  }

  /* Never throws. A piece the phone will not keep stays in memory until the server
     has it, and he is told once that this page has to stay open until it is sent. */
  async function keepPiece(record) {
    try {
      await idbPut(record);
      state.memoryPieces.delete(record.key);
    } catch (_) {
      if (record.uploaded) state.memoryPieces.delete(record.key);
      else state.memoryPieces.set(record.key, record);
      if (!state.warnedNoPhoneCopy) {
        state.warnedNoPhoneCopy = true;
        showNotice("This browser is not keeping a copy on the phone (a private tab does this), so the video goes straight to the server. Keep this page open until the take is saved.", 9000);
      }
    }
  }

  function dropMemoryPieces(clipId) {
    [...state.memoryPieces.keys()].forEach((key) => {
      if (state.memoryPieces.get(key).clipId === clipId) state.memoryPieces.delete(key);
    });
  }

  async function idbForClip(clipId) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const request = db.transaction("chunks").objectStore("chunks").index("clip").getAll(clipId);
      request.onsuccess = () => resolve(request.result.sort((a, b) => a.sequence - b.sequence));
      request.onerror = () => reject(request.error);
    });
  }

  async function idbDeleteClip(clipId) {
    const db = await openDb();
    const rows = await idbForClip(clipId);
    return new Promise((resolve, reject) => {
      const tx = db.transaction("chunks", "readwrite");
      rows.forEach((row) => tx.objectStore("chunks").delete(row.key));
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
    });
  }

  async function sha256(blob) {
    const bytes = await blob.arrayBuffer();
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
  }

  function updateSyncLabel() {
    const pending = state.pendingSync.size;
    $("syncState").textContent = navigator.onLine
      ? (pending ? `Saving ${pending}` : "Ready")
      : "No signal: kept on this phone";
    updateSessionLabels();
  }

  async function syncChunk(record) {
    const token = `${record.clipId}:${record.sequence}`;
    if (state.pendingSync.has(token)) return state.pendingSync.get(token);
    const work = (async () => {
      try {
        await api(`/recording-clips/${record.clipId}/chunks/${record.sequence}`, {
          method: "PUT", body: record.blob, headers: { "Content-Type": record.blob.type || "application/octet-stream", "X-Chunk-Sha256": record.sha256 },
          timeoutMs: PIECE_TIMEOUT_MS,
        });
        record.uploaded = true;
        await keepPiece(record);
        return true;
      } catch (error) {
        record.uploaded = false;
        await keepPiece(record);
        return false;
      } finally {
        state.pendingSync.delete(token);
        updateSyncLabel();
      }
    })();
    state.pendingSync.set(token, work);
    updateSyncLabel();
    return work;
  }

  async function retryStoredChunks(clipId = null) {
    if (!navigator.onLine) return false;
    const sessionClips = (state.session?.clips || []).map((clip) => clip.id);
    const activeClip = state.clip?.id ? [state.clip.id] : [];
    const clips = clipId ? [clipId] : [...new Set([...sessionClips, ...activeClip])];
    const owed = [];
    for (const id of clips) {
      // The phone's copy and the pieces held in memory because the phone would not keep them.
      const rows = await idbForClip(id).catch(() => []);
      const held = [...state.memoryPieces.values()].filter((row) => row.clipId === id);
      const byKey = new Map([...rows, ...held].map((row) => [row.key, row]));
      owed.push(...[...byKey.values()].filter((row) => !row.uploaded).sort((a, b) => a.sequence - b.sequence));
    }
    // 10-Dec (T-28457): two at a time, oldest first. All of a backlog at once (his 9-Dec
    // walk had ~50 pieces of 4 MB waiting) split a phone's thin upload that many ways,
    // so each piece crawled and a cut connection lost all of them mid-way (the server
    // logged 275 cut-off pieces that day). The first failure stops the sending; what
    // is left goes on the next try.
    let ok = true;
    const lane = async () => {
      while (ok && owed.length) {
        if (!(await syncChunk(owed.shift()))) ok = false;
      }
    };
    await Promise.all([lane(), lane()]);
    return ok && !owed.length;
  }

  /* 25-Nov: "To continue recording". A tab beside the ready scripts, shown only when
     something is waiting to be finished; each card says the line he starts again from. */
  function renderQueueTabs() {
    const tabs = $("queueTabs");
    const waiting = state.continueItems.length;
    if (!waiting && state.queueTab === "continue") state.queueTab = "ready";
    tabs.hidden = !waiting || Boolean(batch);
    $("readyTab").textContent = `Ready to record (${state.ideas.length})`;
    $("continueTab").textContent = `${state.continueLabel || "To continue recording"} (${waiting})`;
    [["readyTab", "ready"], ["continueTab", "continue"]].forEach(([id, key]) => {
      $(id).classList.toggle("is-active", state.queueTab === key);
      $(id).setAttribute("aria-selected", String(state.queueTab === key));
    });
  }

  function addRecordingFacts(host, idea) {
    if (!idea) return;
    const facts = recordingFacts(idea);
    const row = document.createElement("div");
    row.className = "record-facts";
    function chip(type, label, names = []) {
      const tag = document.createElement("span");
      tag.className = "record-fact record-" + type;
      const text = document.createElement("span");
      text.textContent = label;
      tag.appendChild(text);
      for (const name of names) {
        const value = document.createElement("bdi");
        value.textContent = name;
        tag.append(" · ", value);
      }
      row.appendChild(tag);
      return tag;
    }
    if (facts.length) chip("length", facts.length, [facts.range]);
    if (facts.estimate > 0) chip("estimate", "Script estimate", [facts.estimate + " sec"]);
    if (facts.trends.length) chip("trend", "Trend", facts.trends);
    if (facts.hooks.length) chip("hook", "Visual hook", facts.hooks);
    let pickRow = null;
    if (facts.status === "No hook assigned" && hookPickerAllowed(idea)) {
      // T-28929: this label picks a hook; the rest of the card still opens the recording.
      // It sits on its own row at the bottom edge of the card, so a tap on the middle
      // of the card still opens the video.
      const tag = chip("unassigned", facts.status, ["Pick one"]);
      pickRow = document.createElement("div");
      pickRow.className = "record-facts record-pick-row";
      pickRow.appendChild(tag);
      tag.classList.add("record-pick");
      tag.setAttribute("role", "button");
      tag.tabIndex = 0;
      tag.setAttribute("aria-label", "No hook assigned. Pick a visual hook");
      const open = (event) => {
        event.preventDefault();
        event.stopPropagation();
        openHookPicker(idea);
      };
      tag.addEventListener("click", open);
      tag.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") open(event);
      });
    } else if (facts.status) chip("unassigned", facts.status);
    const title = host.querySelector("strong");
    if (title) title.after(row);
    else host.appendChild(row);
    if (pickRow) host.appendChild(pickRow);
  }

  function renderContinueQueue() {
    const queue = $("queue");
    queue.replaceChildren();
    $("emptyQueue").hidden = true;
    state.continueItems.forEach((item) => {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "idea-card continue-card";
      card.innerHTML = `<strong></strong><span></span><div class="idea-meta"></div>`;
      card.querySelector("strong").textContent = item.title;
      card.querySelector("span").textContent = item.repeat_line
        ? `You stopped after: "${item.repeat_line}". Start by saying it again, then record the rest.`
        : "Start from the top of the script.";
      if (item.full_retake) card.querySelector("span").textContent = "Full retake. Record the complete script from the top.";
      if (item.continuity_note) card.querySelector("span").textContent += " Match the original: " + item.continuity_note;
      const building = item.active_session_status === "finalizing";
      card.querySelector(".idea-meta").textContent = building
        ? (item.full_retake ? "Preparing the new take for editing" : "Being joined to the first part for editing")
        : item.active_session_id ? "Continue your recording" : "Finish this video";
      card.disabled = building;
      addRecordingFacts(card, item);
      card.addEventListener("click", () => chooseIdea(item));
      queue.appendChild(card);
    });
  }

  function renderQueue() {
    renderQueueTabs();
    if (state.queueTab === "continue") { renderContinueQueue(); showNextScript(); return; }
    const queue = $("queue");
    queue.replaceChildren();
    $("emptyQueue").hidden = state.ideas.length > 0;
    state.ideas.forEach((idea, index) => {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "idea-card";
      card.innerHTML = `<strong></strong><span></span><div class="idea-meta"></div>`;
      card.querySelector("strong").textContent = idea.title;
      card.querySelector("span").textContent = idea.big_idea;
      // 8-Oct: a take set Finish just sent is being built in the background; it
      // takes no new clips until it is done, so it is not offered to continue.
      const building = idea.active_session_status === "finalizing";
      const status = building
        ? "Being put together for editing"
        : idea.active_session_id ? `Continue take set ${idea.active_session_status}` : "Start a new take set";
      const meta = card.querySelector(".idea-meta");
      // 10-Dec: recorded already, its video still on its way from the phone. Listed last
      // (the server's order) and said plainly, so it is never mistaken for one to do.
      if (idea.on_the_way) meta.textContent = "Recorded. Its video is still on its way from your phone.";
      else if (window.TCE_SCOPED) meta.textContent = `${index + 1} of ${state.ideas.length} · ${status}`;
      else if (idea.active_session_id) meta.textContent = building ? status : "Continue your recording";
      else meta.remove();
      card.disabled = building;
      addRecordingFacts(card, idea);
      card.addEventListener("click", () => chooseIdea(idea));
      queue.appendChild(card);
    });
    showNextScript();
  }

  const FINISH_NEXT_MAX = 3;

  function showNextScript() {
    if (batch) { renderBatch(); return; }
    const button = $("finishNext");
    // 1-Dec (QC call): a video waiting to be finished is offered before a new script.
    const open = idea => idea.candidate_id !== state.finishedCandidate && idea.active_session_status !== "finalizing"
      && !idea.on_the_way;
    // 15-Dec (T-29305), Ziv: the box should give "a few options of what to record
    // next", not one. Up to three, in the list's own order: videos to finish first,
    // then this week's ready scripts.
    const choices = !window.TCE_SCOPED && state.finishedCandidate
      ? [...state.continueItems.filter(open), ...state.ideas.filter(open)].slice(0, FINISH_NEXT_MAX)
      : [];
    button.parentElement.querySelectorAll(".finish-next-more").forEach(extra => extra.remove());
    const next = choices[0];
    button.hidden = !next;
    if (!next) return;
    const paint = (host, idea) => {
      host.textContent = `Record next: ${idea.title}`;
      addRecordingFacts(host, idea);
      host.onclick = () => chooseIdea(idea);
    };
    paint(button, next);
    let after = button;
    for (const idea of choices.slice(1)) {
      const extra = document.createElement("button");
      extra.type = "button";
      extra.className = "finish-next finish-next-more";
      paint(extra, idea);
      after.after(extra);
      after = extra;
    }
  }

  // The normal queue covers this week's primary scripts. A named read also returns
  // one ready script outside the Week. Keep its complete native packet and hooks.
  async function growthQueue(data, read) {
    const growth = await answer(await fetch(apiV1 + "/hooks/growth", {
      credentials: "same-origin", cache: "no-store",
    }));
    const plan = growth.state;
    if (!growth.username || !Array.isArray(plan?.campaign) || !Array.isArray(growth.topics)) {
      throw new Error("The owner campaign is unavailable. Check scripts again.");
    }
    const id = JSON.stringify([plan.campaign, growthWeek]);
    let previous = batch;
    if (previous.id !== id) {
      try { previous = JSON.parse(sessionStorage.getItem(batchKey)); }
      catch { previous = null; }
    }
    const prior = previous?.id === id && Array.isArray(previous.items) ? previous.items : [];
    const topics = new Map(growth.topics.map(topic => [topic.candidate_id, topic]));
    const available = new Map((data.ideas || []).map(idea => [idea.candidate_id, idea]));
    const items = [];
    for (let n = 1; n <= 5; n++) {
      const slot = "w" + growthWeek + "-" + n;
      const cid = plan.assignments?.[slot]?.candidate_id;
      if (!cid || items.some(item => item.id === cid)) continue;
      const topic = topics.get(cid);
      const check = growth.readiness?.[slot];
      const old = prior.find(item => item?.id === cid);
      const item = { id: cid, title: topic?.title || "Lesson " + n };
      if (old?.session) {
        item.session = old.session;
        item.saved = old.saved === true;
      } else if (!check || check.candidate_id !== cid) item.reason = "Check this assignment again";
      else if (check.recordable !== true) item.reason = check.reason || "This lesson is unavailable";
      else if (!topic?.prepared || !check.packet_id || check.packet_id !== topic.packet_id) {
        item.reason = "Check the current script again";
      }
      else if (topic.used || plan.confirmed?.[slot]) item.reason = "Already scheduled or posted";
      else if (["recorded", "published"].includes(topic.status)) item.reason = "Already recorded";
      items.push(item);
    }
    const scripts = await Promise.all(items.map(async item => {
      if (item.reason || item.session) return null;
      let idea = available.get(item.id);
      if (!idea) {
        try {
          const named = await api("/recording-queue?candidate=" + encodeURIComponent(item.id), { timeoutMs: 15000 });
          idea = named.ideas?.find(row => row.candidate_id === item.id);
          // The visual library can only assign a pick to a current Week entry.
          if (idea) idea = { ...idea, outsideWeek: true };
        } catch {
          item.reason = "Check this script again";
          return null;
        }
      }
      if (!idea?.packet_id || !ideaVerdict(idea).recordable) item.reason = "Script unavailable";
      else if (idea.packet_id !== topics.get(item.id).packet_id) item.reason = "Script changed. Check again";
      else if (idea.on_the_way || idea.active_session_status === "finalizing") item.reason = "Already sending";
      if (item.reason) return null;
      item.title = idea.title;
      return idea;
    }));
    if (read !== growthRead) return;
    // The background saver may have finished while the named reads were in flight.
    for (const item of items) {
      const current = prior.find(old => old?.id === item.id);
      if (current?.session) {
        item.session = current.session;
        item.saved = current.saved === true;
      }
    }
    batch.id = id;
    batch.items = items;
    growthNote = "No lessons assigned to Instagram week " + growthWeek + " yet.";
    return scripts.filter(Boolean);
  }

  async function loadQueue() {
    const read = growthWeek ? ++growthRead : 0;
    try {
      // The list is what he has still to film. A topic named in the link ("Record
      // it again", "Start recording" in the topic room) is asked for by name, so
      // the server adds it even when he filmed it already (28-Sep review).
      const named = !growthWeek && new URLSearchParams(window.location.search).get("candidate");
      const data = await earlyOrAsk("/recording-queue" + (named ? `?candidate=${encodeURIComponent(named)}` : ""));
      const ideas = growthWeek ? await growthQueue(data, read) : data.ideas;
      if (growthWeek && read !== growthRead) return;
      state.ideas = ideas || [];
      // 1-Dec (QC call): a batch can hold videos to finish, so it keeps this list too
      // (its tabs stay hidden in a batch). Outside a batch, the first visit opens on
      // the videos to finish: they come before new scripts.
      const firstLoad = !state.queueLoaded;
      state.queueLoaded = true;
      state.continueItems = data.continue || [];
      if (firstLoad && !batch && state.continueItems.length) state.queueTab = "continue";
      state.continueLabel = data.continue_label;
      batchQueueReady = true;
      renderQueue();
      if (growthWeek && firstLoad) resumeSaves();
      $("syncState").textContent = `${state.ideas.length} ready script${state.ideas.length === 1 ? "" : "s"}`;
    } catch (error) {
      if (growthWeek && read !== growthRead) return;
      if (growthWeek) growthNote = "Could not load the Instagram batch. Check scripts again.";
      $("syncState").textContent = "Could not load scripts";
      if (batch) { batchQueueReady = false; renderBatch(); }
      showNotice(error.message);
    }
  }

  function selectedHook(idea) {
    return (idea.hook_options || []).find((hook) => hook.id === idea.selected_hook_id) || idea.hook_options?.[0];
  }

  function renderReader() {
    const idea = state.idea;
    if (!idea) return;
    const reader = $("reader");
    const items = state.mode === "points" ? idea.bullets : idea.script_phrases;
    reader.className = `reader ${state.mode}`;
    reader.replaceChildren();
    // 14-Dec: "Rehearse first" heads the words, so it is the first thing he sees
    // before a take; the bottom bar stays one Record button (T-24294). Hidden while
    // a take runs (recording.css). T-29311: only on a trend video, whose steps it
    // walks; a regular video has no practice mode.
    if (trendRehearsalCues(state.trendFormat, idea.script_phrases).length) {
      const rehearse = document.createElement("button");
      rehearse.type = "button";
      rehearse.id = "rehearseOpen";
      rehearse.className = "visual-hook-how reader-rehearse";
      rehearse.setAttribute("aria-haspopup", "dialog");
      rehearse.textContent = "Rehearse first";
      // The Aa panel closes on any pointerdown outside it; a tap meant to put it
      // away only does that, as a tap anywhere else on the words would.
      rehearse.addEventListener("pointerdown", () => {
        rehearse.dataset.closing = document.getElementById("readerSettings")?.hidden === false ? "1" : "";
      });
      rehearse.addEventListener("click", () => {
        if (rehearse.dataset.closing) { rehearse.dataset.closing = ""; return; }
        openRehearsal();
      });
      reader.appendChild(rehearse);
    }
    // The opening is the first thing he says, so in Points it is the first line,
    // not a panel taking a third of the screen. The full script already starts
    // with it (choosing an opening rewrites the first spoken phrase). When the
    // chosen opening IS the first point almost word for word - which is what
    // choosing the recommended one usually gives - the two are one line, not the
    // same sentence printed twice.
    const hook = state.mode === "points" ? selectedHook(idea) : null;
    const merged = Boolean(hook && items.length && sameLine(hook.text, items[0]));
    if (hook && !merged) reader.appendChild(openingLine(idea, hook.text, "points-opening"));
    // 25-Nov: continuing a stopped video, in the full script: the lines already
    // recorded are faded, the one to say again is marked "Start here".
    const resume = state.mode === "script" && idea.continue_upload_id
      ? Math.max(0, Number(idea.resume_index || 0) - (idea.repeat_line ? 1 : 0))
      : -1;
    items.forEach((text, index) => {
      const line = document.createElement("p");
      line.className = "reader-line";
      line.id = `${state.mode}-${index}`;
      if (resume >= 0 && index < resume) line.classList.add("already-said");
      if (resume >= 0 && index === resume) {
        line.classList.add("resume-here");
        const label = document.createElement("span");
        label.className = "reader-index";
        label.textContent = idea.repeat_line ? "Start here: say this line again" : "Start here";
        line.appendChild(label);
      }
      // Points keep their number; spoken phrases do not - "p028" was noise
      // to read past while talking.
      if (state.mode === "points") {
        if (merged && index === 0) {
          reader.appendChild(openingLine(idea, text, "points-0"));
          return;
        }
        const label = document.createElement("span");
        label.className = "reader-index";
        label.textContent = `Point ${index + 1}`;
        line.appendChild(label);
      }
      const sentences = readerSentences(text, PAGE_LANG);
      if (sentences.length > 1) {
        sentences.forEach((sentence) => {
          const span = document.createElement("span");
          span.className = "reader-sentence";
          span.textContent = sentence;
          line.appendChild(span);
        });
      } else {
        line.appendChild(document.createTextNode(text));
      }
      if(index===0 && state.mode!=="points")markTrigger(line,idea);
      reader.appendChild(line);
    });
    const tail = document.createElement("div");
    tail.className = "reader-tail";
    tail.setAttribute("aria-hidden", "true");
    reader.appendChild(tail);
    // New words: auto-scroll measures them again and carries on from where they land.
    scroller.measure = null;
    scroller.pos = null;
    const saved = Number(localStorage.getItem(`tce-reader-${idea.packet_id}-${state.mode}`) || 0);
    const start = resume >= 0 && state.continueScrolled !== idea.continue_upload_id
      ? document.getElementById(`script-${resume}`) : null;
    requestAnimationFrame(() => {
      if (start) {
        // Once per visit: after that, wherever he scrolled to is kept.
        state.continueScrolled = idea.continue_upload_id;
        reader.scrollTop = Math.max(0, start.offsetTop - reader.offsetTop - 12);
      } else reader.scrollTop = saved;
      syncScrollRail();
    });
  }

  /* Two lines are the same line when one starts with the other: the opening and
     the first point differ only by a trailing clause ("...on the phone." against
     "...on the phone after the event"). Unicode aware, so a Hebrew script is
     compared, not emptied. */
  function sameLine(a, b) {
    const flat = (text) => String(text || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
    const one = flat(a);
    const two = flat(b);
    if (!one || !two) return false;
    return one.startsWith(two) || two.startsWith(one);
  }

  function openingLine(idea, text, id) {
    const line = document.createElement("p");
    line.className = "reader-line opening";
    // Merged into point 1 it IS point 1, so it answers to that point's jump
    // button; standing on its own it needs an id of its own, not a second
    // "points-0" that would swallow the jump to the first point.
    line.id = id;
    const label = document.createElement("span");
    label.className = "reader-index";
    label.textContent = "Opening";
    line.append(label, document.createTextNode(text));
    markTrigger(line,idea);
    const recording = Boolean(state.recorder && state.recorder.state !== "inactive");
    if ((idea.hook_options || []).length >= 2 && !state.hookLock && !recording) {
      const change = document.createElement("button");
      change.type = "button";
      change.className = "hook-change opening-change";
      change.textContent = "Change";
      change.addEventListener("click", () => openHookChooser(idea));
      line.appendChild(change);
    }
    return line;
  }

  /* THE POINT NUMBERS PAGE (24-Sep): "if there are more than 5 the sixth one is
     an arrow for the next batch of points and if I click it the top number
     changes to up button". The column holds as many round buttons as fit its
     height, six at most: page one is 1..5 then a down arrow; later pages start
     with an up arrow. A short column (split screen) simply pages sooner rather
     than cutting buttons off. */
  const BEAT_SLOT = 52; // a 42px button plus its gap
  function beatSlots(rail) {
    const room = rail.clientHeight - 28;
    // n buttons take n slots less one gap.
    const fit = room > 0 ? Math.floor((room + 10) / BEAT_SLOT) : 6;
    // Under three there is no room for an arrow, a number and an arrow: a very
    // short split-screen half just scrolls its numbers (the column clips, so
    // nothing ever paints over the bar above it).
    return fit < 3 ? 0 : Math.min(6, fit);
  }
  function beatPages(count, slots) {
    if (slots < 3) return [{ start: 0, end: count, up: false, down: false }];
    // Five numbers at most, as asked; a sixth point turns the sixth slot into an arrow.
    if (count <= Math.min(slots, 5)) return [{ start: 0, end: count, up: false, down: false }];
    const pages = [];
    let start = 0;
    while (start < count) {
      const first = pages.length === 0;
      const room = first ? slots - 1 : slots - 1;
      const left = count - start;
      if (!first && left <= room) {
        pages.push({ start, end: count, up: true, down: false });
        break;
      }
      const numbers = first ? slots - 1 : slots - 2;
      pages.push({ start, end: start + numbers, up: !first, down: true });
      start += numbers;
    }
    return pages;
  }
  function arrowButton(label, direction) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "beat-button beat-arrow";
    button.setAttribute("aria-label", direction > 0 ? "Next points" : "Earlier points");
    button.textContent = label;
    button.addEventListener("click", () => {
      state.beatPage = Math.max(0, (state.beatPage || 0) + direction);
      renderBeats();
    });
    return button;
  }
  function renderBeats() {
    const rail = $("beatRail");
    const beats = state.idea ? (state.idea.beats || []) : [];
    const pages = beatPages(beats.length, beatSlots(rail));
    state.beatPage = Math.min(state.beatPage || 0, pages.length - 1);
    const page = pages[state.beatPage];
    rail.replaceChildren();
    if (page.up) rail.appendChild(arrowButton("\u2191", -1));
    for (let index = page.start; index < page.end; index += 1) {
      const beat = beats[index];
      const button = document.createElement("button");
      button.type = "button";
      button.className = "beat-button" + (index === state.currentBeat ? " is-current" : "");
      button.dataset.beat = String(index);
      button.textContent = index + 1;
      button.title = beat.label;
      button.addEventListener("click", () => jumpToBeat(beat, index));
      rail.appendChild(button);
    }
    if (page.down) rail.appendChild(arrowButton("\u2193", 1));
  }

  // The line a point starts on, in whichever tab is open.
  function beatLine(beat) {
    const target = state.mode === "points" ? beat.bullet_index : Math.max(0, Number(beat.start_phrase_id?.slice(1)) - 1);
    return $(`${state.mode}-${target}`);
  }

  function markCurrentBeat(index) {
    state.currentBeat = index;
    [...$("beatRail").querySelectorAll("[data-beat]")].forEach((button) => {
      button.classList.toggle("is-current", Number(button.dataset.beat) === index);
    });
  }

  function jumpToBeat(beat, index) {
    markCurrentBeat(index);
    const line = beatLine(beat);
    if (line) {
      // Auto-scroll lets the jump land, then carries on from the new place.
      holdAutoScroll(800);
      line.scrollIntoView({ block: "start", behavior: "smooth" });
      line.classList.add("is-focus");
      setTimeout(() => line.classList.remove("is-focus"), 1200);
    }
  }

  function readerPreference() {
    try { return localStorage.getItem("tce-reader-preference" + pathPrefix); }
    catch { return null; }
  }

  function preferMode(mode) {
    try { localStorage.setItem("tce-reader-preference" + pathPrefix, mode); }
    catch { /* storage may be disabled */ }
    setMode(mode);
  }

  function setMode(mode) {
    state.mode = mode;
    $("pointsTab").classList.toggle("is-active", mode === "points");
    $("scriptTab").classList.toggle("is-active", mode === "script");
    $("pointsTab").setAttribute("aria-selected", String(mode === "points"));
    $("scriptTab").setAttribute("aria-selected", String(mode === "script"));
    renderReader();
    // Each tab has its own auto-scroll switch.
    paintAutoScroll();
    kickAutoScroll();
  }

  // Several things want the take set open at once (the hook step handing over, the
  // reader, the record button). Without one shared promise they each POST and the
  // second one collides on the take-set key.
  function ensureSession() {
    // Never a take set on a version the scan flagged (the server refuses it too).
    const verdict = ideaVerdict(state.idea);
    if (!verdict.recordable) return Promise.reject(new Error(verdict.summary));
    // 25-Nov: the take set for the rest of a stopped video is its own, never a plain
    // take of the same script (and the other way round).
    const continues = state.idea.continue_upload_id || null;
    const forKey = `${state.idea.packet_id}:${continues || ""}`;
    if (state.session && state.session.packet_id === state.idea.packet_id
        && (state.session.continues_upload_id || null) === continues) {
      return Promise.resolve(state.session);
    }
    if (!state.sessionPending || state.sessionPendingFor !== forKey) {
      state.sessionPendingFor = forKey;
      state.sessionPending = openSession().finally(() => { state.sessionPending = null; });
    }
    return state.sessionPending;
  }

  async function openSession() {
    if (state.idea.active_session_id) {
      const data = await api(`/recording-sessions/${state.idea.active_session_id}`);
      state.session = data.session;
    } else {
      const data = await api("/recording-sessions", {
        method: "POST",
        body: JSON.stringify({
          candidate_id: state.idea.candidate_id,
          packet_id: state.idea.packet_id,
          continues_upload_id: state.idea.continue_upload_id || null,
          device_meta: {
            user_agent: navigator.userAgent.slice(0, 300),
            viewport: `${innerWidth}x${innerHeight}`,
            orientation: screen.orientation?.type || "",
            camera: state.cameraReport || null,
          },
        }),
      });
      state.session = data.session;
      state.idea.active_session_id = state.session.id;
    }
    updateSessionLabels();
    return state.session;
  }

  function renderHookPanel(idea, lockNote = "") {
    const hook = selectedHook(idea);
    const panel = $("hookPanel");
    panel.replaceChildren();
    state.hookLock = lockNote;
    // The opening now lives in the reader as its first line (renderReader), so
    // this panel only speaks when the opening is locked and he needs to know why.
    panel.hidden = !hook || !lockNote;
    if (!hook || !lockNote) return;
    const line = document.createElement("div");
    line.className = "hook-line";
    const strong = document.createElement("strong");
    strong.textContent = hook.text;
    const question = document.createElement("span");
    question.className = "hook-line-question";
    question.textContent = hook.question;
    line.append(strong, question);
    if (lockNote) {
      const note = document.createElement("span");
      note.className = "hook-lock";
      note.textContent = lockNote;
      line.appendChild(note);
    }
    panel.appendChild(line);
    // The choice is made once. After that it is one line, and Change brings the
    // options back - so the camera and the script share the screen instead.
    const options = (idea.hook_options || []).length;
    if (options >= 2 && !lockNote) {
      const change = document.createElement("button");
      change.type = "button";
      change.className = "hook-change";
      change.textContent = "Change";
      change.addEventListener("click", () => openHookChooser(idea));
      panel.appendChild(change);
    }
  }

  function hookChosenKey(idea) {
    return `tce-hook-chosen-${idea.candidate_id}-v${idea.packet_version}`;
  }

  function markHookChosen(idea) {
    try { localStorage.setItem(hookChosenKey(idea), "1"); } catch { /* private mode */ }
  }

  function hookAlreadyChosen(idea) {
    try { return localStorage.getItem(hookChosenKey(idea)) === "1"; } catch { return false; }
  }

  function openHookChooser(idea) {
    const model = hookChooserModel(idea, {
      sessionStatus: state.session?.status,
      clipCount: boundClipCount(),
      recorderActive: Boolean(state.recorder && state.recorder.state !== "inactive"),
    });
    if (!model.show) {
      showNotice(model.reason || "The opening cannot be changed for this take set.");
      return;
    }
    renderHookChooser(model);
  }

  function renderHookOptions(list, model, onChoose, labels = {}) {
    list.replaceChildren();
    // The recommended opening is always the first card (his own pick or line
    // included, T-27344); the rest keep their order.
    const ordered = [...model.options].sort((a, b) => Number(b.recommended) - Number(a.recommended));
    const compact = list === $("hookViewOptions");
    const alternatives = document.createElement("details");
    alternatives.className = "hook-alternatives";
    const summary = document.createElement("summary");
    summary.textContent = "Other openings or write my own";
    alternatives.append(summary);
    ordered.forEach((option) => {
      const card = document.createElement("article");
      card.className = `hook-option${option.current ? " is-current" : ""}`;
      card.dataset.hookId = option.id;
      const rank = document.createElement("div");
      rank.className = "hook-rank";
      const own = option.own ? "your opening" : "your pick";
      rank.textContent = (option.style ? option.style + " / " : "") + (option.recommended ? (option.ownPick ? `Recommended · ${own}` : "Recommended") : (option.own ? "Your opening" : `Option ${option.rank}`)) + (option.current ? " · current opening" : "");
      const text = document.createElement("p");
      text.className = "hook-text";
      text.textContent = option.text;
      const question = document.createElement("p");
      question.className = "hook-detail";
      question.textContent = `Viewer question: ${option.question}`;
      const why = document.createElement("p");
      why.className = "hook-detail hook-why";
      why.textContent = `Why (private): ${option.rationale}`;
      const use = document.createElement("button");
      use.type = "button";
      use.className = "hook-use";
      use.textContent = option.current ? (labels.recordLabel || "Keep this opening") : "Use this opening";
      if (option.current && labels.recordLabel) use.classList.add("hook-record");
      use.addEventListener("click", () => onChoose(option.id));
      card.append(rank, text);
      if (!option.own) {
        const reason = document.createElement("details");
        reason.className = "hook-reason";
        const summary = document.createElement("summary");
        summary.textContent = "Why this opening";
        reason.append(summary, question, why);
        card.append(reason);
      }
      card.append(use);
      if (compact && option.recommended && option.current) {
        use.textContent = state.hookOffer ? "Read with this visual" : "Open my script";
      }
      if (compact && !option.recommended) alternatives.append(card);
      else list.appendChild(card);
    });
    if (compact) {
      alternatives.append(ownHookBox());
      list.appendChild(alternatives);
    } else {
      list.appendChild(ownHookBox());
    }
  }

  /* T-27344 (Ziv, 3-Dec call): "you show me the recommended hook, and then you
     allow me to change it or define it." Under the suggested openings, his own
     line: saved on the list at once, then the whole script is written to follow
     from it, exactly like picking one of the others. */
  function ownHookBox() {
    const box = document.createElement("div");
    box.className = "hook-own";
    const label = document.createElement("label");
    label.className = "hook-own-label";
    label.textContent = "Or write your own opening";
    const input = document.createElement("textarea");
    input.className = "hook-own-input";
    input.rows = 2;
    input.maxLength = 280;
    input.placeholder = "The first line you will say on camera";
    input.id = `hookOwn-${++ownHookBox.count}`;
    label.htmlFor = input.id;
    const use = document.createElement("button");
    use.type = "button";
    use.className = "hook-own-use";
    use.textContent = "Use my opening";
    use.disabled = true;
    input.addEventListener("input", () => { use.disabled = !input.value.trim(); });
    const note = document.createElement("p");
    note.className = "hook-own-state";
    note.setAttribute("role", "status");
    note.setAttribute("aria-live", "polite");
    use.addEventListener("click", () => applyOwnHook(input.value, box));
    box.append(label, input, use, note);
    return box;
  }
  ownHookBox.count = 0;

  function ownHookSay(box, text) {
    const note = box?.querySelector(".hook-own-state");
    if (note) note.textContent = text;
    const use = box?.querySelector(".hook-own-use");
    if (use) use.classList.toggle("is-writing", Boolean(text) && use.disabled);
  }

  // The lists on screen, painted again for `idea` (his line added to them).
  function repaintOpenings(idea) {
    const model = hookChooserModel(idea, { clipCount: 0 });
    if (!$("hookView").hidden) showHookStep(idea, model);
    if (!$("hookChooser").hidden) {
      if (state.chooserAsksBeforeRecord) askOpeningBeforeRecord();
      else renderHookChooser(model);
    }
  }

  function lockOpeningChoices() {
    const enabled = [...document.querySelectorAll(
      "#hookOptions button:enabled, #hookView button:enabled, #hookOfferSheet button:enabled",
    )];
    enabled.forEach(button => { button.disabled = true; });
    return enabled;
  }

  function unlockOpeningChoices(buttons) {
    buttons.forEach(button => { button.disabled = false; });
  }

  async function applyOwnHook(text, box) {
    const idea = state.idea;
    const line = String(text || "").trim();
    if (!idea || !line) return;
    const buttons = lockOpeningChoices();
    box.querySelector(".hook-own-input").readOnly = true;
    ownHookSay(box, "Saving your opening");
    let next = idea;
    try {
      const response = await fetch(`${apiV1}/editorial/packets/${idea.packet_id}/own-hook`, {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: line }),
      });
      let data = await response.json().catch(() => ({}));
      if (state.idea !== idea) return;
      if (!response.ok) {
        const detail = data.detail;
        // His line can be saved while its script could not be written: it is on
        // the list to pick later, and the opening in use did not move.
        if (detail && typeof detail === "object" && detail.packet) {
          next = packetToIdea(idea, detail.packet);
          state.ideas = rebindIdeas(state.ideas, next);
          state.idea = next;
          renderQueue();
        }
        const words = typeof detail === "string" ? detail : detail?.message;
        throw new Error(words || `Request failed with ${response.status}`);
      }
      if (response.status === 202) {
        // Saved; its whole script is being written on the new version.
        next = packetToIdea(idea, data.packet);
        state.ideas = rebindIdeas(state.ideas, next);
        state.idea = next;
        renderQueue();
        data = await waitForHookScript(next, (words) => ownHookSay(box, words));
        if (state.idea !== next) return;
      }
      next = packetToIdea(idea, data);
      state.ideas = rebindIdeas(state.ideas, next);
      state.idea = next;
      renderQueue();
      state.session = null;
      ownHookSay(box, "");
      const verdict = ideaVerdict(next);
      if (!verdict.recordable) {
        showFlagged(next, verdict);
        return;
      }
      renderBeats();
      setMode(state.mode);
      showNotice(`Your opening is in. Packet version ${next.packet_version} is bound to this take set.`, 6000);
      state.openingConfirmed = true;
      closeHookChooser();
      await ensureSession();
    } catch (error) {
      if (state.idea !== next) return;
      if (next !== idea) repaintOpenings(next);
      // Painted again or not, the box on screen keeps his words and says why.
      const shown = [...document.querySelectorAll(".hook-own")].find((el) => !el.closest("[hidden]")) || box;
      const alternatives = shown.closest("details");
      if (alternatives) alternatives.open = true;
      const input = shown.querySelector(".hook-own-input");
      input.readOnly = false;
      if (!input.value) input.value = line;
      shown.querySelector(".hook-own-use").disabled = false;
      ownHookSay(shown, error.message);
    } finally {
      unlockOpeningChoices(buttons);
    }
  }

  function renderHookChooser(model) {
    state.chooserAsksBeforeRecord = false;
    renderHookOptions($("hookOptions"), model, (hookId) => applyHookChoice(hookId));
    $("hookChooserTitle").textContent = "Choose the opening";
    $("hookChooserHint").textContent = HOOK_HINT;
    $("hookPanel").hidden = true;
    $("hookChooser").hidden = false;
  }

  async function askForMoreOpenings() {
    const idea = state.idea;
    if (!idea) return;
    const button = $("moreHooksButton");
    const label = $("moreHooksState");
    button.disabled = true;
    label.textContent = "Asked. They are being written now; this can take a few minutes.";
    try {
      const response = await fetch(`${apiV1}/editorial/packets/${idea.packet_id}/more-hooks`, {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || `Request failed with ${response.status}`);
      pollMoreOpenings(idea);
    } catch (error) {
      label.textContent = error.message;
      button.disabled = false;
    }
  }

  // The job queues behind whatever the worker is already doing, so the page
  // says where it stands instead of holding a connection open and looking dead.
  async function pollMoreOpenings(idea, attempt = 0) {
    const label = $("moreHooksState");
    const button = $("moreHooksButton");
    try {
      const response = await fetch(`${apiV1}/editorial/packets/${idea.packet_id}/more-hooks-status`, { credentials: "same-origin" });
      const data = await response.json().catch(() => ({}));
      if (state.idea !== idea || $("hookView").hidden) return;
      const activity = data.current_activity || "Working";
      if (data.state === "done") {
        const packet = data.result?.packet;
        if (packet) {
          const next = packetToIdea(idea, packet);
          state.ideas = rebindIdeas(state.ideas, next);
          state.idea = next;
          renderQueue();
          // The new version is scanned on its own and can come back a draft.
          const verdict = ideaVerdict(next);
          if (!verdict.recordable) {
            showFlagged(next, verdict);
          } else {
            const model = hookChooserModel(next, { clipCount: 0 });
            renderHookOptions($("hookViewOptions"), model, (hookId) => {
              markHookChosen(next);
              applyHookChoice(hookId);
            });
          }
        }
        label.textContent = data.detail || "More openings are ready.";
        button.disabled = false;
        return;
      }
      if (data.state === "failed" || data.state === "idle") {
        label.textContent = data.detail || activity;
        button.disabled = false;
        return;
      }
      const waited = attempt * 5;
      label.textContent = waited > 20 ? `${activity} (${waited}s so far)` : activity;
      if (attempt > 120) {
        label.textContent = `${activity}. Still queued after ten minutes; it will finish on its own, check back.`;
        button.disabled = false;
        return;
      }
      setTimeout(() => pollMoreOpenings(idea, attempt + 1), 5000);
    } catch (error) {
      label.textContent = `Lost contact while waiting: ${error.message}`;
      button.disabled = false;
    }
  }

  function closeHookChooser() {
    $("hookChooser").hidden = true;
    if (!$("hookView").hidden && state.idea) {
      enterStudio(state.idea);
      return;
    }
    if (state.idea) renderHookPanel(state.idea);
  }

  // A recommended visual already works with the current words. Recheck it on
  // the server, rather than silently rewriting a line the owner has just read.
  async function acceptPreparedVisual(idea, offer) {
    const status = $("hookViewVisualState");
    status.textContent = "Preparing the visual for these words…";
    await pickHook(offer.id, {
      candidate_id: idea.candidate_id, keep_packet_id: idea.packet_id, ...offeredInputs(idea, offer.id),
    }, status);
    if (state.idea !== idea) return;
    const data = await throughRestart(() => api(`/recording-queue?candidate=${encodeURIComponent(idea.candidate_id)}`));
    const fresh = data.ideas?.find(row => row.candidate_id === idea.candidate_id);
    if (state.idea !== idea) return;
    if (!fresh || fresh.packet_id !== idea.packet_id || fresh.visual_hooks?.[0]?.id !== offer.id) {
      throw new Error("This script or visual changed. Reload before recording.");
    }
    Object.assign(idea, fresh);
    state.ideas = rebindIdeas(state.ideas, idea);
    refreshBatchOffers(data.ideas);
    state.hookOffer = null;
    status.textContent = "";
  }

  // A pick changes which visual is recommended on the next video. The queue
  // we just read includes those offers. Leave explicit choices and scripts alone.
  function refreshBatchOffers(rows) {
    if (!batch) return;
    for (const item of batch.items) {
      if (item.saved || item.session || item.continue) continue;
      const idea = state.ideas.find(row => batchMatch(item, row));
      if (!idea?.visual_hook_offer || idea === state.idea || idea.visual_hooks?.length
          || idea.no_visual_hook || idea.active_session_id) continue;
      const fresh = rows.find(row => batchMatch(item, row) && row.packet_id === idea.packet_id);
      if (!fresh) continue;
      idea.visual_hook_offer = fresh.visual_hook_offer || null;
      if (fresh.visual_hooks?.length) idea.visual_hooks = fresh.visual_hooks;
      if (fresh.no_visual_hook) idea.no_visual_hook = true;
    }
  }

  async function applyHookChoice(hookId) {
    const idea = state.idea;
    if (!idea) return;
    markHookChosen(idea);
    // Both lists: a second tap on the step's list sent a second choice for the
    // version the first one had just replaced.
    const buttons = lockOpeningChoices();
    try {
      let next = idea;
      const currentId = idea.selected_hook_id || idea.hook_options?.[0]?.id;
      document.querySelectorAll(".hook-option .hook-note").forEach((note) => note.remove());
      if (hookId === currentId && state.hookOffer && !$("hookView").hidden
          && hookChooserModel(idea).options.some(item => item.id === hookId && item.recommended)) {
        await acceptPreparedVisual(idea, state.hookOffer);
        if (state.idea !== idea) return;
      }
      if (hookId !== currentId) {
        hookProgress("Switching to this opening and its whole script", hookId);
        const response = await fetch(`${apiV1}/editorial/packets/${idea.packet_id}/choose-hook`, {
          method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ hook_id: hookId }),
        });
        let data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || `Request failed with ${response.status}`);
        // 202: the whole script for this opening is being written. The recorder
        // stays shut until it is there; the old script never shows under it.
        if (response.status === 202) data = await waitForHookScript(idea);
        if (state.idea !== idea) return;
        next = packetToIdea(idea, data);
        state.ideas = rebindIdeas(state.ideas, next);
        state.idea = next;
        renderQueue();
        // The draft session (if any) belongs to the previous version; the new
        // version gets its own take set the moment it is needed.
        state.session = null;
      }
      // The new version was scanned on its own (28-Sep review). A flagged one is
      // not recorded: he stays on the choice, told which line and why.
      const verdict = ideaVerdict(next);
      if (!verdict.recordable) {
        showFlagged(next, verdict);
        return;
      }
      if (next !== idea) {
        renderBeats();
        setMode(state.mode);
        showNotice(`Opening changed. Packet version ${next.packet_version} is bound to this take set.`, 6000);
      }
      hookProgress("");
      // He just answered the opening question: his next Record press records.
      state.openingConfirmed = true;
      closeHookChooser();
      await ensureSession();
    } catch (error) {
      if (state.idea !== idea && state.idea?.candidate_id !== idea.candidate_id) return;
      // Said on the opening he tapped, where his thumb is, never as a toast over
      // the cards (T-24293). The opening did not change.
      hookProgress("");
      hookNote(hookId, error.message);
      $("hookChooserHint").textContent = error.message;
      const note = $("moreHooksState");
      if (note && !$("hookView").hidden) {
        note.textContent = error.message;
        $("hookViewVisualState").textContent = error.message;
      }
    } finally {
      unlockOpeningChoices(buttons);
    }
  }

  function hookButtons(hookId) {
    return [...document.querySelectorAll(".hook-option")]
      .filter((card) => card.dataset.hookId === hookId)
      .map((card) => card.querySelector(".hook-use"))
      .filter(Boolean);
  }

  // One plain line ON the button he pressed, so a pick never looks frozen.
  function hookProgress(text, hookId = hookProgress.hookId) {
    hookProgress.hookId = hookId;
    $("hookChooserHint").textContent = text || HOOK_HINT;
    for (const button of hookButtons(hookId || "")) {
      if (!button.dataset.label) button.dataset.label = button.textContent;
      button.textContent = text || button.dataset.label;
      button.classList.toggle("is-writing", Boolean(text));
      button.setAttribute("aria-live", "polite");
    }
  }

  function hookNote(hookId, text) {
    document.querySelectorAll(".hook-option .hook-note").forEach((note) => note.remove());
    for (const button of hookButtons(hookId)) {
      const note = document.createElement("p");
      note.className = "hook-note";
      note.setAttribute("role", "status");
      note.textContent = text;
      button.insertAdjacentElement("afterend", note);
      if (!note.closest("[hidden]")) note.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }

  async function waitForHookScript(idea, say = hookProgress) {
    const started = Date.now();
    for (;;) {
      const seconds = Math.round((Date.now() - started) / 1000);
      say(seconds < 5
        ? "Writing the whole script for this opening"
        : `Writing its whole script (${seconds}s so far)`);
      await new Promise((resolve) => setTimeout(resolve, 3000));
      const response = await fetch(`${apiV1}/editorial/packets/${idea.packet_id}/choose-hook-status`, { credentials: "same-origin" });
      const data = await response.json().catch(() => ({}));
      if (data.state === "done" && data.result?.packet) return data.result.packet;
      if (data.state === "failed" || data.state === "idle") {
        throw new Error(data.detail || "The opening was not changed. Try again in a minute.");
      }
      if (Date.now() - started > 10 * 60 * 1000) {
        throw new Error("Still writing after ten minutes, so the opening was not changed yet. Pick it again in a few minutes.");
      }
    }
  }

  async function openIdea(idea) {
    state.idea = idea;
    state.session = null;
    state.openingConfirmed = false;
    try {
      // An existing take set is already bound to this packet version; read it
      // before deciding whether the opening may still change.
      if (idea.active_session_id) await ensureSession();
    } catch (error) {
      showNotice(error.message);
    }
    const model = hookChooserModel(idea, {
      sessionStatus: state.session?.status,
      clipCount: boundClipCount(),
      recorderActive: Boolean(state.recorder && state.recorder.state !== "inactive"),
    });
    /* T-27290 (3-Dec): every video asks its opening, the batch's second one
       too; nothing on the phone remembers an earlier answer. A take set that
       already holds a clip keeps its opening and opens straight in the studio. */
    if (model.show) {
      showHookStep(idea, model);
      return;
    }
    enterStudio(idea, model.locked ? model.reason : "");
  }

  function showHookStep(idea, model) {
    $("queueView").hidden = true;
    $("studioView").hidden = true;
    $("hookView").hidden = false;
    setStudioMode(false);
    $("hookViewIdea").textContent = idea.title;
    $("hookViewFlags").hidden = true;
    window.scrollTo(0, 0);
    $("moreHooksState").textContent = "";
    $("moreHooksButton").disabled = false;
    paintHookViewOffer(idea);
    renderHookOptions($("hookViewOptions"), model, (hookId) => {
      markHookChosen(idea);
      applyHookChoice(hookId);
    });
  }

  /* The version he just made cannot be recorded: back to the choice (out of the
     studio if he chose there), on that version's openings, with the flagged lines
     in his words and the script one tap away. No take set is opened. */
  function showFlagged(idea, verdict) {
    state.session = null;
    $("hookChooser").hidden = true;
    showHookStep(idea, hookChooserModel(idea, { clipCount: 0 }));
    const box = $("hookViewFlags");
    const head = document.createElement("strong");
    head.textContent = verdict.summary;
    box.replaceChildren(head);
    if (verdict.lines.length) {
      const list = document.createElement("ul");
      verdict.lines.forEach((text) => {
        const item = document.createElement("li");
        item.textContent = text;
        list.appendChild(item);
      });
      box.appendChild(list);
    }
    const next = document.createElement("p");
    next.textContent = "Choose another opening, or fix the line in the script first.";
    const link = document.createElement("a");
    link.href = `${pathPrefix}/scripts/${encodeURIComponent(idea.packet_id)}`;
    link.textContent = "Open the script";
    box.append(next, link);
    box.hidden = false;
    box.scrollIntoView({ block: "start" });
  }

  async function enterStudio(idea, lockNote = "") {
    $("openingPreviewClip").pause();
    $("queueView").hidden = true;
    $("hookView").hidden = true;
    $("studioView").hidden = false;
    setStudioMode(true);
    // Finish leaves with the press that sends a take set; the next one has its own.
    if (!state.finishing) $("finishSessionButton").hidden = false;
    paintControls();
    $("scriptTitle").textContent = idea.title;
    // 25-Nov: the rest of a stopped video. The full script, the line to say again
    // marked, so he picks up where he left off.
    $("bigIdea").textContent = idea.continue_upload_id
      ? (idea.repeat_line
        ? `Finishing this video. Start by saying "${idea.repeat_line}" again, then record the rest.`
        : "Finishing this video. Start from the top of the script.")
      : idea.big_idea;
    if (idea.full_retake) $("bigIdea").textContent = "Full retake. Record the complete script from the top.";
    if (idea.continuity_note) $("bigIdea").textContent += " Match the original: " + idea.continuity_note;
    $("hookChooser").hidden = true;
    renderHookPanel(idea, lockNote);
    paintVisualHook(idea);
    paintTrendFormat(idea);
    // A different idea starts its numbers from the first page, nothing marked,
    // and its clock at zero.
    if (!state.recorder || state.recorder.state === "inactive") resetTimer();
    state.beatPage = 0;
    state.currentBeat = null;
    renderBeats();
    // The Hebrew studio opens on its labeled points unless the reader chose a tab.
    // Script-only ideas and continued recordings still use the full script.
    setMode(initialReaderMode(idea, readerPreference() ?? (PAGE_LANG === "he" ? "points" : null)));
    updateSessionLabels();
    try {
      // The camera first, so what it actually gave is written into the take set:
      // a phone that has no portrait mode can only be diagnosed from its own data.
      await ensureMedia();
      await ensureSession();
    } catch (error) {
      showNotice(error.message);
    }
  }

  function chooseIdea(idea) {
    if (batch) {
      const index = batch.items.findIndex(item => batchMatch(item, idea));
      if (index >= 0) $("studioName").textContent = `Video ${index + 1} of ${batch.items.length}`;
    }
    if (state.idea?.packet_id === idea.packet_id
        && (state.idea?.continue_upload_id || null) === (idea.continue_upload_id || null)) { openIdea(idea); return; }
    if (state.recorder && state.recorder.state !== "inactive") {
      state.pendingIdea = idea;
      $("switchDialog").showModal();
      return;
    }
    openIdea(idea);
  }

  /* "a few times today the video turned black and I had to re run it" (24-Sep).
     Android switches the camera off when the screen locks, another app takes it,
     or a call comes in. The 9:16 crop records a canvas, and a canvas stream never
     ends on its own, so `state.stream.active` stayed true over a dead camera: the
     studio never reopened it and only a reload brought the picture back. What
     counts is the CAMERA's own track. */
  function cameraLive() {
    return Boolean(state.rawStream?.getVideoTracks().some((track) => track.readyState === "live"));
  }

  function releaseMedia() {
    state.portraitStopped = true;
    cancelAnimationFrame(state.portraitFrame);
    [state.rawStream, state.stream].forEach((stream) => stream?.getTracks().forEach((track) => track.stop()));
    state.rawStream = null;
    state.stream = null;
    state.cameraSource = null;
  }

  // One opening at a time: Record pressed while the camera is coming back waits
  // for that reopen instead of asking Android for a second camera it refuses.
  function ensureMedia() {
    if (state.stream?.active && cameraLive()) return Promise.resolve(state.stream);
    if (!state.mediaPending) {
      state.mediaPending = openMedia().finally(() => { state.mediaPending = null; });
    }
    return state.mediaPending;
  }

  async function openMedia() {
    if (state.stream) releaseMedia();
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder || !supportedMime) {
      throw new Error("This browser cannot record camera video with audio.");
    }
    const camera = await openCamera();
    state.rawStream = camera.stream;
    if (!state.rawStream.getAudioTracks().some((track) => track.enabled)) throw new Error("The recording has no active microphone track.");
    state.stream = portraitStream(camera);
    state.cameraSource = camera.element;
    state.rawStream.getVideoTracks().forEach((track) => {
      track.addEventListener("ended", () => { if (state.rawStream === camera.stream) cameraLost(); });
    });
    $("camera").srcObject = state.stream;
    await $("camera").play();
    $("cameraEmpty").hidden = true;
    return state.stream;
  }

  /* The camera died under the studio. Anything being recorded is kept as its
     own clip (a recorder cannot switch cameras mid-file, and recording on would
     only record black), and the picture comes back by itself - now if the page
     is on screen, else the moment he returns to it. */
  function cameraSending() {
    return Boolean(state.rawStream?.getVideoTracks().some((track) => track.readyState === "live" && !track.muted));
  }

  let reopening = null;
  async function cameraLost({ force = false } = {}) {
    if (state.recorder && state.recorder.state !== "inactive" && !state.finalizing.size) {
      // Stopped on the phone now; its pieces keep uploading, and Finish waits for them.
      await finishClip({ waitForServer: false }).catch(() => {});
      showNotice("The phone switched the camera off. What you recorded is kept - press Record to go on.", 8000);
    }
    await reviveCamera({ force });
  }

  function reviveCamera({ force = false } = {}) {
    if (document.hidden || $("studioView").hidden) return Promise.resolve();
    // Never pull the camera out from under a clip that is still being ended.
    if (force && !state.recorder && !state.mediaPending) releaseMedia();
    if (cameraLive()) {
      // Alive but paused while the page was hidden: a paused source paints the
      // same frame forever.
      state.cameraSource?.play().catch(() => {});
      $("camera").play().catch(() => {});
      return Promise.resolve();
    }
    if (!reopening) {
      reopening = ensureMedia()
        .catch((error) => showNotice(`The camera did not come back: ${error.message}`, 7000))
        .finally(() => { reopening = null; });
    }
    return reopening;
  }

  /* Ask the phone for a real portrait camera before settling for cropping one.
     A cropped 16:9 frame is the worst of both: Chrome has already thrown away the
     top and bottom to make it wide, and cropping the sides to 9:16 then throws
     away two thirds of what is left, which is why he saw himself "zoomed in A
     LOT". So: portrait modes first (nothing is cropped at all if one works), then
     the TALLEST frame on offer - 4:3 keeps far more of him than 16:9 - and the
     crop takes its full height. Each attempt that comes back landscape is stopped
     before the next, so the camera light never stacks up. */
  /* 19-Nov-2026: the 4:3 mode at 1920x1440, before the sensor's largest. Chrome on Android
     reads the size the sensor's way round, so it comes back as a PORTRAIT 1440x1920 (real
     front camera of a Galaxy S25 Ultra; asked as 1440x1920 it comes back landscape). Cropped
     to 9:16 that is exactly 1080x1920: the same framing and the same file as the 3000x4000
     mode, from a quarter of the pixels, and a mode the camera runs at up to 60 a second where
     3000x4000 is held to 30 and every frame is redrawn at 12 megapixels. His walks from that
     mode came out at 13 to 25 pictures a second. Taken only when it is that tall. */
  const FULL_HD_4_3 = { width: { ideal: 1920 }, height: { ideal: 1440 }, aspectRatio: { ideal: 4 / 3 } };
  const CAMERA_ATTEMPTS = [
    { width: { exact: 1080 }, height: { exact: 1920 } },
    { width: { exact: 720 }, height: { exact: 1280 } },
    { aspectRatio: { exact: 9 / 16 } },
    FULL_HD_4_3,
    // No portrait mode: take the most vertical field of view there is, to crop.
    // The sensor's largest 4:3 mode first (his reports 3056x2296): cropped to
    // 9:16 at its full height that is more than 1080x1920, so the file comes out
    // at full HD vertical instead of 810x1440 from the 1920x1440 mode.
    { width: { ideal: 4096 }, height: { ideal: 3072 }, aspectRatio: { ideal: 4 / 3 } },
    { width: { ideal: 1440 }, height: { ideal: 1920 }, aspectRatio: { ideal: 3 / 4 } },
    { width: { ideal: 1080 }, height: { ideal: 1440 }, aspectRatio: { ideal: 3 / 4 } },
    { width: { ideal: 1080 }, height: { ideal: 1920 } },
  ];

  /* The size a track reports the instant it opens is not the size of its frames.
     Android reported nothing at all on 22-Sep, so `height >= width` was 0 >= 0,
     the frames were called portrait and the crop was skipped: the take came back
     2288x1716, landscape, after the fix was already live. The only number worth
     believing is the one a <video> element gives once it has real frames, so
     every attempt is measured that way and the element is kept for the canvas. */
  function measure(stream) {
    const element = document.createElement("video");
    element.playsInline = true;
    element.muted = true;
    element.srcObject = stream;
    element.play().catch(() => { /* metadata still arrives */ });
    return new Promise((resolve) => {
      const done = () => resolve({
        stream, element, width: element.videoWidth || 0, height: element.videoHeight || 0,
      });
      if (element.videoWidth) { done(); return; }
      element.addEventListener("loadedmetadata", done, { once: true });
      // Never hang the studio on a camera that says nothing: 0x0 falls through
      // to the next attempt, and a 0x0 last resort is passed through uncropped.
      setTimeout(done, 2500);
    });
  }

  /* 🚨 ONE CAMERA AT A TIME. Android opens the camera once: the ladder used to
     keep its best stream so far open while trying the next attempt, so every
     attempt after the first landscape answer failed with NotReadableError - on
     his phone the 720x1280 and exact-9:16 portrait modes were never tried at all
     (camera report, 22-Sep). Each attempt is now measured and CLOSED, and only the
     winner is opened again at the end. */
  /* 23-Nov-2026 (wait-less F12): the rung of the ladder this device's camera took last time is
     asked for first, so the camera opens in one ask instead of walking the ladder again. One
     record for the studio, Record without a script and the Book (the same ladder in each). It is
     kept only for this ladder, this browser and this camera, and used only when the same camera
     answers at the same size; anything else, or no storage (private browsing), walks the whole
     ladder as before. */
  const CAMERA_PICK = "tce-camera-pick";
  function ladderKey() {
    const text = `${JSON.stringify(CAMERA_ATTEMPTS)}|${navigator.userAgent}`;
    let hash = 0;
    for (let i = 0; i < text.length; i += 1) hash = (Math.imul(hash, 31) + text.charCodeAt(i)) | 0;
    return String(hash);
  }
  const cameraOf = (opened) => { try { return opened.stream.getVideoTracks()[0].getSettings().deviceId || ""; } catch (_) { return ""; } };
  function keepCamera(attempt, opened) {
    const camera = cameraOf(opened);
    const index = CAMERA_ATTEMPTS.indexOf(attempt);
    if (!camera || index < 0 || !opened.width || !opened.height) return;
    try {
      localStorage.setItem(CAMERA_PICK, JSON.stringify({ ladder: ladderKey(), index, camera, size: `${opened.width}x${opened.height}` }));
    } catch (_) { /* private browsing: the whole ladder next time */ }
  }
  async function rememberedCamera(open, close) {
    let pick = null;
    try { pick = JSON.parse(localStorage.getItem(CAMERA_PICK) || "null"); } catch (_) { return null; }
    if (!pick || pick.ladder !== ladderKey() || !Number.isInteger(pick.index) || !CAMERA_ATTEMPTS[pick.index]) return null;
    let opened = null;
    try { opened = await open(CAMERA_ATTEMPTS[pick.index]); } catch (_) { return null; }
    if (cameraOf(opened) === pick.camera && `${opened.width}x${opened.height}` === pick.size) return opened;
    close(opened);
    try { localStorage.removeItem(CAMERA_PICK); } catch (_) { /* private browsing */ }
    return null;
  }

  async function openCamera() {
    // 29-Sep, his pick: no echo cancellation. Nothing plays from the speaker while he
    // records, and on Android it put the mic in call mode, which cut it to digital
    // silence between words (53 % of the 28-Sep walk). Noise suppression stays for wind.
    const audio = { echoCancellation: false, noiseSuppression: true };
    const open = (attempt) => navigator.mediaDevices.getUserMedia({
      video: { facingMode: "user", ...attempt }, audio,
    }).then(measure);
    const stop = (opened) => opened.stream.getTracks().forEach((track) => track.stop());
    const remembered = await rememberedCamera(open, stop);
    if (remembered) {
      state.cameraReport = { chose: `${remembered.width}x${remembered.height}`, portrait: remembered.height >= remembered.width,
        tried: [], remembered: true };
      return describe(remembered);
    }
    const tried = [];
    let best = null;
    for (const attempt of CAMERA_ATTEMPTS) {
      let opened = null;
      try {
        opened = await open(attempt);
      } catch (error) {
        tried.push({ attempt, error: error.name });
        continue;
      }
      tried.push({ attempt, got: `${opened.width}x${opened.height}` });
      const portrait = opened.width && opened.height && opened.height >= opened.width;
      if (portrait && attempt === FULL_HD_4_3 && opened.height < 1920) {
        // A smaller portrait 4:3 would crop to less than full HD: the next attempts do better.
        stop(opened);
        continue;
      }
      if (portrait) {
        keepCamera(attempt, opened);
        state.cameraReport = { chose: `${opened.width}x${opened.height}`, portrait: true, tried };
        return describe(opened);
      }
      // The tallest landscape frame is the least zoom once cropped. Remember the
      // ATTEMPT, not the stream: the camera must be free for the next try.
      if (!best || opened.height > best.height) best = { attempt, height: opened.height };
      stop(opened);
    }
    if (!best) throw new Error("The camera did not open.");
    const chosen = await open(best.attempt);
    keepCamera(best.attempt, chosen);
    state.cameraReport = {
      chose: `${chosen.width}x${chosen.height}`,
      portrait: chosen.height >= chosen.width,
      tried,
    };
    return describe(chosen);
  }

  /* What the camera could have given, next to what it gave: the largest mode and
     the screen's rotation are what tell "this phone has no portrait mode" apart
     from "the browser would not hand it over". */
  function describe(opened) {
    try {
      const track = opened.stream.getVideoTracks()[0];
      const caps = track.getCapabilities ? track.getCapabilities() : {};
      state.cameraReport = {
        ...(state.cameraReport || {}),
        max: caps.width && caps.height ? `${caps.width.max}x${caps.height.max}` : "",
        angle: screen.orientation ? screen.orientation.angle : null,
      };
    } catch { /* the report is a diagnosis, never a reason not to record */ }
    return opened;
  }

  /* Every clip this phone recorded on 22-Sep came out 2288x1288: upright, but
     framed landscape, so it cut the top of his head off and could not be posted
     as a vertical video. Chrome on Android gives a landscape camera on a portrait
     phone and ignores the size hints. When that happens the frames are drawn
     through a 9:16 canvas, centre cropped, and the canvas is what gets recorded
     AND previewed - so what he sees is what the file holds. A camera that is
     already portrait is passed straight through and nothing is re-encoded. */
  function portraitStream(camera) {
    const raw = camera.stream;
    const track = raw.getVideoTracks()[0];
    // Measured from real frames, never from getSettings() at open time.
    const width = camera.width;
    const height = camera.height;
    if (!track || !width || !height) return raw;
    // Pass straight through only a frame that is ALREADY a 9:16 video of a size
    // the phone can encode. His phone's first portrait answer was 3000x4000: a
    // 3:4 picture (black bands above and below in a phone-shaped box) at 12
    // megapixels a frame, which it could only record at 20 frames a second
    // (take c2e0b4fb, 23-Sep). Everything else goes through the canvas.
    const TARGET = 9 / 16;
    if (Math.abs(width / height - TARGET) < 0.01 && height <= 1920) return raw;

    const source = camera.element;
    const canvas = document.createElement("canvas");
    // Crop the largest 9:16 area out of the middle: trim the sides of a wide or
    // 3:4 frame, the top and bottom of an over-tall one.
    const cropWidth = width / height > TARGET ? height * TARGET : width;
    const cropHeight = width / height > TARGET ? height : width / TARGET;
    const cropX = (width - cropWidth) / 2;
    const cropY = (height - cropHeight) / 2;
    // Full HD vertical at most: 1080x1920 is what a phone's own camera records,
    // and a quarter of the pixels of the 3000x4000 source keeps it at 30 fps.
    canvas.height = Math.round(Math.min(1920, cropHeight) / 2) * 2;
    canvas.width = Math.round(canvas.height * TARGET / 2) * 2;
    const context = canvas.getContext("2d");

    const draw = () => {
      if (state.portraitStopped) return;
      if (source.readyState >= 2) {
        context.drawImage(source, cropX, cropY, cropWidth, cropHeight, 0, 0, canvas.width, canvas.height);
        state.draws = (state.draws || 0) + 1;
      }
      state.portraitFrame = requestAnimationFrame(draw);
    };
    state.portraitStopped = false;
    source.play().catch(() => { /* a paused element still paints once it can */ });
    draw();

    const out = canvas.captureStream(30);
    raw.getAudioTracks().forEach((audio) => out.addTrack(audio));
    // When the camera itself stops, stop painting too.
    track.addEventListener("ended", () => {
      state.portraitStopped = true;
      cancelAnimationFrame(state.portraitFrame);
    });
    return out;
  }

  /* 19-Nov-2026: his walks came out at 13 to 25 pictures a second and the file cannot say
     which step lost them: the camera, the page redrawing it, or the recorder. At Record and
     at Stop the studio counts the camera's own frames (MediaStreamTrack.stats, Chrome 121+),
     the page's redraws and the recorded track's frames; the rates ride on the clip's finish
     call. A diagnosis only: anything the browser does not offer is null, never an error. */
  function rateSnapshot() {
    const count = (stream) => {
      try {
        const stats = stream?.getVideoTracks()[0]?.stats;
        return stats ? { delivered: stats.deliveredFrames, total: stats.totalFrames } : null;
      } catch { return null; }
    };
    const canvas = state.stream && state.stream !== state.rawStream;
    return {
      at: performance.now(), camera: count(state.rawStream),
      output: canvas ? count(state.stream) : null, draws: state.draws || 0,
    };
  }

  function phoneReport(start) {
    try {
      if (!start) return null;
      const end = rateSnapshot();
      const seconds = (end.at - start.at) / 1000;
      if (!(seconds > 0.5)) return null;
      const rate = (a, b) => (Number.isFinite(a) && Number.isFinite(b) ? Math.round(((b - a) / seconds) * 10) / 10 : null);
      const canvas = state.stream !== state.rawStream;
      const camera = state.rawStream?.getVideoTracks()[0];
      const recorded = state.stream?.getVideoTracks()[0];
      const cameraSet = camera?.getSettings ? camera.getSettings() : {};
      const recordedSet = recorded?.getSettings ? recorded.getSettings() : {};
      return {
        type: state.recorder?.mimeType || supportedMime,
        path: canvas ? "canvas" : "direct",
        camera_size: state.cameraReport?.chose || (cameraSet.width ? `${cameraSet.width}x${cameraSet.height}` : null),
        recorded_size: recordedSet.width ? `${recordedSet.width}x${recordedSet.height}` : null,
        camera_set_fps: Number.isFinite(cameraSet.frameRate) ? Math.round(cameraSet.frameRate * 10) / 10 : null,
        seconds: Math.round(seconds * 10) / 10,
        camera_fps: rate(start.camera?.total, end.camera?.total),
        camera_delivered_fps: rate(start.camera?.delivered, end.camera?.delivered),
        redraw_fps: canvas ? rate(start.draws, end.draws) : null,
        canvas_fps: rate(start.output?.delivered, end.output?.delivered),
      };
    } catch { return null; }
  }

  async function requestWakeLock() {
    try { state.wakeLock = await navigator.wakeLock?.request("screen"); } catch (_) { state.wakeLock = null; }
  }

  /* T-27290 (Ziv, 3-Dec call): "the question about the hook is being presented
     every time I click record. You show me the recommended hook, and then you
     allow me to change it." Record on a take set whose opening can still change
     asks first, every press, never remembered on the phone. A take set with clips
     keeps its opening (the server refuses a change), so Record goes straight. */
  function boundClipCount() {
    // A clip retained on the phone already binds this opening, even while its
    // first upload is waiting for a retry. Never count a different take set.
    const session = state.session;
    if (!session?.id) return 0;
    return (session.clips || []).length
      + (state.unfinished || []).filter(item => item.session?.id === session.id).length;
  }

  function openingQuestionDue() {
    if (!state.idea || state.openingConfirmed) return false;
    return hookChooserModel(state.idea, {
      sessionStatus: state.session?.status,
      clipCount: boundClipCount(),
      recorderActive: Boolean(state.recorder && state.recorder.state !== "inactive"),
    }).show;
  }

  function askOpeningBeforeRecord() {
    const model = hookChooserModel(state.idea, {
      sessionStatus: state.session?.status,
      clipCount: boundClipCount(),
    });
    state.chooserAsksBeforeRecord = true;
    renderHookOptions($("hookOptions"), model, (hookId) => {
      const same = hookId === model.currentId;
      state.openingConfirmed = true;
      if (same) { closeHookChooser(); startRecording(); return; }
      applyHookChoice(hookId);
    }, { recordLabel: "Record with this opening" });
    $("hookChooserTitle").textContent = "Before you record: the opening";
    $("hookChooserHint").textContent = OPENING_ASK_HINT;
    $("hookPanel").hidden = true;
    $("hookChooser").hidden = false;
    $("hookChooser").scrollIntoView({ block: "start" });
  }

  async function startRecording() {
    if (openingQuestionDue()) { askOpeningBeforeRecord(); return; }
    // 10-Dec (T-28457): his 9-Dec walk was recorded twice at once. A second press came while
    // the first was still opening the camera and asking for a clip (Record only greyed out
    // at the end), so two recorders ran on one take and wrote into one clip, and the server
    // could not read the joined file. One start at a time, as the solo recorder already does.
    if (state.starting || (state.recorder && state.recorder.state !== "inactive")) return;
    state.starting = true;
    $("recordButton").disabled = true;
    try {
      // Pressing Record with the chooser open confirms the current opening; the
      // walking reader carries no editorial detail from here on.
      if (!$("hookChooser").hidden) closeHookChooser();
      // Camera first here too: a take set opened before the camera is described
      // carries no camera report, which is how a landscape take got through.
      const stream = await ensureMedia();
      await ensureSession();
      const localId = crypto.randomUUID();
      const extension = supportedMime.startsWith("video/mp4") ? "mp4" : "webm";
      const response = await api(`/recording-sessions/${state.session.id}/clips`, {
        method: "POST", body: JSON.stringify({ local_clip_id: localId, mime_type: supportedMime, extension }),
      });
      const clip = response.clip;
      state.clip = clip;
      // Written down beside its pieces, so a page he moves to can close it (T-11436).
      window.TCEResume.rememberClip({ clipId: clip.id, sessionId: state.session.id, stopped: false });
      state.sequence = 0;
      // This recorder's own clip and count: even if another recorder were running, its
      // pieces could never land in this clip or take this clip's numbers.
      let next = 0;
      resetTimer({ hide: false });
      state.activeStartedAt = performance.now();
      state.startedAt = Date.now();
      state.takeMarkers = [];
      state.pendingWrites = [];
      // 10-Dec (T-28457): asked 8 Mbps, his phone wrote ~11 (4.2 MB per 3-second piece)
      // and sent at ~3.4, so a take took three and a half times its length to leave the
      // phone. Asked 4 Mbps, the same overshoot gives about 5.5 (read it off his next
      // take's piece sizes): still a clean 1080x1920 phone video, and half the wait to send.
      state.recorder = new MediaRecorder(stream, { mimeType: supportedMime, videoBitsPerSecond: 4000000, audioBitsPerSecond: 128000 });
      state.rateStart = rateSnapshot();
      const recorder = state.recorder;
      recorder.ondataavailable = (event) => {
        if (!event.data?.size) return;
        const sequence = next++;
        if (state.clip?.id === clip.id) state.sequence = next;
        const task = (async () => {
          const digest = await sha256(event.data);
          const record = { key: `${clip.id}:${sequence}`, clipId: clip.id, sequence, blob: event.data, sha256: digest, uploaded: false };
          await keepPiece(record);
          updateSyncLabel();
          syncChunk(record);
        })();
        state.pendingWrites.push(task);
      };
      recorder.start(3000);
      state.openingConfirmed = false;
      // The editorial workspace is a different page that can hold the microphone
      // for voice. Two things must never own the mic at once, and the studio
      // wins: it is capturing a take that cannot be redone. The workspace reads
      // this flag and refuses to start listening while it is set.
      cameraFlag(true);
      await requestWakeLock();
      state.timerId = setInterval(updateTimer, 250);
      $("recordingFlag").hidden = false;
      $("timer").hidden = false;
      $("recordButton").disabled = true;
      $("pauseButton").disabled = false;
      $("finishClipButton").disabled = false;
      // The one button that ends it while recording must never be greyed out.
      $("finishSessionButton").disabled = false;
      $("pauseButton").textContent = "Pause";
      setRecordingChrome(true);
      kickAutoScroll();
      // No "Recording started" toast: it sat over the red flag and the timer for
      // four seconds, and the red flag already says it.
    } catch (error) {
      // Greyed at the press now, so a start that failed must hand the button back.
      if (!(state.recorder && state.recorder.state !== "inactive")) $("recordButton").disabled = false;
      paintControls();
      showNotice(`Recording did not start: ${error.message}`, 7000);
    } finally {
      state.starting = false;
    }
  }

  /* 28-Sep call: after a nine-minute take and "start editing", the next script
     opened with the timer still reading nine minutes. Nothing reset the number
     on screen: Stop cleared the interval and freeStudio zeroed activeMs, but the
     text stayed until the first tick of the next take, 250 ms after Record. A
     new script, and a new take, start from zero here. The recording itself never
     carried over (new take set per script, new clip per take). */
  function resetTimer({ hide = true } = {}) {
    clearInterval(state.timerId);
    state.timerId = null;
    state.activeMs = 0;
    $("timer").textContent = "00:00";
    $("timer").hidden = hide;
  }

  function updateTimer() {
    let milliseconds = state.activeMs;
    if (state.recorder?.state === "recording") milliseconds += performance.now() - state.activeStartedAt;
    const total = Math.floor(milliseconds / 1000);
    $("timer").textContent = `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
  }

  function pauseResume() {
    if (!state.recorder) return;
    if (state.recorder.state === "recording") {
      state.activeMs += performance.now() - state.activeStartedAt;
      state.recorder.pause();
      $("pauseButton").textContent = "Resume";
      $("recordingFlag").hidden = true;
      document.body.classList.add("rec-paused");
      showNotice("Paused. The current clip is still open.");
    } else if (state.recorder.state === "paused") {
      state.activeStartedAt = performance.now();
      state.recorder.resume();
      $("pauseButton").textContent = "Pause";
      $("recordingFlag").hidden = false;
      document.body.classList.remove("rec-paused");
      kickAutoScroll();
    }
  }

  function currentBeatId() {
    return Number.isInteger(state.currentBeat) ? state.idea.beats[state.currentBeat]?.id : null;
  }

  // Mark take was removed on 20-Sep-2026: the editor finds repeated takes from
  // the words themselves (it dropped a duplicated line unaided in the first real
  // edit), so a button asking the person walking and talking to also log
  // boundaries was work for no gain. The server still accepts take_markers, so
  // an automatic source of them can be added later without a migration.

  function stopRecorderLocally() {
    return new Promise((resolve) => {
      if (!state.recorder || state.recorder.state === "inactive") { resolve(); return; }
      if (state.recorder.state === "recording") state.activeMs += performance.now() - state.activeStartedAt;
      state.recorder.addEventListener("stop", resolve, { once: true });
      state.recorder.stop();
    });
  }

  /* 24-Sep walk: Stop, then Finish a moment later. Stop was still sending the
     last pieces of a 5.6-minute clip, Finish did not wait for it, and the video
     was built from the 3-second clip before it - the walk looked lost. Every
     ending clip is now registered BEFORE its first await, and Finish waits for
     all of them. Each settles true (on the server) or false (still on the phone). */
  function finishClip(options) {
    if (!state.clip || !state.recorder) return Promise.resolve(null);
    let settle;
    const ending = new Promise((resolve) => { settle = resolve; });
    state.finalizing.add(ending);
    ending.then(() => { state.finalizing.delete(ending); paintControls(); });
    const run = finishClipNow(options, settle);
    run.catch(() => settle(false));
    return run;
  }

  /* Sending a stopped clip is its own step, so it can be retried: a clip whose
     closing call failed (bad signal) stays on the phone in state.unfinished and
     Finish sends it before building the video. */
  async function sendClip(entry) {
    const { clip, session, activeSeconds, takeMarkers, phone } = entry;
    const synced = await retryStoredChunks(clip.id);
    if (!synced) throw new Error("Some of the video is still on this phone. It is sent again in a few seconds, from any TCE page.");
    const response = await api(`/recording-clips/${clip.id}/finish`, {
      method: "POST", body: JSON.stringify({ active_duration_s: activeSeconds, take_markers: takeMarkers, phone: phone || null }),
    });
    // The server has the clip: clearing the phone's copy is tidying, never a reason to fail.
    await idbDeleteClip(clip.id).catch(() => {});
    dropMemoryPieces(clip.id);
    window.TCEResume.forgetClip(clip.id);
    session.clips = [...(session.clips || []).filter((item) => item.id !== response.clip.id), response.clip].sort((a, b) => a.position - b.position);
    state.unfinished = (state.unfinished || []).filter((item) => item.clip.id !== clip.id);
    return response.clip;
  }

  /* 24-25 Sep: a failed clip finish left Record greyed out for good - the studio
     was stuck until a reload. Whatever happens to the send, the studio is free
     again: the clip is either on the server, kept on the phone for Finish to
     retry, or (no data at all) dropped with a word saying so. */
  function freeStudio(clip) {
    if (state.clip?.id !== clip.id) return;
    state.clip = null;
    state.recorder = null;
    cameraFlag(false);
    state.activeMs = 0;
    updateSessionLabels();
    $("recordButton").disabled = false;
  }

  async function finishClipNow({ waitForServer = true } = {}, settle = () => {}) {
    const clip = state.clip;
    const session = state.session;
    const takeMarkers = [...state.takeMarkers];
    const phone = phoneReport(state.rateStart);
    state.rateStart = null;
    // Stop is pressed: from here the clip is owed to the server even if he leaves
    // before the recorder hands over its last piece (T-11436).
    const running = state.recorder?.state === "recording" ? performance.now() - state.activeStartedAt : 0;
    const owed = { clipId: clip.id, sessionId: session.id, stopped: true, takeMarkers };
    window.TCEResume.rememberClip({ ...owed, activeSeconds: Number(((state.activeMs + running) / 1000).toFixed(3)) });
    await stopRecorderLocally();
    setRecordingChrome(false);
    const activeSeconds = Number((state.activeMs / 1000).toFixed(3));
    window.TCEResume.rememberClip({ ...owed, activeSeconds });
    // Settled, not all-or-nothing: one piece the phone refused must never strand Stop (26-Oct).
    await Promise.allSettled(state.pendingWrites);
    // Pieces of video the recorder actually handed over. A quick Record-then-Stop
    // can hand over none; the server would refuse it as "missing chunk sequences".
    const pieces = state.sequence;
    clearInterval(state.timerId);
    $("recordingFlag").hidden = true;
    $("pauseButton").disabled = true;
    // A take stopped while paused left the greyed button reading "Resume".
    $("pauseButton").textContent = "Pause";
    $("finishClipButton").disabled = true;
    const entry = { clip, session, activeSeconds, takeMarkers, phone };
    const finalize = (async () => {
      if (!pieces) {
        await idbDeleteClip(clip.id).catch(() => {});
        dropMemoryPieces(clip.id);
        window.TCEResume.forgetClip(clip.id);
        freeStudio(clip);
        const error = new Error("That take was too short to keep. Press Record again.");
        error.tooShort = true;
        throw error;
      }
      try {
        const saved = await sendClip(entry);
        if (state.clip?.id === clip.id) showNotice("Clip saved and checked for camera and microphone tracks.");
        freeStudio(clip);
        return saved;
      } catch (error) {
        // Kept on the phone; Finish sends it before building the video.
        if (!(state.unfinished || []).some((item) => item.clip.id === clip.id)) {
          state.unfinished = [...(state.unfinished || []), entry];
        }
        freeStudio(clip);
        throw error;
      }
    })();
    // A dropped empty take is not a clip Finish must wait for.
    finalize.then(() => settle(true), (error) => settle(Boolean(error && error.tooShort)));
    if (waitForServer) return finalize.catch((error) => { showNotice(error.message, 7000); if (!error.tooShort) throw error; return null; });
    finalize.catch((error) => showNotice(error.message, 7000));
    freeStudio(clip);
    return clip;
  }

  /* Finish, once (8-Oct, T-10566 and T-10568). Ziv pressed Finish, saw only the
     thin top line, pressed it again, and the second build failed with an error
     after the take had saved. "I don't even need to see the finish button after
     I clicked on it already." "Show me a modal for three seconds about what is
     going to be done in the background and then move me to the next phase."
     So the button goes the moment it is pressed, the note below names the steps,
     and he lands on his list with the take's progress at the top. Only the part
     that needs this phone (sending the end of a clip) asks him to wait, and it
     says so plainly. The server builds the video in the background. */
  const FINISH_NOTE_MS = 3000;
  const FINISH_KEY = "tce-finish-tracking";
  const FINISH_STEPS = [
    ["send", "Sending the last clip from this phone"],
    ["build", "Putting the clips together and checking the sound"],
    ["edit", "Editing the video"],
  ];
  const EDIT_DONE = new Set(["edited", "needs_review", "published"]);
  const EDIT_STOPPED = new Set(["failed", "unavailable", "interrupted"]);

  function paintSteps(list, current, failed = false) {
    const at = FINISH_STEPS.findIndex(([key]) => key === current);
    list.replaceChildren(...FINISH_STEPS.map(([key, label], index) => {
      const item = document.createElement("li");
      item.textContent = label;
      item.className = current === "done" || index < at ? "done" : index === at ? (failed ? "failed" : "now") : "next";
      return item;
    }));
  }

  function paintNow(element, text, mode = "") {
    element.textContent = text;
    element.classList.toggle("must-wait", mode === "wait");
    element.classList.toggle("failed", mode === "failed");
  }

  function finishNote(step, text, mode = "") {
    paintSteps($("finishDialogSteps"), step);
    paintNow($("finishDialogNow"), text, mode);
  }

  /* In the background (12-Oct, T-11436). "I don't want you to hold me and make me
     wait until you finish saving, I want the save to happen in the background."
     Finish no longer waits on this phone. What is still owed (the clip Stop is
     ending, a clip that did not get through, handing the take set over) is written
     down at the press, and recording-resume.js sends it from whichever TCE page he
     is on. The three-second note stays (8-Oct, his ask), but a tap or Escape puts it
     away at once, and the list shows the take's progress at the top. */
  async function finishSession() {
    if (state.finishing) return;
    const session = state.session;
    const live = state.recorder && state.recorder.state !== "inactive";
    const owedHere = live || state.finalizing.size
      || (state.unfinished || []).some((entry) => entry.session.id === session?.id);
    if (!session || (!owedHere && !(session.clips || []).some((clip) => clip.status === "ready"))) {
      showNotice("Nothing recorded yet, so there is nothing to send for editing.", 7000);
      return;
    }
    state.finishing = true;
    $("finishSessionButton").hidden = true;
    const dialog = $("finishDialog");
    // A clip Stop is already ending must not be ended a second time.
    if (live && !state.finalizing.size) finishClip({ waitForServer: false });
    const title = state.idea?.title || "";
    state.finishedCandidate = state.idea?.candidate_id;
    state.rewardSession = session.id;
    const batchItem = batch?.items.find(item => batchMatch(item, state.idea) && !item.saved);
    if (batchItem) { batchItem.session = session.id; keepBatch(); }
    window.TCEResume.rememberFinish({ sessionId: session.id, candidateId: state.finishedCandidate, title });
    finishNote("send", "Sending the last clip in the background. You can leave this page.");
    if (!dialog.open) dialog.showModal();
    // This page's own sends first; the shared saver closes what is left and hands the take set over.
    Promise.all([...state.finalizing]).then(() => window.TCEResume.drain());
    await new Promise((resolve) => {
      setTimeout(resolve, FINISH_NOTE_MS);
      dialog.addEventListener("close", resolve, { once: true });
    });
    if (dialog.open) dialog.close();
    resetTimer();
    state.finishing = false;
    // 1-Dec (QC call): in a batch, Finish goes straight on to the next video, camera
    // still open; only the last one (or one that cannot open) goes back to the list.
    const next = batch && batchNextItem();
    if (next) {
      chooseIdea(batchIdea(next));
      return;
    }
    showQueue();
    if (window.TCEResume.owes(session.id)) paintSaving({ kind: "sending" }, title);
  }

  /* The card at the top of the list, while the take is still leaving this phone.
     Once it is handed over, trackFinish follows the build and the edit. */
  function paintSaving(event, title) {
    clearTimeout(state.finishPoll);
    $("finishStatus").hidden = false;
    if (title !== undefined) $("finishStatusTitle").textContent = title || "Your take";
    else if (!$("finishStatusTitle").textContent) $("finishStatusTitle").textContent = "Your take";
    $("finishOpen").hidden = true;
    $("finishLabel").textContent = "The take you just sent";
    $("finishRetry").hidden = true;
    const steps = $("finishStatusSteps");
    const now = $("finishStatusNow");
    if (event.kind === "sending") {
      paintSteps(steps, "send");
      if (!event.progress) {
        paintNow(now, "Sending the last clip in the background. You can leave this page: it carries on from any TCE page.");
      } else {
        // 10-Dec (T-28457): how far it got, and whether TCE has to stay open, in the
        // same words as the line on every other TCE page.
        paintNow(now, window.TCEResume.sendingText(event.progress));
        const hint = document.createElement("span");
        hint.className = "finish-hint";
        hint.textContent = ` ${window.TCEResume.sendingHint()}`;
        now.append(hint);
      }
    } else if (event.kind === "done") {
      paintSteps(steps, "send");
      paintNow(now, "Your video is on the server.");
    } else if (event.kind === "waiting") {
      paintSteps(steps, "send");
      paintNow(now, "Not sent yet: the rest of the take is kept on this phone and sent again in a few seconds, from any TCE page.", "wait");
    } else if (event.kind === "lost") {
      paintSteps(steps, "send", true);
      paintNow(now, `A clip did not arrive and could not be saved (${event.error.message}). The rest of the take is still sent for editing.`, "failed");
    }
  }

  window.TCEResume.onStatus((event) => {
    if (event.kind === "sent") {
      if (!$("queueView").hidden) loadQueue();
      trackFinish(event.tracked);
    } else if (event.kind === "nothing") {
      const empty = batch?.items.find(item => item.session === event.intent?.sessionId && !item.saved);
      if (empty) { delete empty.session; keepBatch(); }
      stopTracking();
      showNotice("Nothing recorded yet, so there is nothing to send for editing.", 7000);
    } else if (!state.finishing) {
      paintSaving(event);
    }
  });

  function readTracked() {
    try {
      const tracked = JSON.parse(localStorage.getItem(FINISH_KEY) || "null");
      // A take from a day ago is in the Library by now; the card is for this sitting.
      return tracked && tracked.sessionId && Date.now() - tracked.at < 12 * 3600 * 1000 ? tracked : null;
    } catch (error) {
      return null;
    }
  }

  function stopTracking() {
    clearTimeout(state.finishPoll);
    localStorage.removeItem(FINISH_KEY);
    $("finishStatus").hidden = true;
    state.rewardSession = null;
    state.savedSession = null;
  }

  function celebrateSavedSession() {
    if (!state.rewardSession || state.savedSession !== state.rewardSession || $("queueView").hidden) return;
    window.TCETakeReward?.show(state.rewardSession, $(batch ? "batchPanel" : "finishStatus"));
    state.rewardSession = null;
  }

  async function trackFinish(tracked) {
    if (batch && !batch.items.some(item => item.session === tracked.sessionId)) return;
    clearTimeout(state.finishPoll);
    const again = (ms) => {
      // An hour is longer than any edit; past it the Library is the place to look.
      if (Date.now() - tracked.at < 3600 * 1000) state.finishPoll = setTimeout(() => trackFinish(tracked), ms);
    };
    const box = $("finishStatus");
    const now = $("finishStatusNow");
    const steps = $("finishStatusSteps");
    const open = $("finishOpen");
    const retry = $("finishRetry");
    box.hidden = false;
    state.finishedCandidate = tracked.candidateId;
    showNextScript();
    $("finishStatusTitle").textContent = tracked.title || "Your take";
    open.href = `${pathPrefix}/library?filter=editing`;
    open.hidden = true;
    retry.hidden = true;
    let session;
    try {
      session = (await api(`/recording-sessions/${tracked.sessionId}`)).session;
    } catch (error) {
      paintNow(now, "Could not check on it just now. Trying again in a moment.");
      again(8000);
      return;
    }
    if (session.status === "finalizing") {
      paintSteps(steps, "build");
      paintNow(now, "Putting the clips together and checking the sound.");
      tracked.building = true;
      again(2500);
      return;
    }
    if (tracked.building) {
      tracked.building = false;
      if (!$("queueView").hidden) loadQueue();
    }
    if (!session.canonical_upload_id) {
      paintSteps(steps, "build", true);
      paintNow(now, session.error_detail || "The video was not put together. Press the button below to try again.", "failed");
      retry.hidden = false;
      retry.onclick = async () => {
        retry.disabled = true;
        const ready = (session.clips || []).filter((clip) => clip.status === "ready").sort((a, b) => a.position - b.position);
        try {
          await api(`/recording-sessions/${session.id}/finish`, {
            method: "POST", body: JSON.stringify({ selected_clip_ids: ready.map((clip) => clip.id) }),
          });
          trackFinish({ ...tracked, at: Date.now() });
        } catch (error) {
          paintNow(now, error.message, "failed");
        } finally {
          retry.disabled = false;
        }
      };
      return;
    }
    let upload;
    try {
      upload = await api(`/uploads/${session.canonical_upload_id}`);
    } catch (error) {
      paintNow(now, "Could not check on it just now. Trying again in a moment.");
      again(8000);
      return;
    }
    open.hidden = false;
    if (!window.TCE_SCOPED) $("finishLabel").textContent = "Take saved";
    state.savedSession = tracked.sessionId;
    const savedItem = batch?.items.find(item => item.session === tracked.sessionId && !item.saved);
    if (savedItem) { savedItem.saved = true; keepBatch(); }
    celebrateSavedSession();
    if (EDIT_DONE.has(upload.status)) {
      paintSteps(steps, "done");
      paintNow(now, "Edited. It is waiting for you in the Library.");
      open.href = `${pathPrefix}/library`;
      return;
    }
    if (upload.status === "superseded") {
      paintSteps(steps, "done");
      paintNow(now, "This take was replaced by a newer version.");
      open.href = `${pathPrefix}/library`;
      return;
    }
    if (EDIT_STOPPED.has(upload.status)) {
      paintSteps(steps, "edit", true);
      paintNow(now, upload.status_detail || "The edit stopped. Open it in the Library to see why.", "failed");
      return;
    }
    paintSteps(steps, "edit");
    paintNow(now, upload.status === "uploaded" ? "Saved as one video. The edit starts in a moment." : (upload.status_detail || "Editing the video."));
    again(6000);
  }

  function updateSessionLabels() {
    // The strip only appears when something needs saying. The clip count was
    // never his problem, and "Phone copy is safe" explained our storage to him
    // rather than telling him anything he could act on.
    paintControls();
    const pending = state.pendingSync.size;
    const offline = !navigator.onLine;
    const strip = $("sessionStrip");
    if (!pending && !offline) {
      strip.hidden = true;
      return;
    }
    strip.hidden = false;
    $("clipCount").textContent = offline ? "No signal" : "";
    $("uploadState").textContent = offline
      ? "Keeping everything on this phone until you are back online"
      : `Uploading ${pending} piece${pending === 1 ? "" : "s"}`;
  }

  function showQueue() {
    if (batch) $("studioName").textContent = "Recording batch";
    if (state.recorder?.state === "recording") pauseResume();
    $("studioView").hidden = true;
    $("queueView").hidden = false;
    setStudioMode(false);
    window.scrollTo({ top: 0, behavior: "smooth" });
    celebrateSavedSession();
    // Take sets and packet versions change while the studio is open; the queue
    // must say what is bound now, not what it said when the page loaded.
    loadQueue();
  }

  function syncScrollRail() {
    // The slider this used to drive is gone; where he was reading is still kept.
    // While the words scroll by themselves this fires every frame: once a second is plenty.
    if (scroller.frame && performance.now() - scroller.savedAt < 1000) return;
    scroller.savedAt = performance.now();
    const reader = $("reader");
    if (state.idea) localStorage.setItem(`tce-reader-${state.idea.packet_id}-${state.mode}`, String(reader.scrollTop));
  }

  /* Plus and minus, in steps of 10%, remembered on this phone. The old single
     button cycled 85 -> 100 -> 115 -> 130 -> back to 85, so one tap too many
     threw the words back to their smallest mid-take. */
  const TEXT_MIN = .7;
  const TEXT_MAX = 2;
  function applyTextSize() {
    $("reader").style.setProperty("--reader-size", `${(1.55 * state.textSize).toFixed(2)}rem`);
    $("textSizeValue").textContent = `${Math.round(state.textSize * 100)}%`;
    $("textSmaller").disabled = state.textSize <= TEXT_MIN + 1e-9;
    $("textBigger").disabled = state.textSize >= TEXT_MAX - 1e-9;
    // Bigger words take more pixels each, so auto-scroll measures them again.
    scroller.measure = null;
  }
  function changeTextSize(step) {
    const next = Math.round((state.textSize + step) * 10) / 10;
    state.textSize = Math.min(TEXT_MAX, Math.max(TEXT_MIN, next));
    try { localStorage.setItem("tce-reader-size", String(state.textSize)); } catch { /* private mode */ }
    applyTextSize();
  }
  function restoreTextSize() {
    let saved = NaN;
    try { saved = Number(localStorage.getItem("tce-reader-size")); } catch { /* private mode */ }
    if (saved >= TEXT_MIN && saved <= TEXT_MAX) state.textSize = saved;
    applyTextSize();
  }

  /* AUTO-SCROLL (27-Oct). Angel, testing Connie's app: "I thought the script would
     automatically scroll if I continued reading it." While the camera records, the
     words move at a speed in words per minute: Pause holds them, Resume carries on,
     Stop ends it and the end of the text is the end. A finger or a wheel on the
     words holds them until three seconds after it lifts; a point number moves them
     and they carry on from there, and the number lit on the rail follows the words.
     Off until he turns it on (Ziv, 28-Oct). One switch per tab, so turning it on
     for the Full script he reads word for word leaves the Points he jumps between
     by number still; switch and speed are remembered on this phone. */
  const AUTO_SCROLL_DEFAULT = { points: false, script: false };
  const WPM_DEFAULT = 130;
  const WPM_MIN = 60;
  const WPM_MAX = 250;
  // A breath and the first line after Record before the words move. Started at
  // once, the line being read rode the top edge, half cut; this way it sits about
  // where a point number puts its line, with room for a slower reader.
  const SCROLL_LEAD_MS = 3000;
  const SCROLL_HOLD_MS = 3000; // after the finger lifts
  const READING_LINE = 90; // where a point number puts its line (scroll-margin-top 80px)
  const scroller = {
    frame: 0, last: 0, pos: null, heldUntil: 0, finger: false,
    measure: null, measuredAt: 0, savedAt: 0,
    // This visit's own choice, so the switch works in a private tab that keeps nothing.
    choice: { points: null, script: null },
  };
  function readSetting(key) {
    try { return localStorage.getItem(key); } catch { return null; }
  }
  function writeSetting(key, value) {
    try { localStorage.setItem(key, value); } catch { /* private mode: this visit only */ }
  }
  function autoScrollOn() {
    if (typeof scroller.choice[state.mode] === "boolean") return scroller.choice[state.mode];
    const saved = readSetting(`tce-autoscroll-${state.mode}`);
    return saved === null ? Boolean(AUTO_SCROLL_DEFAULT[state.mode]) : saved === "1";
  }
  function recordingLive() {
    return state.recorder?.state === "recording";
  }
  function paintAutoScroll() {
    const on = autoScrollOn();
    $("scrollToggle").setAttribute("aria-pressed", String(on));
    $("scrollSpeed").hidden = !on;
    $("scrollSpeedValue").textContent = String(state.wpm);
    $("scrollFaster").disabled = state.wpm >= WPM_MAX;
    $("scrollSlower").disabled = state.wpm <= WPM_MIN;
  }
  function toggleAutoScroll() {
    const on = !autoScrollOn();
    scroller.choice[state.mode] = on;
    writeSetting(`tce-autoscroll-${state.mode}`, on ? "1" : "0");
    paintAutoScroll();
    // While recording the lit button says it; a toast would sit over the camera.
    if (!recordingLive()) {
      showNotice(on
        ? "Auto-scroll on: the words move by themselves once you press Record."
        : "Auto-scroll off: the words move only when you scroll them.");
    }
    kickAutoScroll();
  }
  function changeSpeed(step) {
    state.wpm = Math.min(WPM_MAX, Math.max(WPM_MIN, state.wpm + step));
    writeSetting("tce-autoscroll-wpm", String(state.wpm));
    paintAutoScroll();
  }
  function restoreSpeed() {
    const saved = Number(readSetting("tce-autoscroll-wpm"));
    state.wpm = saved >= WPM_MIN && saved <= WPM_MAX ? saved : WPM_DEFAULT;
    paintAutoScroll();
  }
  function holdAutoScroll(ms) {
    scroller.heldUntil = Math.max(scroller.heldUntil, performance.now() + ms);
  }

  /* Pixels per word for THIS text at THIS size and width: the height of the words
     over how many there are. Measured again when the text, its size or the box
     changes, and every two seconds anyway (a font arriving late reflows it). */
  function measureScroll() {
    const reader = $("reader");
    const lines = [...reader.querySelectorAll(".reader-line")];
    if (!lines.length) return null;
    let words = 0;
    lines.forEach((line) => line.childNodes.forEach((node) => {
      if (node.nodeType === 1 && (node.classList.contains("reader-index") || node.tagName === "BUTTON")) return;
      words += (node.textContent.match(/\S+/g) || []).length;
    }));
    const origin = reader.getBoundingClientRect().top - reader.scrollTop;
    const top = lines[0].getBoundingClientRect().top - origin;
    const height = lines[lines.length - 1].getBoundingClientRect().bottom - origin - top;
    if (!words || height <= 0) return null;
    const beats = (state.idea?.beats || []).map((beat, index) => {
      const line = beatLine(beat);
      return line ? { index, top: line.getBoundingClientRect().top - origin } : null;
    }).filter(Boolean);
    return { pxPerWord: height / words, beats };
  }

  // The number on the rail follows the words: the last point whose line reached the reading line.
  function followBeat(pos) {
    let current = null;
    (scroller.measure?.beats || []).forEach((beat) => {
      if (beat.top <= pos + READING_LINE) current = beat.index;
    });
    if (current === null || current === state.currentBeat) return;
    const rail = $("beatRail");
    if (rail.querySelector(`[data-beat="${current}"]`)) {
      markCurrentBeat(current);
      return;
    }
    // Its number is on another page of the rail: turn to that page.
    state.currentBeat = current;
    const pages = beatPages(state.idea.beats.length, beatSlots(rail));
    const page = pages.findIndex((item) => current >= item.start && current < item.end);
    if (page >= 0) state.beatPage = page;
    renderBeats();
  }

  function kickAutoScroll() {
    if (scroller.frame || !autoScrollOn() || !recordingLive()) return;
    // CSS smooth scrolling turns a per-frame scroll into a lagging chase.
    $("reader").style.scrollBehavior = "auto";
    scroller.pos = null;
    scroller.last = performance.now();
    holdAutoScroll(SCROLL_LEAD_MS);
    scroller.frame = requestAnimationFrame(stepAutoScroll);
  }
  function stopAutoScroll() {
    cancelAnimationFrame(scroller.frame);
    scroller.frame = 0;
    $("reader").style.scrollBehavior = "";
    scroller.savedAt = 0;
    syncScrollRail();
  }
  function stepAutoScroll(now) {
    scroller.frame = 0;
    if (!autoScrollOn() || !recordingLive()) {
      stopAutoScroll();
      return;
    }
    const reader = $("reader");
    // A frame the phone skipped (a call, a busy moment) is not a leap down the page.
    const seconds = Math.min(now - scroller.last, 100) / 1000;
    scroller.last = now;
    scroller.frame = requestAnimationFrame(stepAutoScroll);
    if (scroller.finger || now < scroller.heldUntil) {
      scroller.pos = reader.scrollTop;
      return;
    }
    // Moved by something else (a drag on the scrollbar, the page restoring a
    // place): let it land, then carry on from there.
    if (scroller.pos === null || Math.abs(reader.scrollTop - scroller.pos) > 3) {
      if (scroller.pos !== null) holdAutoScroll(600);
      scroller.pos = reader.scrollTop;
      return;
    }
    if (!scroller.measure || now - scroller.measuredAt > 2000) {
      scroller.measure = measureScroll();
      scroller.measuredAt = now;
    }
    const end = reader.scrollHeight - reader.clientHeight;
    if (!scroller.measure || scroller.pos >= end) return;
    scroller.pos = Math.min(end, scroller.pos + (state.wpm / 60) * scroller.measure.pxPerWord * seconds);
    reader.scrollTop = scroller.pos;
    followBeat(scroller.pos);
  }

  /* The house means home, and home is Today - except inside the studio, where
     the only thing above it is the list you came from and there is no bottom nav
     to get back with. The label always says which, so it is never a guess. */
  function inStudio() { return document.body.classList.contains("in-studio"); }

  function paintHomeButton() {
    const button = $("homeButton");
    if (!button) return;
    button.setAttribute("aria-label", inStudio() ? "Back to the list" : "Back to Today");
    button.title = inStudio() ? "Back to the list" : "Back to Today";
  }

  // The header microphone: the Talk with TCE call about the script that is
  // open, or the week from the list. Worked out at the tap, so it is never stale.
  $("talkHeader").addEventListener("click", () => {
    const context = inStudio() && state.idea && state.idea.candidate_id
      ? `topic:${state.idea.candidate_id}` : "week";
    const here = window.location.pathname + window.location.search;
    // 29-Oct: a client login with its own call seat (Connie) calls that seat.
    const seat = window.TCE_VOICE_SEAT || "tce";
    $("talkHeader").href = `/voice?seat=${seat}&context=${context}&return=${encodeURIComponent(here)}`;
  });

  $("homeButton").addEventListener("click", () => {
    if (inStudio()) { showQueue(); return; }
    window.location.href = `${pathPrefix}/today`;
  });

  // The nav ships absolute hrefs; this page is served at /record and /tce/record.
  document.querySelectorAll("#bottomNav a, #soloEntry").forEach((link) => {
    link.setAttribute("href", pathPrefix + link.getAttribute("href"));
  });
  $("moreHooksButton").addEventListener("click", askForMoreOpenings);
  /* Two layout switches on the right rail, remembered on this phone: swap words
     and video, and words over the video (the see-through prompter). */
  function applyLayout() {
    let flipped = false;
    let overlay = false;
    try {
      flipped = localStorage.getItem("tce-layout-flipped") === "1";
      overlay = localStorage.getItem("tce-layout-overlay") === "1";
    } catch { /* private mode: defaults */ }
    document.body.classList.toggle("layout-flipped", flipped);
    document.body.classList.toggle("overlay-mode", overlay);
    $("overlayButton").setAttribute("aria-pressed", String(overlay));
  }
  function toggleLayout(key) {
    try {
      const on = localStorage.getItem(key) === "1";
      localStorage.setItem(key, on ? "0" : "1");
    } catch { /* private mode: the switch still works for this visit */
      document.body.classList.toggle(key === "tce-layout-flipped" ? "layout-flipped" : "overlay-mode");
      return;
    }
    applyLayout();
  }
  $("flipLayoutButton").addEventListener("click", () => toggleLayout("tce-layout-flipped"));
  $("overlayButton").addEventListener("click", () => toggleLayout("tce-layout-overlay"));
  applyLayout();
  /* The background behind the words, five steps from white to black; from the
     third step the letters turn white so they pop (24-Sep). Remembered on this
     phone. In words-over-video mode the same steps set how dark the see-through
     backing is. */
  const SHADE_MAX = 4;
  function applyShade() {
    const level = Math.max(0, Math.min(SHADE_MAX, Number(state.shade) || 0));
    document.querySelector(".reader-shell").dataset.shade = String(level);
    $("shadeLighter").disabled = level === 0;
    $("shadeDarker").disabled = level === SHADE_MAX;
  }
  function changeShade(step) {
    state.shade = Math.max(0, Math.min(SHADE_MAX, (Number(state.shade) || 0) + step));
    try { localStorage.setItem("tce-reader-shade", String(state.shade)); } catch { /* private mode */ }
    applyShade();
  }
  try { state.shade = Number(localStorage.getItem("tce-reader-shade")) || 0; } catch { state.shade = 0; }
  applyShade();
  $("shadeDarker").addEventListener("click", () => changeShade(1));
  $("shadeLighter").addEventListener("click", () => changeShade(-1));
  // The number column pages by its own height, so a resize re-pages it.
  if (window.ResizeObserver) new ResizeObserver(() => { if (state.idea) renderBeats(); }).observe($("beatRail"));
  /* 8-Dec (James): one Aa button opens text size, background and auto-scroll in a
     small panel; Aa again, Escape or a tap anywhere else closes it. */
  function closeReaderSettings() {
    const panel = document.getElementById("readerSettings");
    if (!panel || panel.hidden) return;
    panel.hidden = true;
    document.getElementById("readerSettingsButton")?.setAttribute("aria-expanded", "false");
  }
  $("readerSettingsButton").addEventListener("click", () => {
    const panel = $("readerSettings");
    if (!panel.hidden) { closeReaderSettings(); return; }
    panel.hidden = false;
    $("readerSettingsButton").setAttribute("aria-expanded", "true");
  });
  document.addEventListener("pointerdown", (event) => {
    if (event.target.closest?.("#readerSettings, #readerSettingsButton")) return;
    closeReaderSettings();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeReaderSettings();
  });
  $("textBigger").addEventListener("click", () => changeTextSize(.1));
  $("textSmaller").addEventListener("click", () => changeTextSize(-.1));
  restoreTextSize();
  $("scrollToggle").addEventListener("click", toggleAutoScroll);
  $("scrollFaster").addEventListener("click", () => changeSpeed(10));
  $("scrollSlower").addEventListener("click", () => changeSpeed(-10));
  restoreSpeed();
  // A hand on the words holds auto-scroll: a finger until three seconds after it
  // lifts, a mouse on the scrollbar the same, a wheel turn or a key three seconds.
  $("reader").addEventListener("touchstart", () => { scroller.finger = true; }, { passive: true });
  ["touchend", "touchcancel"].forEach((type) => $("reader").addEventListener(type, (event) => {
    if (event.touches.length) return;
    scroller.finger = false;
    holdAutoScroll(SCROLL_HOLD_MS);
  }, { passive: true }));
  $("reader").addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch") scroller.finger = true;
  });
  window.addEventListener("pointerup", (event) => {
    if (event.pointerType === "touch" || !scroller.finger) return;
    scroller.finger = false;
    holdAutoScroll(SCROLL_HOLD_MS);
  });
  ["wheel", "keydown"].forEach((type) => $("reader").addEventListener(type, () => holdAutoScroll(SCROLL_HOLD_MS), { passive: true }));
  // Swapping, words over the video, turning the phone: the words take new room.
  if (window.ResizeObserver) new ResizeObserver(() => { scroller.measure = null; }).observe($("reader"));
  $("pointsTab").addEventListener("click", () => preferMode("points"));
  $("scriptTab").addEventListener("click", () => preferMode("script"));
  $("recordButton").addEventListener("click", startRecording);
  $("pauseButton").addEventListener("click", pauseResume);
  $("finishClipButton").addEventListener("click", () => finishClip());
  $("finishSessionButton").addEventListener("click", finishSession);
  $("finishStatusClose").addEventListener("click", () => {
    stopTracking();
    showNotice("Hidden. Your take is saved and is still being edited. It will be in the Library.", 6000);
  });
  // The note never holds him (T-11436): a tap anywhere on it puts it away, and so does Escape.
  $("finishDialog").addEventListener("click", () => $("finishDialog").close());
  $("reader").addEventListener("scroll", syncScrollRail, { passive: true });
  $("switchDialog").addEventListener("close", async () => {
    if ($("switchDialog").returnValue !== "confirm" || !state.pendingIdea) { state.pendingIdea = null; return; }
    const next = state.pendingIdea;
    state.pendingIdea = null;
    await finishClip({ waitForServer: false });
    openIdea(next);
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && state.recorder?.state === "recording") {
      pauseResume();
      $("interruptionFlag").hidden = false;
    } else if (!document.hidden) {
      $("interruptionFlag").hidden = true;
      requestWakeLock();
      // Back on screen: a camera the phone switched off meanwhile comes back now.
      // Android can also hand it back "live" but muted for good, which is just as
      // black, so a camera still muted after a moment is treated as gone.
      if (state.stream) {
        setTimeout(() => {
          if (document.hidden || !state.stream) return;
          if (cameraSending()) reviveCamera();
          else cameraLost({ force: true });
        }, 1200);
      }
    }
  });
  window.addEventListener("online", () => { updateSyncLabel(); retryStoredChunks(); });
  window.addEventListener("offline", updateSyncLabel);
  // A crashed or closed studio tab must not leave voice locked out forever.
  window.addEventListener("pagehide", () => cameraFlag(false));

  window.addEventListener("beforeunload", (event) => {
    if (state.recorder && state.recorder.state !== "inactive") { event.preventDefault(); event.returnValue = ""; }
  });

  /* Deep link straight into one idea.
     Without this, getting from a topic he has already chosen to actually
     recording it meant: open the topic, open the script workshop, go to the
     studio, then find the same card in the queue and tap it again. Four taps to
     reach a screen he had already told us he wanted. `?candidate=<uuid>` (or
     `?packet=<uuid>`) opens it directly; the opening chooser still appears if
     the opening is not settled, because that is a real decision and not a step
     to skip. An id that is not in the queue falls back to the list rather than
     erroring - the script may not be ready yet. */
  function openFromQuery() {
    var params = new URLSearchParams(window.location.search);
    if (batch) {
      if (!growthWeek && params.has("start") && batchQueueReady) {
        params.delete("start");
        history.replaceState({}, "", location.pathname + "?" + params.toString());
        const first = batch.items.find(item => !item.session && batchIdea(item));
        if (first && !batch.items.some(item => item.session)) chooseIdea(batchIdea(first));
      }
      return true;
    }
    // 25-Nov: "Finish recording" on Today links straight to the video to finish.
    var continueId = params.get("continue");
    if (continueId) {
      var rest = state.continueItems.find(function (item) { return item.continue_upload_id === continueId; });
      window.history.replaceState({}, "", `${pathPrefix}/record`);
      if (!rest) { showNotice("That video is no longer waiting to be finished."); return false; }
      state.queueTab = "continue";
      renderQueue();
      chooseIdea(rest);
      return true;
    }
    var candidateId = params.get("candidate");
    var packetId = params.get("packet");
    if (!candidateId && !packetId) return false;
    var wanted = state.ideas.find(function (idea) {
      return (candidateId && idea.candidate_id === candidateId)
        || (packetId && idea.packet_id === packetId);
    });
    if (!wanted) {
      showNotice("That script is not ready to record yet. Here is what is.");
      return false;
    }
    // Drop the query so a reload, or the back button, does not reopen it after
    // he has deliberately come back to the list.
    window.history.replaceState({}, "", `${pathPrefix}/record`);
    chooseIdea(wanted);
    return true;
  }

  if (batch) {
    document.body.classList.add("batch-session");
    if (growthWeek) {
      // Keep the primary action visible above the five script cards on phones.
      $("batchList").before($("batchNext"));
    }
    $("studioName").textContent = growthWeek ? "Instagram week " + growthWeek : "Recording batch";
    $("queueView").setAttribute("aria-labelledby", "batchProgress");
    $("batchRefresh").onclick = async () => {
      $("batchRefresh").disabled = true;
      $("syncState").textContent = "Checking your scripts";
      await loadQueue();
      $("batchRefresh").disabled = false;
    };
    $("batchEnd").onclick = () => {
      if (!growthWeek) {
        try { sessionStorage.removeItem(batchKey); } catch { /* videos are already kept separately */ }
      }
      location.replace(pathPrefix + "/today");
    };
    renderBatch();
  }
  $("readyTab").addEventListener("click", () => { state.queueTab = "ready"; renderQueue(); });
  $("continueTab").addEventListener("click", () => { state.queueTab = "continue"; renderQueue(); });
  updateSyncLabel();
  loadQueue().then(function () {
    try { openFromQuery(); } catch (error) { /* the list still works */ }
  });
  // Back on the page after sending a take: its progress is still at the top.
  function resumeSaves() {
    const lastSent = readTracked();
    const awaitingSave = batch?.items.find(item => item.session && !item.saved);
    if (awaitingSave && !window.TCEResume.owes(awaitingSave.session)) {
      trackFinish({ candidateId: awaitingSave.id, title: awaitingSave.title, sessionId: awaitingSave.session, at: Date.now() });
    } else if (lastSent && !awaitingSave) trackFinish(lastSent);
  }
  if (!growthWeek) resumeSaves();
  // A take left on its way from an earlier visit is sent from here too.
  window.TCEResume.drain();
})();
