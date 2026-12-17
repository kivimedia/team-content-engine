/* Research and results in the same workspace as the video they inform. */
(function () {
  "use strict";
  const names = {
    trend:"Dated trend", evergreen:"Reusable format", audience_question:"Audience question",
    youtube:"YouTube", instagram:"Instagram", tiktok:"TikTok", facebook:"Facebook", linkedin:"LinkedIn", other:"Other",
    qualified_inquiries:"Qualified inquiries", bookings:"Bookings", creator_minutes:"Creator time (minutes)",
    average_percentage_viewed:"Average percentage viewed", stayed_to_watch:"Stayed to watch", skip_rate:"Skip rate",
    average_watch_seconds:"Average watch time (seconds)", completion_rate:"Completion rate", three_second_views:"Three-second views"
  };
  function label(v) { return names[v] || String(v).replaceAll("_"," "); }
  function dateToday() {
    const d = new Date();
    return [d.getFullYear(), String(d.getMonth()+1).padStart(2,"0"), String(d.getDate()).padStart(2,"0")].join("-");
  }
  window.TCEStudioResearch = async function (root, env) {
    if (!root) return;
    const {api,go,esc}=env;
    const workspace=root;
    const statusNode=document.createElement("p");
    statusNode.setAttribute("role","status");
    const body=document.createElement("div");
    root.replaceChildren(statusNode,body);
    function status(text) { statusNode.textContent=text; }
    function opt(value, text, chosen) {
      return '<option value="'+esc(value)+'"'+(chosen?' selected':'')+'>'+esc(text)+'</option>';
    }
    function choices(rows) { return rows.map(v=>opt(v,label(v))).join(""); }
    function field(text, element) { return '<label class="studio-field">'+esc(text)+element+'</label>'; }
    function input(name,type,required,extra) {
      return '<input type="'+type+'" name="'+name+'"'+(required?' required':'')+' '+(extra||'')+'>';
    }
    function select(name, options) { return '<select name="'+name+'" required>'+options+'</select>'; }
    const fmtList=Array.isArray(env.formats)?env.formats:[];
    const fmtOptions = (s) => {
      const preferred = (s.kind==="audience_question") ? "comment-test" : (s.id==="youtube-serial-2026") ? "progress-series" : "";
      return fmtList.map(f=>opt(f.id,f.name, f.id===preferred)).join("");
    };
    let data;
    function signal(s) {
      const date=esc(s.observed_on), region=esc(s.region||"Unspecified"), typ=esc(label(s.kind));
      const ref=s.url && /^https:\/\//i.test(s.url)?'<a href="'+esc(s.url)+'" target="_blank" rel="noopener noreferrer">Read source</a>':'';
      return '<article class="card"><h3>'+esc(s.title)+'</h3><p>'+esc(s.observation)+'</p><p>'+typ+' · '+esc(label(s.platform))+' · '+region+' · '+date+
        (s.expires_on?' · '+(s.expired?'Expired ':'Use through ')+esc(s.expires_on):'')+' · '+esc(s.origin)+'</p>'+ref+
        (!s.expired && fmtList.length ? '<form data-plan="'+esc(s.id)+'">'+field("Video format",select("format",fmtOptions(s)))+
          '<button class="btn primary">Plan my video</button></form>':'')+'</article>';
    }
    function sourceForm() {
      const today=dateToday();
      return '<details class="card"><summary>Add a reference or audience question</summary><form data-source>'+
        field("What did you find?",input("title","text",true,'maxlength="200"'))+
        field("Source link",input("url","url",true))+
        field("What the source shows",'<textarea name="observation" required maxlength="600"></textarea>')+
        field("Type",select("kind",choices(["trend","audience_question","evergreen"])))+
        field("Platform",select("platform",choices(["youtube","instagram","tiktok","facebook","linkedin","other"])))+
        field("Market",input("region","text",true,'placeholder="US, Israel or Global" maxlength="80"'))+
        field("Observed on",input("observed_on","date",true,'value="'+today+'" max="'+today+'"'))+
        field("Use through",input("expires_on","date",true))+
        '<button class="btn">Save reference</button></form></details>';
    }
    function trial() {
      const pilot=data.pilot;
      if(!pilot) return "";
      const count=pilot.videos.length;
      const measured=Object.keys(data.learning||{}).length;
      const item = pilot.videos.find(v=>v.state==="single");
      const priority=["proof-pop","split-screen","payoff-rewind","comment-answer","mistake-replay","blind-ab","hands-sound-first","beat-the-clock"];
      const hasProof = item && item.hooks.some(h=>priority.includes(h));
      const alternate = hasProof ? "word-by-word" : "proof-pop";
      return '<section class="card" data-opening-pilot><h3>Opening comparison</h3>'+
        '<p>'+count+' of '+esc(pilot.target)+' videos started &middot; '+esc(pilot.paired)+' with two openings &middot; '+esc(pilot.measured)+' measured</p>'+
        '<p>Compare a visible result with a simple headline on the same take. Keep the rest of the edit unchanged. Nothing posts automatically.</p>'+
        (item?'<p>'+esc(item.title)+'</p><button type="button" class="btn" data-trial-upload="'+esc(item.upload_id)+'" data-trial-hook="'+alternate+'">'+
          (hasProof?'Preview a headline':'Try a proof image')+'</button>':'')+
        (measured?'<p>Matched results can help choose between equally suitable openings. These are directional comparisons.</p>':
          '<p>Recommendations start using results after three comparable topics per opening. A single popular post gets no extra weight.</p>')+
        '<details><summary>What counts as a fair comparison?</summary><p>Use separate posts with the same platform, metric, post age and distribution. Use equal randomized audiences if available. Otherwise the comparison is directional. Record views for that same period and creator minutes separately. Only confirmed versions of the same cut inform suggestions.</p></details></section>';
    }
    function spokenResults() {
      const info=data.spoken;
      if(!info) return "";
      const takes=info.takes.map(t=>{
        const choice=t.selected ? esc(t.selected)+(t.picked?" (your pick)":" (in use)") : "Other";
        return '<li>'+choice+' &rarr; '+esc(t.recorded||"No clear match")+' &middot; '+esc(t.count)+'</li>';
      });
      const metrics=info.metrics.map(m=>{
        const unit=m.metric==="three_second_views"?" per 1,000 views":"%";
        const visual=m.visual==="spoken-only"?"No visual hook":label(m.visual);
        return '<li><strong>'+esc(m.style)+' &middot; '+esc(m.value)+unit+'</strong> '+
          esc(label(m.metric))+' ('+esc(m.originals)+' original'+(m.originals===1?'':'s')+')'+
          '<br>'+esc(label(m.platform))+' &middot; '+esc(m.length)+' &middot; Day '+esc(m.days)+
          ' &middot; '+(m.organic?"Organic":"Paid")+' &middot; '+esc(visual)+'</li>';
      });
      return '<details class="card" data-spoken-results><summary>Spoken openings by video length</summary>'+
        '<h4>Selected &rarr; recorded</h4>'+
        (takes.length?'<ul>'+takes.join("")+'</ul>':'<p>Record and edit a new script to see which opening you used.</p>')+
        '<p>Each upload counts once among the 120 most recent edited uploads. Only a unique match at the start of the transcript counts.</p>'+
        '<h4>What viewers heard</h4>'+
        (metrics.length?'<ul>'+metrics.join("")+'</ul>':'<p>No confirmed retention or completion results yet. Add the platform reading and views under Learn from published openings.</p>')+
        '<p>Lengths are the script formats. Only confirmed cuts with a matching first line and known views are included. Compare the same length, platform, visual, distribution and day. Lower skip rates are better. Each original counts once per group. These averages cannot establish cause.</p></details>';
    }
    function results() {
      const posts = data.posts || [];
      const selector = select("opening",data.openings.map((o,i)=>opt(i,o.title+(o.spoken?.delivered?' / '+o.spoken.delivered:'')+' · '+o.hook_id+' · '+o.render_ref)).join(""));
      const observations = [...data.outcomes].sort((a,b)=>b.observed_on.localeCompare(a.observed_on)).slice(0,8);
      return spokenResults()+trial()+'<details class="card" data-opening-results><summary>Learn from published openings</summary>'+
        (observations.length ? '<ul>'+observations.map(o=>'<li>'+esc(o.hook_id)+' · '+esc(label(o.platform))+' · '+esc(label(o.metric))+
        ' '+esc(o.value)+' · '+esc(o.observed_on)+' · '+esc(o.attribution)+'</li>').join('')+'</ul>':'')+
        (data.comparisons||[]).slice(-4).map(c=>'<p>'+esc(c.second.hook_id)+' versus '+esc(c.first.hook_id)+' on '+esc(label(c.second.platform))+
        ' · '+esc(label(c.metric))+' '+esc(c.difference>0?'+'+c.difference:c.difference)+' '+esc(c.unit)+
        (c.metric==="creator_minutes"?'':'. Views for each post were '+esc(c.second.exposures)+' and '+esc(c.first.exposures))+'.</p>').join('')+
        '<p>'+esc(data.next_experiment)+'</p>'+
        (observations[0]?.candidate_id ? '<button type="button" class="btn" data-test-opening="'+esc(observations[0].candidate_id)+'">Try another opening on this video</button>':'')+
        (data.openings.length ? '<form data-outcome>'+
         (posts.length?field("Published post",'<select name="known">'+opt("","Link a post manually")+posts.map((o,i)=>opt(i,o.platform+' · '+o.published_on+' · '+o.hook_id)).join('')+'</select>'):'')+
         field("Rendered opening",selector)+field("Platform",select("platform",choices(Object.keys(data.metrics))))+
         field("Public post link",input("post_url","url",true))+
         field("Posted on",input("published_on","date",true,'max="'+dateToday()+'"'))+
         field("Measured on",input("observed_on","date",true,'value="'+dateToday()+'" max="'+dateToday()+'"'))+
         field("Result to measure",select("metric",""))+field("Measured value",input("value","number",true,'min="0" step="any"'))+
         field("Views in the same period",input("exposures","number",false,'min="1" step="1"'))+
         '<p data-prefill role="status"></p><p data-measure-hint></p>'+
         '<label data-verify><input type="checkbox" name="confirmed_version"> I checked that this post uses this exact rendered version.</label>'+
         field("Distribution",select("organic",opt("yes","Organic")+opt("no","Paid")))+
         '<button class="btn">Save result</button></form>':'<p>Your finished openings will appear here after rendering.</p>')+'</details>';
    }
    function measurement(form) {
      const metric=form.elements.metric.value;
      const rate=["qualified_inquiries","bookings","shares","saves","three_second_views"].includes(metric);
      form.elements.exposures.required=rate;
      form.elements.value.step=rate||metric==="views"?"1":"any";
      form.querySelector("[data-measure-hint]").textContent=rate?
        "Enter the count. TCE compares results per 1,000 views.":
        metric==="creator_minutes"?"Include preparation, recording and manual editing time.": "Add views to compare native metrics on similar posts.";
    }
    function prefill(form, post, initial=false) {
      const fields=form.elements, note=form.querySelector("[data-prefill]");
      if(!post) return;
      if(initial){
        fields.observed_on.value=post.observed_on || dateToday();
        fields.exposures.value="";
        fields.value.value="";
      }
      const date=fields.observed_on.value;
      const readback=post.observed_on===date && Number.isInteger(post.views);
      const prev=data.outcomes.filter(r=>r.upload_id===post.upload_id && r.render_ref===post.render_ref &&
        r.platform===post.platform && r.post_url===post.post_url && r.observed_on===date && r.organic===(fields.organic.value==="yes"));
      const match=prev.find(r=>r.metric===fields.metric.value);
      const savedViews=prev.find(r=>r.exposures)?.exposures;
      const views=savedViews || (readback && fields.organic.value==="yes" && post.views>0 ? post.views : "");
      fields.exposures.value=views;
      fields.value.value=match?.value ?? (readback && fields.metric.value==="views" && fields.organic.value==="yes" ? post.views : "");
      note.textContent=match?"Existing measurement for this post and date. Saving updates it.":
        savedViews?"Views copied from the matching measurement.":
        readback && fields.organic.value==="yes"?"Views from the existing owner report. Check distribution and use results for the same date.":"";
    }
    function metrics(form) {
      const metrics=data.metrics[form.elements.platform.value]||[];
      form.elements.metric.innerHTML=choices(metrics);
      const preferred=metrics.find(m=>["stayed_to_watch","skip_rate","completion_rate","average_watch_seconds"].includes(m));
      if(preferred) form.elements.metric.value=preferred;
      measurement(form);
    }
    async function refresh(message) {
      status(message || "Reading your trend sources and published openings");
      data=await api("/hooks/research");
      if(!workspace.isConnected) return;
      const available=data.signals.filter(s=>!s.expired), old=data.signals.filter(s=>s.expired);
      body.innerHTML='<h2>Research for your next video</h2><button type="button" class="btn" data-find-sources>Find recent YouTube videos</button>'+sourceForm()+available.map(signal).join('')+
        (old.length?'<details><summary>Expired references ('+old.length+')</summary>'+old.map(signal).join('')+'</details>':'')+results();
      const form=body.querySelector('[data-outcome]'); if(form) metrics(form);
      if(location.hash==="#opening-results"){
        const result=body.querySelector("[data-opening-results]");
        result.open=true;
        const spoken=body.querySelector("[data-spoken-results]");
        if(spoken) spoken.open=true;
        (body.querySelector("[data-spoken-results]") || body.querySelector("[data-opening-pilot]") || result).scrollIntoView({block:"start"});
      }
      status(message ? "Saved." : "");
    }
    root.addEventListener('click',async e=>{
      const pick=e.target.closest('[data-trial-upload]');
      if(pick){go('/make?upload='+encodeURIComponent(pick.dataset.trialUpload)+'&hook='+encodeURIComponent(pick.dataset.trialHook));return;}
      const experiment=e.target.closest('[data-test-opening]');
      if(experiment){go('/make?candidate='+encodeURIComponent(experiment.dataset.testOpening));return;}
      const btn=e.target.closest('[data-find-sources]');
      if(!btn || btn.disabled)return;
      btn.disabled=true;
      status("Checking recent videos against your workspace topics and language");
      try {
        const feed=await api('/hooks/trending?again=1');
        await refresh();
        status(feed.said || "Search complete.");
      } catch(err){status(err.message || "Video search is unavailable. Try again.");}
      finally{btn.disabled=false;}
    });
    root.addEventListener('change',e=>{
      const form=e.target.form;if(!form)return;
      if(form.matches('[data-source]') && e.target.name==='kind') form.elements.expires_on.required=e.target.value==='trend';
      if(!form.matches('[data-outcome]'))return;
      if(e.target.name==='platform') metrics(form);
      if(e.target.name==='metric') measurement(form);
      if(["observed_on","metric","organic"].includes(e.target.name) && form.elements.known?.value){
        prefill(form,data.posts[Number(form.elements.known.value)]);
      }
      if(["platform","opening","post_url","published_on","known"].includes(e.target.name)) {
        form.elements.confirmed_version.checked=false;
        if(e.target.name!=="known" && form.elements.known?.value) {
          form.elements.known.value="";
          form.elements.exposures.value="";
          form.elements.value.value="";
          form.querySelector("[data-prefill]").textContent="";
        }
        form.querySelector("[data-verify]").hidden=!!form.elements.known?.value;
      }
      if(e.target.name==='known' && e.target.value!=='') {
        const post=data.posts[Number(e.target.value)], ix=data.openings.findIndex(o=>o.upload_id===post.upload_id&&o.render_ref===post.render_ref);
        if(ix<0){status("This post's rendered version is unavailable.");return;}
        form.elements.opening.value=String(ix);form.elements.platform.value=post.platform;metrics(form);
        form.elements.post_url.value=post.post_url;form.elements.published_on.value=post.published_on;
        prefill(form,post,true);
      }
    });
    root.addEventListener('submit',async e=>{
      const form=e.target;if(!(form instanceof HTMLFormElement))return;
      e.preventDefault(); const btn=form.querySelector('button');if(btn.disabled)return;
      const values=Object.fromEntries(new FormData(form));btn.disabled=true;
      try {
        if(form.matches('[data-plan]')){
          status("Reading your voice, pillars and selected reference");
          await api('/hooks/formats/'+encodeURIComponent(values.format)+'/research/retry',
            {method:'POST',body:{source_ids:[form.dataset.plan]}});
          go('/make?format='+encodeURIComponent(values.format)+'&source='+encodeURIComponent(form.dataset.plan));
        } else if(form.matches('[data-source]')) {
          status("Saving your source and observation");if(!values.expires_on) values.expires_on=null;
          await api('/hooks/research/sources',{method:'POST',body:values}); await refresh('Refreshing sources');
        } else if(form.matches('[data-outcome]')) {
          status("Linking the result to this rendered opening");
          const o=data.openings[Number(values.opening)];
          delete values.opening;delete values.known;
          Object.assign(values,{upload_id:o.upload_id,render_ref:o.render_ref,value:Number(values.value),
            confirmed_version:values.confirmed_version==="on",
            organic:values.organic==='yes',exposures:values.exposures?Number(values.exposures):null});
          await api('/hooks/research/outcomes',{method:'POST',body:values});await refresh('Updating the comparison');
          const updated=body.querySelector('[data-outcome]');
          if(updated){
            updated.closest("details").open=true;
            const ix=(data.posts||[]).findIndex(r=>r.upload_id===o.upload_id && r.render_ref===o.render_ref &&
              r.platform===values.platform && r.post_url===values.post_url);
            if(ix>=0 && updated.elements.known){
              updated.elements.known.value=String(ix);
              updated.elements.known.dispatchEvent(new Event("change",{bubbles:true}));
              updated.elements.observed_on.value=values.observed_on;
              updated.elements.organic.value=values.organic?"yes":"no";
              updated.elements.metric.value=values.metric;
              updated.elements.metric.dispatchEvent(new Event("change",{bubbles:true}));
            }
          }
        }
      } catch(err){status(err.message||"Could not save. Your entries are still here.");}
      finally {btn.disabled=false;}
    });
    try { await refresh(); } catch(err) {
      status(err.message||"Research could not be loaded.");
      const retry=document.createElement("button");retry.type="button";retry.className="btn";retry.textContent="Retry research";
      retry.onclick=async()=>{try{await refresh();}catch(e){status(e.message||"Research is still unavailable.");}};body.replaceChildren(retry);
    }
  };
})();

/* The ready scripts share the recording, safety and publication path with the studio. */
(function () {
  "use strict";
  const copy = {
    'good-better-best': ['One take','Compare three options for a buyer.',1],
    'never-again': ['One take','Use a mistake you actually made.',1],
    'what-it-costs': ['Check a price','Use an approved quote and verify what it includes.',0],
    'search-demo': ['Show one step','Have a real demonstration ready.',0],
    'comment-test': ['Run a test','Anonymize the suggestion. Show what actually happened.',2],
    'progress-series': ['Show an update','Use two dated, comparable checkpoints.',2],
    'expectation-reality': ['Two shots','Show the same job before and after.',2],
    'sourced-reaction': ['Source rights','Use a cleared image or finish with native remix.',2],
    'beat-montage': ['Three shots','Use the included beat or add music on the platform.',2],
    'blind-comparison': ['Run a test','Compare actual samples and reveal the result.',1],
    'day-in-the-life': ['Several clips','Show the work behind a customer decision.',2],
    'book-alphabet': ['Gather books','Use actual books you can show.',2]
  };
  window.tceTrendEffort = id => copy[id]?.slice(0,2).join(' · ') || '';
  const titles = {price:'Buyer question',comparison:'Comparison',story:'Story',trial:'Test'};
  const fields = {qualified_replies:'Qualified replies',inquiries:'Inquiries',quotes:'Quotes',bookings:'Bookings'};
  const pretty = v => String(v??'').replaceAll('_',' ').replaceAll('-',' ');
  const date = v => v ? new Date(v).toLocaleDateString(undefined,{month:'short',day:'numeric'}) : '';
  const safe = v => typeof v === 'string' && /^https:\/\//.test(v);
  const interval = ms => new Promise(done=>setTimeout(done,ms));

  window.tceBusinessTrends = function (root,{api,esc,prefix,scope}) {
    const ready=root.querySelector('[data-ready]'), result=root.querySelector('[data-measure]'),
          research=root.querySelector('[data-weekly]');
    const say = (node,msg)=>{const line=node.querySelector('[role=status]');if(line)line.textContent=msg;};
    const btn=(action,text,extra='')=>'<button type="button" class="btn '+extra+'" data-business="'+action+'">'+esc(text)+'</button>';
    const status='<p class="business-status" role="status"></p>';
    let scripts=[],index=0,drafts={},busy=false,writing=false,clock=0,entered=performance.now(),visible=!document.hidden;
    let book,confirmations={},editing=null,older={};
    function restore(saved) {
      const selected=scripts.findIndex(s=>s.id===saved.selected);
      if(selected>=0)index=selected;
      drafts=saved.drafts || {};
      confirmations=saved.confirmations || {};
      older=saved.older || {};
      editing=saved.editing;
      paint();
      if(editing?.id===scripts[index]?.id)edit(editing.lines);
    }
    function save(lazy=false){
      const s=scripts[index];if(!s || !book)return;
      const lines=[...ready.querySelectorAll('.read-lines textarea')].map(e=>e.value);
      const confirmation=ready.querySelector('[data-confirm-fact]');
      if(confirmation)confirmations[s.id]=confirmation.checked;
      editing=lines.length?{id:s.id,lines}:null;
      const labels={...older};
      for(const script of scripts)if(drafts[script.id] || editing?.id===script.id)labels[script.id]=script.title || script.kind;
      return book.save({selected:s.id, drafts, editing, confirmations,older:labels},lazy);
    }
    ready.addEventListener('input',e=>{
      if(e.target.matches('.read-lines textarea,[data-confirm-fact]'))save(true);
    });
    const tick=()=>{
      let now=performance.now();
      if(visible && ready.getBoundingClientRect().bottom>0 && ready.getBoundingClientRect().top<innerHeight)
        clock+=Math.min(1500,now-entered);
      entered=now;visible=!document.hidden;
    };
    const timer=setInterval(()=>{if(!root.isConnected)clearInterval(timer);else tick();},1000);
    function paint(){
      const s=scripts[index];
      if(!s){ready.innerHTML='<p>There is no usable script yet.</p>'+btn('load','Check again')+status;return;}
      const lines=drafts[s.id] || s.lines;
      ready.innerHTML='<div class="business-top"><h2>Ready to record</h2><span>One take · No props</span></div>'+
        '<div class="business-tabs" role="group" aria-label="Choose a script">'+scripts.map((item,i)=>
        '<button type="button" data-index="'+i+'" aria-pressed="'+(i===index)+'">'+esc(titles[item.kind]||item.kind)+'</button>').join('')+'</div>'+
        (s.generated||s.title===lines[0]?'':'<h3 dir="auto">'+esc(s.title)+'</h3>')+
        '<div class="read-lines" dir="auto">'+lines.map(l=>'<p>'+esc(l)+'</p>').join('')+'</div>'+
        '<p class="business-source">'+esc(s.source_label || 'Practice example')+' · '+(s.generated?'AI draft':'Suggested wording')+'</p>'+
        (s.confirmation?'<label class="business-check"><input type="checkbox" data-confirm-fact> '+esc(s.confirmation)+'</label>':'')+
        '<div class="business-actions">'+btn('record','Record this script','primary')+btn('edit','Edit words','quiet')+
        btn('refresh','Write three new scripts','quiet')+'</div>'+status;
      const confirmation=ready.querySelector('[data-confirm-fact]');
      if(confirmation)confirmation.checked=!!confirmations[s.id];
      for(const id of Object.keys(older)){
        if(scripts.some(item=>item.id===id))continue;
        const old=editing?.id===id ? editing.lines : drafts[id];
        if(!Array.isArray(old))continue;
        ready.insertAdjacentHTML('beforeend','<details><summary>Previous draft · '+esc(older[id])+'</summary><p>These words belong to an earlier script. Review and copy any lines you want to keep.</p>'+
          old.map(line=>'<p><q>'+esc(line)+'</q></p>').join('')+'</details>');
      }
      if(book)book.mount();
      ready.querySelector('[data-business=refresh]').disabled=writing;
      if(writing)say(ready,'Writing from your workspace sources. You can still record this version.');
    }
    function edit(working){
      const script=scripts[index],lines=working || drafts[script.id]||script.lines;
      ready.querySelector('.read-lines').innerHTML=lines.map((l,n)=>'<label>Line '+(n+1)+
        '<textarea dir="auto" maxlength="600" rows="2">'+esc(l)+'</textarea></label>').join('');
      ready.querySelector('.business-actions').innerHTML=btn('keep','Use these words','primary')+btn('cancel','Cancel');
      ready.querySelector('textarea').focus();
    }
    async function load(){
      ready.innerHTML='<p role="status">Finding the questions and scripts you can record now.</p>';
      try {
        const data=await api('/hooks/business/scripts');
        if(!root.isConnected)return;
        scripts=data.scripts || []; index=0;
        let applied=false;
        book=await window.TCEStudio.rehearsal(api,scope,'pilot-scripts',ready,saved=>{applied=true;restore(saved);});
        if(!root.isConnected)return;
        if(!applied)paint();
        book.mount();
        if(data.writer?.state==='writing'&&!writing)void refresh(true);
      }catch(e){ready.innerHTML='<p>'+esc(e.message || 'Could not read the scripts.')+'</p>'+btn('load','Retry scripts')+status;}
    }
    async function refresh(resume){
      if(writing)return;
      writing=true; const at=Date.now();
      try {
        const button=ready.querySelector('[data-business=refresh]');if(button)button.disabled=true;
        say(ready,'Checking your business questions and approved examples.');
        let progress=resume?{state:'writing'}:await api('/hooks/business/refresh',{method:'POST'});
        while(progress.state==='writing' && root.isConnected && Date.now()-at<280000){
          say(ready,'Writing your three scripts · '+Math.floor((Date.now()-at)/1000)+' seconds. You can still record the current version.');
          await interval(2400);if(!root.isConnected)return;
          progress=await api('/hooks/business/writer',{retry:false});
        }
        if(progress.state!=='ready')throw Error(progress.state==='failed'?progress.message:'The writer did not finish. You can retry.');
        if(ready.querySelector('textarea')||Object.keys(drafts).length||busy){
          say(ready,'New scripts are available. Reload the page when you have finished editing.');
          return;
        }
        await load();say(ready,'Three new scripts are ready.');
      }catch(e){say(ready,e.message || 'Could not finish writing. Try again.');}
      finally{writing=false; const b=ready.querySelector('[data-business=refresh]');if(b)b.disabled=false;}
    }
    async function record(){
      const s=scripts[index], check=ready.querySelector('[data-confirm-fact]');
      if(busy||!s)return;
      if(book?.conflict)return say(ready,'Compare the two drafts before recording.');
      if(check&&!check.checked){say(ready,'Check the detail above before recording.');check.focus();return;}
      busy=true;tick(); const controls=[...ready.querySelectorAll('button:not(:disabled)')];
      controls.forEach(b=>b.disabled=true);say(ready,'Checking the script and preparing your reader.');
      let elapsed=0;
      const heartbeat=setInterval(()=>{elapsed+=3;say(ready,'Opening your recording draft · '+elapsed+' seconds');},3000);
      try{
        const d=await api('/hooks/business/record',{method:'POST',body:{
          script_id:s.id,confirmed:!!check?.checked,prep_seconds:Math.round(clock/1000),lines:drafts[s.id]||null}});
        if(!root.isConnected)return;
        const url=d.record_url||d.room_url;
        if(!url||!/^\/(record\?|topics\/)/.test(url))throw Error('Open this draft from This week to continue.');
        location.assign(prefix+url);
      }catch(e){
        say(ready,e.message||'Recording unavailable. Try again.');
        if(e.status===409)ready.insertAdjacentHTML('beforeend',btn('load','Reload scripts'));
      }finally{clearInterval(heartbeat);busy=false;controls.forEach(b=>b.disabled=false);}
    }
    ready.addEventListener('click',e=>{
      const b=e.target.closest('button'); if(!b||b.disabled||busy)return;
      if(b.hasAttribute('data-index')){if(ready.querySelector('textarea'))return say(ready,'Keep or cancel your changes first.');index=Number(b.dataset.index);paint();save();return;}
      switch(b.dataset.business){
        case 'load': drafts={};void load();break;
        case 'refresh':void refresh(false);break;
        case 'record':void record();break;
        case 'edit':edit();break;
        case 'cancel':paint();save();break;
        case 'keep': {
          const lines=[...ready.querySelectorAll('textarea')].map(t=>t.value.trim());
          if(lines.some(l=>!l))return say(ready,'Each spoken line needs words.');
          drafts[scripts[index].id]=lines; confirmations[scripts[index].id]=false;paint();save(); break;
        }
      }
    });
    root.closest('.page').addEventListener('click',e=>{
      const b=e.target.closest('[data-script-instead]');if(!b||busy)return;
      if(scripts.length&&!ready.querySelector('textarea')){
        index=copy[b.dataset.scriptInstead]?.[2]||0;paint();
        say(ready,'Spoken alternative. This version needs no extra footage.');
      }
      // 15-Dec (QC): the ready list is on its own tab; the alternative opens it.
      if(window.tceShowStudioTab)window.tceShowStudioTab('ready');
      ready.scrollIntoView({block:'start'});
    });
    const trialPicker=document.createElement('div');
    trialPicker.className='business-actions trial-picker';
    ready.after(trialPicker);
    let trials=[];
    trialPicker.onclick=e=>{
      const b=e.target.closest('button[data-test-format]');
      if(!b||busy||!scripts.length)return;
      if(ready.querySelector('textarea'))return say(ready,'Keep or cancel your changes first.');
      const trial=trials.find(t=>t.id===b.dataset.testFormat);
      if(!trial)return;
      scripts=[...scripts.filter(t=>t.kind!=='trial'),trial];
      index=scripts.length-1;
      paint();
      say(ready,'One take. This format is being tested.');
      ready.scrollIntoView({block:'start'});
    };
    async function weekly(){
      try{
        const d=await api('/hooks/business/discovery');
        trials=d.trials||[];
        trialPicker.innerHTML=trials.map(t=>'<button type="button" class="btn quiet" data-test-format="'+esc(t.id)+'">'+esc('Try '+t.title)+'</button>').join('');
        const experiments=(d.experiments||[]).map(p=>{
          const examples=(p.examples||[]).map(x=>{
            const link=safe(x.url)?'<a target="_blank" rel="noopener noreferrer" href="'+esc(x.url)+'">'+esc(x.channel)+'</a>':esc(x.channel);
            const views=x.views==null?'Count unavailable':Number(x.views).toLocaleString()+' views';
            const measured=x.views_date?' on '+date(x.views_date):'';
            const count=safe(x.views_source)?'<a target="_blank" rel="noopener noreferrer" href="'+esc(x.views_source)+'">'+esc(views+measured)+'</a>':esc(views+measured);
            const comparison=x.median_views?'Reported median of '+x.comparison_count+' posts was '+Number(x.median_views).toLocaleString():
              (x.comparisons?.length?x.comparisons.length+' earlier videos compared':'No matched baseline');
            return '<p>'+link+' · '+esc(({instagram:'Instagram',tiktok:'TikTok',youtube:'YouTube'})[x.platform]||'YouTube')+' · '+esc(x.historical?'Earlier review':'Reviewed')+' '+esc(date(x.observed_on))+
              ' · '+count+' · '+esc(comparison)+'</p><p>'+esc([x.opening,x.proof,x.next_step].join(' '))+'</p>';
          }).join('');
          return '<article><h3>Worth testing · '+esc(p.name)+'</h3>'+
            (p.reason?'<p>'+esc(p.reason)+'</p>':'')+examples+
            (p.candidate?(trials.some(t=>t.format_id===p.format_id)?'<p>A one-take script is available above.</p>':'<p>New idea under review. A recording guide is still needed.</p>'):'<a href="#format-'+encodeURIComponent(p.format_id)+'">Try this format</a>')+'</article>';
        }).join('');
        const patterns=(d.patterns||[]).map(p=>'<article><h3>'+esc(p.name)+'</h3>'+
          (p.examples||[]).map(x=>'<p>'+(safe(x.url)?'<a target="_blank" rel="noopener noreferrer" href="'+esc(x.url)+'">'+esc(x.title)+'</a>':esc(x.title))+
          ' · '+esc(x.channel)+' · '+esc(date(x.observed_on))+'</p><p>'+esc([x.opening,x.proof,x.next_step].filter(Boolean).join(' '))+'</p>').join('')+
          (p.candidate?(trials.some(t=>t.format_id===p.format_id)?'<p>A one-take script is available above.</p>':'<p>New format to try. A recording guide is still needed.</p>'):'<a href="#format-'+encodeURIComponent(p.format_id)+'">See the format</a>')+'</article>').join('');
        research.innerHTML='<p><strong>'+esc(d.last_run_at?'Last check '+date(d.last_run_at):'Weekly creator research')+'</strong>'+
          ' · '+esc(d.channels||0)+' channels · '+esc(d.videos||0)+' videos'+(d.next_due_at?' · Next check '+esc(date(d.next_due_at)):'')+'</p>'+
          '<p>'+esc((d.matched_channels||0)+' creators with matches · '+(d.shortlisted||0)+' shortlisted to watch · '+(d.reviewed||0)+' watched')+'</p>'+
          (d.external_reviewed?'<p>'+esc(d.external_reviewed+' additional public examples reviewed this week.')+'</p>':'')+
          '<p>'+esc(d.detail||'')+'</p>'+patterns+experiments;
      }catch(e){research.innerHTML='<p>'+esc(e.message)+'</p>'+btn('research','Retry weekly research');}
    }
    research.onclick=e=>{if(e.target.closest('[data-business=research]'))void weekly();};

    const number=(k,label,v,max,required=false)=>'<label>'+esc(label)+'<input type="number" min="0" step="1" max="'+max+'" name="'+k+'" value="'+esc(String(v??''))+'"'+(required?' required':'')+'></label>';
    function original(row,options){
      const snapshot=[row.latest,row.seven_day].filter(Boolean).sort((a,b)=>b.through.localeCompare(a.through))[0];
      const activity=row.posts.map(post=>{
        const name=esc(post.platform+' · '+date(post.published_at));
        return '<li>'+(safe(post.post_url)?'<a href="'+esc(post.post_url)+'" target="_blank" rel="noopener noreferrer">'+name+'</a>':name)+
        (post.render_ref?' · Edit '+esc(post.render_ref):' · Edit unconfirmed')+
        (post.metrics||[]).map(m=>' · '+esc(pretty(m.metric))+' '+esc(String(m.value))).join('')+'</li>';
      }).join('');
      const counts=snapshot?Object.entries(fields).map(([k,label])=>label+' '+snapshot[k]).join(' · '):'No checked result';
      const timeLabels={combined:'prep and recording',prep:'prep only',recording:'recording only',manual:'confirmed total'};
      const time=row.owner_seconds==null?'Time unmeasured':row.owner_seconds+'s '+(timeLabels[row.owner_time_source]||'observed');
      const effort=number('owner_seconds','Total owner seconds',row.owner_time_source==='manual'?row.owner_seconds:null,604800)+
        number('retakes','Retakes',null,10000)+number('edits','Manual edits',null,10000);
      return '<details class="business-row"><summary>'+esc(row.title)+' · '+esc(pretty(row.status))+(row.day7_due?' · Week one due':'')+'</summary>'+
        '<p>'+esc(pretty(row.format_id))+' · '+esc(time)+' · Retakes '+esc(String(row.retakes??'unknown'))+' · Edits '+esc(String(row.edits??'unknown'))+'</p>'+
        (activity?'<ul>'+activity+'</ul><p>'+esc(counts)+'</p>':'')+
        (row.seven_day?'<p>First week · '+esc(Object.entries(fields).map(([k,l])=>l+' '+row.seven_day[k]).join(' · '))+'</p>':'')+
        '<form data-result-id="'+esc(row.candidate_id)+'">'+
        (row.published_at?'<label>What did you check?<select name="window"><option value="">Effort only</option>'+
          (row.day7_eligible||row.day7_due?'<option value="seven_day">First seven days</option>':'')+
          '<option value="latest">Totals through today</option></select></label>'+
          '<fieldset hidden disabled><legend>Unique people or bookings across all posts of this video</legend><div class="business-fields">'+
          Object.entries(fields).map(([k,label])=>number(k,label,null,100000000,true)).join('')+'</div>'+
          '<label>How do you know?<select required name="evidence"><option value="">Choose evidence</option>'+
          Object.entries(options).map(([k,label])=>'<option value="'+esc(k)+'">'+esc(label)+'</option>').join('')+'</select></label></fieldset>':'')+
        '<details><summary>Correct effort or draft status</summary><div class="business-fields">'+effort+'</div>'+
        (!row.published_at?'<label>Draft status<select name="abandoned"><option value="">Keep current</option><option value="true">Abandoned</option><option value="false">Active</option></select></label>':'')+
        '</details><button type="submit" class="btn">Save changes</button>'+status+'</form></details>';
    }
    function formatScore(x){
      const first=x.week_one;
      let text=pretty(x.format_id)+' · '+x.measured+' measured · '+x.inquiries+' inquiries · '+x.bookings+' bookings';
      if(!first?.originals)return '<p>'+esc(text)+'</p>';
      const rate=n=>Number(n.toPrecision(3)).toString();
      return '<p><b>'+esc(text)+'</b><br>Week one · '+esc(first.originals+' originals · '+first.totals.qualified_replies+
        ' qualified replies · '+first.totals.quotes+' quotes · '+rate(first.per_original.inquiries)+' inquiries per original · '+
        rate(first.per_original.bookings)+' bookings per original')+
        (first.timed?'<br>'+esc(rate(first.per_minute.inquiries)+' inquiries and '+rate(first.per_minute.bookings)+
          ' bookings per owner minute across '+first.timed+' with complete time'):'<br>Owner time incomplete')+'</p>';
    }
    let resultsPage;
    function paintResults(d,message){
      resultsPage=d; const s=d.summary;
      const checked=s.measured?(' · '+s.measured+' measured · '+s.inquiries+' inquiries · '+s.bookings+' bookings'):' · No checked business results';
      result.innerHTML='<h3>Business results</h3><p>'+esc(s.published+' published originals · '+s.posts+' posts'+checked)+'</p>'+
        '<p class="business-source">Count each original once. Report confirmed totals across all posts. Leave unmeasured videos blank.</p>'+
        (d.by_format||[]).filter(x=>x.measured).map(formatScore).join('')+
        status+(d.originals.length?d.originals.map(row=>original(row,d.evidence_options)).join(''):'<p>Choose a script to see your first recording here.</p>');
      say(result,message||'');
    }
    result.onchange=e=>{
      if(e.target.name!=='window')return;
      const f=e.target.form, group=f.querySelector('fieldset'), w=e.target.value;
      group.hidden=group.disabled=!w;
      const row=resultsPage.originals.find(r=>r.candidate_id===f.dataset.resultId), saved=row?.[w];
      for(const k of [...Object.keys(fields),'evidence'])f.elements[k].value=saved?.[k]??'';
    };
    result.onsubmit=async e=>{
      e.preventDefault();const f=e.target,b=f.querySelector('[type=submit]');if(!b||b.disabled)return;
      const data={candidate_id:f.dataset.resultId};
      for(const [k,v] of new FormData(f)){
        if(!v)continue;
        data[k]=k==='abandoned'?v==='true':['window','evidence'].includes(k)?v:Number(v);
      }
      if(Object.keys(data).length===1)return say(f,'Enter a correction or choose a reporting window.');
      b.disabled=true;say(f,'Checking the publication and saving your counts.');
      try{
        const d=await api('/hooks/business/results',{method:'POST',body:data});
        paintResults(d,'Saved. Your totals now include this change.');
        const updated=[...result.querySelectorAll('[data-result-id]')].find(n=>n.dataset.resultId===data.candidate_id);
        if(updated){updated.closest('.business-row').open=true;say(updated,'Saved.');}
      }catch(err){say(f,err.message||'Could not save your result.');b.disabled=false;}
    };
    const fetchResults=async()=>{
      result.innerHTML='<p role="status">Matching originals, edits and published posts.</p>';
      try{paintResults(await api('/hooks/business/results'));}
      catch(e){result.innerHTML='<p>'+esc(e.message)+'</p>'+btn('results','Retry results');}
    };
    result.onclick=e=>{if(e.target.closest('[data-business=results]'))void fetchResults();};
    result.parentNode.addEventListener('toggle',()=>{if(result.parentNode.open&&!result.hasChildNodes())void fetchResults();});
    void load();void weekly();
  };
})();
