/* Owner-only weekly studies. No network call to YouTube until playback is requested. */
(function () {
  "use strict";
  if (window.TCE_SCOPED) return;
  const prefix = location.pathname.indexOf("/tce/") === 0 ? "/tce" : "";
  const base = prefix + "/api/v1/hooks/studies";
  const esc = value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
  const states = {
    empty:"No relevant videos found this week.", checking:"Checking YouTube for this week’s leads.",
    unavailable:"YouTube was unavailable. The scheduled study will retry.",
    quota:"YouTube paused lookups. The study will retry after the daily limit resets.",
    refused:"YouTube refused the configured key. Check the connection.",
    no_key:"The YouTube connection needs a key."
  };
  const field = (name, title, value) => '<label class="studio-field">' + esc(title) +
    '<input name="' + name + '" maxlength="220" required value="' + esc(value) + '"></label>';
  const check = (name, title) => '<p><label><input type="checkbox" style="width:auto" name="' +
    name + '" required> ' + esc(title) + '</label></p>';
  function leadCard(root, v, data) {
    if (!/^[a-zA-Z0-9_-]{11}$/.test(v.id)) return;
    const card = document.createElement("details");
    card.className = "card";
    card.style.overflowWrap = "anywhere";
    const sample = v.sample || {};
    const approved = !!v.review?.signal_id;
    const lead = 'https://youtu.be/' + v.id;
    const score = v.multiple == null ? 'No reliable comparison' :
      v.multiple.toFixed(1) + '× the creator’s usual pace';
    card.innerHTML = '<summary>' + esc(v.lane) + ' · ' + esc(v.channel) + ' · ' + esc(score) + '</summary>' +
      '<h3>' + esc(v.title) + '</h3><p>' + Number(v.views).toLocaleString() + ' views in ' +
      esc(v.hours) + ' hours. ' + (v.multiple == null ? 'Not enough comparable views.' :
      esc(v.views_per_hour) + ' views per hour compared with a median of ' + esc(v.typical_per_hour) +
      ' on ' + esc(v.sample) + ' recent videos of similar length. Age and paid distribution may differ.') +
      '</p><p><a target="_blank" rel="noopener noreferrer" href="' + lead + '">Open original video</a></p>';
    root.append(card);
    if (approved) {
      const r = v.review;
      card.insertAdjacentHTML("beforeend", '<p>Reviewed and saved to Trends · ' +
        esc(data.prototypes[r.hook]?.name) + '</p><p>0s ' + esc(r.zero) + ' · 1s ' + esc(r.one) +
        ' · 3s ' + esc(r.three) + '</p><p>' + esc(r.question) + '</p>');
      return;
    }
    const clips = sample.frames || [];
    card.insertAdjacentHTML("beforeend", '<p><strong>Unverified opening.</strong> ' +
      (clips.length ? 'Measurements from a permitted sample are ready for review.' :
       'The suggestion comes from the title and topic. Only mark what you can see or hear.') + '</p>');
    if (clips.length) {
      const frames = document.createElement("div");
      frames.style.cssText = "display:flex;gap:6px";
      clips.forEach(c => {
        const img = document.createElement("img");
        img.alt = "Frame at " + c.s + " seconds";
        img.src = "data:image/jpeg;base64," + c.jpeg;
        img.style.cssText = "width:31%;min-width:0";
        frames.append(img);
      });
      card.append(frames);
    }
    if (v.embeddable) {
      const controls = document.createElement("div");
      const player = document.createElement("div");
      for (const [sec, muted, label] of [[0,1,'0s muted'],[1,1,'1s muted'],[3,1,'3s muted'],[0,0,'With sound']]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.className = "btn";
        button.addEventListener("click", () => {
          const frame = document.createElement("iframe");
          frame.title = "YouTube source";
          frame.style.cssText = "border:0;width:100%;height:340px";
          frame.allow = "autoplay; encrypted-media";
          frame.src = "https://www.youtube-nocookie.com/embed/" + v.id + "?playsinline=1&autoplay=1&start=" + sec +
            "&mute=" + muted + "&rel=0";
          player.replaceChildren(frame);
        });
        controls.append(button);
      }
      card.append(controls, player);
      card.insertAdjacentHTML("beforeend", "<p>Playback may start near a marked time. Leave it unverified if the video cannot play.</p>");
    } else if (!clips.length) {
      card.insertAdjacentHTML("beforeend", "<p>Embedded playback is unavailable. A permitted sample is needed to study this video.</p>");
      return;
    }
    const form = document.createElement("form");
    form.innerHTML = '<label class="studio-field">Proposed experiment<select name="hook">' +
      Object.entries(data.prototypes).map(([id,p]) => '<option value="' + esc(id) + '"' +
         (id === v.hook ? ' selected' : '') + '>' + esc(p.name) + '</option>').join('') +
      '</select></label><div class="study-trial"></div><details><summary>Review and save the reference</summary>' +
      '<p>This step is for the research team. The speaker can use the proposed opening without completing it.</p>' +
      field('zero','What is visible at 0 seconds?', '') +
      field('one','What changes at 1 second?', '') + field('three','What is clear at 3 seconds?', '') +
      (clips.length ? '<p>' + esc(clips.slice(1).map(c=>c.note).join(' · ')) + '</p>' : '') +
      field('line','First line, or indicate a silent opening',sample.first_line || '') +
      field('audio','What does sound add?',sample.sound || '') +
      field('question','Buyer question',v.question) +
      field('effort','Who supplies what?', '') +
      check('checked_muted','I reviewed the opening with sound off.') +
      check('checked_sound','I reviewed it with sound on.') +
      check('checked_mobile','I checked this prototype at phone size.') +
      '<div class="study-evidence"></div><p role="status"></p></details>';
    const trial = form.querySelector('.study-trial'), evidence = form.querySelector(".study-evidence");
    const msg = form.querySelector('[role="status"]');
    function change() {
      const id = form.elements.hook.value, p = data.prototypes[id];
      form.elements.checked_mobile.checked = false;
      trial.innerHTML = '<p>' + esc(p.experiment) + '</p>' +
        (p.preview ? '<p>Existing prototype on your footage</p><video controls playsinline preload="none" ' +
          'style="max-width:100%;max-height:380px" src="' + esc(prefix + "/api/v1/" + p.preview) + '"></video>' :
          '<p>Awaiting a verified prototype on your footage.</p>') +
        '<p><a class="btn" href="' + prefix + '/make?hook=' + encodeURIComponent(id) + '">Try this opening</a></p>';
      const matches = data.trials.map((v,i)=>[v,i]).filter(([t])=>t.hook_id === id);
      evidence.innerHTML = p.preview && matches.length ?
        '<label class="studio-field">Your recorded trial<select name="trial" required><option value="">Choose the matching edit</option>' +
        matches.map(([t,i])=>'<option value="'+i+'">'+esc(t.title)+' · '+esc(t.render_ref)+'</option>').join('') +
        '</select></label><button type="submit" class="btn primary">Save to Trends research</button>' :
        '<p>A verified prototype and a finished trial using this opening are required before saving.</p>';
      msg.textContent = "";
    }
    form.elements.hook.addEventListener("change", change);
    change();
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const payload = Object.fromEntries(new FormData(form));
      const t = data.trials[payload.trial];
      if (!t) return;
      delete payload.trial;
      Object.assign(payload, {upload_id:t.upload_id,render_ref:t.render_ref,
        prototype_version:data.prototypes[payload.hook].version});
      for (const k of ['checked_muted','checked_sound','checked_mobile']) payload[k] = form.elements[k].checked;
      const submit = form.querySelector('button[type="submit"]');
      submit.disabled = true;
      msg.textContent = 'Verifying the recorded edit and saving the reference';
      try {
        const r = await fetch(base + '/' + v.id + '/approve', {
          method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
        });
        const result = await r.json();
        if (!r.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Check the evidence fields and try again.');
        form.replaceChildren();
        form.textContent = 'Reviewed and saved to Trends research.';
      } catch (error) {
        msg.textContent = error.message;
        submit.disabled = false;
      }
    });
    card.append(form);
  }
  function mount() {
    const host = document.getElementById("hookTrending")?.closest("section");
    if (!host || host.dataset.studyMounted) return;
    host.dataset.studyMounted = "yes";
    const panel = document.createElement("details");
    panel.className = "card";
    panel.innerHTML = '<summary>Weekly creator study</summary><p role="status">Reading saved creator studies</p>';
    host.before(panel);
    const status = panel.querySelector("p");
    panel.addEventListener("toggle", async function load(){
      if (!panel.open || panel.dataset.loaded) return;
      panel.dataset.loaded = "yes";
      try {
        const response = await fetch(base,{credentials:"same-origin",cache:"no-store"});
        if (response.status === 403) return panel.remove();
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!panel.isConnected) return;
        status.textContent = (states[data.state] || '') + (data.observed ?
          ' Latest saved examples from ' + data.observed + '. Comparisons use lifetime views per hour. They do not establish sales.' :
          (!data.state ? 'The first scheduled study has not run yet.' : ''));
        for (const video of data.videos) leadCard(panel,video,data);
      } catch (_) {
        delete panel.dataset.loaded;
        status.textContent = "The study could not load. Close and reopen it to retry.";
      }
    });
  }
  const view = document.getElementById("view");
  if (view) {
    new MutationObserver(mount).observe(view, {childList:true});
    mount();
  }
})();
