"""A creator can turn a dated signal into a draft and record platform-native results on a phone."""

from pathlib import Path

import pytest


def test_phone_source_action_and_rendered_opening_attribution():
    playwright = pytest.importorskip("playwright.sync_api")
    js = Path(__file__).resolve().parents[2] / "src/tce/api/creator-research.js"
    with playwright.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except playwright.Error as exc:
            pytest.skip(f"Chromium unavailable: {exc}")
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            page.set_content('<meta name="viewport" content="width=device-width"><main id="app"></main>')
            page.add_script_tag(path=str(js))
            page.evaluate("""async () => {
              window.calls=[];window.visited='';
              const response={profile:{},signals:[{id:'source-1',kind:'trend',platform:'youtube',region:'US',title:'Real reference',
                observed_on:'2026-11-01',expires_on:'2026-12-01',origin:'creator reference',url:'https://example.org/source',observation:'An opening demo'}],
                spoken:{takes:[{selected:'Story',picked:true,recorded:'Authority',count:2}],
                  metrics:[{style:'Authority',metric:'completion_rate',value:42.5,originals:2,platform:'tiktok',
                  length:'short',days:7,organic:true,visual:'spoken-only'}]},
                pilot:{videos:[{state:'single',title:'My video',upload_id:'u1',hooks:['big-number']}],target:12,paired:0,measured:0},
                outcomes:[],openings:[{title:'My video',upload_id:'u1',render_ref:'v3',hook_id:'big-number'}],posts:[{upload_id:'u1',render_ref:'v3',published_on:'2026-11-01',observed_on:'2026-11-08',views:2453,post_url:'https://youtu.be/abcdefghijk',platform:'youtube',hook_id:'big-number'}],metrics:{youtube:['stayed_to_watch','qualified_inquiries','creator_minutes'],instagram:['skip_rate']},comparisons:[],next_experiment:'Keep the body fixed.'};
              await TCEStudioResearch(document.querySelector('main'),{formats:[{id:'comment-test',name:'Reply to a comment'}],esc:v=>String(v),go:p=>{window.visited=p},status:()=>{},
                api:async(p,opts)=>{window.calls.push([p,opts]);return p==='/hooks/research'?response:{state:'writing'};}});
            }""")
            page.locator("[data-spoken-results] summary").click()
            panel = page.locator("[data-spoken-results]")
            assert "Story (your pick)" in panel.inner_text()
            assert "42.5%" in panel.inner_text() and "short" in panel.inner_text()
            assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth")
            page.get_by_role("button", name="Find recent YouTube videos").click()
            assert page.evaluate("calls.some(([p])=>p==='/hooks/trending?again=1')")
            page.get_by_role("button", name="Plan my video").click()
            assert page.evaluate("visited") == "/make?format=comment-test&source=source-1"
            assert page.evaluate("calls.at(-1)[1].body.source_ids") == ["source-1"]
            page.get_by_role("button", name="Try a proof image").click()
            assert page.evaluate("visited") == "/make?upload=u1&hook=proof-pop"
            page.get_by_text("Learn from published openings").click()
            form = page.locator("[data-outcome]")
            form.locator("[name=known]").select_option("0")
            assert form.locator("[name=post_url]").input_value() == "https://youtu.be/abcdefghijk"
            assert not form.locator("[name=confirmed_version]").is_visible()
            assert form.locator("[name=exposures]").input_value() == "2453"
            assert form.locator("[name=observed_on]").input_value() == "2026-11-08"
            form.locator("[name=metric]").select_option("qualified_inquiries")
            assert form.locator("[name=exposures]").evaluate("el=>el.required")
            assert "1,000 views" in form.locator("[data-measure-hint]").inner_text()
            form.locator("[name=metric]").select_option("creator_minutes")
            assert not form.locator("[name=exposures]").evaluate("el=>el.required")
            form.locator("[name=platform]").select_option("instagram")
            assert form.locator("[name=known]").input_value() == ""
            assert form.locator("[name=metric]").input_value() == "skip_rate"
            form.locator("[name=post_url]").fill("https://www.instagram.com/reel/abc123/")
            form.locator("[name=published_on]").fill("2026-11-01")
            form.locator("[name=value]").fill("40")
            form.locator("[name=exposures]").fill("800")
            form.get_by_role("button").click()
            body = page.evaluate("calls.find(c=>c[0].endsWith('/outcomes'))[1].body")
            assert (body["upload_id"], body["render_ref"], body["value"], body["exposures"]) == (
                "u1",
                "v3",
                40,
                800,
            )
        finally:
            browser.close()
