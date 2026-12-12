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
    function results() {
      const posts = data.posts || [];
      const selector = select("opening",data.openings.map((o,i)=>opt(i,o.title+' · '+o.hook_id+' · '+o.render_ref)).join(""));
      const observations = [...data.outcomes].sort((a,b)=>b.observed_on.localeCompare(a.observed_on)).slice(0,8);
      return trial()+'<details class="card" data-opening-results><summary>Learn from published openings</summary>'+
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
        (body.querySelector("[data-opening-pilot]") || result).scrollIntoView({block:"start"});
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
