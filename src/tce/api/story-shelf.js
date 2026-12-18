/* The owner records by role. The server owns clip order, replacement and the edit. */
(function () {
  "use strict";
  const path = "/hooks/business/storytelling";
  const enc = encodeURIComponent;
  const needsClip = step => step.kind !== "action";
  const editing = run => ["queued", "editing"].includes(run?.status);
  const stopTracks = stream => stream?.getTracks().forEach(t => t.stop());

  window.TCEStoryShelf = async function (root, {api, esc, prefix,scope}) {
    if (window.TCE_SCOPED && !window.TCE_STORY_TEST) return;
    let formats, sessions, canAdapt, archive;
    const pick = selector => root.querySelector(selector);
    const button = (key, label, style = "") =>
      `<button class="story-button ${style}" data-story="${esc(key)}" type="button">${esc(label)}</button>`;
    const sessionPath = run => path + "/sessions/" + enc(run.id);
    const stored = run => new Set(run.recorded || []);
    const count = run => run.steps.filter(needsClip).length;
    const setup = f => ({"One take":"One setup","Two takes":"Two roles","Three takes":"Three roles"})[f.effort] || f.effort;
    const resumable = run => run && (run.status !== "recording" || stored(run).size);
    const description = run => {
      if (run.status === "ready") return "Watch your edit";
      if (run.status === "failed") return "Review your clips";
      if (editing(run)) return "Check the edit";
      return `Continue · ${stored(run).size} of ${count(run)} saved`;
    };

    async function load() {
      root.innerHTML = '<p role="status">Getting your scripts and saved clips.</p>';
      try {
        const data = await api(path);
        if (!root.isConnected) return;
        formats = data.formats || [];
        archive = new Map((data.history || Object.values(data.sessions || {})).filter(resumable).map(s => [s.id,s]));
        canAdapt = data.can_adapt === true;
        sessions = new Map(Object.values(data.sessions || {}).map(s => [s.format_id, s]));
        const tabCount = window.tceStudioTabCount || (() => {});
        if (!formats.length) { root.hidden = true; tabCount("story", 0); return; }
        // 15-Dec (QC): the count is on the Storytelling tab, next to Classic formats' own.
        tabCount("story", formats.length);
      } catch (e) {
        if ([401,403,404].includes(e.status)) { root.hidden = true; (window.tceStudioTabCount || (() => {}))("story", 0); return; }
        root.innerHTML = '<p role="status">Storytelling scripts could not load.</p>' + button("reload","Try again");
        pick("button").onclick = load;
        return;
      }
      root.innerHTML = `<div class="story-heading"><div>
        <h2>Storytelling trends</h2><p>Pick a script. TCE guides each shot and puts the clips together.</p></div>
        <div class="story-tools">
        <label>Show<select data-story-filter>
          <option value="featured">Start with three</option>
          <option value="all">All ${formats.length} trends</option>
          <option value="saved">My recordings</option>
          <option value="solo">Simple solo videos</option>
          <option value="repeated">Across creators</option>
        </select></label>
        <label>Find a trend<input type="search" data-story-find placeholder="Try jacket or grades"></label></div></div>
        <p class="story-meta" data-story-total role="status"></p><div class="story-grid"></div>
        <dialog data-story-dialog aria-labelledby="story-title"></dialog>`;
      const filter = pick("[data-story-filter]"), search = pick("[data-story-find]");
      filter.onchange = () => {search.value = ""; cards();};
      search.oninput = () => { if (search.value.trim()) filter.value = "all"; cards(); };
      pick(".story-grid").onclick = e => {
        const choice = e.target.closest("[data-story-pick],[data-story-new]");
        if (choice) {
          const f = formats.find(f => f.id === (choice.dataset.storyPick || choice.dataset.storyNew));
          const id = choice.dataset.storySession;
          open(f,id === "new" ? null : id ? archive.get(id) : sessions.get(f.id));
        }
      };
      cards();
      if (location.hash === "#storytelling") root.scrollIntoView({block:"start"});
    }

    function cards() {
      const mode = pick("[data-story-filter]").value;
      const query = pick("[data-story-find]").value.toLowerCase().trim();
      const shown = formats.filter(f => {
        if (mode === "featured") return f.featured;
        if (mode === "solo") return /one take|point/i.test(f.effort);
        if (mode === "repeated") return /across creators/i.test(f.evidence_label);
        return [f.title,f.description,f.effort,f.film,f.evidence_label,f.steps.map(s=>s.label+" "+s.direction).join(" "),f.lines.join(" ")].join(" ").toLowerCase().includes(query);
      });
      const saved = archive.size;
      if (mode === "saved") {
        pick("[data-story-total]").textContent = saved ? `${saved} saved ${saved === 1 ? "video" : "videos"} · Newest first` : "Your recordings will appear here.";
        pick(".story-grid").innerHTML = [...archive.values()].sort((a,b)=>b.updated_at.localeCompare(a.updated_at)).map(s => {
          const f = formats.find(item=>item.id === s.format_id);
          if (!f) return "";
          return `<article class="story-card">
            <div class="story-meta">${esc(new Date(s.updated_at).toLocaleString())}</div>
            <h3>${esc(f.title)}</h3><p dir="auto">${esc(s.lines[0])}</p>
            <button type="button" class="story-button" data-story-pick="${esc(f.id)}" data-story-session="${esc(s.id)}">${description(s)}</button>
          </article>`;
        }).join("");
        return;
      }
      pick("[data-story-total]").textContent = shown.length ?
        `${shown.length} of ${formats.length} trends${saved ? " · " + saved + (saved === 1 ? " saved video" : " saved videos") : ""}` :
        "No matching trends. Try a different search.";
      pick(".story-grid").innerHTML = shown.map(f => {
        const run = sessions.get(f.id);
        return `<article class="story-card"><div class="story-meta">${esc(f.evidence_label)} · ${esc(setup(f))} · ${count(f)} clips</div>
          <h3>${esc(f.title)}</h3><p>${esc(f.description)}</p>
          <button type="button" class="story-button" data-story-pick="${esc(f.id)}">${resumable(run) ? description(run) : "See script & record"}</button>
          ${resumable(run) ? `<button type="button" class="story-button subtle" data-story-new="${esc(f.id)}" data-story-session="new">New video</button>` : ""}</article>`;
      }).join("");
    }

    function open(format,run) {
      const dialog = pick("dialog");
      if (dialog.open) return;
      const $ = selector => dialog.querySelector(selector);
      let draft = [...format.lines], index = 0, practice = 0;
      let book,topic='',ticket,transfer,discarded=false;
      const mediaKey='story:'+format.id;
      const media=value=>window.TCEStudio.pendingMedia(scope,mediaKey,value);
      const snapshot=()=>({draft,topic,working:[...dialog.querySelectorAll('textarea')].map(el=>el.value)});
      function applyDraft(saved){
        if(!alive())return;
        if(Array.isArray(saved.draft) && saved.draft.length===format.lines.length)draft=saved.draft;
        topic=saved.topic || '';
        const edit=saved.working?.length===draft.length;
        intro(edit);
        if(edit)dialog.querySelectorAll('textarea').forEach((el,i)=>el.value=saved.working[i]);
      }
      function save(lazy=false){return book?.save(snapshot(),lazy);}
      function storeClip(){
        if(!ticket)ticket=window.TCEStudio.operationId();
        return media({blob,run,index,ticket});
      }
      async function loadDraft() {
        // Paint the script immediately. Keep editing locked until the
        // saved draft arrives so a late reply cannot erase a new line.
        if(resumable(run))frame('<p>Checking your recording and unsent clips.</p>','','Opening your recording');
        else {
          intro();
          dialog.querySelectorAll('button:not([data-story="close"]),input,textarea').forEach(el=>el.disabled=true);
          message("Example script · Checking for your private draft.");
        }
        const pending=await media().catch(()=>null);
        if(!alive())return;
        if(pending?.blob && pending.run?.format_id===format.id){
          run=pending.run;index=pending.index;blob=pending.blob;ticket=pending.ticket;
          frame('<p data-story-live>Unsent recording · '+esc(run.steps[index].label)+'</p>',
            button("retry","Retry upload","main")+button("discard","Discard & retake"),'Recover your take');
          return;
        }
        if(resumable(run)){
          frame("<h3>Opening your recording</h3>","","Your saved video");
          check();return;
        }
        let restored=false;
        book=await window.TCEStudio.rehearsal(api,scope,'story-'+format.id,dialog,data=>{restored=true;applyDraft(data);});
        if(!alive())return;
        if(!restored){lock(false);message("");}
        book.mount();
      }
      let stream, recorder, blob, pollTimer, ticker, disconnected, cameraRequest = 0;
      let saving = false, adapting = false, closed = false;
      const alive = () => !closed && dialog.open && root.isConnected;
      const message = (text, error = false) => {
        const p = $("[role=status]");
        if (!p) return;
        p.textContent = text;
        p.classList.toggle("story-error",error);
      };
      function frame(body, actions, step = "Storytelling trends") {
        dialog.innerHTML = `<div class="story-bar"><div><div class="story-meta">${esc(step)}</div>
          <h2 id="story-title">${esc(format.title)}</h2></div>${button("close","Close","subtle")}</div>
          <div class="story-body">${body}</div><div class="story-controls"><div role="status" aria-live="polite"></div>
          <div class="story-actions">${actions}</div></div>`;
        if(run?.last_good_url && /^\/api\/v1\//.test(run.last_good_url) && run.status!=="ready"){
          $(".story-body").insertAdjacentHTML("beforeend",'<a class="story-button subtle" href="'+esc(prefix+run.last_good_url)+'" target="_blank" rel="noopener">Previous cut</a>');
        }
        dialog.scrollTop = 0;
        if (dialog.open) dialog.focus({preventScroll:true});
      }
      function retain(s) {
        if (resumable(s)) {
          archive.set(s.id,s);
          const latest = sessions.get(format.id);
          if (!latest || latest.updated_at <= s.updated_at) sessions.set(format.id,s);
        }
        run = s;
        if (root.isConnected) cards();
      }
      function release() {
        cameraRequest++;
        stopTracks(stream);
        stream = null;
      }
      function leave() {
        if (closed) return;
        closed = true;
        clearTimeout(pollTimer);
        clearInterval(ticker);
        disconnected.disconnect();
        window.removeEventListener("pagehide",leave);
        window.removeEventListener("beforeunload",warn);
        if(book)void book.flush();
        if (recorder?.state === "recording") recorder.stop();
        release();
        dialog.close();
        dialog.replaceChildren();
        pick("[data-story-filter]")?.focus({preventScroll:true});
      }
      function warn(e) {
        if (recorder || blob) { e.preventDefault(); e.returnValue = ""; }
      }
      function close() {
        if (saving && !adapting) { message("Please wait while TCE saves this step."); return; }
        if(recorder || blob){
          if(!confirm("Discard this unsaved clip? Your saved clips stay in TCE."))return;
          discarded=true;void media(null).catch(()=>{});
        }
        leave();
      }
      function lock(value) {
        saving = value;
        dialog.querySelectorAll("button,input,textarea").forEach(el => {el.disabled = value;});
      }
      const sources = () => `<details class="story-details"><summary>Why try this · ${esc(format.evidence_label)}</summary>
        <p>${esc(format.why)}</p><p>${esc(format.evidence)}</p><div class="story-links">
        ${(format.sources || []).filter(s => /^https:\/\//i.test(s.url)).map(s =>
          `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.label)} ↗</a>`).join("")}</div></details>`;
      function roleText(text,lines) {
        if (format.id !== "two-role-sale" || !lines.some((line,i)=>line !== format.lines[i])) return text;
        return text.replace(/\bDJ\b/g,"Expert");
      }
      function speaker(i,lines = draft) {
        const role = format.steps.find(s => s.kind === "speech" && s.line_index === i)?.label;
        return role && !/^Line [0-9]/.test(role) && role !== "Narration" ? roleText(role,lines) : "";
      }
      const script = lines => `<ol class="story-lines">${lines.map((l,i) =>
        `<li>${speaker(i,lines) ? '<strong class="story-role">'+esc(speaker(i,lines))+'</strong>' : ""}<span dir="auto"><q>${esc(l)}</q></span></li>`).join("")}</ol>`;
      async function adapt() {
        topic = $("[data-story-topic]").value.trim();
        const started = performance.now();
        adapting = true;
        lock(true);
        $('[data-story="close"]').disabled = false;
        const update = () => {
          const sec = Math.round((performance.now()-started)/1000);
          message(`Writing your version of “${format.title}” · ${sec}s elapsed. Your current script stays here until the new lines arrive.`);
        };
        update();
        ticker = setInterval(update,1000);
        try {
          const data = await api(path + "/adapt",{method:"POST",body:{format_id:format.id,topic}});
          if (!alive()) return;
          if (!Array.isArray(data.lines) || data.lines.length !== format.lines.length ||
              !data.lines.every(l => typeof l === "string" && l.trim())) throw new Error("The draft is incomplete. Try another topic.");
          draft = data.lines;
          intro();save();
          message("Your AI draft is ready. Check facts, ratings and on-screen cues before filming.");
        } catch (e) {
          if (alive()) message((e.message || "Writing was interrupted.") + " Your previous script is still here.",true);
        } finally {
          clearInterval(ticker);
          adapting = false;
          if (alive()) lock(false);
        }
      }
      function intro(edit = false) {
        release();
        const lines = edit ? draft.map((l,i) => `<label>Line ${i+1} ${esc(speaker(i))}<textarea required maxlength="240" rows="2" dir="auto">${esc(l)}</textarea></label>`).join("") : script(draft);
        const writer = !edit && canAdapt ? `<div class="story-writer">
          <label>Topic (optional)<input type="text" data-story-topic maxlength="180" value="${esc(topic)}" placeholder="Use my business context"></label>
          ${button("adapt","Write with AI")}</div>` : "";
        frame(`${writer}<div class="story-meta">Say this aloud · Finished order</div>${lines}
          ${edit ? '<p class="story-small">Keep the same roles, props and gestures. TCE uses your words with this shot plan.</p>' : ""}
          <div class="story-instruction"><div class="story-meta">Do this silently</div><p>${esc(roleText(format.film,draft))}</p></div>
          <p><strong>The edit</strong></p><p>${esc(format.edit)}</p>${sources()}
          <p class="story-small">Private draft. Nothing is posted automatically.</p>`,
          edit ? button("apply","Use my words","main") + button("cancel","Cancel") :
            button("start","Guide me through it","main") + button("rehearse","Rehearse first") + button("adjust","Edit words"),
          `${setup(format)} · ${count(format)} clips`);
        book?.mount();
        if (edit) $("textarea")?.focus();
      }
      async function start() {
        if(book?.conflict){message("Compare the two drafts before recording.",true);return;}
        lock(true);
        message("Preparing the camera cues and recording order.");
        try {
          await book?.flush();
          if(book?.conflict){lock(false);message("Compare the two drafts before recording.",true);return;}
          const s = await api(path + "/sessions",{method:"POST",body:{format_id:format.id,lines:draft}});
          if (!alive()) return;
          retain(s);
          saving = false;
          cue(0);
        } catch(e) {lock(false);message(e.message || "Could not start. Check your words and try again.",true);}
      }
      function resume() {
        if (editing(run)) { progress(); return; }
        if (run.status === "ready") { ready(); return; }
        const first = run.steps.findIndex(s => needsClip(s) && !stored(run).has(s.id));
        if (first < 0) { review(); return; }
        let i = first;
        while (i > 0 && !needsClip(run.steps[i-1])) i--;
        cue(i);
      }
      // One cue on screen: the words to say or the move to make, then how. Shared by
      // the rehearsal (camera off, no session) and the recording walk.
      function signalFor(steps, step) {
        const targets = [...new Set(steps.map(s => s.target).filter(Boolean))];
        return targets.length ? `<div class="story-targets">${targets.map(t =>
          `<span class="${step.target === t ? "current" : ""}">${esc(t)}</span>`).join("")}</div>` : "";
      }
      function instructionFor(step, lines, rehearsing = false) {
        const silent = step.kind !== "speech";
        const label = silent ? "Do this silently" : "Say this aloud";
        const text = !silent && step.line_index != null ? lines[step.line_index] : roleText(step.direction,lines);
        const advice = rehearsing ? "Practice the move. Nothing is recorded." :
          step.sound ? "Record the real sound." : step.kind === "action" ? "No recording needed for this step." : "Record this shot without speaking.";
        return `<div class="${silent ? "story-instruction" : "story-prompt"}"><div class="story-meta">${esc(label)}</div>
          <p class="story-cue" dir="auto">${silent ? esc(text) : "<q>"+esc(text)+"</q>"}</p></div>
          ${silent ? `<p class="story-advice">${advice}</p>` :
            `<div class="story-instruction"><div class="story-meta">Acting note · Do not read</div><p>${esc(step.direction)}</p></div>`}`;
      }
      // Rehearsal: the same cues in filming order with the camera and microphone off.
      // Nothing is saved and no take set is started; the last screen is the story order.
      function rehearse(i) {
        release();
        const steps = format.steps;
        if (i >= steps.length) { rehearsed(); return; }
        practice = Math.max(0, i);
        const step = steps[practice];
        frame(`<progress value="${practice+1}" max="${steps.length+1}" aria-label="Rehearsal steps"></progress>
          <h3>${esc(roleText(step.label,draft))}</h3>${signalFor(steps,step)}
          <div class="story-stage story-rehearsal"><div>${instructionFor(step,draft,true)}</div></div>`,
          button("practice-next",step.kind === "speech" ? "Next cue" : "I'm ready","main") +
            (practice ? button("practice-back","Back","subtle") : "") + button("practice-stop","Back to script","subtle"),
          `Rehearsal · Camera and microphone off · Cue ${practice+1} of ${steps.length}`);
      }
      function rehearsed() {
        practice = format.steps.length;
        frame(`<progress value="1" max="1" aria-label="Rehearsal steps"></progress><h3>Story order</h3>
          <div class="story-meta">Say this aloud · Finished order</div>${script(draft)}
          <div class="story-instruction"><div class="story-meta">The edit · Do not read</div><p>${esc(format.edit)}</p></div>`,
          button("start","Guide me through it","main") + button("rehearse","Rehearse again") + button("practice-back","Back","subtle"),
          "Rehearsal · Camera and microphone off");
      }
      function cue(i) {
        if (i >= run.steps.length) { review(); return; }
        index = i;
        const step = run.steps[i], saved = stored(run).has(step.id);
        const signal = signalFor(run.steps,step);
        const instruction = instructionFor(step,run.lines);
        const camera = `<div class="story-camera"><video autoplay muted playsinline aria-label="Your framing"></video>
          <span data-story-live>Camera off</span></div>`;
        const jump = i ? button("back","Back","subtle") : "";
        if (!needsClip(step)) release();
        frame(`<progress value="${i+1}" max="${run.steps.length}" aria-label="Filming steps"></progress>
          <h3>${esc(roleText(step.label,run.lines))}</h3>${signal}
          <div class="story-stage"><div>${instruction}</div>${needsClip(step) ? camera : ""}</div>`,
          (needsClip(step) ? button("record",saved ? "Retake clip" : "Record clip","main") +
            (saved ? button("next","Keep saved clip") : "") +
            `<label class="story-button subtle">Use file<input type="file" accept="video/mp4,video/webm,video/quicktime,.mov" data-story-file></label>` :
            button("next","I'm ready","main")) + jump +
            (stored(run).size === count(run) ? button("review","All clips","subtle") : ""),
          `Step ${i+1} of ${run.steps.length} · ${stored(run).size} ${stored(run).size === 1 ? "clip" : "clips"} saved`);
        if (needsClip(step)) connectCamera();
      }
      async function connectCamera() {
        const token = ++cameraRequest;
        const video = $("video"), b = $('[data-story="record"]');
        b.disabled = true;
        message("Opening the camera and microphone. Allow both to record here.");
        try {
          if (!window.MediaRecorder || !navigator.mediaDevices?.getUserMedia) throw new Error();
          if (!stream?.active || stream.getTracks().some(t=>t.readyState !== "live")) {
            stopTracks(stream);
            const next = await navigator.mediaDevices.getUserMedia({video:{facingMode:"user",width:{ideal:1080},height:{ideal:1920},aspectRatio:{ideal:9/16}}, audio:true});
            if (token !== cameraRequest || !alive()) {stopTracks(next);return;}
            stream = next;
          }
          video.srcObject = stream;
          video.muted = true;
          await video.play();
          if (token !== cameraRequest || !alive()) return;
          b.textContent = stored(run).has(run.steps[index].id) ? "Retake clip" : "Record clip";
          $("[data-story-live]").textContent = "Preview";
          message("Camera on. Tap when ready.");
        } catch (_) {
          if (token !== cameraRequest || !alive()) return;
          release();
          message("Allow camera and microphone access, then retry. You can also use an MP4, MOV or WebM file.",true);
          b.textContent = "Retry camera";
        } finally {if (!saving) b.disabled = false;}
      }
      function record() {
        if (!stream?.active || stream.getTracks().some(t=>t.readyState !== "live")) {connectCamera();return;}
        const chunks = [];
        try {
          const mime = ["video/webm;codecs=vp8,opus","video/mp4","video/webm"].find(t => MediaRecorder.isTypeSupported(t));
          if (!mime) throw new Error();
          recorder = new MediaRecorder(stream,{mimeType:mime,videoBitsPerSecond:5000000});
          recorder.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
          recorder.onstop = () => {
            if (!alive()){
              if(chunks.length && !discarded){blob=new Blob(chunks,{type:mime.split(";")[0]});void storeClip().catch(()=>{});}
              return;
            }
            clearInterval(ticker);
            const failed = !recorder || !chunks.length;
            recorder = null;
            if (failed) {
              cue(index);
              message("The clip was interrupted. Please record this step again.", true);
              return;
            }
            blob = new Blob(chunks,{type:mime.split(";")[0]});
            upload();
          };
          recorder.onerror = () => { clearInterval(ticker); recorder = null; };
          recorder.start(1000);
        } catch (_) {
          recorder = null;
          message("This browser could not start recording. Choose an MP4, MOV or WebM clip.",true);
          return;
        }
        $(".story-actions").innerHTML = button("stop","Stop & save clip","stop");
        const started = performance.now();
        const tick = () => {
          const seconds = Math.floor((performance.now()-started)/1000);
          $("[data-story-live]").textContent = `Recording · ${seconds}s`;
          if (seconds >= 88 && recorder?.state === "recording") dispatch("stop");
        };
        tick();
        ticker = setInterval(tick,500);
        message("Stop when done. Recording stops automatically at 88 seconds.");
      }
      async function upload() {
        if (blob.size > 128 * 1024 * 1024) {
          blob = null;
          cue(index);
          message("This clip is too large. Use a file up to 128 MB and 90 seconds.",true);
          return;
        }
        const step = run.steps[index], ordinal = run.steps.slice(0,index+1).filter(needsClip).length;
        lock(true);
        cameraRequest++;
        $("[data-story-live]").textContent = "Saving";
        const label = `Saving clip ${ordinal} of ${count(run)}`;
        message(label + ".");
        try {
          let onDevice=true;
          await storeClip().catch(()=>{onDevice=false;});
          if(!alive())return;
          if(!onDevice)message(label+". Storage unavailable. Keep this window open.");
          $(".story-actions").innerHTML=button("abort","Cancel upload");
          const s = await new Promise((resolve,reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open("PUT", prefix + "/api/v1" + sessionPath(run) + "/takes/" + enc(step.id));
            transfer=xhr;
            xhr.setRequestHeader("Content-Type",blob.type.split(";")[0] || "application/octet-stream");
            xhr.setRequestHeader("X-Request-ID",ticket);
            xhr.onabort=()=>reject(new Error("Upload cancelled. The clip is still here."));
            xhr.timeout = 120000;
            xhr.upload.onprogress = e => {
              if (e.lengthComputable) message(e.loaded === e.total ? "Checking the video and saving this clip." :
                `${label} · ${Math.round(100*e.loaded/e.total)}%`);
            };
            xhr.onerror = xhr.ontimeout = () => reject(new Error("Connection interrupted. The clip is still available here."));
            xhr.onload = () => {
              let data;
              try {data = JSON.parse(xhr.responseText);} catch (_) { /* Proxy errors can be HTML. */ }
              if (xhr.status >= 200 && xhr.status < 300 && data?.recorded?.includes(step.id)) resolve(data);
              else reject(new Error(typeof data?.detail === "string" ? data.detail : "The clip could not be saved. Retry or record it again."));
            };
            xhr.send(blob);
          });
          transfer=null;
          await media(null).catch(()=>{});
          if (!alive()) return;
          retain(s);
          blob = ticket = null;
          saving = false;
          cue(index+1);
        } catch (e) {
          if (!alive()) return;
          release();
          lock(false);
          $("[data-story-live]").textContent = "Not saved";
          message(e.message,true);
          $(".story-actions").innerHTML = button("retry","Retry upload","main") + button("discard","Discard & retake");
        }
      }
      function review() {
        release();
        const failed = run.status === "failed";
        const done = run.status === "ready";
        const rows = run.steps.map((s,i)=>({s,i})).filter(({s})=>needsClip(s));
        frame(`<h3>${done ? "Change a clip" : "Your clips are saved"}</h3>
          <p>${done ? "Saving a replacement will require a new edit." : esc(format.edit)}</p>
          <ol class="story-clips">${rows.map(({s,i},j) =>
            `<li><div><strong>${j+1} · ${esc(roleText(s.label,run.lines))}</strong><p dir="auto">${s.kind === "speech" ? "<q>"+esc(run.lines[s.line_index])+"</q>" : esc(s.direction)}</p></div>
            ${button("take-"+i,"Retake","subtle")}</li>`).join("")}</ol>
          <details class="story-details"><summary>Read in finished order</summary>${script(run.lines)}</details>`,
          done ? button("watch","Back to video","main") :
            button("finish",failed ? "Retry automatic edit" : "Make my video","main"), `${count(run)} clips saved`);
        if (failed) message(run.message || "TCE could not finish the edit. You can try again.",true);
      }
      async function finish() {
        lock(true);
        message("Sending the saved clips to the editor.");
        try {
          const s = await api(sessionPath(run)+"/finish",{method:"POST"});
          if (!alive()) return;
          saving = false;
          retain(s);
          resume();
        } catch (e) {
          if (!alive()) return;
          lock(false);
          message(e.message,true);
          $(".story-actions").innerHTML = button("check","Check saved clips","main");
        }
      }
      function progress() {
        frame(`<h3>Making your video</h3><progress value="${Number(run.progress)||0}" max="100" aria-label="Edit progress"></progress>
          <p>You can close this window. Choose My recordings to come back to your edit.</p>`,"","Automatic edit");
        message(`${run.message || "Waiting for the editor"} · ${Number(run.progress)||0}%`);
        pollTimer = setTimeout(check,1800);
      }
      async function check() {
        clearTimeout(pollTimer);
        message("Checking your saved clips and edit progress.");
        $(".story-actions").replaceChildren();
        try {
          const s = await api(sessionPath(run), {retry:false});
          if (!alive()) return;
          retain(s);
          resume();
        } catch (e) {
          if (!alive()) return;
          message(e.message || "Could not reach the editor.",true);
          $(".story-actions").innerHTML = button("check","Check again","main");
        }
      }
      function ready() {
        const url = esc(prefix + "/api/v1" + sessionPath(run) + "/output");
        const tag = "&amp;v="+enc(run.updated_at);
        frame(`<video class="story-output" playsinline controls preload="metadata" src="${url}?download=false${tag}"></video>
          <p>Private preview. Nothing has been published.</p>
          ${(run.warnings||[]).map(w => `<p class="story-warning">${esc(w)}</p>`).join("")}${sources()}`,
          `<a class="story-button main" download href="${url}?download=true${tag}">Download MP4</a>` +
          button("review","Retake a clip"),"Edit complete");
        $("video").onerror = () => message("Playback is unavailable. Try downloading the MP4.",true);
      }
      function dispatch(key) {
        if (key === "close") {close();return;}
        if(key==="abort"){transfer?.abort();return;}
        if (saving) return;
        if (key.startsWith("take-")) { cue(Number(key.slice(5))); return; }
        switch(key) {
          case "adapt": adapt(); break;
          case "adjust": intro(true); break;
          case "cancel": intro();save(); break;
          case "apply": {
            const fields = [...dialog.querySelectorAll("textarea")];
            const empty = fields.find(t=>!t.value.trim());
            if (empty) {empty.focus();message("Fill in each line before recording.",true);return;}
            draft = fields.map(t=>t.value.trim());
            intro();save(); break;
          }
          case "start": start(); break;
          case "rehearse": rehearse(0); break;
          case "practice-next": rehearse(practice+1); break;
          case "practice-back": rehearse(practice-1); break;
          case "practice-stop": intro(); break;
          case "next": cue(index+1); break;
          case "back": cue(index-1); break;
          case "record": record(); break;
          case "stop":
            if (recorder?.state === "recording") {
              $('[data-story="stop"]').disabled = true;
              message("Finishing the clip.");
              recorder.stop();
            }
            break;
          case "discard": void media(null).catch(()=>{});blob=ticket=null;cue(index);break;
          case "retry": upload(); break;
          case "review": review(); break;
          case "watch": ready(); break;
          case "finish": finish(); break;
          case "check": check(); break;
        }
      }
      dialog.onclick = e => {
        const b = e.target.closest("[data-story]");
        if (b && !b.disabled) dispatch(b.dataset.story);
      };
      dialog.oninput=e=>{
        if(e.target.matches('[data-story-topic]'))topic=e.target.value;
        if(e.target.matches('textarea,[data-story-topic]'))save(true);
      };
      dialog.onchange = e => {
        if (!e.target.matches("[data-story-file]") || saving) return;
        const file = e.target.files[0];
        if (!file) return;
        if (!["","application/octet-stream","video/mp4","video/webm","video/quicktime","video/x-m4v"].includes(file.type.split(";")[0].toLowerCase())) {message("Choose an MP4, MOV or WebM video.",true);return;}
        blob = file;
        upload();
      };
      dialog.oncancel = e => {e.preventDefault();close();};
      disconnected = new MutationObserver(() => {if (!root.isConnected) leave();});
      disconnected.observe(document.getElementById("view") || document.body,{childList:true,subtree:true});
      window.addEventListener("pagehide",leave);
      window.addEventListener("beforeunload",warn);
      dialog.showModal();
      void loadDraft();
    }
    await load();
  };
})();
