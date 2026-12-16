"""Exercise actual frontend modules in a fake, offline workspace. No production data."""

from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
api = Path(__file__).resolve().parents[2] / "src/tce/api"


@pytest.fixture(scope="module")
def engine():
    with pw.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except pw.Error as exc:
            pytest.skip(str(exc))
        yield browser
        browser.close()


@pytest.fixture()
def page(engine):
    tab = engine.new_page(viewport={"width": 390, "height": 844})
    tab.route("**/*", lambda route: route.fulfill(body="<body><div id='view'></div></body>", content_type="text/html"))
    tab.goto("https://studio.test/make")
    tab.add_script_tag(path=api / "creator-studio.js")
    tab.set_default_timeout(2200)
    tab.evaluate("""() => {
        window.errors = [];
        window.addEventListener('error', e=>errors.push(e.message));
        window.env = {esc: String, prefix:'',status: s=>window.last=s, api: async (path,opts)=>{
            if (path==='/hooks') return window.library;
            if (path==='/hooks/studio/clips') return {clips:[{id:'A',candidate_id:'CA'}, {id:'B',candidate_id:'CB'}]};
            if (path.endsWith('/kept')) return {versions:[]};
            if (path.endsWith('/brief')) return {title:path.split('/')[4], first_line:'Build a better build.'};
            if (path.startsWith('/production/uploads/')) return window.rows[path.split('/')[3]];
            if (path.includes('/rehearsal/')) return {revision:0,workspace_scope:'w1',data:{}};
            throw Error('Unexpected path '+path);
        }};
        window.library = {hooks:[{id:'whip-in',name:'Whip'},
            {id:'punch-in',name:'Punch',pick:{candidate_id:'CB'},picks:[{candidate_id:'CB'},{candidate_id:'CA'}]}],
            workspace_scope:'w1'};
        window.rows = { A:{id:'A',candidate_id:'CA',status:'ready',status_detail:'First clip'},
            B:{id:'B',candidate_id:'CB',status:'ready',status_detail:'Second clip'} };
        window.start = async (query)=>{
            history.replaceState({},'', '/make?'+query);
            await TCEStudio.make(document.querySelector('#view'),env);
        };
    }""")
    yield tab
    assert not tab.evaluate("window.errors")
    tab.close()


def test_pick_all_assigned_clips_and_mark_repeat(page):
    page.evaluate("start('upload=A')")
    assert page.locator("[data-opening-select]").input_value() == "punch-in"
    assert page.locator("[data-trigger-word]").count() == 4
    page.locator("[data-trigger-word]").last.click()
    assert page.locator("[name=keyword_occurrence]").input_value() == "2"
    assert page.locator("[name=keyword]").input_value().lower() == "build"


def test_no_final_download_for_unfinished_cut(page):
    page.evaluate("""() => {
        Object.assign(rows.A, {edited_url:'edit', render_ref:'ref',final_ready:false,
            edit_plan:{studio_revisions:{ref:{state:'needs_input',reason:'Choose a real proof'}}}});
        return start('upload=A');
    }""")
    assert page.locator('a[href*="download=1"]').count() == 0
    assert "Draft" in page.locator('[data-studio-cut]').inner_text()


def test_late_clip_reply_cannot_replace_selection(page):
    page.evaluate("""() => {
        const realTimer = window.setTimeout;
        window.setTimeout = (fn,ms,...args)=>realTimer(fn,ms===3000?10:ms,...args);
        rows.A.status='rendering';
        let reads=0;
        const original=env.api;
        env.api=async path=>{
            if(path.endsWith('/uploads/A') && ++reads>1)return new Promise(resolve=>window.late=resolve);
            return original(path);
        };
        return start('upload=A&mode=clip');
    }""")
    page.wait_for_function("!!window.late")
    page.locator('[data-existing]').select_option("B")
    page.wait_for_function("location.search.includes('upload=B')")
    page.evaluate("late({...rows.A, status:'ready'})")
    assert page.locator('[data-edit-status]').inner_text() == "Second clip"


def test_validation_lists_are_readable(page):
    js = (api / "recording.js").read_text(encoding="utf-8")
    tab_fn = js[js.index("  async function answer(response)"):js.index("  /* The page itself asked")]
    message = page.evaluate("""async () => {
        """ + tab_fn + """
        try { await answer({ok:false,status:422,json:async()=>({detail:[{loc:['body','keyword'],msg:'Missing word'}]})}); }
        catch(e) {return e.message;}
    }""")
    assert "Missing word" in message and "keyword" in message


def test_separate_lost_requests_even_for_same_hook(page):
    js = (api / "recording.js").read_text(encoding="utf-8")
    section = js[js.index("  async function hooksApi("):js.index("  // Both changing the effect")]
    result = page.evaluate("""async () => {
        const apiV1='/api/v1', answer=async r=>{if(!r.ok)throw Object.assign(Error(),{status:502});return r.body},
            posts=[], state={};
        async function fetch(url,opts){
            if(opts.method==='POST'){
                posts.push(JSON.parse(opts.body));
                return {ok:posts.length===3,body:{ok:true}};
            }
            return {ok:true,body:{hooks:[{id:'comment-answer',request_id:'other',inputs:{comment:'old'}}]}};
        }
        """ + section + """
        const body={candidate_id:'CA',inputs:{comment:'new'}};
        await pickHook('comment-answer',body,{});
        return posts;
    }""")
    assert len(result) == 3
    assert len({p["request_id"] for p in result}) == 1


def test_browser_drafts_conflicts_and_workspace_boundary(page):
    page.evaluate("""async () => {
        window.server={revision:0,data:{},workspace_scope:'w1'};
        window.apiDraft=async (url,opts={})=>{
            if(opts.method==='PUT'){
                if(opts.body.revision!==server.revision)throw Object.assign(Error('changed'),{status:409});
                window.server={data:opts.body.data,revision:server.revision+1,workspace_scope:'w1'};
            }
            return server;
        };
        window.bind=()=>TCEStudio.rehearsal(apiDraft,'w1','story-book',view, data=>window.restored=data.lines);
        window.draft=await bind();
        await draft.save({lines:['first']});
        window.second=await bind();
        await draft.save({lines:['edit from tab A']});
        await second.save({lines:['edit from tab B']});
    }""")
    assert page.evaluate("server.data.lines") == ["edit from tab A"]
    page.get_by_role("button", name="Compare").click()
    assert "edit from tab B" in page.locator('#view').inner_text()
    page.get_by_role("button", name="Keep mine").click()
    page.wait_for_function("server.data.lines[0]==='edit from tab B'")
    page.evaluate("""async () => {
        window.restored=null;
        await TCEStudio.rehearsal(async()=>({revision:0,data:{},workspace_scope:'w2'}),'w2','story-book',view,d=>window.restored=d.lines);
    }""")
    assert page.evaluate("window.restored") is None


def _draft_screen(page):
    page.add_script_tag(path=api / "creator-research.js")
    page.add_script_tag(path=api / "story-shelf.js")
    page.evaluate("""() => {
        window.db={};
        window.scripts=[{id:'one',title:'First topic',lines:['Hello'],kind:'price'},
            {id:'two',title:'Second topic',lines:['Edited in tab two'],kind:'story',confirmation:'Fact checked'}];
        window.fixture={id:'sale',title:'Sale',effort:'One take',featured:true,lines:['Default'],
            steps:[{label:'First',id:'first',kind:'speech',line_index:0,direction:'Look left.'}]};
        env.scope='w1';
        env.api=async (url,opts={})=>{
            if(url.endsWith('/business/scripts'))return {scripts};
            if(url.endsWith('/storytelling'))return {formats:[fixture],can_adapt:true};
            if(url.endsWith('/adapt'))return {lines:['AI rehearsal']};
            if(url.endsWith('/sessions'))return {id:'run',format_id:'sale',status:'recording',
                recorded:[],lines:opts.body.lines,steps:fixture.steps};
            if(!url.includes('rehearsal/'))return {};
            const key=url.split('/').pop();
            const current=db[key]||{revision:0,data:{},workspace_scope:'w1'};
            if(opts.method==='PUT'){
              if(current.revision!==opts.body.revision)throw Object.assign(Error('changed'),{status:409});
              db[key]={data:opts.body.data,revision:current.revision+1,workspace_scope:'w1'};
            }
            return structuredClone(db[key] || current);
        };
        window.pilot=()=>{
            view.className='page';
            view.innerHTML='<section data-ready></section><details><div data-measure></div></details><div data-weekly></div>';
            tceBusinessTrends(view,env);
        };
        window.story=()=>TCEStoryShelf(view,env);
    }""")


def test_business_words_restore_compare_and_recover(page):
    _draft_screen(page)
    page.evaluate("pilot()")
    page.locator('[data-index="1"]').click()
    page.locator('[data-business=edit]').click()
    page.locator('textarea').fill("First local change")
    page.locator('[data-business=keep]').click()
    page.locator('[data-confirm-fact]').check()
    page.wait_for_function("db['pilot-scripts']?.data.confirmations.two")
    page.evaluate("pilot()")
    assert page.locator('.read-lines p').inner_text() == 'First local change'
    assert page.locator('[data-confirm-fact]').is_checked()
    page.evaluate("""() => {
      db['pilot-scripts'].revision++;
      db['pilot-scripts'].data.drafts.two=['Other device'];
    }""")
    page.locator('[data-business=edit]').click()
    page.locator('textarea').fill("Keep both until decided")
    page.locator('[data-business=keep]').click()
    page.get_by_role('button', name='Compare').click()
    assert "Other device" in page.locator('.rehearsal-status').inner_text()
    page.get_by_role('button', name='Use latest').click()
    assert page.locator('.read-lines p').inner_text() == 'Other device'


def test_owner_rehearsal_survives_early_close(page):
    _draft_screen(page)
    page.evaluate("story()")
    page.locator('[data-story-pick]').click()
    page.locator('[data-story-topic]').fill('A planning call')
    page.locator('[data-story=adapt]').click()
    page.wait_for_function("db['story-sale']?.data.draft[0]==='AI rehearsal'")
    page.locator('[data-story=adjust]').click()
    page.locator('textarea').fill('My exact line')
    page.locator('[data-story=close]').click()
    page.wait_for_function("db['story-sale']?.data.working[0]==='My exact line'")
    page.locator('[data-story-pick]').click()
    assert page.locator('textarea').input_value() == "My exact line"
    page.locator('[data-story=apply]').click()
    page.locator('[data-story=rehearse]').click()
    assert page.locator('.story-cue q').inner_text() == 'My exact line'
    assert page.locator('.story-instruction q').count() == 0


def test_clip_recovery_keeps_blob_request_and_workspace(page):
    page.evaluate("""async () => {
        const file=new File(['clip-bytes'],'camera.mov',{type:''});
        await TCEStudio.pendingMedia('w1','make:CA',{file,name:file.name,request:'first-try'});
        return start('candidate=CA');
    }""")
    page.wait_for_selector('[data-do=retry-file]')
    assert not page.evaluate("TCEStudio.pendingMedia('w2','make:CA')")
    page.evaluate("""() => {
        window.sent=[];
        window.XMLHttpRequest=class {
            constructor(){this.upload={};this.headers={};}
            setRequestHeader(k,v){this.headers[k]=v;}
            open(method,url){this.url=url;}
            send(data){
                sent.push({name:data.get('file').name,id:this.headers['X-Request-ID'],url:this.url});
                if(sent.length===1){this.onerror();return;}
                this.status=200;this.responseText=JSON.stringify(rows.A);this.onload();
            }
        };
    }""")
    page.locator('[data-do=retry-file]').click()
    page.wait_for_function("sent.length===1")
    assert page.evaluate("(async()=> (await TCEStudio.pendingMedia('w1','make:CA')).file.text())()") == "clip-bytes"
    page.evaluate("start('candidate=CA')")
    page.locator('[data-do=retry-file]').click()
    page.wait_for_function("location.search.includes('upload=A')")
    assert page.evaluate("sent.map(o=>o.id)") == ["first-try", "first-try"]
    assert page.evaluate("sent[1].name") == "camera.mov"
    assert page.evaluate("TCEStudio.pendingMedia('w1','make:CA')") is None


def test_preview_input_and_revision_guard(page):
    page.evaluate("""() => {
        window.requested=[];
        const base=env.api;
        Object.assign(rows.A,{edit_revision:'one'});
        env.api=async (path,opts)=>{
            if(!opts?.method)return base(path,opts);
            requested.push(opts.body);
            if(path.endsWith('/audition'))return {url:'preview',original_url:'orig',edit_revision:'one'};
            if(path.endsWith('/opening'))return {edit_revision:'two'};
            if(path.endsWith('/auto-edit'))return {...rows.A,status:'ready',edit_revision:'three'};
        };
        return start('upload=A&hook=punch-in');
    }""")
    page.locator('[data-do=audition]').click()
    page.locator('[data-trigger-word]').last.click()
    assert page.locator('[data-do=edit]').is_disabled()
    assert page.locator('[data-audition] video').count() == 0
    page.locator('[data-do=audition]').click()
    page.locator('[data-do=edit]').click()
    page.wait_for_function('requested.length===4')
    assert page.evaluate("requested[1].inputs.keyword_occurrence") == 2
    assert page.evaluate("requested[2].expected_revision") == "one"
    assert page.evaluate("requested[3].expected_revision") == "two"


def test_first_kept_words_and_clock_guard(page):
    page.evaluate("""async () => {
        library.hooks.push({id:'bw-to-color',name:'Color'}, {id:'beat-the-clock',name:'Clock'});
        Object.assign(rows.A,{edit_plan:{keep:[[2,6]]},duration_s:6,has_transcript:true,
            transcript:[{text:'Discarded',start_s:1},{text:'first',start_s:2},{text:'second',start_s:2.65},
            {text:'late',start_s:6.1}]});
        return start('upload=A&hook=bw-to-color');
    }""")
    assert page.locator('[data-trigger-word]').all_inner_texts() == ['first', 'second']
    assert page.locator('[data-trigger-word][aria-pressed=true]').inner_text() == 'second'
    page.locator('[data-opening-select]').select_option('beat-the-clock')
    page.locator('[name=challenge_end_s]').fill('9')
    page.locator('[data-do=edit]').click()
    assert 'deadline' in page.locator('[data-progress]').inner_text()
    page.locator('[data-do=clock-suggestion]').click()
    assert page.locator('[name=challenge_end_s]').input_value() == '6'


def test_two_cards_finish_in_reverse_and_keep_editor(page):
    js = (api / 'workspace.js').read_text(encoding='utf-8')
    section = js[js.index('  var trendBusy ='):js.index('  function hookStyle(')]
    page.evaluate("""() => {
      const state={route:'trends'}, $=id=>document.getElementById(id);
      const apiV1='/api/v1', prefix='', status=s=>window.last=s, esc=String, plural=()=>'', studioPicker=()=>'', ownerProofIndex=()=>'';
      const pending={}, api=(path,opts)=>new Promise(resolve=>pending[path.split('/')[3]]=resolve);
      const formats=['one','two'].map(id=>({id,name:id,steps:[]}));
      """ + section + """
      startOwnerPreviews=()=>{};
      paintTrends({formats,big_ideas:[]});
      const editor=document.createElement('textarea');
      editor.value='Keep my changes';view.querySelector('[data-ready]').append(editor);
      window.finish=id=>pending[id]({
        formats:formats.map(f=>({...f,decision:f.id===id?'want':null})),
        big_ideas:[{trend_id:id,trend:id,idea_state:'ready',idea:{topic:id}}]
      });
    }""")
    for key in ('one', 'two'):
        page.locator(f'#format-{key} [data-choice=want]').click()
        assert 'Saving' in page.locator(f'#format-{key} [data-trend-note]').inner_text()
    for key in ('two', 'one'):
        page.evaluate('id=>finish(id)', key)
        page.wait_for_selector(f'#format-{key}.is-wanted')
        assert page.locator(f'#format-{key} [data-trend-note] a').get_attribute('href') == f'make?format={key}'
    assert page.locator('.is-wanted').count() == 2
    assert page.locator('[data-ready] textarea').input_value() == 'Keep my changes'


def test_ten_minute_timeout_missing_or_superseded_never_ready(page):
    js = (api / 'recording.js').read_text(encoding='utf-8')
    section = js[js.index('  function checkOpening('):js.index('  // Both changing the effect')]
    result = page.evaluate("""() => {
        """ + section + """
        return [null,{request_id:'older',script:{state:'fitted'}},
            {request_id:'mine',script:{state:'writing'}},{request_id:'mine',script:{state:'failed'}},
            {request_id:'mine',script:{state:'fitted'}}].map(p=>{
                try{return checkOpening(p,'mine',600);} catch{return false;}
            });
    }""")
    assert result == [False, False, False, False, True]


def test_punch_studio_matches_the_spoken_zoom_and_allows_correction(page):
    page.evaluate("""() => {
        const old=env.api;
        env.api=async (path, opts)=>path.endsWith('/brief')?
          {title:'Focus', first_line:'What if everything you knew about success was wrong?'}:old(path, opts);
        return start('upload=A');
    }""")
    assert page.locator("[name=keyword]").input_value() == "success"
    page.locator("[data-trigger-word]").first.click()
    assert page.locator("[name=keyword]").input_value() == "What"
