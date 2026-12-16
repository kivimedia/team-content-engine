/* Creator-facing production workflow. The URL carries server IDs so a saved video can resume. */
(function () {
  "use strict";
  const enc = encodeURIComponent;

  // A request keeps its identity across network retries. Do not replay unkeyed writes.
  function operationId() {
    if (globalThis.crypto?.randomUUID) return crypto.randomUUID();
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    bytes[6]=(bytes[6]&15)|64; bytes[8]=(bytes[8]&63)|128;
    return [...bytes].map((x,i)=>([4,6,8,10].includes(i)?'-':'')+x.toString(16).padStart(2,'0')).join('');
  }
  async function saveIntent(api,path,body,report) {
    const data={...body,request_id:body.request_id || operationId()};
    for(let attempt=0; ;attempt++){
      try {return await api(path,{method:'POST',body:data,timeoutMs:30000});}
      catch(error){
        if(attempt>=4 || (error.status && ![502,503,504].includes(error.status)))throw error;
        report?.('Connection interrupted. Checking the same choice again in a moment.');
        await new Promise(r=>setTimeout(r,2000*(attempt+1)));
      }
    }
  }

  // Keep unsent words per workspace and per document. Save in order so typing
  // while an earlier request is in flight cannot overwrite the newer words.
  async function rehearsal(api,scope,key,host,restore) {
    const url='/hooks/rehearsal/'+enc(key);
    let revision=0,remote,local,dirty=false,timer,conflict=false,serial=Promise.resolve(),unavailable=false;
    const slot=()=>scope && 'tce.rehearsal.'+scope+'.'+key;
    const read=()=>{try{return slot() && JSON.parse(localStorage.getItem(slot()));}catch{return null;}};
    const retain=()=>{try{if(slot()){localStorage.setItem(slot(),JSON.stringify({data:local,revision,dirty}));return true;}}catch{}return false;};
    const valid=d=>d && Object.keys(d).length>0;
    const panel=document.createElement('div');
    panel.setAttribute('aria-live','polite');
    panel.className='rehearsal-status';
    panel.style.cssText='overflow-wrap:anywhere;white-space:pre-wrap';
    function mount(){
      const place=host.querySelector('.story-body') || host;
      if(panel.parentNode!==place)place.append(panel);
    }
    function add(label,handler) {
      const b=document.createElement('button');
      b.type='button'; b.className='btn quiet'; b.textContent=label; b.onclick=handler; panel.append(' ',b);
    }
    function note(text){mount(); panel.textContent=text;}
    const printable=obj=>Object.values(obj || {}).map(v=>v && typeof v==='object'?printable(v):String(v??'')).join('\n');
    function compare(latest) {
      conflict=true;
      note('This draft changed elsewhere. Both versions are available.');
      add('Compare',()=>{const p=document.createElement('p');p.textContent='My draft\n'+printable(local)+'\n\nLatest\n'+printable(latest.data);panel.querySelector('p')?.remove();panel.append(p);});
      add('Keep mine',()=>{revision=latest.revision;conflict=false;save(local);});
      add('Use latest',()=>{conflict=dirty=false;revision=latest.revision;local=latest.data;retain();restore(JSON.parse(JSON.stringify(local)));note('Using the latest saved draft.');});
    }
    async function write() {
      if(!dirty || conflict)return;
      const data=local;
      try {
        const result=await api(url,{method:'PUT',timeoutMs:12000,body:{data,revision}});
        if(typeof result?.revision!=='number'||(scope && result.workspace_scope && scope!==result.workspace_scope))throw Error('Could not verify this save.');
        revision=result.revision;
        dirty=local!==data;
        retain();
        if(!dirty)note('Draft saved.');
      } catch(e) {
        if(e.status===409){
          try{
            const latest=await api(url,{retry:false});
            if(JSON.stringify(latest.data)===JSON.stringify(data)){
              revision=latest.revision; dirty=local!==data;retain();if(!dirty)note('Draft saved.');return;
            }
            compare(latest);return;
          } catch {}
        }
        note(retain()?'Saved on this device. Sync interrupted.':'Save interrupted. Keep this tab open.');
        add('Retry save',flush);
      }
    }
    function flush(){clearTimeout(timer);return serial=serial.then(write);}
    function save(value,debounce=false){
      local=JSON.parse(JSON.stringify(value));dirty=true;retain();
      if(conflict){mount();return;}
      note('Saving draft…');
      clearTimeout(timer);
      if(debounce)timer=setTimeout(flush,500);
      else return flush();
    }
    try {
      remote=await api(url,{retry:false,timeoutMs:10000});
      if(scope && remote.workspace_scope && scope!==remote.workspace_scope)throw Error('Workspace changed.');
      scope=scope || remote.workspace_scope;revision=remote.revision || 0;
    } catch {remote=null;unavailable=true;}
    const backup=read();
    if(backup?.dirty || unavailable){
      if(valid(backup?.data)){
        local=backup.data;restore(JSON.parse(JSON.stringify(local)));
        revision=backup.revision;dirty=backup.dirty;
        if(remote && revision!==remote.revision && JSON.stringify(local)!==JSON.stringify(remote.data))compare(remote);
        else if(dirty)flush();
      }
    } else if(valid(remote?.data)){local=remote.data;retain();restore(JSON.parse(JSON.stringify(local)));}
    return {save,flush,mount,get conflict(){return conflict;},get dirty(){return dirty;}};
  }

  // Store a Blob (never a data URL) before starting transfer. Delete only
  // after the server confirms the matching take or the creator discards it.
  async function pendingMedia(scope,key,value) {
    if(!scope||!window.indexedDB)throw Error('Offline storage is unavailable.');
    return new Promise((resolve,reject)=>{
      const req=indexedDB.open('tce.pending-media',1);
      req.onupgradeneeded=()=>req.result.createObjectStore('clips');
      req.onerror=req.onblocked=()=>reject(Error('Storage unavailable.'));
      req.onsuccess=()=>{
        const db=req.result;
        const name=scope+':'+key;
        try{
          const tx=db.transaction('clips',value===undefined?'readonly':'readwrite');
          const table=tx.objectStore('clips');
          const request=value===undefined?table.get(name):value===null?table.delete(name):table.put(value,name);
          tx.oncomplete=()=>resolve(request.result);
          tx.onabort=tx.onerror=()=>reject(Error('Storage is full or unavailable.'));
        }catch(error){reject(error);}
        finally{db.close();}
      };
    });
  }

  const recipeFields = {
    "comment-answer": [["comment", "Viewer question", "text"]],
    "payoff-rewind": [["result_s", "When the finished result appears (seconds)", "number"], ["setup_s","First real step (seconds)","number"]],
    "blind-ab": [["a_s", "Option A starts at (seconds)", "number"], ["b_s", "Option B starts at (seconds)", "number"], ["winner", "Winning option", "winner"]],
    "mistake-replay": [["mistake_s", "Mistake at (seconds)", "number"], ["correction_s", "Correction at (seconds)", "number"]],
    "hands-sound-first": [["action_s", "First action at (seconds)", "number"], ["original_action_audio", "This take includes the original sound", "checkbox"]],
    "beat-the-clock": [["challenge_start_s", "Timer starts at (seconds)", "number"], ["challenge_end_s", "Timer stops at (seconds)", "number"], ["target","What is the challenge?","text"]],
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
  async function uploadFile(url, file, progress, field, extra, signal, requestId) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest(), data = new FormData();
      data.append(field || 'file', file);
      Object.entries(extra || {}).forEach(([key,value]) => data.append(key,value));
      xhr.open('POST', url);
      if(requestId)xhr.setRequestHeader('X-Request-ID',requestId);
      xhr.timeout=180000;
      xhr.ontimeout=()=>reject(Error('The transfer timed out. Retry the saved clip.'));
      xhr.onabort=()=>reject(Error('Upload stopped. Retry or discard the saved clip.'));
      signal?.addEventListener('abort',()=>xhr.abort(),{once:true});
      xhr.upload.onprogress = event => { if (event.lengthComputable) progress('Uploading ' + Math.round(event.loaded / event.total * 100) + '%'); };
      xhr.onload = () => {
        let result = {}; try { result = JSON.parse(xhr.responseText); } catch (_) {}
        if (xhr.status >= 200 && xhr.status < 300 && (field || result.id || result.approved_picture || url.endsWith('/proof'))) resolve(result);
        else reject(new Error(typeof result.detail === 'string' ? result.detail : 'The upload could not finish. Choose the file and retry.'));
      };
      xhr.onerror = () => reject(new Error('The upload lost its connection. Your saved draft is ready to retry.'));
      xhr.send(data);
    });
  }
  function assignment(h, candidate){
    return candidate && [...(h?.picks || []),h?.pick].find(p=>p?.candidate_id===candidate);
  }
  function pickHook(ctx) {
    const hooks = ctx.library.hooks || [];
    const exact = hooks.find(h => h.id === ctx.hookId);
    if (exact) return exact;
    const assigned = hooks.find(h => assignment(h,ctx.candidate));
    const fit = ctx.format === 'blind-comparison' ? 'blind-ab' : ctx.format === 'comment-test' ? 'comment-answer' :
      ctx.format === 'progress-series' ? 'payoff-rewind' : 'whip-in';
    const frozen = ctx.row?.edit_plan?.studio_opening?.hook_id || ctx.row?.studio_opening?.hook_id;
    const suggested = ctx.brief?.suggestions?.[0]?.id;
    return hooks.find(h=>h.id===frozen) || assigned || hooks.find(h=>h.id===(ctx.format ? fit : suggested)) || hooks.find(h=>h.id===fit) || hooks[0];
  }
  const timedWords=['punch-in','bw-to-color','freeze-stamp','background-jump'];
  const trimWord=w=>w.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu,'');
  function takeWords(ctx) {
    const plan=ctx.row?.edit_plan || {};
    const raw=Array.isArray(plan.words) && plan.words.length?plan.words:ctx.row?.transcript;
    if(!Array.isArray(raw) || !raw.length)return [];
    const ranges=plan.keep?.length ? plan.keep : [[0,Infinity]];
    let elapsed=0;
    const out=[];
    for(const [start,end] of ranges){
      for(const w of raw){
        const t=Number(w.start_s ?? w.s ?? w.start);
        if(t>=start && t<end && t-start+elapsed<4 && w.text && w.keep!==false && !w.deleted)out.push({text:w.text,time:t-start+elapsed});
      }
      elapsed+=end-start;
      if(elapsed>=4)break;
    }
    return out.slice(0,14);
  }
  function cueHtml(ctx,id) {
    if(!timedWords.includes(id))return '';
    const esc=ctx.env.esc;
    const take=takeWords(ctx);
    const plain=take.length?take.map(w=>w.text):String(ctx.brief?.first_line||'').split(/\s+/).filter(Boolean).slice(0,14);
    const words=plain.map(trimWord);
    let index=words.slice(0,8).findIndex(w=>w.length>=4);
    if(id==='punch-in' && !ctx.inputs.keyword){
      const filler=new Set("what when which would have your that this everything anything something knew about could should really with from here there these".split(" "));
      const focus=words.slice(0,8).findIndex(w=>w.length>=4 && !filler.has(w.toLowerCase()));
      if(focus>=0)index=focus;
    }
    if(index<0&&words.length)index=0;
    if(id==='bw-to-color' && index===0 && (take[0]?.time ?? 0)<0.2){
      const later=take.length?take.findIndex(w=>w.time>=0.2):1;
      if(words[later])index=later;
    }
    const key=ctx.inputs.keyword || words[index] || '';
    const occurrence=ctx.inputs.keyword?Math.max(1,Number(ctx.inputs.keyword_occurrence)||1):
      Math.max(1,words.slice(0,index+1).filter(w=>w.toLowerCase()===key.toLowerCase()).length);
    const parts=plain.map((word,i)=>{
      const count=words.slice(0,i+1).filter(w=>w.toLowerCase()===words[i].toLowerCase()).length;
      const active=words[i].toLowerCase()===key.toLowerCase() && occurrence===count;
      return '<button type="button" data-trigger-word="'+esc(words[i])+'" data-count="'+count+'" aria-pressed="'+active+'" style="font:inherit;min-height:44px;padding:6px;border-radius:8px;color:#163e3c;border:1px solid #69968c;background:'+(active?'#b7f091;font-weight:800':'#fff')+'">'+esc(word)+'</button>';
    });
    return '<section data-cue><b>Emphasize the highlighted word in the first four seconds</b>'+
      (parts.length?'<p>Tap the exact word to change it.</p><q style="display:block;line-height:2.5">'+parts.join(' ')+'</q>':'<p>Choose a word from your clip, or let TCE find one.</p>')+
      '<p role="status" data-trigger-tip>'+esc(key?'Stress “'+key+'” · occurrence '+occurrence:'TCE will listen for the first key word.')+'</p>'+
      '<details><summary>Adjust the trigger</summary><label>Word<input data-hook-input name="keyword" value="'+esc(key)+'" maxlength="80"></label>'+
      '<label>Occurrence<input name="keyword_occurrence" data-hook-input type="number" step="1" min="1" max="14" value="'+occurrence+'"></label></details></section>';
  }
  function readInputs(ctx) {
    const inputs=getValues(ctx.root, '[data-hook-input]');
    if(!inputs.keyword || !timedWords.includes(pickHook(ctx)?.id))delete inputs.keyword_occurrence;
    else inputs.keyword_occurrence=inputs.keyword_occurrence || 1;
    return inputs;
  }
  function fingerprint(ctx){
    return JSON.stringify([ctx.library.workspace_scope,ctx.upload,ctx.candidate,ctx.source,pickHook(ctx)?.id,ctx.row?.edit_revision,readInputs(ctx)]);
  }
  function invalidate(ctx) {
    ctx.inputs=readInputs(ctx);
    if(ctx.preview && ctx.preview!==fingerprint(ctx)){
      ctx.preview=null;ctx.previewExpired=true;
      track(ctx.root,'[data-audition]','You changed the opening. Preview again before applying it.');
    }
    ctx.dirty=true;
    ctx.root.querySelectorAll('[data-do="keep"],[data-final]').forEach(e=>e.hidden=true);
    if(ctx.previewExpired)ctx.root.querySelectorAll('[data-do="edit"],[data-do="visual-edit"]').forEach(b=>b.disabled=true);
  }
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
    const guidance={'beat-montage':'Record three distinct actions including the reveal. Pause briefly between lines. The editor cuts on the half-second beats.',
      'book-alphabet':'Give each letter its own book. Say the letter and full title shown in your approved script.',
      'sourced-reaction':'Select one approved source image, or match its picture note to the source credit exactly. Keep the claim visible while you respond.'};
    const asset=ctx.format==='sourced-reaction' ? '<label>Source footage<select data-asset><option value="native">Finish as a credited remix in the original platform</option><option value="owned">Use an image I own or have permission to use</option></select></label><label>Source credit<input data-credit maxlength="180"></label><p data-credit-preview aria-live="polite"></p>' : '';
    return stage((next ? 'Episode '+ctx.episode+' · ' : '')+esc(idea.topic), '<p>' + esc(idea.idea || '') + '</p><p>' + esc([idea.pillar,idea.why].filter(Boolean).join(' · ')) +
      '</p>' + (guidance[ctx.format]?'<p>'+esc(guidance[ctx.format])+'</p>':'') + (sources ? '<p>' + sources + '</p>' : '') + (next ? '<p>Write what changed since the last episode, the result you can show, and your next attempt.</p>' : '') +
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
    const spoken=cueHtml(ctx,hook.id) || (ctx.brief?.first_line ? '<p><b>Your first line</b><br><q>'+esc(ctx.brief.first_line)+'</q></p>' : '');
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
    const fields = manual + '<details><summary>Adjust the opening words</summary>' + fieldHtml(ctx,['title','On-screen title','text']) + (timedWords.includes(hook.id)?'':fieldHtml(ctx,['keyword','Emphasize this spoken word','text'])) + '</details>';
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
    if(hook.id==='beat-the-clock' && ctx.row?.duration_s){
      const duration=Number(ctx.row.duration_s);
      inner+='<p>Clip length · '+duration.toFixed(1)+' seconds</p>';
      const spoken=takeWords(ctx).map(w=>w.text).join(' ') || String(ctx.brief?.first_line||'');
      const deadline=spoken.match(/\b(\d+(?:\.\d+)?)\s*(?:seconds?|secs?)\b/i);
      const seconds=deadline?Math.min(duration,Number(deadline[1])):Math.floor(duration*10)/10;
      inner+='<p data-clock-suggestion>Suggested deadline · '+seconds+' seconds</p>'+button('clock-suggestion','Use suggested timing',false);
    }
    if(hook.id==='beat-the-clock')inner+='<p>TCE can time the challenge from your spoken deadline. Check the suggested timing in the preview and adjust the end time if needed.</p>';
    if (ctx.upload) {
      if(hook.id==='word-behind' && !ctx.row.has_transcript)inner+='<p>For a silent clip, enter the on-screen title under Adjust the opening words.</p>';
      inner += '<div class="actions">' + button('audition','Preview on my clip',true) + button('edit','Apply opening and edit',false) + '</div><div data-audition></div>';
      if (!ctx.row?.has_transcript && (Object.hasOwn(recipeFields,hook.id) || hook.id==='word-behind')) inner += button('visual-edit','Edit without captions',false);
      if (!ctx.row?.has_transcript && !Object.hasOwn(recipeFields,hook.id)) inner += '<p>This opening follows your spoken words.</p>' + button('transcribe','Prepare transcript',false);
    } else if (ctx.brief && !ctx.brief.record_url || ctx.recordUrl === null) inner += '<p>Review the script before recording.</p><a class="btn primary" href="'+ctx.env.prefix+ctx.env.esc(ctx.brief?.room_url || ctx.roomUrl)+'">Review my script</a>';
    else if (ctx.writer && ctx.writer.id===hook.id){
      const ready=['fitted','kept'].includes(ctx.writer.state);
      const line=ctx.writer.state==='writing' ? 'Writing an opening in your voice. The current script stays saved.' : ctx.writer.detail || (ready?'Your recording script is ready.':'The script is not ready yet.');
      inner+='<p aria-live="polite">'+esc(line)+'</p>'+(ready?button('open-camera','Record with this opening',true):ctx.writer.state==='writing'?button('check-writer','Check progress',false):button('choose-record','Retry this opening',true));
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
      const trend=receipt?.trend_format, missing=ctx.dirty || busyRow(row) || row.final_ready!==true || (receipt?.hook_id && receipt.hook_id!==pickHook(ctx)?.id) || receipt?.state==='needs_input'||trend?.state==='needs_input'||trend?.native_finish, kept=(ctx.kept||[]).some(v=>v.render_ref===row.render_ref);
      if(missing)inner+='<p role="status"><strong>Draft</strong> · '+esc(row.final_detail || 'Review the selected opening and finish this edit before downloading.')+'</p>';
      if(receipt?.state==='needs_input') inner += '<p role="status"><b>Your opening needs attention.</b> '+esc(receipt.reason || 'Review the opening requirements above and apply it again.')+'</p>';
      if(trend) {
        const label=trend.state==='needs_input'?'Your trend edit needs attention':trend.native_finish?'Finish this remix in the original app':trend.name;
        inner += '<p role="status"><b>'+esc(label)+'.</b> '+esc(trend.detail)+'</p>';
      }
      if(receipt?.state==='applied') inner += '<p>Opening applied: '+esc(ctx.library.hooks.find(h=>h.id===receipt.hook_id)?.name||receipt.hook_id)+'</p>';
      // T-27469: the cut plays at its speed (1.25x unless a note chose another).
      inner += '<video controls playsinline preload="metadata" data-speed="' + esc(String(row.speed || 1)) + '" onloadedmetadata="this.defaultPlaybackRate=this.playbackRate=Number(this.dataset.speed)||1" src="' + esc(url) + '"></video><div class="actions">'+
        (missing ? '' : (kept ? '<strong>Kept in my cuts</strong>' : button('keep','Keep this cut',true))+'<a class="btn" data-final href="' +
        esc(url) + '&amp;download=1">Download this cut</a>')+'<a class="btn" href="' + ctx.env.prefix + '/library/' + enc(row.id) + '/talk">Review and request a change</a></div>';
    }
    if(row.last_good_url && /^\/api\/v1\//.test(row.last_good_url))
      inner+='<p><a class="btn" href="'+esc(ctx.env.prefix+row.last_good_url)+'" target="_blank" rel="noopener">Previous cut</a></p>';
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
    const id=ctx.upload, epoch=ctx.epoch;
    if (!id) return;
    const row = await ctx.env.api('/production/uploads/' + enc(ctx.upload));
    if(!ctx.root.isConnected || epoch!==ctx.epoch || id!==ctx.upload)return;
    if(!row || row.id!==id)throw Error('The returned clip did not match the selection. Please refresh.');
    ctx.row=row;ctx.candidate=row.candidate_id;
  }
  async function details(ctx) {
    const {epoch,candidate,upload}=ctx;
    const [brief,kept]=await Promise.all([candidate?ctx.env.api('/hooks/studio/candidates/'+enc(candidate)+'/brief'):null,
      upload?ctx.env.api('/hooks/studio/clips/'+enc(upload)+'/kept'):null]);
    if(ctx.root.isConnected && epoch===ctx.epoch && candidate===ctx.candidate && upload===ctx.upload) {
      ctx.brief=brief;ctx.kept=kept?.versions || [];
    }
  }
  function hydrate(ctx) {
    const hook=pickHook(ctx);
    const chosen=assignment(hook,ctx.candidate);
    ctx.writer=!ctx.upload && chosen?.script ? {id:hook.id,request_id:chosen.request_id,...chosen.script}:null;
    const previous=ctx.row?.edit_plan?.studio_opening || ctx.row?.studio_opening;
    ctx.inputs={...(chosen?.inputs || {})};
    if(!previous || previous.hook_id===hook?.id)Object.assign(ctx.inputs,previous?.inputs,ctx.row?.edit_plan?.overrides?.studio_inputs);
    ctx.preview=null;ctx.previewExpired=false;
    ctx.dirty=!!(previous?.hook_id && previous.hook_id!==hook?.id);
  }
  async function selectMaterial(ctx,el) {
    const epoch=++ctx.epoch;
    const next={...ctx,hookId:ctx.upload?null:ctx.hookId,brief:null,kept:[],row:null,writer:null,watching:null,followEdit:false};
    ctx.selecting=true;
    setStatus(ctx,'Checking the selected recording and its opening');
    ctx.root.querySelectorAll('[data-do]').forEach(b=>b.disabled=true);
    try{
      if(el.matches('[data-topic-choice]')){next.candidate=el.value;next.upload=null;}
      else {
        const selected=ctx.clips.find(c=>c.id===el.value);
        if(!selected)throw Error('Choose a saved recording.');
        if(ctx.candidate && !ctx.upload && selected.candidate_id!==ctx.candidate) {
          const copy=await ctx.env.api('/hooks/studio/candidates/'+enc(ctx.candidate)+'/use-clip/'+enc(selected.id),{method:'POST',body:{}});
          next.upload=copy.id;
        }else{
          if(ctx.upload && selected.candidate_id!==ctx.candidate){next.format=null;next.big=null;next.source=null;}
          next.upload=selected.id;
        }
        await loadRow(next);
        if(!next.row)throw Error('The selected clip changed. Choose it again.');
      }
      next.mode='';
      await details(next);
      if(!ctx.root.isConnected || ctx.epoch!==epoch)return;
      Object.assign(ctx,next);hydrate(ctx);updateUrl(ctx);paint(ctx);
      setStatus(ctx,ctx.row?.status_detail || 'Selection ready');
    }catch(error){
      if(ctx.epoch!==epoch || !ctx.root.isConnected)return;
      paint(ctx);setStatus(ctx,error.message);
    }finally{
      if(ctx.epoch===epoch && ctx.root.isConnected){
        ctx.selecting=false;
        if(ctx.row && busyRow(ctx.row))watchRow(ctx);
        if(ctx.writer?.state==='writing')waitForScript(ctx,ctx.writer.id);
      }
    }
  }
  async function recoverFile(ctx){
    if(!ctx.candidate || ctx.upload)return;
    const key='make:'+ctx.candidate;
    const saved=ctx.pending || await pendingMedia(ctx.library.workspace_scope,key).catch(()=>null);
    if(!saved || !ctx.root.isConnected || key!=='make:'+ctx.candidate || ctx.upload)return;
    ctx.pending=saved;
    if(!ctx.root.querySelector('[data-do="retry-file"]'))ctx.root.querySelector('[data-progress]')?.insertAdjacentHTML('afterend',
      '<div data-recover>Unsent recording · '+ctx.env.esc(saved.name || 'Recording')+' '+button('retry-file','Retry upload',true)+button('discard-file','Discard local copy',false)+'</div>');
  }
  async function make(view, env) {
    const root=document.createElement('div');view.replaceChildren(root);
    root.textContent='Reading your topics and recordings';
    const params=new URLSearchParams(location.search);
    const [lib,materialData] = await Promise.all([env.api('/hooks'),env.api('/hooks/studio/clips')]);
    if(!root.isConnected) return;
    const ctx={root,env,library:lib,clips:materialData.clips||[], candidate:params.get('candidate'),upload:params.get('upload'),hookId:params.get('hook'),
      format:params.get('format'),mode:params.get('mode')||'',source:params.get('source'),inputs:{},busy:false,epoch:0};
    ctx.big=(lib.big_ideas||[]).find(i=>i.trend_id===ctx.format);
    ctx.episode=ctx.format==='progress-series' ? Number(params.get('episode')) || 1 : 1;
    if(ctx.big?.production && !ctx.candidate && ctx.episode===1) acceptDraft(ctx,ctx.big.production);
    await loadRow(ctx);
    await details(ctx);
    hydrate(ctx);paint(ctx);recoverFile(ctx);
    root.addEventListener('input',event=>{
      const el=event.target;
      if(el.matches('[data-credit]'))track(root,'[data-credit-preview]',el.value?'Credit as shown · '+el.value:'');
      if(!el.matches('[data-hook-input]'))return;
      invalidate(ctx);
      if(el.name==='keyword' || el.name==='keyword_occurrence'){
        const count=ctx.inputs.keyword_occurrence || 1, key=ctx.inputs.keyword || '';
        root.querySelectorAll('[data-trigger-word]').forEach(b=>{
          const active=b.dataset.triggerWord.toLowerCase()===key.toLowerCase() && Number(b.dataset.count)===count;
          b.setAttribute('aria-pressed',String(active));b.style.background=active?'#b7f091':'#fff';b.style.fontWeight=active?'800':'inherit';
        });
        track(root,'[data-trigger-tip]',key?'Stress “'+key+'” · occurrence '+count:'TCE will listen for the first key word.');
      }
    });
    root.addEventListener('change',event=>{
      const el=event.target;
      if(ctx.busy)return;
      if(el.matches('[data-opening-select]')){
        ctx.hookId=el.value;ctx.inputs={};ctx.writer=null;ctx.dirty=true;ctx.preview=null;
        ctx.previewExpired=false;updateUrl(ctx);paint(ctx);recoverFile(ctx);
      }
      if(el.matches('[data-existing],[data-topic-choice]') && el.value)selectMaterial(ctx,el);
    });
    root.addEventListener('click', event=>{
      const word=event.target.closest('[data-trigger-word]');
      if(word && !ctx.busy){
        const input=root.querySelector('[name=keyword]');
        input.value=word.dataset.triggerWord;
        root.querySelector('[name=keyword_occurrence]').value=word.dataset.count;
        input.dispatchEvent(new Event('input',{bubbles:true}));
      }
      const b=event.target.closest('[data-do]'); if(b && !ctx.selecting) perform(ctx,b);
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
    const {upload,epoch}=ctx;
    const live=()=>ctx.root.isConnected && upload===ctx.upload && epoch===ctx.epoch;
    if(ctx.watching===epoch)return;
    ctx.watching=epoch;
    try{
      for(let i=0;live() && i<200;i++){
        await new Promise(r=>setTimeout(r,3000));
        if(!live())return;
        await loadRow(ctx);
        if(!live())return;
        if(!busyRow(ctx.row)){
          ctx.inputs=readInputs(ctx);paint(ctx);setStatus(ctx,ctx.row.status_detail || ctx.row.status);
          if(ctx.followEdit && ctx.row.edited_url)ctx.root.querySelector('[data-studio-cut]')?.scrollIntoView({block:'start'});
          ctx.followEdit=false;return;
        }
        track(ctx.root,'[data-edit-status]',ctx.row.status_detail || ctx.row.status);
      }
      if(live())setStatus(ctx,'The edit is still running. Reopen the saved clip to check again.');
    }catch(err){if(live())setStatus(ctx,err.message+' Reopen the clip to check again.');}
    finally{if(ctx.watching===epoch)ctx.watching=null;}
  }
  async function waitForScript(ctx,id){
    const writer=ctx.writer;
    const live=()=>ctx.root.isConnected && ctx.writer===writer && !ctx.upload;
    if(writer.pending)return;
    writer.pending=true;
    try{
      for(let i=0;i<80 && live();i++){
        const data=await ctx.env.api('/hooks/for/'+enc(ctx.candidate));
        if(!live())return;
        const pick=data.hooks?.find(h=>h.id===id);
        if(!pick || (writer.request_id && pick.request_id!==writer.request_id))throw Error('The saved opening changed. Refresh to check the current choice.');
        const result=pick.script;
        if(result && result.state!=='writing'){
          await details(ctx);
          if(!live())return;
          ctx.writer={...result,id};paint(ctx);
          setStatus(ctx,result.detail || (['fitted','kept'].includes(result.state)?'Recording script ready':'Writing interrupted. Retry this opening.'));
          return;
        }
        setStatus(ctx,'Writing your opening · check '+(i+1)+' of 80');
        await new Promise(resolve=>setTimeout(resolve,3000));
      }
      if(live())setStatus(ctx,'The script is still being written. Choose Check progress to reconnect.');
    }catch(error){if(live()){setStatus(ctx,error.message+' Choose Check progress or refresh.');}}
    finally{writer.pending=false;}
  }
  async function perform(ctx,b) {
    if(ctx.busy)return;
    const {env,root}=ctx, action=b.dataset.do, api=env.api, post=(url,body)=>api(url,{method:'POST',body});
    const hook=pickHook(ctx), inputs=readInputs(ctx);
    ctx.busy=true;b.disabled=true;
    const controls=[...root.querySelectorAll('[data-hook-input],[data-existing],[data-opening-select],[data-topic-choice],[data-trigger-word]')].filter(el=>!el.disabled);
    controls.forEach(el=>el.disabled=true);
    try {
      if(action==='clock-suggestion'){
        const end=root.querySelector('[name=challenge_end_s]');
        end.value=Number(root.querySelector('[data-clock-suggestion]').textContent.match(/[\d.]+/)[0]);
        root.querySelector('[name=challenge_start_s]').value='0';
        const target=root.querySelector('[name=target]');
        if(!target.value)target.value=String(ctx.brief?.first_line || '').slice(0,70);
        end.dispatchEvent(new Event('input',{bubbles:true}));return;
      }
      if(['audition','edit','visual-edit'].includes(action)){
        if(hook.id==='blind-ab' && (inputs.a_s==null || inputs.b_s==null || inputs.a_s===inputs.b_s || !inputs.winner))throw Error('Choose two different moments and the winning option before continuing.');
        if(hook.id==='hands-sound-first' && !inputs.original_action_audio)throw Error('Confirm this take has its original sound before continuing.');
        if(hook.id==='word-behind' && !ctx.row.has_transcript && !inputs.title)throw Error('For a silent opening, enter the title under Adjust the opening words.');
        if(hook.id==='beat-the-clock' && (inputs.challenge_end_s<= (inputs.challenge_start_s||0) || inputs.challenge_end_s>Number(ctx.row.duration_s)))throw Error('Choose a deadline after the start and within this clip.');
      }
      if(action==='discard-file'){
        if(confirm('Discard the unsent recording from this device?')){
          await pendingMedia(ctx.library.workspace_scope,'make:'+ctx.candidate,null).catch(()=>{});
          ctx.pending=null;root.querySelector('[data-recover]')?.remove();
        }
        return;
      }
      if(action==='check-writer'){waitForScript(ctx,hook.id);return;}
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
      if(action==='make-draft'||action==='add-file'||action==='practice'||action==='retry-file'){
        let file=root.querySelector('[data-file]')?.files[0];
        if(action==='retry-file')file=ctx.pending?.file;
        if(ctx.pending && action!=='retry-file')throw Error('Retry or discard the unsent clip first.');
        if(action==='practice'){
          setStatus(ctx,'Loading the pinwheel practice clip');
          const response=await fetch(env.prefix+'/api/v1/hooks/studio/practice-clip',{signal:AbortSignal.timeout(30000)});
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
        if(!ctx.candidate) acceptDraft(ctx,await saveIntent(api,'/hooks/drafts',{topic,source_ids:ctx.source?[ctx.source]:[]},s=>setStatus(ctx,s)));
        if(file){
          const mediaKey='make:'+ctx.candidate;
          const scope=ctx.library.workspace_scope;
          const held=ctx.pending || {file,name:file.name,request:operationId()};
          ctx.pending=held;
          await pendingMedia(scope,mediaKey,held).catch(()=>setStatus(ctx,'Storage unavailable. Keep this page open while uploading.'));
          const controller=new AbortController();
          const control=document.createElement('button');control.className='btn quiet';control.textContent='Cancel upload';
          control.onclick=()=>controller.abort();
          root.querySelector('[data-progress]').after(control);
          try{
            const row=await uploadFile(env.prefix+'/api/v1/production/candidates/'+enc(ctx.candidate)+'/recording',file,t=>setStatus(ctx,t),'file',null,controller.signal,held.request);
            if(!row?.id || (row.candidate_id && row.candidate_id!==ctx.candidate))throw Error('Could not verify the recording. Retry upload.');
            ctx.upload=row.id;await loadRow(ctx);
            if(!ctx.row || ctx.row.id!==row.id)throw Error('Could not verify the uploaded recording.');
            await pendingMedia(scope,mediaKey,null).catch(()=>{});
            ctx.pending=null;
          }catch(error){ctx.upload=null;await recoverFile(ctx);throw error;}
          finally{control.remove();}
        }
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
        const request_id=operationId();
        await saveIntent(api,'/hooks/'+enc(hook.id)+'/pick',{candidate_id:ctx.candidate,inputs,request_id},s=>setStatus(ctx,s));
        ctx.writer={id:hook.id,state:'writing',request_id};ctx.inputs=inputs;paint(ctx);waitForScript(ctx,hook.id);return;
      }
      if(action==='keep'){
        if(ctx.dirty || !ctx.row.final_ready || ctx.upload!==ctx.row.id)throw Error('Review the finished edit before keeping it.');
        const ref=ctx.row.render_ref;
        const current=await api('/production/uploads/'+enc(ctx.upload));
        if(current.render_ref!==ref || current.edit_revision!==ctx.row.edit_revision || !current.final_ready)throw Error('This cut changed. Reopen the latest preview before keeping it.');
        setStatus(ctx,'Saving the exact cut you reviewed');
        await post('/hooks/studio/clips/'+enc(ctx.upload)+'/keep/'+enc(ref),{});
        await details(ctx);paint(ctx);setStatus(ctx,'Cut saved');return;
      }
      if(action==='restore'){
        const previous=ctx.kept?.find(v=>v.render_ref===b.dataset.ref)?.opening;
        if(previous){ctx.hookId=previous.hook_id;ctx.inputs={...previous.inputs};ctx.dirty=true;ctx.preview=null;updateUrl(ctx);paint(ctx);setStatus(ctx,'Saved opening settings restored. Preview or apply them to this cut.');}return;
      }
      if(action==='transcribe'){
        setStatus(ctx,'Preparing the word timings from your recording');ctx.row=await post(base+'/transcribe',{});watchRow(ctx);return;
      }
      if(action==='audition'){
        setStatus(ctx,'Rendering the first three seconds on your footage');
        const mark=fingerprint(ctx);
        const result=await post('/hooks/studio/clips/'+enc(ctx.upload)+'/audition',{hook_id:hook.id,inputs});
        if((result.edit_revision && result.edit_revision!==ctx.row.edit_revision)||mark!==fingerprint(ctx))throw Error('Opening changed. Preview again.');
        ctx.preview=mark;ctx.previewExpired=false;
        root.querySelectorAll('[data-do="edit"],[data-do="visual-edit"]').forEach(el=>el.disabled=false);
        root.querySelector('[data-audition]').innerHTML='<div class="studio-compare"><figure><figcaption>Same cut before the opening</figcaption><video controls playsinline src="'+env.prefix+'/api/v1/'+env.esc(result.original_url)+'"></video></figure><figure><figcaption>Your opening</figcaption><video controls playsinline src="'+env.prefix+'/api/v1/'+env.esc(result.url)+'"></video></figure></div>';
        setStatus(ctx,'Opening ready to compare with your source audio. The finished edit includes the full sound mix.');return;
      }
      if(action==='edit'||action==='visual-edit'){
        setStatus(ctx,'Saving your opening on this recording');
        if(ctx.row.id!==ctx.upload || ctx.previewExpired || (ctx.preview && ctx.preview!==fingerprint(ctx)))throw Error('This preview changed. Preview the opening again.');
        const saved=await post('/hooks/uploads/'+enc(ctx.upload)+'/opening',{hook_id:hook.id,inputs,expected_revision:ctx.row.edit_revision});
        if(!saved.edit_revision)throw Error('Save could not be verified. Reopen the clip to check it.');
        ctx.row.edit_revision=saved.edit_revision;
        ctx.dirty=true;ctx.preview=null;ctx.inputs=inputs;
        root.querySelectorAll('[data-do="keep"],[data-final]').forEach(el=>el.hidden=true);
        ctx.followEdit=true;setStatus(ctx,'Starting the edit from your saved recording');
        ctx.row=await post(base+(action==='visual-edit' || ctx.row?.edit_plan?.keep?.length || ctx.format==='beat-montage' || ctx.brief?.format_id==='beat-montage'?'/render':'/auto-edit'),{expected_revision:saved.edit_revision});
        ctx.dirty=false;
        ctx.inputs=inputs;paint(ctx);setStatus(ctx,ctx.row.status_detail||'Editing');watchRow(ctx);
      }
    } catch(err){if(root.isConnected)setStatus(ctx,err.message);}
    finally {ctx.busy=false;b.disabled=false;controls.forEach(el=>el.disabled=false);}
  }

  window.TCEStudio={make, ownerHookExample, rehearsal, pendingMedia, saveIntent, operationId};
})();
