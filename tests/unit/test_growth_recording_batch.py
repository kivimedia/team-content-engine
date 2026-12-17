"""Exercise the shipped Record batch loader offline, with a synthetic owner queue."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_owner_campaign_batches_load_native_packets_without_starting_a_take():
    node = shutil.which("node")
    if not node:
        pytest.skip("This client-side test requires Node")
    recording = Path(__file__).parents[2] / "src/tce/api/recording.js"
    subprocess.run([node, "-e", _CHECK, str(recording)], check=True, timeout=20)


_CHECK = r"""
const assert = require("node:assert/strict");
const source = require("node:fs").readFileSync(process.argv[1], "utf8");
function part(start, end) {
  const a = source.indexOf(start), b = source.indexOf(end, a + start.length);
  assert.ok(a >= 0 && b > a, start);
  return source.slice(a, b);
}
// Run the real selectors, persistence and rendering. Stub camera, transport and
// background saver so a surprise start, a write, or an extra read fails the test.
const init = new Function("window", "location", "sessionStorage", "fetch", "document",
  "api", "earlyOrAsk", "chooseIdea", "trackFinish", "$", [
    'const state = {}; const answer = async x => x;',
    'const addRecordingFacts = () => {}, showNotice = () => {}, readTracked = () => null;',
    'function renderQueue() { renderBatch(); }',
    part("function ideaVerdict(", "function rebindIdeas("),
    part("  const pathPrefix = ", "  const PAGE_LANG"),
    part("  async function growthQueue(", "  function selectedHook("),
    part("  function openFromQuery()", '  if (batch) {\n    document.body.classList.add("batch-session")'),
    part("  function resumeSaves()", "  if (!growthWeek) resumeSaves();"),
    'return {loadQueue, openFromQuery, keepBatch, batch, state};',
  ].join("\n"));
const storage = new Map([["tce-batch/tce", "unrelated"]]);
const tab = {getItem: k => storage.get(k), setItem: (k,v) => storage.set(k,v)};
const idea = (n, version=1) => ({
  candidate_id: "topic-" + n, packet_id: "packet-" + n + "-" + version,
  title: "Lesson " + n, hook_options: [{text:"Opening " + version}], selected_hook_id:"pick-" + n
});
const owner = {
  username:"therealzivraviv",
  topics:[1,2,3,4,5,6].map(n => ({...idea(n, [2,4].includes(n) ? 1 : 2), prepared:true, used:false, status:"selected"})),
  state:{campaign:["owner","2026-12-16"], assignments:{}, confirmed:{}},
  readiness:{},
};
for (const n of [5,3,4,1,2]) owner.state.assignments["w1-"+n] = {candidate_id:"topic-"+n};
owner.state.assignments["w2-1"] = {candidate_id:"topic-6"};
for (const [slot, assignment] of Object.entries(owner.state.assignments)) {
  const {candidate_id,packet_id} = owner.topics.find(t=>t.candidate_id === assignment.candidate_id);
  owner.readiness[slot] = {candidate_id,packet_id,recordable:true,reason:""};
}
async function visit({week=1, scoped=false, unavailable=false, regular=[idea(2),idea(4)]}={}) {
  const elements = new Map(), requests = [], choices = [], pending = [];
  const $ = key => {
    if (!elements.has(key)) elements.set(key, {replaceChildren(...nodes) {this.nodes = nodes;}});
    return elements.get(key);
  };
  const loc = {pathname:"/tce/record",search:"?growthWeek="+week+"&start=1"};
  const app = init({location:loc, TCE_SCOPED:scoped, TCEResume:{owes:()=>false}}, loc, tab,
    async (url, options) => {
      requests.push(url);
      assert.equal(options.method || "GET","GET");
      if (unavailable) throw Error("denied");
      return owner;
    },
    {createElement:()=>({}), querySelectorAll:()=>[]},
    async (url, options) => {
      requests.push(url);
      assert.equal(options?.method || "GET","GET");
      const n = Number(url.split("topic-").pop());
      return {ideas:[idea(99),idea(n,2)]};
    },
    async path => {requests.push(path); return {ideas:regular};},
    row=>choices.push(row), job=>pending.push(job.sessionId), $);
  await app.loadQueue();
  app.openFromQuery();
  assert.deepEqual(choices, []);
  return {...app,requests,choices,pending,$};
}
(async () => {
  // Picking a visual changes the ranking of suggestions for the remaining batch.
  // The existing read after the pick already contains their new recommendations.
  const stale = {id:"old"}, fresh = {id:"new", inputs:{comment:"Prepared words"}};
  const scripts = [1,2,3,4,5,6].map(n=>({...idea(n), visual_hook_offer:stale}));
  scripts[2].visual_hooks = [{id:"chosen"}];
  scripts[3].no_visual_hook = true;
  const queue = scripts.map(row=>({...row, visual_hook_offer:fresh}));
  queue[0].visual_hooks = [stale];
  queue[4].packet_id = "replacement";
  const state = {idea:scripts[0], ideas:scripts};
  const batch = {items:scripts.slice(0,5).map(row=>({id:row.candidate_id}))};
  const calls = [], picks = [];
  const accept = new Function("state","batch","window","crypto","hooksApi","api", [
    'const $ = () => ({}), offeredInputs = () => ({});',
    part("function ideaVerdict(", "(() => {"),
    part("  function batchMatch(", "  function batchIdea("),
    // Include the real retry and request-ID logic. Stub only its transport.
    part("  const RESTART_CODES =", "  function checkOpening("),
    part("  async function acceptPreparedVisual(", "  async function applyHookChoice("),
    'return acceptPreparedVisual;',
  ].join("\n"))(state, batch, {}, require("node:crypto").webcrypto,
    async (url, body) => { calls.push(url); picks.push(body); },
    async url => { calls.push(url); return {ideas:queue}; });
  await accept(state.idea,stale);
  assert.deepEqual(calls,["/old/pick","/recording-queue?candidate=topic-1"]);
  assert.equal(picks.length,1);
  assert.equal(picks[0].candidate_id,"topic-1");
  assert.equal(picks[0].keep_packet_id,"packet-1-1");
  assert.ok(picks[0].request_id);
  assert.deepEqual(state.ideas.slice(1).map(row=>row.visual_hook_offer),[fresh,stale,stale,stale,stale]);
  const a = await visit();
  assert.deepEqual(a.requests, ["/recording-queue","/tce/api/v1/hooks/growth",
    ...[1,3,5].map(n=>"/recording-queue?candidate=topic-"+n)]);
  assert.deepEqual(a.batch.items.map(i=>i.id),[1,2,3,4,5].map(n=>"topic-"+n));
  assert.equal(a.$("batchNext").hidden,false);
  a.$("batchNext").onclick();
  assert.deepEqual(a.choices,[{...idea(1,2),outsideWeek:true}]);
  const allow = new Function("hookOfferAllowed",
    part("  function hookPickerAllowed(", "  let hookLibrary =") +
    "return hookPickerAllowed;")(()=>true);
  assert.equal(allow(a.choices[0]),false);
  assert.equal(allow(a.state.ideas.find(i=>i.candidate_id==="topic-2")),true);
  Object.assign(a.batch.items[0],{saved:true,session:"sent"});
  a.batch.items[1].session="sending";
  a.keepBatch();
  const reload = await visit();
  assert.deepEqual(reload.pending,["sending"]);
  assert.equal(reload.$("batchNext").textContent,"Record next: Lesson 3");
  assert.ok(!reload.requests.includes("/recording-queue?candidate=topic-1"));
  assert.equal(storage.get("tce-batch/tce"),"unrelated");
  owner.topics[2].used = true;
  owner.topics[3].prepared = false;
  const filtered = await visit({regular:[{...idea(5),on_the_way:true}]});
  assert.equal(filtered.$("batchNext").hidden,true);
  assert.deepEqual(filtered.requests,["/recording-queue","/tce/api/v1/hooks/growth"]);
  assert.equal((await visit({week:2})).batch.items[0].id,"topic-6");
  const verdict = owner.readiness["w2-1"];
  for (const invalid of [null, {...verdict, recordable:false, reason:"The campaign is paused."},
                         {...verdict, candidate_id:"topic-1"}, {...verdict, packet_id:"stale"}]) {
    owner.readiness["w2-1"] = invalid;
    const blocked = await visit({week:2});
    assert.equal(blocked.$("batchNext").hidden,true);
    assert.deepEqual(blocked.requests,["/recording-queue","/tce/api/v1/hooks/growth"]);
  }
  owner.readiness["w2-1"] = verdict;
  const revised = await visit({week:2, regular:[idea(6,3)]});
  assert.equal(revised.$("batchNext").hidden,true);
  delete owner.readiness;
  const unknown = await visit({week:2});
  assert.equal(unknown.$("batchNext").hidden,true);
  assert.deepEqual(unknown.requests,["/recording-queue","/tce/api/v1/hooks/growth"]);
  assert.equal((await visit({week:3})).$("batchNext").hidden,true);
  assert.equal((await visit({unavailable:true})).$("batchNext").hidden,true);
  assert.deepEqual((await visit({scoped:true})).requests,["/recording-queue"]);
  assert.deepEqual((await visit({week:5})).requests,["/recording-queue"]);
})().catch(error => {console.error(error);process.exitCode=1;});
"""
