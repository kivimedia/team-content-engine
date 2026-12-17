/* Creator-facing production workflow. The URL carries server IDs so a saved video can resume. */
(function () {
  "use strict";
  const enc = encodeURIComponent;
  const recipeFields = {
    "comment-answer": [["comment", "Viewer question", "text"]],
    "payoff-rewind": [["result_s", "When the finished result appears (seconds)", "number"]],
    "blind-ab": [["a_s", "Option A starts at (seconds)", "number"], ["b_s", "Option B starts at (seconds)", "number"], ["winner", "Winning option", "winner"]],
    "mistake-replay": [["mistake_s", "Mistake at (seconds)", "number"], ["correction_s", "Correction at (seconds)", "number"]],
    "hands-sound-first": [["action_s", "First action at (seconds)", "number"], ["original_action_audio", "This take includes the original sound", "checkbox"]],
    "beat-the-clock": [["challenge_start_s", "Timer starts at (seconds)", "number"], ["challenge_end_s", "Timer stops at (seconds)", "number"]],
    "split-screen": [["before_s", "Before at (seconds)", "number"], ["after_s", "After at (seconds)", "number"]],
    "background-jump": [["background_picture", "Background image", "picture"]],
    "proof-pop": [["proof_picture", "Proof image", "picture"]]
  };
  function getValues(root, selector) {
    const data = {};
    root.querySelectorAll(selector).forEach(el => {
      if (el.type === "checkbox") data[el.name] = el.checked;
      else if (el.value.trim() !== "") data[el.name] = el.type === "number" ? Number(el.value) : el.value.trim();
    });
    return data;
  }
  function stage(label, body) { return '<section class="studio-step"><h2>' + label + '</h2>' + body + '</section>'; }
  function button(action, label, main) {
    return '<button type="button" class="btn ' + (main ? 'primary' : 'quiet') + '" data-do="' + action + '">' + label + '</button>';
  }
  function opt(esc, value, label, selected) {
    return '<option value="' + esc(value) + '"' + (selected ? ' selected' : '') + '>' + esc(label) + '</option>';
  }
  function addressed(base, obj) {
    const search = new URLSearchParams();
    Object.keys(obj).forEach(k => { if (obj[k]) search.set(k, obj[k]); });
    return base + (search.size ? '?' + search.toString() : '');
  }
  function track(root, selector, text) {
    const line = root.querySelector(selector);
    if (line) line.textContent = text;
  }
  function setStatus(ctx, status) {
    track(ctx.root, '[data-progress]', status);
    ctx.env.status(status);
  }
  function safeWeb(url) {
    try { const u = new URL(url); return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : ''; }
    catch (_) { return ''; }
  }
  async function uploadFile(url, file, progress, field, extra) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest(), data = new FormData();
      data.append(field || 'file', file);
      Object.entries(extra || {}).forEach(([key,value]) => data.append(key,value));
      xhr.open('POST', url);
      xhr.upload.onprogress = event => { if (event.lengthComputable) progress('Uploading ' + Math.round(event.loaded / event.total * 100) + '%'); };
      xhr.onload = () => {
        let result = {}; try { result = JSON.parse(xhr.responseText); } catch (_) {}
        if (xhr.status >= 200 && xhr.status < 300) resolve(result);
        else reject(new Error(typeof result.detail === 'string' ? result.detail : 'The upload could not finish. Choose the file and retry.'));
      };
      xhr.onerror = () => reject(new Error('The upload lost its connection. Your saved draft is ready to retry.'));
      xhr.send(data);
    });
  }
  function pickHook(ctx) {
    const hooks = ctx.library.hooks || [];
    const exact = hooks.find(h => h.id === ctx.hookId);
    if (exact) return exact;
    const assigned = hooks.find(h => h.pick && h.pick.candidate_id === ctx.candidate);
    const fit = ctx.format === 'blind-comparison' ? 'blind-ab' : ctx.format === 'comment-test' ? 'comment-answer' :
      ctx.format === 'progress-series' ? 'payoff-rewind' : 'whip-in';
    const frozen = ctx.row?.edit_plan?.studio_opening?.hook_id || ctx.row?.studio_opening?.hook_id;
    const suggested = ctx.brief?.suggestions?.[0]?.id;
    return hooks.find(h=>h.id===frozen) || assigned || hooks.find(h=>h.id===(ctx.format ? fit : suggested)) || hooks.find(h=>h.id===fit) || hooks[0];
  }
  function readInputs(ctx) { return getValues(ctx.root, '[data-hook-input]'); }
  function updateUrl(ctx) {
    history.replaceState({}, '', addressed(ctx.env.prefix + '/make', {candidate:ctx.candidate, upload:ctx.upload,
      format:ctx.format, hook:ctx.hookId, mode:ctx.mode, source:ctx.source, episode:ctx.candidate ? null : ctx.episode}));
  }
  function fieldHtml(ctx, field) {
    const [key, label, type] = field, esc = ctx.env.esc;
    const val = ctx.inputs[key] ?? (key === 'comment' ? ctx.brief?.prepared_comment : undefined);
    if (key === 'proof_picture' && ctx.candidate && !ctx.upload) {
      const approved = ctx.brief?.approved_picture;
      const source = ctx.env.prefix+'/api/v1/hooks/studio/candidates/'+enc(ctx.candidate)+'/proof/';
      if (approved) return '<figure><figcaption>Approved for this video</figcaption><img style="max-width:100%;max-height:240px" alt="Approved proof" src="'+esc(source+enc(approved))+'"></figure>'
        +button('remove-proof','Remove approved picture',false);
      return '<label>Picture for this topic<input type="file" accept="image/png,image/jpeg,image/webp" data-proof-file></label>'
        +'<p>Use a picture you have permission to show. Hide any private details first.</p>'
        +button('approve-proof','Approve for this video',false);
    }
    if (type === 'picture' && !ctx.upload) return '<p>' + esc(label) + ': attach it after recording.</p>';
    if (type === 'picture' || type === 'winner') {
      const options = type === 'winner' ? [{id:'A',note:'A'},{id:'B',note:'B'}] : (ctx.row?.pictures || []);
      return '<label>' + esc(label) + '<select name="' + key + '" data-hook-input>' + opt(esc,'','Choose',!val) +
        options.map((p,i)=>opt(esc,p.id,p.note || 'Picture ' + (i+1),p.id === val)).join('') + '</select></label>';
    }
    if (type === 'checkbox') return '<label class="studio-check"><input type="checkbox" data-hook-input name="' + key + '"' +
      (val ? ' checked' : '') + '>' + esc(label) + '</label>';
    return '<label>' + esc(label) + '<input name="' + key + '" data-hook-input type="' + type + '"' +
      (type === 'number' ? ' min="0" step="0.01" inputmode="decimal"' : ' maxlength="200"') + ' value="' + esc(String(val ?? '')) + '"></label>';
  }
  function ideaBrief(ctx) {
    const idea = ctx.big?.idea;
    if (!ctx.candidate && ctx.format && !idea) {
      const msg = ctx.big?.detail || 'Checking the saved idea for this format.';
      return stage('Your video plan', '<p data-research-state>' + ctx.env.esc(msg) + '</p>' + button('retry-research','Refresh my plan',false));
    }
    if (ctx.candidate && ctx.format==='progress-series' && ctx.big?.production?.next_episode) {
      const next=ctx.big.production.next_episode;
      const url=addressed(ctx.env.prefix+'/make',{format:ctx.format,episode:next});
      return stage('Your progress series','<a class="btn quiet" href="'+ctx.env.esc(url)+'">Plan episode '+Number(next)+'</a>');
    }
    if (!idea || ctx.candidate) return '';
    const esc = ctx.env.esc;
    const next = ctx.format==='progress-series' && ctx.episode>1;
    // T-29310: the interviewer's question before a line is added in the edit, never said
    // by him and never on the prompter, so it shows apart from his words.
    const asked = (s)=>s.asks ? '<span class="studio-asks" data-asks><i>Interviewer voice, added in the edit</i> ' + esc(s.asks) + '</span>' : '';
    const lines = (idea.steps || []).map((s,i)=>'<label><b>' + (i+1) + '. ' + esc(s.label) + '</b>' + asked(s) +
      '<span>' + esc(s.line || '') + '</span><textarea data-shot name="' + esc(s.step) + '" maxlength="500" rows="2">' +
      (next ? '' : esc(idea.steps.some(row=>Object.hasOwn(row,'say')) ? (s.say || '') : (s.line || ''))) + '</textarea></label>').join('');
    const sources = (idea.sources || []).filter(s => safeWeb(s.url)).map(s=>'<a href="' + esc(safeWeb(s.url)) +
      '" target="_blank" rel="noopener">' + esc(s.title || s.url) + '</a>').join(' · ');
    const asset=ctx.format==='sourced-reaction' ? '<label>Source footage<select data-asset><option value="native">Finish as a credited remix in the original platform</option><option value="owned">Use an image I own or have permission to use</option></select></label><label>Source credit<input data-credit maxlength="180"></label>' : '';
    return stage((next ? 'Episode '+ctx.episode+' · ' : '')+esc(idea.topic), '<p>' + esc(idea.idea || '') + '</p><p>' + esc([idea.pillar,idea.why].filter(Boolean).join(' · ')) +
      '</p>' + (sources ? '<p>' + sources + '</p>' : '') + (next ? '<p>Write what changed since the last episode, the result you can show, and your next attempt.</p>' : '') +
      '<details'+(next ? ' open' : '')+'><summary>Review my lines and shots</summary>' + lines + '</details>' +
      (next || (idea.confirm||[]).length ? '<label class="studio-check"><input data-confirm type="checkbox"><span>' +
      (next ? 'I checked the progress and results in this episode.' : 'I checked these details: '+esc(idea.confirm.join(' · '))) +
      '</span></label>' : '') + asset + button('make-trend',next ? 'Make episode '+ctx.episode : 'Make this video',true));
  }
  function material(ctx) {
    if (ctx.candidate && !ctx.mode) return '';
    const esc = ctx.env.esc;
    let inner = '<div class="actions">' + button('clip-mode','I have a clip',ctx.mode==='clip') + button('film-mode','Help me film',ctx.mode!=='clip') + '</div>';
    const personalOpening = ctx.hookId && pickHook(ctx)?.owner_proof;
    if (!ctx.candidate && !ctx.format && !ctx.mode && !personalOpening) inner += button('practice','Try a practice clip',false);
    if (ctx.mode === 'clip') {
      if (ctx.clips.length) inner += '<label>From my library<select data-existing>' + opt(esc,'','Choose a recording',!ctx.upload) +
        ctx.clips.map(c=>opt(esc,c.id,c.title + ' · ' + c.filename,c.id===ctx.upload)).join('') + '</select></label>';
      inner += '<label>Or upload a video<input type="file" accept="video/*" data-file></label><label>Video topic<input data-topic maxlength="220" value="' +
        esc(ctx.topic || '') + '"></label>' + button('add-file','Use this clip',true);
    } else if (ctx.mode === 'film') {
      const ideas = ctx.library.videos || [];
      if (ideas.length) inner += '<label>From my week<select data-topic-choice>' + opt(esc,'','Choose a topic',!ctx.candidate) +
        ideas.map(i=>opt(esc,i.candidate_id,i.title,i.candidate_id===ctx.candidate)).join('') + '</select></label>';
      inner += '<label>Or start with one sentence<input data-topic maxlength="220" value="' + esc(ctx.topic||'') + '"></label>' + button('make-draft','Start my video',true);
    }
    return stage('What are you making?',inner);
  }
  function ownerHookExample(hook, apiV1, esc) {
    const proof = hook.owner_proof;
    if (!proof || window.TCE_SCOPED) return '';
    if (proof.status !== 'verified') return '<p class="owner-proof-needed">Needs a matching take</p>';
    const player = (label, url) => '<figure><figcaption>' + label + '</figcaption>'
      + '<video controls playsinline preload="metadata" aria-label="' + label + '" src="'
      + esc(apiV1 + '/' + url) + '#t=0.01"></video></figure>';
    return '<div class="owner-hook-proof"><p><strong>Your footage</strong> · ' + esc(proof.source_label) + '</p>'
      + '<p>' + esc(proof.observation) + '</p><div class="owner-proof-pair">'
      + player('Original take', proof.source_url) + player('With this hook', proof.edited_url) + '</div></div>';
  }

  function opening(ctx) {
    const hook = pickHook(ctx);
    if (!hook) return '';
    if (!ctx.candidate && !ctx.upload) {
      if (!ctx.hookId || !hook.owner_proof) return '';
      return stage(ctx.env.esc(hook.name), ownerHookExample(hook, ctx.env.prefix + '/api/v1', ctx.env.esc)
        + '<p>' + ctx.env.esc(hook.record) + '</p>');
    }
    const esc = ctx.env.esc, hooks = ctx.library.hooks || [];
    const stored = ctx.row?.edit_plan?.overrides || {};
    const tip=ctx.brief?.suggestions?.find(s=>s.id===hook.id);
    const explanation=tip ? '<p><b>Why it fits your video</b> ' + esc(tip.reason) + '</p>' : '';
    const spoken=ctx.brief?.first_line ? '<p><b>Your first line</b><br>'+esc(ctx.brief.first_line)+'</p>' : '';
    const select = '<label>Opening<select data-opening-select>' +
      hooks.map(h=>opt(esc,h.id,h.name,h.id === hook.id)).join('') + '</select></label>';
    const previewUrl = ctx.env.prefix + '/api/v1/hooks/' + enc(hook.id) + (window.TCE_SCOPED ? '/demo':'/preview')+'?v=pinwheel2';
    const ready = (ctx.brief?.prepared_openings || []).includes(hook.id);
    const timed = ['payoff-rewind','mistake-replay','blind-ab','split-screen'].includes(hook.id);
    const preparedQuestion = hook.id==='comment-answer' && ctx.brief?.prepared_comment;
    const controls = (recipeFields[hook.id] || []).map(f=>fieldHtml(ctx,f)).join('');
    const manual = (timed || preparedQuestion) && controls ?
      '<p>' + (preparedQuestion ? 'Your opening question is ready to show.' :
      'TCE will look for the spoken cues in your kept footage. Preview to check the timing.') +
      '</p><details'+ (!ready && !ctx.upload ? ' open':'') +'><summary>Adjust '+ (timed ? 'moments' : 'question') +'</summary>'+controls+'</details>' : controls;
    const fields = manual + '<details><summary>Adjust the opening words</summary>' + fieldHtml(ctx,['title','On-screen title','text']) + fieldHtml(ctx,['keyword','Emphasize this spoken word','text']) + '</details>';
    const proof = ownerHookExample(hook, ctx.env.prefix + '/api/v1', esc);
    let inner = select + (proof || '<div class="studio-recipe"><video controls playsinline muted preload="metadata" src="' + esc(previewUrl) + '"></video>') +
      '<div><p>' + esc(hook.what) + '</p><strong>Film this</strong><p>' + esc(hook.record) + '</p></div>' + (proof ? '' : '</div>');
    if (!ctx.upload && (ctx.library.spoken_hooks || []).length) {
      const shapes = ctx.library.spoken_hooks;
      const selected = ctx.inputs.spoken_hook || '';
      inner += '<label>How to say the opening<select name="spoken_hook" data-hook-input>' +
        opt(esc, '', 'Let the writer choose', !selected) +
        shapes.map(s => opt(esc, s.id, s.name, s.id === selected)).join('') + '</select></label>';
    }
    inner += explanation + spoken + fields;
    if ((recipeFields[hook.id] || []).length && !ready) {
      inner += button('read-instead','Use spoken words only',false);
    }
    if (ctx.upload && (['background-jump','proof-pop'].includes(hook.id) || ctx.format==='sourced-reaction' || ctx.format==='what-it-costs')) inner += '<label>Attach an image<input type="file" accept="image/*" data-picture></label><label>'+(ctx.format==='what-it-costs'?'Item name as you say it in the video':'What does it show?')+'<input data-picture-note maxlength="200"></label>' + button('add-picture','Attach picture',false);
    if (ctx.upload) {
      inner += '<div class="actions">' + button('audition','Preview on my clip',true) + button('edit','Apply opening and edit',false) + '</div><div data-audition></div>';
      if (!ctx.row?.has_transcript && Object.hasOwn(recipeFields,hook.id)) inner += button('visual-edit','Edit without captions',false);
      if (!ctx.row?.has_transcript && !Object.hasOwn(recipeFields,hook.id)) inner += '<p>This opening follows your spoken words.</p>' + button('transcribe','Prepare transcript',false);
    } else if (ctx.brief && !ctx.brief.record_url || ctx.recordUrl === null) inner += '<p>Review the script before recording.</p><a class="btn primary" href="'+ctx.env.prefix+ctx.env.esc(ctx.brief?.room_url || ctx.roomUrl)+'">Review my script</a>';
    else if (ctx.writer && ctx.writer.id===hook.id){
      const line=ctx.writer.state==='writing' ? 'Writing an opening in your voice. You can keep the existing script.' : ctx.writer.detail || 'Your recording script is ready.';
      inner += '<p aria-live="polite">'+esc(line)+'</p>'+button('open-camera',ctx.writer.state==='fitted'?'Record with this opening':'Record with the current script',true);
    }
    else inner += '<div class="actions">' + button('choose-record','Use opening and record',true) + button('clip-mode','Use an existing clip',false) + '</div>';
    if (stored.style && stored.style !== 'creatorz') inner += '<p>Applying an opening selects the Creatorz edit style for this version.</p>';
    return stage('Choose the opening',inner);
  }
  function delivery(ctx) {
    const row=ctx.row, esc=ctx.env.esc;
    if (!row) return '';
    let inner='<p data-edit-status>' + esc(row.status_detail || row.status || '') + '</p>';
    if(row.edited_url && row.render_ref) {
      const url = ctx.env.prefix + '/api/v1/production/uploads/' + enc(row.id) + '/edited?review_ref=' + enc(row.render_ref);
      const receipt=(row.edit_plan?.studio_revisions||{})[row.render_ref];
      const trend=receipt?.trend_format, missing=receipt?.state==='needs_input'||trend?.state==='needs_input', kept=(ctx.kept||[]).some(v=>v.render_ref===row.render_ref);
      if(receipt?.state==='needs_input') inner += '<p role="status"><b>Your opening needs attention.</b> '+esc(receipt.reason || 'Review the opening requirements above and apply it again.')+'</p>';
      if(trend) {
        const label=trend.state==='needs_input'?'Your trend edit needs attention':trend.native_finish?'Finish this remix in the original app':trend.name;
        inner += '<p role="status"><b>'+esc(label)+'.</b> '+esc(trend.detail)+'</p>';
      }
      if(receipt?.state==='applied') inner += '<p>Opening applied: '+esc(ctx.library.hooks.find(h=>h.id===receipt.hook_id)?.name||receipt.hook_id)+'</p>';
      // T-27469: the cut plays at its speed (1.25x unless a note chose another).
      inner += '<video controls playsinline preload="metadata" data-speed="' + esc(String(row.speed || 1)) + '" onloadedmetadata="this.defaultPlaybackRate=this.playbackRate=Number(this.dataset.speed)||1" src="' + esc(url) + '"></video><div class="actions">'+
        (missing ? '' : kept ? '<strong>Kept in my cuts</strong>' : button('keep','Keep this cut',true))+'<a class="btn" href="' +
        esc(url) + '&amp;download=1">Download this cut</a><a class="btn" href="' + ctx.env.prefix + '/library/' + enc(row.id) + '/talk">Review and request a change</a></div>';
    }
    if(ctx.kept?.length) inner += '<details><summary>My saved cuts ('+ctx.kept.length+')</summary>'+ctx.kept.map(v=>{
      const label=ctx.library.hooks.find(h=>h.id===v.opening?.hook_id)?.name || 'Saved cut';
      return '<p><a href="'+esc(ctx.env.prefix+'/api/v1/'+v.url)+'" target="_blank" rel="noopener">'+esc(label)+' · '+esc(v.render_ref)+'</a> '+
        (v.opening?.hook_id && v.render_ref!==row.render_ref ? '<button class="btn quiet" data-do="restore" data-ref="'+esc(v.render_ref)+'">Use these opening settings</button>' : '')+'</p>';
    }).join('')+'</details>';
    return '<section class="studio-step" data-studio-cut><h2>My cut</h2>'+inner+'</section>';
  }
  function paint(ctx) {
    if (!ctx.root.isConnected) return;
    const title = ctx.brief?.title || ctx.clips.find(x=>x.id===ctx.upload)?.title || (ctx.library.videos||[]).find(x=>x.candidate_id===ctx.candidate)?.title || ctx.big?.idea?.topic || ctx.topic;
    ctx.root.innerHTML = '<div class="page studio-page"><p><a href="trends">Trends</a> · <a href="hooks">Hooks</a></p><h1>Make one video</h1>' +
      (title ? '<p class="lede">' + ctx.env.esc(title) + '</p>' : '') + '<p class="studio-progress" aria-live="polite" data-progress></p>' +
      (ctx.finishInstruction ? '<p>'+ctx.env.esc(ctx.finishInstruction)+'</p>' : '') +
      ideaBrief(ctx) + (ctx.big && !ctx.candidate ? '' : material(ctx)) + opening(ctx) + delivery(ctx) + '</div>';
  }
  function acceptDraft(ctx, draft) {
    ctx.candidate = draft.candidate_id; ctx.upload = draft.upload_id || ctx.upload;
    if (draft.next_episode && ctx.big) ctx.big.production=draft;
    ctx.finishInstruction=draft.finish_instruction;ctx.mode = ''; ctx.packet = draft.packet_id; ctx.recordUrl=draft.record_url; ctx.roomUrl=draft.room_url; updateUrl(ctx);
  }
  async function loadRow(ctx) {
    if (!ctx.upload) return;
    ctx.row = await ctx.env.api('/production/uploads/' + enc(ctx.upload));
    ctx.candidate=ctx.row.candidate_id;
  }
  async function details(ctx) {
    if (ctx.candidate) ctx.brief = await ctx.env.api('/hooks/studio/candidates/'+enc(ctx.candidate)+'/brief');
    if (ctx.upload) ctx.kept = (await ctx.env.api('/hooks/studio/clips/'+enc(ctx.upload)+'/kept')).versions;
  }
  async function make(view, env) {
    const root=document.createElement('div');view.replaceChildren(root);
    root.textContent='Reading your topics and recordings';
    const params=new URLSearchParams(location.search);
    const [lib,materialData] = await Promise.all([env.api('/hooks'),env.api('/hooks/studio/clips')]);
    if(!root.isConnected) return;
    const ctx={root,env,library:lib,clips:materialData.clips||[], candidate:params.get('candidate'),upload:params.get('upload'),hookId:params.get('hook'),
      format:params.get('format'),mode:params.get('mode')||'',source:params.get('source'),inputs:{},busy:false};
    ctx.big=(lib.big_ideas||[]).find(i=>i.trend_id===ctx.format);
    ctx.episode=ctx.format==='progress-series' ? Number(params.get('episode')) || 1 : 1;
    if(ctx.big?.production && !ctx.candidate && ctx.episode===1) acceptDraft(ctx,ctx.big.production);
    await loadRow(ctx);
    await details(ctx);
    const current=pickHook(ctx);
    if(!ctx.upload && current?.pick?.candidate_id===ctx.candidate && current.pick.script) ctx.writer={id:current.id,...current.pick.script};
    const active=ctx.row?.edit_plan?.overrides || {};
    const visual = pickHook(ctx);
    const selected = ctx.candidate && [...(visual?.picks || []), visual?.pick].find(pick => pick?.candidate_id === ctx.candidate);
    ctx.inputs={...(selected?.inputs || {}), ...(ctx.row?.edit_plan?.studio_opening?.inputs || {}), ...(active.studio_inputs || {})};
    paint(ctx);
    root.addEventListener('change', async event=>{
      const el=event.target;
      if (ctx.busy) return;
      if (el.matches('[data-opening-select]')) { ctx.hookId=el.value;ctx.inputs={};ctx.writer=null;updateUrl(ctx);paint(ctx); }
      if (el.matches('[data-topic-choice]') && el.value) { ctx.candidate=el.value;ctx.mode='';try {await details(ctx);updateUrl(ctx);paint(ctx);} catch(err){setStatus(ctx,err.message);} }
      if (el.matches('[data-existing]') && el.value) {
        const selected=ctx.clips.find(c=>c.id===el.value);
        try {
          ctx.busy=true;
          if(ctx.candidate && selected && selected.candidate_id!==ctx.candidate){
            setStatus(ctx,'Attaching a copy of your recording to this draft');
            const copied=await ctx.env.api('/hooks/studio/candidates/'+enc(ctx.candidate)+'/use-clip/'+enc(selected.id),{method:'POST',body:{}});
            ctx.upload=copied.id;
          } else ctx.upload=el.value;
          ctx.mode='';await loadRow(ctx);await details(ctx);ctx.inputs={...(ctx.row?.edit_plan?.overrides?.studio_inputs||{})};updateUrl(ctx);paint(ctx); }
        catch(err){setStatus(ctx,err.message);} finally {ctx.busy=false;}
      }
    });
    root.addEventListener('click', event=>{
      const b=event.target.closest('[data-do]'); if(b) perform(ctx,b);
    });
    if (ctx.format && !ctx.candidate && !ctx.big?.idea) watchResearch(ctx);
    if (ctx.row && busyRow(ctx.row)) watchRow(ctx);
    if(ctx.writer?.state==='writing')waitForScript(ctx,ctx.writer.id);
    env.status('Make one video');
  }
  async function watchResearch(ctx) {
    if (ctx.researchPolling) return;
    ctx.researchPolling = true;
    try {
      for (let attempt=0; attempt<80 && ctx.root.isConnected && !ctx.candidate; attempt++) {
        const response=await ctx.env.api('/hooks/trend-ideas');
        if (!ctx.root.isConnected) return;
        ctx.big=(response.trends||[]).find(item=>item.trend_id===ctx.format);
        if (ctx.big?.idea_state === 'ready') {
          paint(ctx); setStatus(ctx,'Your video plan is ready to review'); return;
        }
        if (!ctx.big || ctx.big.idea_state==='failed') {
          paint(ctx); setStatus(ctx,ctx.big?.detail || 'Choose Refresh my plan to research this format.'); return;
        }
        track(ctx.root,'[data-research-state]',ctx.big.detail || 'Reading your sources and video examples');
        await new Promise(resolve=>setTimeout(resolve,3000));
      }
      if(ctx.root.isConnected && !ctx.candidate) setStatus(ctx,'Your plan is saved. Refresh to check the writer again.');
    } catch(err) { if(ctx.root.isConnected) setStatus(ctx,err.message); }
    finally { ctx.researchPolling=false; }
  }
  function busyRow(row) {
    return row.edit_running || ['transcribing','planning','rendering','editing','proofreading','checking','processing','joining'].includes(row.status);
  }
  async function watchRow(ctx) {
    if(ctx.watching) return; ctx.watching=true;
    try {
      while(ctx.root.isConnected && ctx.upload){
        await new Promise(r=>setTimeout(r,3000));
        if(!ctx.root.isConnected) return;
        await loadRow(ctx);
        if(!ctx.root.isConnected) return;
        if(!busyRow(ctx.row)) {
          ctx.inputs=readInputs(ctx);paint(ctx);setStatus(ctx,ctx.row.status_detail||ctx.row.status);
          if(ctx.followEdit && ctx.row.edited_url)ctx.root.querySelector('[data-studio-cut]')?.scrollIntoView({block:'start'});
          ctx.followEdit=false;return;
        }
        track(ctx.root,'[data-edit-status]',ctx.row.status_detail||ctx.row.status);
      }
    } catch(err){if(ctx.root.isConnected)setStatus(ctx,err.message);}
    finally {ctx.watching=false;}
  }
  async function waitForScript(ctx, id) {
    for(let i=0;i<80 && ctx.root.isConnected && ctx.writer?.id===id;i++){
      try{
        const data=await ctx.env.api('/hooks/for/'+enc(ctx.candidate));
        const result=data.hooks?.find(h=>h.id===id)?.script;
        if(result && result.state!=='writing'){
          ctx.writer={...result,id};await details(ctx);
          if(ctx.root.isConnected){paint(ctx);setStatus(ctx,result.detail || 'Recording script ready');}
          return;
        }
      }catch(error){if(ctx.root.isConnected)setStatus(ctx,error.message);return;}
      await new Promise(resolve=>setTimeout(resolve,3000));
    }
  }
  async function perform(ctx,b) {
    if(ctx.busy)return;
    const {env,root}=ctx, action=b.dataset.do, api=env.api, post=(url,body)=>api(url,{method:'POST',body});
    const hook=pickHook(ctx), inputs=readInputs(ctx);
    ctx.busy=true;b.disabled=true;
    try {
      if(action==='clip-mode'||action==='film-mode'){ctx.mode=action==='clip-mode'?'clip':'film';updateUrl(ctx);paint(ctx);return;}
      if(action==='retry-research'){
        const body=ctx.source?{source_ids:[ctx.source]}:{};
        if(!ctx.big) await post('/hooks/formats/'+enc(ctx.format)+'/decide',{choice:'want'});
        await post('/hooks/formats/'+enc(ctx.format)+'/research/retry',body);
        setStatus(ctx,'Looking up your saved research');watchResearch(ctx);return;
      }
      if(action==='make-trend'){
        const confirm=root.querySelector('[data-confirm]');
        if(confirm&&!confirm.checked)throw Error('Check the details above before recording this idea.');
        setStatus(ctx,'Saving the idea, shot list and recording script');
        const idea=ctx.big.idea;
        const draft=await post('/hooks/formats/'+enc(ctx.format)+'/make-video',{idea_at:idea.at,idea_version:idea.generation||idea.at,episode:ctx.episode,lines:getValues(root,'[data-shot]'),confirmed:!!confirm?.checked,source_ids:idea.source_ids||[],asset_mode:root.querySelector('[data-asset]')?.value||'native',source_credit:root.querySelector('[data-credit]')?.value||''});
        acceptDraft(ctx,draft);await details(ctx);paint(ctx);return;
      }
      if(action==='make-draft'||action==='add-file'||action==='practice'){
        let file=root.querySelector('[data-file]')?.files[0];
        if(action==='practice'){
          setStatus(ctx,'Loading the pinwheel practice clip');
          const response=await fetch(env.prefix+'/api/v1/hooks/studio/practice-clip');
          if(!response.ok) throw Error('The practice clip could not load. Try again.');
          file=new File([await response.blob()],'paper-pinwheel.mp4',{type:'video/mp4'});
          ctx.topic='What makes a paper pinwheel spin?';
          ctx.hookId=ctx.hookId||'comment-answer';
          if(ctx.hookId==='comment-answer') ctx.inputs={comment:'What makes this pinwheel spin?'};
        }
        if(action==='add-file'&&!file)throw Error('Choose a file or select a recording from your library.');
        const topic=(root.querySelector('[data-topic]')?.value||ctx.topic||file?.name||'').trim();
        if(!topic&&!ctx.candidate)throw Error('Give the video a topic in your own words.');
        ctx.topic=topic;setStatus(ctx,'Saving your video draft');
        if(!ctx.candidate) acceptDraft(ctx,await post('/hooks/drafts',{topic,source_ids:ctx.source?[ctx.source]:[]}));
        if(file){const row=await uploadFile(env.prefix+'/api/v1/production/candidates/'+enc(ctx.candidate)+'/recording',file,t=>setStatus(ctx,t));ctx.upload=row.id;await loadRow(ctx);}
        ctx.mode='';await details(ctx);updateUrl(ctx);paint(ctx);return;
      }
      const base='/production/uploads/'+enc(ctx.upload);
      if (action==='read-instead') {
        ctx.hookId='word-by-word';ctx.inputs={};ctx.writer=null;
        updateUrl(ctx);paint(ctx);setStatus(ctx,'Your spoken line will appear in time with your voice.');return;
      }
      if (action==='approve-proof' || action==='remove-proof') {
        const endpoint='/hooks/studio/candidates/'+enc(ctx.candidate)+'/proof';
        if (action==='remove-proof') {
          await api(endpoint,{method:'DELETE'});
        } else {
          const f=root.querySelector('[data-proof-file]')?.files[0];
          if (!f) throw Error('Choose a picture first.');
          if (f.size>10485760) throw Error('Choose a picture up to 10 MB.');
          setStatus(ctx,'Preparing your approved picture');
          await uploadFile(env.prefix+'/api/v1'+endpoint,f,t=>setStatus(ctx,t));
        }
        ctx.inputs=inputs;delete ctx.inputs.proof_picture;
        await details(ctx);paint(ctx);setStatus(ctx,action==='remove-proof'?'Picture removed':'Picture approved for this topic');return;
      }
      if(action==='add-picture'){
        const f=root.querySelector('[data-picture]')?.files[0];if(!f)throw Error('Choose an image first.');
        const note=root.querySelector('[data-picture-note]').value.trim();if(!note)throw Error('Describe the proof image.');
        await uploadFile(env.prefix+'/api/v1'+base+'/pictures',f,t=>setStatus(ctx,t),'file',{note});await loadRow(ctx);ctx.inputs=inputs;paint(ctx);return;
      }
      if(action==='open-camera'){
        const destination=ctx.brief?.record_url || ctx.recordUrl;
        if(destination)location.assign(env.prefix+destination);
        else setStatus(ctx,'Review the script before recording.');
        return;
      }
      if(action==='choose-record'){
        setStatus(ctx,'Attaching your opening to this video');
        await post('/hooks/'+enc(hook.id)+'/pick',{candidate_id:ctx.candidate,inputs});
        ctx.writer={id:hook.id,state:'writing'};ctx.inputs=inputs;paint(ctx);waitForScript(ctx,hook.id);return;
      }
      if(action==='keep'){
        const ref=ctx.row.render_ref;
        setStatus(ctx,'Saving the exact cut you reviewed');
        await post('/hooks/studio/clips/'+enc(ctx.upload)+'/keep/'+enc(ref),{});
        await details(ctx);paint(ctx);setStatus(ctx,'Cut saved');return;
      }
      if(action==='restore'){
        const previous=ctx.kept?.find(v=>v.render_ref===b.dataset.ref)?.opening;
        if(previous){ctx.hookId=previous.hook_id;ctx.inputs={...previous.inputs};updateUrl(ctx);paint(ctx);setStatus(ctx,'Saved opening settings restored. Preview or apply them to this cut.');}return;
      }
      if(action==='transcribe'){
        setStatus(ctx,'Preparing the word timings from your recording');ctx.row=await post(base+'/transcribe',{});watchRow(ctx);return;
      }
      if(action==='audition'){
        setStatus(ctx,'Rendering the first three seconds on your footage');
        const result=await post('/hooks/studio/clips/'+enc(ctx.upload)+'/audition',{hook_id:hook.id,inputs});
        root.querySelector('[data-audition]').innerHTML='<div class="studio-compare"><figure><figcaption>Same cut before the opening</figcaption><video controls playsinline src="'+env.prefix+'/api/v1/'+env.esc(result.original_url)+'"></video></figure><figure><figcaption>Your opening</figcaption><video controls playsinline src="'+env.prefix+'/api/v1/'+env.esc(result.url)+'"></video></figure></div>';
        setStatus(ctx,'Opening ready to compare with your source audio. The finished edit includes the full sound mix.');return;
      }
      if(action==='edit'||action==='visual-edit'){
        setStatus(ctx,'Saving your opening on this recording');
        await post('/hooks/uploads/'+enc(ctx.upload)+'/opening',{hook_id:hook.id,inputs});
        ctx.followEdit=true;setStatus(ctx,'Starting the edit from your saved recording');
        ctx.row=await post(base+(action==='visual-edit' || ctx.row?.edit_plan?.keep?.length || ctx.format==='beat-montage' || ctx.brief?.format_id==='beat-montage'?'/render':'/auto-edit'),{});
        ctx.inputs=inputs;paint(ctx);setStatus(ctx,ctx.row.status_detail||'Editing');watchRow(ctx);
      }
    } catch(err){if(root.isConnected)setStatus(ctx,err.message);}
    finally {ctx.busy=false;b.disabled=false;}
  }

  window.TCEStudio={make, ownerHookExample};
})();
