/**
 * The voice agent's hands.
 *
 * An Opus brain on a live call uses these while Ziv talks. Everything it gets
 * back is text it may read aloud, so every reply is short, plain and says what
 * happened, with the ids it needs kept in the data rather than spoken.
 *
 * The contract (Ziv, 23-Sep): the brain reads a change back to him, then calls
 * tce_edit, which applies it at once. That is safe only because every write is
 * attributed to "voice" and undoable by id, which is what tce_undo is for. The
 * long jobs (a script, more openings, research) never block a spoken turn: they
 * start and return, and tce_jobs says when each one is ready.
 */
import {
  mkdirSync, readdirSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync,
} from 'node:fs';
import { createHash, randomUUID } from 'node:crypto';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

export const FAMILY = 'voice';

/*
 * What this call has done, newest last, so "undo the last thing I changed"
 * means the last entry of THIS call, never someone else's edit.
 *
 * One process is NOT one call: when the brain hits its cap mid-call, KM BOT's
 * voice seat starts a new brain and kills the old one, and this server is
 * respawned with it. Kept only in memory, the ledger came back empty and undo
 * said "nothing has been changed" about an edit from two minutes earlier. So
 * the ledger is a small file named by the call id, which survives a rotation.
 * No call id (the PC terminal) keeps it in memory, as before.
 */
const STALE_MS = 2 * 24 * 3600 * 1000;

/** The file this call's ledger lives in, or null to keep it in memory only. */
export function ledgerPath(env = process.env) {
  const id = String(env.TCE_VOICE_CALL_ID || env.KMBOT_VOICE_SESSION || '').trim();
  if (!id) return null;
  const dir = env.TCE_VOICE_STATE_DIR || join(tmpdir(), 'tce-voice-calls');
  return join(dir, `${id.replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 120)}.json`);
}

function loadLedger(file) {
  const empty = { writes: [], jobs: [] };
  if (!file) return empty;
  try {
    mkdirSync(dirname(file), { recursive: true, mode: 0o700 });
    // Calls from days ago are nobody's "last change" any more.
    for (const name of readdirSync(dirname(file))) {
      const old = join(dirname(file), name);
      if (name.endsWith('.json') && old !== file && Date.now() - statSync(old).mtimeMs > STALE_MS) unlinkSync(old);
    }
  } catch {
    // Housekeeping only; the read below says whether the ledger is usable.
  }
  try {
    const saved = JSON.parse(readFileSync(file, 'utf8'));
    return {
      writes: Array.isArray(saved.writes) ? saved.writes : [],
      jobs: Array.isArray(saved.jobs) ? saved.jobs : [],
    };
  } catch (error) {
    if (error.code !== 'ENOENT') console.error(`tce-mcp: voice ledger ${file} unreadable, starting empty: ${error.message}`);
    return empty;
  }
}

function saveLedger(file, ledger) {
  if (!file) return;
  try {
    const tmp = `${file}.${process.pid}.tmp`;
    writeFileSync(tmp, JSON.stringify(ledger), { mode: 0o600 });
    renameSync(tmp, file);
  } catch (error) {
    // stderr, never stdout: stdout is the MCP stream.
    console.error(`tce-mcp: could not save the voice ledger to ${file}: ${error.message}`);
  }
}

/*
 * One ledger per process, shared by every family that starts a job on this call
 * (1-Oct: the editor's voice tools in video.mjs start "make the new version",
 * and tce_jobs here says when it is ready). Two copies of one file would each
 * save over the other's jobs.
 */
let shared = null;

export function callLedger(env = process.env) {
  if (!shared) {
    const file = ledgerPath(env);
    const ledger = loadLedger(file);
    shared = { file, ledger, save: () => saveLedger(file, ledger) };
  }
  return shared;
}

/** Start following a background job on this call, so tce_jobs reports it. */
export function trackJob(job) {
  const { ledger, save } = callLedger();
  ledger.jobs.push({ ...job, started: new Date().toISOString(), announced: false });
  save();
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const sentence = (text) => String(text || '').trim().replace(/[.!?]+$/, '');

/*
 * Where a new version made from his notes stands, from the sitting TCE returns
 * (GET /production/talk/{id}). A video_edit job is "make the new version"; a
 * video_undo job is going back to the version from before those notes.
 */
export function videoJobState(job, sitting) {
  const s = sitting || {};
  const result = s.result || {};
  const status = sentence(result.status);
  if (job.kind === 'video_undo') {
    const undo = result.undo || {};
    const said = sentence(undo.status);
    if (undo.state === 'done') return { state: 'done', said: `is done: ${said || 'the version from before his notes is back'}` };
    if (undo.state === 'refused' || undo.state === 'stopped') {
      return { state: 'failed', said: `did not go through: ${said || 'it stopped'}` };
    }
    if (undo.state === 'queued' || undo.state === 'rendering') {
      return { state: 'running', said: `is still going (${said || 'putting it back'})` };
    }
    return { state: 'unknown', said: 'could not be checked' };
  }
  if (s.state === 'thinking') return { state: 'running', said: `is still being made (${status || 'reading his notes'})` };
  if (s.state === 'rendering') {
    return { state: 'running', said: `is being rendered (${sentence(s.video_step) || status || 'cutting and burning in the captions'})` };
  }
  const made = (s.notes || []).filter((n) => (result.notes || []).includes(n.id));
  if (s.state === 'done' || s.state === 'needs_you') {
    // A question keeps its question mark: it is what he is asked.
    const asks = made.filter((n) => n.state === 'needs_you')
      .map((n) => `${n.where}: ${String(n.result?.question || '').trim().replace(/\.+$/, '') || 'it needs him'}`);
    const done = made.filter((n) => n.state === 'done' && n.result?.reply)
      .map((n) => `${n.where}: ${clip(sentence(n.result.reply), 160)}`);
    const parts = [`is done: ${status || 'the notes were made'}`];
    if (done.length) parts.push(`What was done: ${done.join('; ')}`);
    if (asks.length) parts.push(`${plural(asks.length, 'note')} need${asks.length === 1 ? 's' : ''} him: ${asks.join('; ')}`);
    return { state: 'done', said: parts.join('. '), needs: asks.length };
  }
  if (s.state === 'open') {
    // Handed back: nothing changed and the notes wait again (a failed job, the worker away too long).
    return { state: 'failed', said: `did not go through: ${status || 'his notes were handed back'}` };
  }
  if (s.state === 'closed') return { state: 'failed', said: 'was closed before it was made' };
  return { state: 'unknown', said: 'could not be checked' };
}

const BRIEF_ALIASES = {
  topic: 'topic',
  audience: 'audience',
  'who it is for': 'audience',
  'big idea': 'big_idea',
  idea: 'big_idea',
  'why now': 'why_now',
  'why this is yours': 'why_this_is_yours',
  'why it s yours': 'why_this_is_yours',
  angle: 'distinctive_perspective',
  perspective: 'distinctive_perspective',
  'your angle': 'distinctive_perspective',
  evidence: 'evidence',
  'claims to avoid': 'claims_to_avoid',
  takeaway: 'takeaway',
  cta: 'cta',
  'call to action': 'cta',
};

const SCRIPT_WORDS = {
  none: 'no script yet',
  ready: 'script ready',
  draft: 'script in draft',
  issues: 'script has issues to check',
};

// The owner's three spoken lengths are independent of where an idea came
// from, its visual opening, and editorial status. Keep these fields optional
// on calls from workspaces without the owner's length controls.
const VIDEO_LENGTHS = {
  short: 'Short, 10 to 20 seconds',
  medium: 'Medium, 30 to 60 seconds',
  regular: 'Regular, 2 to 3 minutes',
};
const TOPIC_VIEWS = {
  best: 'Needs review',
  improve: 'Needs AI work',
  discuss: 'Needs my thinking',
  away: 'Put away',
};
const LENGTH = {
  type: 'string', enum: Object.keys(VIDEO_LENGTHS),
  description: 'Owner video length. Short or super short = 10 to 20 seconds. Medium or one minute = 30 to 60 seconds. Regular = 2 to 3 minutes.',
};
const LENGTHS = {
  type: 'array', items: LENGTH,
  description: 'Allowed lengths, in one request. Short or medium, no regular = ["short","medium"]. Omit for any length.',
};
const lengthOf = (t) => t.video_format || t.video_length;
const lengthList = (values) => [...new Set(values || [])];
const lengthQuery = (values) => values.length ? '&video_formats=' + values.join(',') : '';
const lengthWords = (values) => values.map((v) => VIDEO_LENGTHS[v].split(',')[0]).join(' or ');
const lengthMatch = (t, values) => !values.length || values.includes(lengthOf(t));

function videoDetails(t) {
  const fields = ['video_format', 'video_length', 'video_length_suggested', 'source_category',
    'assigned_visual_hook_name', 'assigned_trend_name', 'trend_based', 'hook_idea', 'no_visual_hook'];
  return Object.fromEntries(fields.filter((key) => t[key] !== undefined).map((key) => [key, t[key]]));
}

function videoNote(t, full = false) {
  const words = VIDEO_LENGTHS[lengthOf(t)];
  const details = [];
  if (words) details.push((full ? words : words.split(',')[0]) + (t.video_length_suggested ? ' (suggested)' : ''));
  if (t.assigned_visual_hook_name) details.push('visual hook ' + t.assigned_visual_hook_name);
  else if (!t.no_visual_hook && t.hook_idea && t.hook_idea.kind !== 'spoken') details.push('opening idea ' + t.hook_idea.text);
  if (t.assigned_trend_name) details.push('trend ' + t.assigned_trend_name);
  else if (t.trend_based) details.push('trend-based');
  return details.length ? ' - ' + details.join(', ') : '';
}

const DECISIONS = {
  this_week: 'this_week',
  'this week': 'this_week',
  approve: 'this_week',
  approved: 'this_week',
  yes: 'this_week',
  good: 'this_week',
  keep: 'this_week',
  discuss: 'discuss',
  think: 'discuss',
  'think about': 'discuss',
  'needs my thinking': 'discuss',
  later: 'later',
  'save for later': 'later',
  away: 'away',
  'put away': 'away',
  bad: 'away',
  ditch: 'away',
  improve: 'improve',
  'needs ai work': 'improve',
  'ai work': 'improve',
};

// "X is already ..." for a decision that changed nothing.
const ALREADY = {
  this_week: 'in this week\'s list',
  discuss: 'marked to think about',
  later: 'saved for later',
  away: 'put away',
  improve: 'marked as needing more AI work',
};

const MOVES = {
  first: { action: 'first' },
  top: { action: 'first' },
  up: { action: 'up' },
  down: { action: 'down' },
  last: { action: 'rank', rank: 99 },
  reserve: { action: 'slot', slot: 'reserve' },
  primary: { action: 'slot', slot: 'primary' },
  remove: { action: 'remove' },
  out: { action: 'remove' },
};

const clean = (value) => String(value ?? '').toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, ' ').replace(/\s+/g, ' ').trim();

/** "point 3" -> {target: script, field: bullets.2}. Null when it is not a part we know. */
export function parsePart(part) {
  const p = clean(part);
  let m = p.match(/^(?:point|bullet|walking point)\s*(\d+)$/);
  if (m) return { target: 'script', field: `bullets.${Number(m[1]) - 1}`, label: `Point ${m[1]}` };
  m = p.match(/^(?:line|script line|phrase|sentence)\s*(\d+)$/);
  if (m) return { target: 'script', field: `script_phrases.${Number(m[1]) - 1}`, label: `Script line ${m[1]}` };
  if (/^(?:the )?(?:opening|opening line|hook|first line)$/.test(p)) {
    return { target: 'script', field: 'script_phrases.0', label: 'The opening line' };
  }
  if (/^(?:the )?facebook(?: post)?$/.test(p)) return { target: 'script', field: 'facebook_post', label: 'The Facebook post' };
  if (/^(?:the )?linkedin(?: post)?$/.test(p)) return { target: 'script', field: 'linkedin_post', label: 'The LinkedIn post' };
  const brief = BRIEF_ALIASES[p.replace(/^the /, '')] || (Object.values(BRIEF_ALIASES).includes(p.replace(/ /g, '_')) ? p.replace(/ /g, '_') : null);
  if (brief) return { target: 'brief', field: brief, label: brief.replace(/_/g, ' ') };
  return null;
}

/*
 * A write names its topic by id, never by words (23-Sep, round 3). Every write
 * applies at once, and word matching kept finding new ways to land on the wrong
 * title: "the first one", "הראשון", "זה שדיברנו עליו" each named a title that
 * happened to hold the word. So words go only to the read tools (tce_topic,
 * tce_week), which answer with the title and its id, or with candidates when
 * the words are not a clear winner; the brain reads the title back to him, and
 * the write takes the id. At worst a stray word makes a read offer candidates.
 */
export const FIND_FIRST = 'Find the topic with tce_topic, read its title back to him, then pass its id.';
const TOPIC_ID = {
  type: 'string',
  description: 'The topic\'s id or short id, as tce_topic or tce_week gave it. Never words from the title.',
};
// A whole id, or the short id (its first 8 characters) or more of it.
const ID_TEXT = /^[0-9a-f]{8}[0-9a-f-]{0,28}$/;

/** "id 1a2b3c4d", "(1a2b3c4d)" -> "1a2b3c4d": the id as the brain may pass it. */
export function idText(raw) {
  return String(raw ?? '').trim().toLowerCase()
    .replace(/^(?:short\s+)?id[\s:]+/, '')
    .replace(/^[\s()[\]"'.]+|[\s()[\]"'.]+$/g, '');
}

/*
 * Put away as he means it: withdrawn, and not still chosen for this week and on
 * its list. Choosing an idea does not move its status, so the engine can withdraw
 * one he chose (a re-run of the week's selection, a stale news idea, the Archive
 * button) while it stays on this week's list; that one can still be put away,
 * which takes it off the list. The decide route draws the same line.
 */
function isAway(t) {
  return Boolean(t.put_away) && !(t.in_this_week && t.decision === 'this_week');
}

/** An uncommitted recording draft. The same topic can be offered under one subject only. */
function recordingDraft(workshop, mix, count) {
  const subjects = ['build', 'copy', 'news'];
  const target = Number.isInteger(count) && count >= 1 && count <= 15 ? count : 12;
  const news = Math.round(target / 4);
  const copy = Math.round(target / 3);
  const wanted = mix ?? { build: target - news - copy, copy, news };
  const counts = subjects.map((subject) => wanted[subject]);
  if (!counts.every((n) => Number.isInteger(n) && n >= 0) ||
      counts.reduce((a, b) => a + b, 0) < 1 || counts.reduce((a, b) => a + b, 0) > 15) {
    return { error: 'The three recording counts must add up to between one and fifteen.' };
  }
  const saved = (topics) => (topics || []).map((t) => ({
    id: t.candidate_id, title: t.title, evidence: t.big_idea, state: 'topic',
    ...videoDetails(t), ...t.news_source,
  }));
  const demos = (workshop.studio?.build_demos || []).map((d) => ({
    id: d.moment_id, title: d.product + ': ' + d.behavior.split(/(?<=[.!?])\s/)[0],
    evidence: d.behavior, url: d.public_url, state: 'proposed demo',
  }));
  const announcements = (workshop.studio?.primary_announcements || []).map((a) => ({
    id: a.url, title: /^v?\d[\d.]+$/.test(a.title) ? a.publisher + ' ' + a.title : a.title,
    date: a.date, publisher: a.publisher, url: a.url, evidence: a.summary, state: 'proposed experiment',
  }));
  const copies = saved(workshop.copy);
  const reservedCopy = new Set(copies.slice(0, wanted.copy).map((t) => t.id));
  const pools = {
    build: [...demos, ...saved((workshop.builds || []).filter((t) => t.about_software && !reservedCopy.has(t.candidate_id)))],
    copy: copies, news: [...saved(workshop.news), ...announcements],
  };
  const ideas = [], missing = {}, ids = new Set(), titles = new Set();
  for (const subject of subjects) {
    let remaining = wanted[subject];
    for (const row of pools[subject]) {
      if (!remaining) break;
      const key = String(row.title || '').trim().toLowerCase();
      if (!key || !row.id || ids.has(row.id) || titles.has(key)) continue;
      ids.add(row.id);
      titles.add(key);
      ideas.push({ number: ideas.length + 1, subject, ...row });
      remaining--;
    }
    missing[subject] = remaining;
  }
  return { ideas, missing, requested: wanted };
}

export function register(server, call, { reply, failure, shortId }) {
  const { ledger, save } = callLedger();

  /**
   * The one topic an id names, for a tool that writes; a reply to return instead
   * when it is not an id, or names no topic. Words are refused before any request.
   */
  async function byId(topic) {
    const id = idText(topic);
    if (!ID_TEXT.test(id)) {
      return {
        stop: reply(
          `A change names its topic by id, not by words ("${String(topic ?? '')}" is not an id). `
            + `${FIND_FIRST} Nothing was changed.`,
          { ok: false, code: 'id_required' },
        ),
      };
    }
    const result = await call('GET', `/editorial/voice/topic?id=${encodeURIComponent(id)}`);
    if (!result.ok) {
      const detail = result.data?.detail;
      if (detail && typeof detail === 'object' && detail.message) {
        const tail = detail.message.includes('tce_topic') ? '' : ` ${FIND_FIRST}`;
        return { stop: reply(`${detail.message}${tail}`, { ok: false, code: detail.code, status: result.status }) };
      }
      return { stop: failure(result, 'find that topic') };
    }
    if (result.data?.status !== 'found' || !result.data.topic) {
      return {
        stop: reply(`No topic has the id "${id}". ${FIND_FIRST} Nothing was changed.`, { ok: false, code: 'unknown_topic' }),
      };
    }
    return { topic: result.data.topic };
  }

  /**
   * One topic by id or words, for reading; a reply to return instead when it is
   * not exactly one. Candidates come back with their titles and ids, so the
   * brain can read them to him and ask which.
   */
  async function resolve(topic) {
    if (!topic) return { stop: reply('Which topic? Say part of its title.', { status: 'none' }) };
    const result = await call('GET', `/editorial/voice/topic?q=${encodeURIComponent(topic)}`);
    if (!result.ok) return { stop: failure(result, 'find that topic') };
    const d = result.data;
    if (d.status === 'found') return { topic: d.topic };
    if (d.status === 'ambiguous' && d.candidates.length === 1) {
      // A close match that is not a sure one: he says whether it is the one.
      const [c] = d.candidates;
      return {
        stop: reply(
          `The closest topic to "${topic}" is "${c.title}" (id ${c.short_id}), but not all of his words are in it. `
            + 'Ask him if that is the one, then use its id.',
          d,
        ),
      };
    }
    if (d.status === 'ambiguous') {
      const names = d.candidates.map((c, n) => `${n + 1}. ${c.title} (id ${c.short_id})`);
      return {
        stop: reply(
          `More than one topic matches "${topic}":\n${names.join('\n')}\nAsk him which one, then use its id.`,
          d,
        ),
      };
    }
    return { stop: reply(`No topic matches "${topic}". Ask him for other words from its title.`, d) };
  }

  /** A refusal said plainly; `more` is added to what he hears. */
  function spokenError(result, what, more = '') {
    const raw = result.data?.detail;
    // A sentence ends before the next one starts, or they run together aloud.
    const detail = raw && typeof raw === 'object' && typeof raw.message === 'string'
      && !/[.!?]["')]?$/.test(raw.message.trim())
      ? { ...raw, message: `${raw.message.trim()}.` }
      : raw;
    const tail = more ? ` ${more}` : '';
    if (result.status === 409 && detail && typeof detail === 'object') {
      const now = detail.current;
      if (typeof now === 'string') {
        return reply(
          `${detail.message} It now says: "${now}". Read him the current text and ask again.${tail}`,
          { ok: false, code: detail.code, current: now },
        );
      }
      // The opening options as they are now, numbered: what to read him instead.
      const options = Array.isArray(now) && now.every((o) => o && typeof o.text === 'string')
        ? ` The options now are: ${now.map((o, n) => `${o.n ?? n + 1}. "${o.text}"`).join(' ')}`
        : '';
      return reply(`${detail.message}${options}${tail}`, { ok: false, code: detail.code, current: now ?? null });
    }
    if (detail && typeof detail === 'object' && detail.message) {
      return reply(`Could not ${what}: ${detail.message}${tail}`, { ok: false, code: detail.code, status: result.status });
    }
    if (!tail) return failure(result, what);
    const failed = failure(result, what);
    return reply(`${failed.content[0].text}${tail}`, failed.structuredContent.data);
  }

  function remember(entry) {
    ledger.writes.push({ ...entry, at: new Date().toISOString(), undone: false });
    save();
  }

  /*
   * A decision write as the call's undo needs it: its own change id. What it
   * replaced and what it did to a week's list are kept on the server with that
   * id, so the undo takes back exactly this write and no other. A write that
   * changed nothing has no id and is not remembered: "approve it" twice, then
   * "undo", takes back the approval that did it.
   */
  function rememberDecision(t, decision, data) {
    if (!data?.change_id) return '';
    remember({
      kind: 'decision',
      id: data.change_id,
      candidate_id: t.candidate_id,
      title: t.title,
      decision,
      summary: `the decision on "${t.title}"`,
    });
    return ` (change ${shortId(data.change_id)})`;
  }

  const track = trackJob;

  /*
   * Undo with nothing on record for this call. That can be a call with no
   * change yet, or a server that restarted without a call id. Either way,
   * "nothing has been changed" may be false, and undoing the newest voice
   * change blindly may undo an earlier call's. So name it and ask.
   */
  async function lastVoiceChange() {
    const recent = await call('GET', '/editorial/voice/activity?hours=1');
    if (!recent.ok) {
      const detail = recent.data?.error || recent.data?.detail || `HTTP ${recent.status}`;
      return reply(
        `I have no record of a change in this call, and I could not check the voice log (${detail}). `
          + 'Nothing was undone.',
        { ok: false, code: 'no_record', status: recent.status },
      );
    }
    const items = recent.data.items || [];
    // Edits and decisions alike: each has its own change id now.
    const last = items.find((i) => (i.kind === 'change' || i.kind === 'decision')
      && !i.is_undo && !i.undone && i.can_undo !== false);
    if (!last) {
      return reply('Nothing has been changed by voice in the last hour, so there is nothing to undo.', { ok: false, code: 'nothing' });
    }
    const what = (last.lines || []).join(' ') || last.summary || 'a change';
    const on = last.title && last.kind === 'change' ? ` on "${last.title}"` : '';
    const short = last.short_id || shortId(last.id);
    return reply(
      `I have no record of a change in this call, so nothing was undone yet. The last voice change I can see is: `
        + `${what}${on} (change ${short}). Is that the one? If he says yes, call tce_undo with change_id ${short}.`,
      {
        ok: false,
        code: 'confirm_needed',
        kind: last.kind,
        change_id: last.id,
        short_id: short,
        candidate_id: last.candidate_id ?? null,
        title: last.title ?? null,
      },
    );
  }

  // ------------------------------------------------------------------ read
  // tce_week and tce_topic are listed as read-only (READ_ONLY_TOOLS in tools.mjs), so a
  // call may read them ahead with nobody asking: they must only ever send GETs.

  server.tool(
    'tce_trend_action',
    'When the creator explicitly asks to research, retry, make or drop one of the trends from tce_week or tce_trends, act on its trend_id. A yes to one of TCE\'s ready trend ideas is research: it keeps the idea he heard. Make needs the current ready idea timestamp and the creator’s confirmation of every listed fact. Report the actual result.',
    { type:'object', required:['format_id','action'], properties:{
      format_id:{type:'string'}, action:{type:'string',enum:['research','retry','make','drop']},
      source_ids:{type:'array',items:{type:'string'}}, idea_at:{type:'string'}, confirmed:{type:'boolean'},
      lines:{type:'object',additionalProperties:{type:'string'}}
    }},
    async ({format_id,action,source_ids,idea_at,confirmed,lines}) => {
      const base='/hooks/formats/'+encodeURIComponent(format_id);
      if (action==='drop') {
        const result=await call('POST',base+'/decide',{choice:'pass'});
        return result.ok?reply('The trend was dropped.',{format_id}):failure(result,'drop the trend');
      }
      if (action==='make') {
        if (!idea_at) return reply('Read the current ready plan with tce_week first.',{format_id});
        const result=await call('POST',base+'/make-video',{idea_at,confirmed:confirmed===true,lines:lines||null,source_ids:source_ids||[]});
        return result.ok?reply('The recording draft is ready.',result.data):failure(result,'create the recording draft');
      }
      if (action==='research' && !source_ids?.length) {
        const chosen=await call('POST',base+'/decide',{choice:'want'});
        return chosen.ok?reply('The format is on the research list. Read its current status in tce_week.',chosen.data):failure(chosen,'choose the format');
      }
      const result=await call('POST',base+'/research/retry',source_ids?{source_ids}:{});
      return result.ok?reply('The plan is being researched. Check its status in tce_week.',result.data):failure(result,'research the trend');
    }
  );

  // T-29568 (Ziv, 16-Dec): the workshop read came back about 80,000 characters and the
  // call could name one trend. This read is small on purpose: every trend TCE supports,
  // one line each, and TCE's ready ideas without their steps. One trend in full is a
  // second call with its id.
  const TREND_CHOICE = { want: 'he said yes', pass: 'he said no' };
  const TREND_IDEA = { ready: 'idea ready', writing: 'idea being written', failed: 'idea not written yet' };
  const clip = (text, n) => {
    const s = String(text || '').replace(/\s+/g, ' ').trim();
    return s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s;
  };
  server.tool(
    'tce_trends',
    'Every trend TCE supports: how many, each one\'s name and what it is in one line, whether he '
      + 'said yes or no, and TCE\'s ready ideas for the ones he has not decided on, each built from '
      + 'something he said on a call, with the facts to confirm. Read-only and small: use it whenever '
      + 'trends come up ("what trends do we have", "go over the trends", "any trend ideas"), never '
      + 'the workshop. Give trend (its id) for one idea in full with its steps.',
    { type: 'object', properties: {
      trend: { type: 'string', description: 'A trend id from this list, for its idea in full.' },
    } },
    async ({ trend } = {}) => {
      const result = await call('GET', '/hooks/trend-list');
      if (!result.ok) return failure(result, 'read the trends');
      const rows = Array.isArray(result.data?.trends) ? result.data.trends : [];
      const ideas = Array.isArray(result.data?.suggestions) ? result.data.suggestions : [];
      if (trend) {
        const row = rows.find((t) => t.trend_id === trend);
        if (!row) return reply('That is not one of the trends TCE supports. Read the list without an id.', { trend });
        const found = ideas.find((t) => t.trend_id === trend);
        if (!found) {
          return reply(`${row.trend}: TCE has no idea of its own ready for it`
            + (row.decision === 'want' ? '. He said yes to it: its idea is in tce_week.' : '.'), { trend: row });
        }
        const idea = found.idea || {};
        const lines = [`${row.trend} (trend ID ${row.trend_id}). TCE's idea: ${idea.idea}`,
          `Topic: ${idea.topic}${idea.pillar ? ` (${idea.pillar})` : ''}. Why it fits: ${idea.why || ''}`.trim(),
          `What it builds on: ${idea.said || ''}`.trim()];
        (idea.steps || []).forEach((s) => lines.push(`- ${s.label}: ${s.say || s.line}`));
        if ((idea.confirm || []).length) lines.push(`To confirm with him, one at a time: ${idea.confirm.join('; ')}.`);
        return reply(lines.join('\n'), { trend: row, idea: {
          topic: idea.topic, pillar: idea.pillar, from_calls: (idea.from_calls || []).map((c) => ({ on: c.on, where: c.where })),
          confirm: idea.confirm || [], at: found.at } });
      }
      const total = result.data?.supported ?? rows.length;
      const lines = [`TCE supports ${total} trend${total === 1 ? '' : 's'}. In order:`];
      rows.forEach((t, n) => {
        const state = [TREND_CHOICE[t.decision] || 'not decided', TREND_IDEA[t.idea_state]].filter(Boolean).join(', ');
        lines.push(`${n + 1}. ${t.trend}: ${clip(t.what, 140)} (${state}; trend ID ${t.trend_id})`);
      });
      if (ideas.length) {
        lines.push(`TCE has ${ideas.length} trend idea${ideas.length === 1 ? '' : 's'} ready for trends he has not decided on:`);
        ideas.forEach((t) => {
          const idea = t.idea || {};
          const confirm = (idea.confirm || []).length ? ` To confirm: ${clip(idea.confirm.join('; '), 220)}.` : '';
          lines.push(`- ${t.trend}: ${clip(idea.idea, 260)} Topic: ${clip(idea.topic, 120)}. `
            + `Builds on: ${clip(idea.said, 180)}.${confirm} (trend ID ${t.trend_id})`);
        });
      } else {
        lines.push('No trend idea of TCE\'s own is ready yet; they are being written.');
      }
      return reply(lines.join('\n'), {
        supported: total,
        trends: rows.map((t) => ({ trend_id: t.trend_id, trend: t.trend, decision: t.decision || null, idea_state: t.idea_state })),
        ideas_ready: ideas.map((t) => ({ trend_id: t.trend_id, topic: (t.idea || {}).topic, at: t.at })),
      });
    }
  );


  async function readCodeReview(limit, fill = false, lengths = [], source) {
    const result = await call('GET', '/editorial/topics?filter=software&limit=' + (source ? 60 : limit) + lengthQuery(lengths));
    const page = result.ok && result.data?.filter === 'software' && Array.isArray(result.data.topics)
      ? result.data : null;
    const topics = (page?.topics || []).filter((t) => t.candidate_id && t.title && !t.decision
      && !t.filmed && !t.in_this_week && !t.set_aside_by_engine && lengthMatch(t, lengths)
      && (!source || t.source_category === source)).slice(0, limit).map((t) => ({
      candidate_id: t.candidate_id, title: t.title, big_idea: t.big_idea,
      source_category_label: t.source_category_label, solution_label: t.solution_label, ...videoDetails(t),
    }));
    const review = { saved_total: page ? (source ? topics.length : page.total) : null, topics, proposals: [] };
    const lines = [page ? `Saved software topics awaiting a decision: ${review.saved_total}.`
      : 'The saved software topic list is unavailable.'];
    for (const t of topics) {
      lines.push(`Saved topic (id ${shortId(t.candidate_id)}): ${t.title}${videoNote(t)}. ${t.big_idea || ''} ${t.source_category_label || ''}`.trim());
    }
    if (lengths.length || source) {
      if (!topics.length) lines.push('No saved match returned. Keep the requested length and source for any further search.');
    } else if (!topics.length || (fill && topics.length < limit)) {
      const studio = await call('GET', '/hooks/workshop');
      if (studio.ok && Array.isArray(studio.data?.build_demos)) {
        const savedProducts = new Set(topics.map((t) => t.solution_label).filter(Boolean));
        review.proposals = studio.data.build_demos
          .filter((d) => d.moment_id && d.product && d.behavior && !savedProducts.has(d.product))
          .slice(0, limit - topics.length)
          .map(({ moment_id, product, behavior, public_url }) => ({ moment_id, product, behavior, public_url }));
        for (const d of review.proposals) lines.push(`Proposed demo from a build: ${d.product}. ${d.behavior}`);
        if (!review.proposals.length) lines.push('No additional demonstrated build was returned.');
      } else {
        lines.push('The build demo list is unavailable.');
      }
    }
    lines.push('For review, discuss one at a time. Open each saved topic by its candidate id. '
      + 'For an unsaved demo, say it is a proposal and explain what the viewer would see. '
      + 'Only a saved topic has an id for an editorial decision.');
    return { review, text: lines.join('\n') };
  }

  // Only the owner's opt-in creative brief asks for this context. Never put
  // private notes into the speakable answer. Missing, denied or slow context
  // must leave the original answer intact, even during a mixed-version release.
  const studioOption = { type: 'boolean', description: 'Only for owner studio calls when the brief explicitly requests it.' };
  async function studioContext(enabled, topic) {
    if (enabled !== true) return {};
    let timer;
    try {
      const path = '/hooks/studio-memory' + (topic ? '?topic=' + encodeURIComponent(topic) : '');
      const result = await Promise.race([
        call('GET', path),
        new Promise((resolve) => { timer = setTimeout(() => resolve(null), 400); }),
      ]);
      const data = result?.data;
      if (!result?.ok || !Array.isArray(data?.preferences) || !Array.isArray(data?.decisions)) return {};
      return { studio_memory: { preferences: data.preferences, decisions: data.decisions } };
    } catch {
      return {};
    } finally {
      clearTimeout(timer);
    }
  }

  server.tool(
    'tce_week',
    'This week at a glance: the recording list in order with each script\'s state (or that he '
      + 'filmed it already: never offer to record a filmed one again), and the ideas '
      + 'still waiting for a decision, each with its id (and, for a client with pillars, each one\'s '
      + 'pillar and how many wait in each pillar), and the trends he said yes to with TCE\'s idea for each. '
      + 'Use video_formats for Short, Medium or Regular, optionally with source for calls, builds or news. '
      + 'For unapproved topics related to code, use subject=code even when no number or project is named. '
      + 'Read-only. Start here when he says "the week"; '
      + 'a change to one of them takes the id listed here. For the trends TCE supports and its trend ideas use '
      + 'tce_trends, not the workshop. For weekly planning or brainstorming '
      + 'openings, set workshop=true to see build, copywriting and news pitches, visual formats and dated observations.',
    { type: 'object', properties: {
      studio: studioOption,
      video_formats: LENGTHS,
      view: { type: 'string', enum: [...Object.keys(TOPIC_VIEWS), 'week'],
        description: 'Read one view only. best = Needs review, improve = Needs AI work, discuss = Needs my thinking, away = Put away, week = this week and reserve.' },
      source: { type: 'string', enum: ['calls', 'builds', 'news'], description: 'Owner source, independent of length. For software demos use subject=code.' },
      subject: { type: 'string', enum: ['code'], description: 'Review software topics awaiting a decision and evidenced build demos.' },
      workshop: { type: 'boolean', description: 'Discuss ideas, hooks, trends or the weekly mix.' },
      count: { type: 'integer', description: 'How many distinct titles the creator asked for, up to 15.' },
      mix: { type: 'object', description: 'The requested numbers of builds, copywriting lessons and AI news stories.',
        properties: { build: { type: 'integer' }, copy: { type: 'integer' }, news: { type: 'integer' } },
        required: ['build', 'copy', 'news'] },
    } },
    async ({ subject, workshop = false, mix, count: requestedCount, studio: recall, video_formats, source, view } = {}) => {
      const lengths = lengthList(video_formats);
      const scoped = Boolean(lengths.length || source || view);
      const inScope = (t) => lengthMatch(t, lengths) && (!source || source === t.source_category)
        && (subject !== 'code' || t.about_software);
      const params = lengthQuery(lengths);
      const limit = Number.isInteger(requestedCount) ? Math.min(15, Math.max(1, requestedCount)) : 15;
      const studioRead = studioContext(recall);
      if (view && view !== 'week') {
        const filter = view === 'best' ? (source || 'best') : view;
        const result = await call('GET', '/editorial/topics?filter=' + filter + '&limit=60' + params);
        if (!result.ok) return failure(result, 'read ' + TOPIC_VIEWS[view]);
        const rows = (result.data?.topics || []).filter((t) => inScope(t)
          && (view !== 'best' || (!t.decision && !t.in_this_week && !t.filmed && !t.set_aside_by_engine)));
        const shown = rows.slice(0, limit).map((t) => ({
          candidate_id: t.candidate_id, title: t.title, decision: t.decision,
          big_idea: t.big_idea, source_category_label: t.source_category_label, ...videoDetails(t),
        }));
        const lines = [TOPIC_VIEWS[view] + (shown.length ? ' - ' + shown.length + ' shown.' : ' - no matches returned.')];
        shown.forEach((t, n) => lines.push(`${n + 1}. ${t.title}${videoNote(t)} (id ${shortId(t.candidate_id)})`));
        if (result.data?.total > result.data?.topics?.length) lines.push('This is a partial page of results.');
        return reply(lines.join('\n'), { view, view_topics: shown, needs_decision: view === 'best' ? shown : [],
          ...await studioRead });
      }
      if (subject === 'code' && view !== 'week') {
        const { review, text } = await readCodeReview(limit, requestedCount !== undefined, lengths, source);
        return reply(text, { code_review: review, ...await studioRead });
      }
      workshop = workshop || Boolean(mix) || (!scoped && requestedCount !== undefined);
      const today = await call('GET', '/editorial/today');
      if (!today.ok && !workshop) return failure(today, 'read this week');
      // 3-Nov: 60, not 8, so the count per pillar covers the waiting list, not its top.
      const week = today.data?.week || {};
      const owner = Boolean(week.source_counts);
      const [waiting, trendRead, codePreview] = await Promise.all([
        view === 'week' ? { ok: false } : call('GET', '/editorial/topics?filter=' + (source || 'best') + '&limit=60' + params),
        scoped ? { ok: false } : call('GET', '/hooks/trend-ideas'),
        owner && !workshop && !scoped ? readCodeReview(1) : null,
      ]);
      const primary = (week.primary || []).filter(inScope);
      const lines = codePreview ? [codePreview.text, 'Read the rest of this code queue with subject=code.'] : [];
      if (lengths.length || source) lines.push('Showing only ' + [lengthWords(lengths), source ? 'from ' + source : ''].filter(Boolean).join(' ') + '.');
      // 28-Sep review: a topic he filmed stays in its week, and Today counts it out
      // of "scripts ready". Said as filmed here too, or the call counts one more
      // script to film than the screen in his hand.
      const filmedNote = (t) => (t.filmed ? ' - filmed already' : '');
      if (primary.length) {
        lines.push(`This week has ${primary.length} topic${primary.length === 1 ? '' : 's'}:`);
        primary.forEach((t, n) => {
          const state = t.filmed ? 'filmed already' : (SCRIPT_WORDS[t.script_state] || t.script_state);
          lines.push(`${n + 1}. ${t.title}${videoNote(t)} - ${state} (id ${shortId(t.candidate_id)})`);
        });
      } else {
        lines.push(today.ok ? (scoped ? 'No matching topics in the main lineup.' : 'Nothing is in this week yet.') : 'The weekly lineup could not be read.');
      }
      const reserve = (week.reserve || []).filter(inScope);
      if (reserve.length) {
        lines.push(`${reserve.length} more in reserve:`);
        reserve.forEach((t) => lines.push(`- ${t.title}${videoNote(t)}${filmedNote(t)} (id ${shortId(t.candidate_id)})`));
      }
      const topics = (waiting.ok ? waiting.data.topics : []) || [];
      const matching = topics.filter((t) => !t.decision && (!scoped || (
        inScope(t) && !t.filmed && !t.in_this_week && !t.set_aside_by_engine)));
      const undecided = scoped ? matching.slice(0, limit) : matching;
      const count = scoped ? undecided.length : today.data?.attention?.waiting ?? undecided.length;
      // A lane client's ideas carry their pillar (Tim 3-Nov: the call could not split
      // "how many in each lane"). The owner's ideas have none and read as before.
      const pillar = (t) => (!owner && t.lane_label ? ` [${t.lane_label}]` : '');
      const perPillar = new Map();
      undecided.forEach((t) => {
        if (!owner && t.lane_label) perPillar.set(t.lane_label, (perPillar.get(t.lane_label) || 0) + 1);
      });
      if (count) {
        if (scoped) lines.push(`${count} matching idea${count === 1 ? '' : 's'} to review:`);
        else lines.push(`${count} idea${count === 1 ? '' : 's'} need${count === 1 ? 's' : ''} a decision, best first:`);
        undecided.slice(0, scoped ? limit : 5).forEach((t) => lines.push(`- ${t.title}${videoNote(t)}${pillar(t)} (id ${shortId(t.candidate_id)})`));
        if (perPillar.size) {
          const partial = (waiting.data?.total ?? 0) > topics.length ? ` (of the first ${topics.length})` : '';
          lines.push(`By pillar${partial}: ${[...perPillar].map(([label, n]) => `${n} ${label}`).join(', ')}.`);
        }
      } else if (view !== 'week') {
        lines.push(waiting.ok ? (scoped ? 'No matching ideas returned for review.' : 'No ideas are waiting for a decision.') : 'The waiting list could not be read.');
      }
      const reviews = today.data?.attention?.pending_reviews || 0;
      if (!scoped && reviews) lines.push(`${reviews} proposed change${reviews === 1 ? ' is' : 's are'} waiting for a yes or no.`);
      if (!scoped && today.data?.next_action?.label) lines.push(`Next: ${today.data.next_action.label}. ${today.data.next_action.detail || ''}`.trim());
      // T-26074 (Ziv, 27-Nov): a trend he said yes to on the Trends page comes back on his
      // next talk with TCE's idea for it. Owner only: a client's key is refused, and the
      // week reads exactly as before.
      const trends = (trendRead.ok ? trendRead.data.trends : []) || [];
      // T-29568: the call always knows every trend TCE supports and how many, in one line.
      const supported = trendRead.ok && Array.isArray(trendRead.data.supported) ? trendRead.data.supported : [];
      if (supported.length) {
        const ready = trendRead.data.suggestions_ready || 0;
        lines.push(`TCE supports ${supported.length} trend${supported.length === 1 ? '' : 's'}: ${supported.join(', ')}.`
          + (ready ? ` TCE has ${ready} trend idea${ready === 1 ? '' : 's'} of its own ready for ones he has not decided on.` : '')
          + ' Read every trend and those ideas with tce_trends.');
      }
      if (trends.length) {
        lines.push('Trends he said yes to on the Trends page (bring a ready idea up early in the call):');
        trends.forEach((t) => {
          const idea = t.idea || {};
          if (t.idea_state !== 'ready') {
            lines.push(`- ${t.trend}: the idea is ${t.idea_state === 'failed' ? 'not worked out yet' : 'still being worked out'}.`);
            return;
          }
          const steps = (idea.steps || []).map((s) => `${s.label}: ${s.line}`).join('; ');
          const confirm = (idea.confirm || []).length ? ` To confirm with him: ${idea.confirm.join('; ')}.` : '';
          lines.push(`- ${t.trend}: ${idea.idea} Topic: ${idea.topic}${idea.pillar ? ` (${idea.pillar})` : ''}. `
            + `Why it fits: ${idea.why} Steps: ${steps}.${confirm} Trend ID: ${t.trend_id}. Ready plan: ${idea.at}.`);
        });
      }
      let workshopData;
      if (workshop) {
        const [studio, builds, news, copy] = await Promise.all([
          call('GET', '/hooks/workshop'),
          call('GET', '/editorial/topics?filter=software&limit=15' + params),
          call('GET', '/editorial/topics?filter=news&limit=60' + params),
          call('GET', '/editorial/topics?filter=copy&limit=60' + params),
        ]);
        const onList = new Set([...primary, ...reserve].map((t) => t.candidate_id));
        const shortlist = (result, eligible = () => true) => result.ok
          ? (result.data.topics || []).filter((t) => !t.decision && !t.filmed && !onList.has(t.candidate_id) && inScope(t) && eligible(t))
            .slice(0, 15).map((t) => {
              const { candidate_id, title, big_idea, source_category_label, about_software, news_source } = t;
              return { candidate_id, title, big_idea, source_category_label, about_software, ...videoDetails(t),
                ...(news_source && { news_source: {
                  publisher: news_source.publisher, date: news_source.date, url: news_source.url,
                } }) };
            })
          : null;
        workshopData = {
          weekly_target: week.primary_slots ?? null, source_counts: week.source_counts ?? null,
          builds: shortlist(builds), copy: shortlist(copy),
          news: shortlist(news, (t) => t.news_kind === 'ai' && !t.news_story_parked
            && !t.freshness_note?.startsWith('Went stale')),
          studio: studio.ok ? (scoped
            ? { ...studio.data, build_demos: [], primary_announcements: [] } : studio.data) : null,
        };
        workshopData.draft = recordingDraft(workshopData, mix, requestedCount ?? workshopData.weekly_target);
        const draft = workshopData.draft;
        if (draft.ideas && (mix || requestedCount !== undefined)) {
          lines.push('Requested draft. Speak each numbered title, in order, once. These are suggestions.');
          draft.ideas.forEach((d) => {
            const source = d.subject === 'news' && d.publisher && d.date ? ` (${d.publisher}, ${d.date})` : '';
            lines.push(d.number + '. ' + d.subject + ': ' + d.title + videoNote(d) + source);
          });
          if (Object.values(draft.missing).some(Boolean)) lines.push('Unfilled slots: ' + JSON.stringify(draft.missing));
        }
        lines.push('Use the workshop data to compare two options for his audience. Open a topic by id for its evidence. '
          + 'A format is a way to film. Only call something a current trend when a dated observation supports it. '
          + (scoped ? 'Keep the requested scope. Report gaps without substituting other lengths, sources or unsized proposals.' :
            'For a proposed demo, explain the behavior attached to that row. Its evidence moment ID is not a saved topic ID. '
          + 'For a proposed experiment, cite its dated announcement and describe a test conditionally. '
          + 'If saved news pitches run short, studio.primary_announcements provides dated publisher sources for proposed tests. '
          + 'Use what the source actually says, distinguish vendor evidence from an owner demo, and never reuse a parked subject. ')
          + 'A null list is unavailable; an empty list means there were no matching candidates.');
      }
      return reply(lines.join('\n'), {
        ...await studioRead,
        ...(codePreview ? { code_review: codePreview.review } : {}),
        ...(workshop ? { workshop: workshopData } : {}),
        trend_ideas: trends,
        trends_supported: supported.length || undefined,
        week: primary.map((t) => ({ candidate_id: t.candidate_id, title: t.title, ...videoDetails(t), rank: t.rank, script_state: t.script_state, packet_id: t.packet_id, filmed: Boolean(t.filmed) })),
        reserve: reserve.map((t) => ({ candidate_id: t.candidate_id, title: t.title, ...videoDetails(t), filmed: Boolean(t.filmed) })),
        needs_decision: undecided.map((t) => ({ candidate_id: t.candidate_id, title: t.title, ...videoDetails(t), ...(!owner && t.lane ? { lane: t.lane, pillar: t.lane_label } : {}) })),
        attention: scoped ? undefined : today.data?.attention,
      });
    },
  );

  server.tool(
    'tce_topic',
    'One topic in full: its brief, and its script (the opening, the numbered points, the numbered '
      + 'script lines and the numbered opening options). Give an id or a few words of the title: this '
      + 'is where words go. If the words are not a clear match it lists the candidates, each with its '
      + 'title and id, so you can ask which. Read the title back to him before any change; the tools '
      + 'that change something take the id this returns, never words. The text is for you; read '
      + 'aloud only the part he asked about.',
    {
      type: 'object',
      properties: { studio: studioOption, topic: { type: 'string', description: 'Id, short id, or words from the title.' } },
      required: ['topic'],
    },
    async ({ topic, studio }) => {
      // Reading: the only close title may be read back; he hears which one it is.
      const found = await resolve(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const lines = [`${t.title} (id ${t.short_id})`];
      const state = isAway(t) ? 'Put away.'
        : t.in_this_week ? 'In this week.'
        : t.decision ? `Decision: ${t.decision.replace('_', ' ')}.` : 'Not decided yet.';
      lines.push(state);
      const video = videoNote(t, true);
      if (video) lines.push('Video' + video + '.');
      const b = t.brief.values || {};
      if (b.big_idea) lines.push(`Big idea: ${b.big_idea}`);
      if (t.news_source) {
        const { publisher, date, url } = t.news_source;
        lines.push(`Primary news source: ${publisher}, ${date}. ${url}`);
      }
      // 18 Nov call: 6 of 11 ideas could not be decided on the big idea alone.
      // The decision pack says why now, what the source said, his angle, a
      // takeaway and the points, and names what is still missing.
      const p = t.decision_pack;
      if (p) {
        if (p.why_now) lines.push(`Why now: ${p.why_now}`);
        if (p.evidence?.length) {
          lines.push('What the source said:');
          p.evidence.forEach((e) => lines.push(`  - ${e}`));
        }
        if (p.angle) lines.push(`Your angle: ${p.angle}`);
        if (p.takeaway) lines.push(`${p.takeaway_proposed ? 'Proposed takeaway (not written yet, offer it)' : 'Takeaway'}: ${p.takeaway}`);
        if (p.points?.length) {
          lines.push('The video would make these points:');
          p.points.forEach((x, n) => lines.push(`  ${n + 1}. ${x}`));
        }
        // 18 Nov: what making it takes was never said (script, length, a hold).
        if (p.takes) lines.push(`What it takes: ${p.takes}`);
        if (p.missing?.length) lines.push(`Still missing: ${p.missing.join(', ')}.`);
        if (!p.ready) lines.push('Not ready to decide yet: say what is missing before asking him to decide.');
        else if (!t.decision && !t.in_this_week && !isAway(t)) {
          lines.push('Ready to decide: read him why now, what the source said, the takeaway and what it takes before asking.');
        }
      } else if (b.takeaway) {
        lines.push(`Takeaway: ${b.takeaway}`);
      }
      const s = t.script;
      if (!s) {
        lines.push('No script yet. tce_write_script starts one.');
      } else {
        lines.push(`Script version ${s.version} (${s.status}).`);
        if (s.opening) lines.push(`Opening: "${s.opening}"`);
        if (s.points.length) {
          lines.push('Points:');
          s.points.forEach((p, n) => lines.push(`  ${n + 1}. ${p}`));
        }
        if (s.hooks.length) {
          lines.push('Opening options:');
          s.hooks.forEach((h) => lines.push(`  ${h.n}. ${h.text}${h.chosen ? ' (in use)' : ''}`));
        }
        if (s.script_phrases.length) {
          lines.push('Script lines:');
          s.script_phrases.forEach((p, n) => lines.push(`  ${n + 1}. ${p}`));
        }
      }
      if (t.research?.state === 'done' && t.research.summary) lines.push(t.research.summary);
      return reply(lines.join('\n'), { ...t, ...await studioContext(studio, t.candidate_id) });
    },
  );

  // ------------------------------------------------------------------ write

  server.tool(
    'tce_edit',
    'Change one part of a script or brief, and apply it at once. Read the new wording back to him '
      + 'FIRST; call this only after he agreed. part is what he calls it: "point 3", "line 5", '
      + '"the opening", "facebook post", or a brief block ("big idea", "takeaway", "your angle", '
      + '"why now", "audience", "call to action", "claims to avoid", "evidence"). Pass expect with '
      + 'the text you read him as the current one: if it changed since, nothing is written and the '
      + `new text comes back. Returns a change id; tce_undo takes it back. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: {
        topic: TOPIC_ID,
        part: { type: 'string', description: 'Which part: "point 3", "line 2", "the opening", "takeaway"...' },
        text: { type: 'string', description: 'The new wording, exactly as agreed.' },
        expect: { type: 'string', description: 'The current wording you read him, to catch a change made meanwhile.' },
      },
      required: ['topic', 'part', 'text'],
    },
    async ({ topic, part, text, expect }) => {
      const where = parsePart(part);
      if (!where) {
        return reply(
          `I do not know which part "${part}" is. I can change: point N, line N, the opening, `
            + 'the Facebook or LinkedIn post, or a brief block (big idea, takeaway, your angle, why now, '
            + 'audience, call to action, claims to avoid, evidence).',
          { ok: false, code: 'unknown_part' },
        );
      }
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const op = { op: 'set_field', field: where.field, after: text };
      if (expect) op.expect = expect;
      const result = await call('POST', '/editorial/voice/change', {
        candidate_id: t.candidate_id,
        target: where.target,
        operations: [op],
        summary: `${where.label} of "${t.title}"`,
        by: 'voice',
      });
      if (!result.ok) return spokenError(result, `change ${where.label.toLowerCase()}`);
      const d = result.data;
      remember({ kind: 'change', id: d.change_set_id, title: t.title, summary: d.said.join(' ') });
      const warn = d.warnings?.length ? ` Note: ${d.warnings.join('; ')}.` : '';
      return reply(`Done on "${t.title}": ${d.said.join(' ')}${warn} (change ${d.short_id}; undo takes it back.)`, d);
    },
  );

  server.tool(
    'tce_decide',
    'Decide a topic. His four choices (18-Nov-2026): good = this_week (keep it, this week or as soon '
      + 'as we can), bad = away (ditch it), improve (needs more AI work: files it out of the week and '
      + 'checks sources and returns a rewritten pitch to Needs review for the owner), discuss (needs his own thinking). later still works for a client. '
      + 'Choosing good starts its script by itself at its planned length (script_started), so do not '
      + 'also call tce_write_script. '
      + `For away, prefer tce_put_away. Returns a change id; tce_undo takes it back. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: {
        topic: TOPIC_ID,
        decision: { type: 'string', description: 'this_week, improve, discuss, away (or later). "good" or "approve" means this_week, "bad" means away.' },
        note: { type: 'string', description: 'Why, in his words, if he said.' },
      },
      required: ['topic', 'decision'],
    },
    async ({ topic, decision, note }) => {
      const wanted = DECISIONS[clean(decision)] || DECISIONS[decision];
      if (!wanted) return reply(`"${decision}" is not a decision. Use this_week, improve, discuss or away.`, { ok: false });
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const result = await call('POST', `/editorial/topics/${t.candidate_id}/decide`, { decision: wanted, note, by: 'voice' });
      if (!result.ok) return spokenError(result, 'decide that topic');
      const d = result.data;
      const sameOnWeek = d.changed === false && !d.added_to_week && !d.removed_from_week;
      if (sameOnWeek && d.pitch_requested) {
        return reply("TCE will retry the rewrite and return it to Needs review.", d);
      }
      if (sameOnWeek && !d.brought_back) {
        return reply(
          `"${t.title}" is already ${ALREADY[wanted] || wanted}. Nothing was changed, so there is nothing new to undo.`,
          d,
        );
      }
      const change = rememberDecision(t, wanted, d);
      if (sameOnWeek) {
        // The engine had withdrawn it; the decision stays, and bringing it back
        // is the change (undo withdraws it again).
        return reply(`"${t.title}" is back from the withdrawn ideas, still ${ALREADY[wanted] || wanted}.${change}`, d);
      }
      const said = {
        this_week: `"${t.title}" is in this week's list${result.data.placed ? `, place ${result.data.placed.rank}` : ''}.`,
        discuss: `"${t.title}" is marked to think about.`,
        later: `"${t.title}" is saved for later.`,
        improve: d.pitch_requested ? "TCE will rewrite the pitch and return it to Needs review."
          : "Fresh research on this idea has started.",
        away: `"${t.title}" is put away. It can be brought back.`,
      }[wanted];
      if (wanted === 'improve' && d.research_id && !d.pitch_requested) {
        track({ kind: 'research', title: t.title, candidate_id: t.candidate_id, research_id: d.research_id });
      }
      const back = d.brought_back ? ' It is back from the withdrawn ideas.' : '';
      // 15-Dec-2026: choosing it for the week starts its script; tce_jobs says when it is ready.
      let script = '';
      if (wanted === 'this_week' && d.script_started) {
        script = ' Its script is being written now.';
        track({ kind: 'script', title: t.title, candidate_id: t.candidate_id, replaces_version: null });
      }
      return reply(`${said}${back}${script}${change}`, d);
    },
  );

  server.tool(
    'tce_put_away',
    'Put an idea away (it stops being offered). Restorable with tce_restore_idea. Say the title back '
      + `to him and get a yes before calling this. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: { topic: TOPIC_ID },
      required: ['topic'],
    },
    async ({ topic }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      if (isAway(t)) return reply(`"${t.title}" is already put away.`, { candidate_id: t.candidate_id });
      const result = await call('POST', `/editorial/topics/${t.candidate_id}/decide`, { decision: 'away', by: 'voice' });
      if (!result.ok) return spokenError(result, 'put that idea away');
      const change = rememberDecision(t, 'away', result.data);
      return reply(`Put away: "${t.title}". It can be brought back.${change}`, result.data);
    },
  );

  server.tool(
    'tce_restore_idea',
    'Bring a put-away idea back to where it was before it was put away. tce_topic finds put-away '
      + `ideas too. Undoable. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: { topic: TOPIC_ID },
      required: ['topic'],
    },
    async ({ topic }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const result = await call('POST', `/editorial/topics/${t.candidate_id}/restore`, { by: 'voice' });
      if (!result.ok) return spokenError(result, 'bring that idea back');
      const change = rememberDecision(t, result.data.decision ?? 'undecided', result.data);
      return reply(`${result.data.said}${change}`, result.data);
    },
  );

  server.tool(
    'tce_choose_hook',
    'Use a different opening for a script: option is the number from tce_topic\'s opening options '
      + '(1, 2, 3), and expect is the text of that opening exactly as you read it to him. The '
      + 'script\'s opening line becomes that option. If the options changed since you read them '
      + '(a new script, more openings), nothing is written and the options as they are now come '
      + `back to read him instead. Undoable. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: {
        topic: TOPIC_ID,
        option: { type: 'string', description: 'The option number (1, 2, 3) or its id.' },
        expect: { type: 'string', description: 'The text of the opening he chose, as you read it to him.' },
      },
      required: ['topic', 'option', 'expect'],
    },
    async ({ topic, option, expect }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const result = await call('POST', '/editorial/voice/change', {
        candidate_id: t.candidate_id,
        target: 'script',
        operations: [{ op: 'choose_hook', after: String(option), expect: expect ?? null }],
        summary: `Opening ${option} for "${t.title}"`,
        by: 'voice',
      });
      if (!result.ok) return spokenError(result, 'change the opening');
      const d = result.data;
      remember({ kind: 'change', id: d.change_set_id, title: t.title, summary: `opening ${option}` });
      const line = d.changes.find((c) => c.field === 'script_phrases.0');
      return reply(
        `Done. The opening of "${t.title}" is now option ${option}${line ? `: "${line.after}"` : ''}. (change ${d.short_id})`,
        d,
      );
    },
  );

  /*
   * T-28289 (9-Dec): his visual openings for a video, up to three, first choice
   * first. The first is put on the video through the same pick the Hooks page
   * uses; the second and third wait in his order, for when the one before cannot
   * be used. Different from tce_choose_hook, which picks the written opening LINE.
   */
  const openingNames = (list) => list.map((o) => `${o.place} ${o.name}${o.note ? ` (${o.note})` : ''}`).join(', ');
  const onVideoWords = (d) => ((d.on_video || []).length
    ? `On the video now: ${d.on_video.map((o) => o.name).join(' and ')}.`
    : 'No visual opening is on the video now.');

  async function putOnVideo(candidateId, opening) {
    const path = opening.kind === 'format'
      ? `/hooks/formats/${encodeURIComponent(opening.id)}/pick`
      : `/hooks/${encodeURIComponent(opening.id)}/pick`;
    return call('POST', path, { candidate_id: candidateId });
  }

  server.tool(
    'tce_openings',
    'Read the visual openings on one video: his ordered list (up to three, first choice first, '
      + 'with his note on each) and which opening is on the video now. Read only. Also returns every '
      + `opening he can name (choices), for tce_set_openings. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: { topic: TOPIC_ID },
      required: ['topic'],
    },
    async ({ topic }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const result = await call('GET', `/hooks/openings/${t.candidate_id}`);
      if (!result.ok) return spokenError(result, 'read the openings');
      const d = result.data;
      const list = d.openings || [];
      const said = list.length
        ? `Openings for "${t.title}": ${openingNames(list)}. ${onVideoWords(d)}`
        : `"${t.title}" has no list of openings yet. ${onVideoWords(d)}`;
      const filmed = d.filmed ? ' It is already filmed, so a new opening can only be added in the edit.' : '';
      return reply(`${said}${filmed}`, d);
    },
  );

  server.tool(
    'tce_set_openings',
    'Set the visual openings for one video, up to three, first choice first. Each opening is its id '
      + 'or its name from tce_openings choices; notes (optional, same order) keep what he said about '
      + 'each one ("only if the script has a real number"). The first one is put on the video; the '
      + 'second and third wait in his order. Read the whole list back to him and get a yes before '
      + 'calling this. An empty list clears it. If the list changed since you read it, nothing is '
      + `written and the list as it is now comes back. Undoable. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: {
        topic: TOPIC_ID,
        openings: {
          type: 'array', maxItems: 3, items: { type: 'string' },
          description: 'Up to three opening ids or names, his first choice first.',
        },
        notes: {
          type: 'array', maxItems: 3, items: { type: 'string' },
          description: 'Optional. His note on each opening, in the same order ("" for none).',
        },
      },
      required: ['topic', 'openings'],
    },
    async ({ topic, openings, notes }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const before = await call('GET', `/hooks/openings/${t.candidate_id}`);
      if (!before.ok) return spokenError(before, 'read the openings');
      const items = (openings || []).map((id, i) => ({ id: String(id), note: String((notes || [])[i] || '') }));
      const result = await call('PUT', `/hooks/openings/${t.candidate_id}`, {
        openings: items,
        by: 'voice',
        expect: (before.data.openings || []).map((o) => o.id),
      });
      if (!result.ok) return spokenError(result, 'set the openings');
      const d = result.data;
      const list = d.openings || [];
      let moved = null;
      let after = d;
      if (list.length && !d.first_is_on && !d.filmed) {
        const picked = await putOnVideo(t.candidate_id, list[0]);
        if (picked.ok) {
          moved = (before.data.on_video || []).find((o) => o.kind === list[0].kind) || null;
          const again = await call('GET', `/hooks/openings/${t.candidate_id}`);
          if (again.ok) after = again.data;
        } else {
          remember({
            kind: 'openings', candidate_id: t.candidate_id, title: t.title,
            previous: d.previous || [], set: list.map((o) => o.id), was_on: null,
            summary: `the openings of "${t.title}"`,
          });
          return spokenError(picked, `put ${list[0].name} on the video`,
            `The list is saved: ${openingNames(list)}. ${onVideoWords(d)}`);
        }
      }
      remember({
        kind: 'openings', candidate_id: t.candidate_id, title: t.title,
        previous: d.previous || [], set: list.map((o) => o.id),
        was_on: moved ? { id: moved.id, kind: moved.kind } : null,
        summary: `the openings of "${t.title}"`,
      });
      if (!list.length) return reply(`The openings list of "${t.title}" is cleared. ${onVideoWords(after)}`, after);
      const filmed = d.filmed && !d.first_is_on
        ? ' It is already filmed, so the first one was not put on the video here; it goes on in the edit.'
        : '';
      return reply(`Done. Openings for "${t.title}": ${openingNames(list)}. ${onVideoWords(after)}${filmed}`, after);
    },
  );

  server.tool(
    'tce_reorder_week',
    'Move a topic in this week\'s list: first, up, down, last, reserve, primary, remove, or a '
      + `position number. Undoable. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: {
        topic: TOPIC_ID,
        move: { type: 'string', description: 'first, up, down, last, reserve, primary, remove, or a number like "2".' },
      },
      required: ['topic', 'move'],
    },
    async ({ topic, move }) => {
      const key = clean(move);
      let spec = MOVES[key] || (/^\d+$/.test(key) ? { action: 'rank', rank: Number(key) } : null);
      if (!spec) return reply(`"${move}" is not a move. Use first, up, down, last, reserve, remove or a number.`, { ok: false });
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      /*
       * The lineup clamps a place past the end, but the change is read back
       * (and listed under "Changes by voice") with the number as asked: "last"
       * came out as "moved to place 99". So send the place it will really get.
       */
      let lastPlace = null;
      if (spec.action === 'rank') {
        const today = await call('GET', '/editorial/today');
        const week = (today.ok && today.data.week) || {};
        const where = [['primary', 'in the week'], ['reserve', 'in reserve']]
          .map(([slot, words]) => ({ list: week[slot] || [], words }))
          .find(({ list }) => list.some((i) => i.candidate_id === t.candidate_id));
        if (where) {
          const size = where.list.length;
          const rank = Math.max(1, Math.min(size, key === 'last' ? size : spec.rank));
          spec = { action: 'rank', rank };
          if (key === 'last' || Number(key) > size) lastPlace = `the last place ${where.words} (place ${rank})`;
        } else if (key === 'last') {
          lastPlace = 'the last place in the week';
        }
      }
      const result = await call('POST', '/editorial/voice/change', {
        candidate_id: t.candidate_id,
        target: 'week',
        operations: [{ op: 'move_topic', after: { ...spec, candidate_id: t.candidate_id } }],
        summary: `Move "${t.title}" ${key}`,
        by: 'voice',
      });
      if (!result.ok) return spokenError(result, 'move that topic');
      const d = result.data;
      const said = lastPlace ? `${t.title} moved to ${lastPlace}.` : d.said.join(' ');
      remember({ kind: 'change', id: d.change_set_id, title: t.title, summary: said });
      return reply(`Done. ${said} (change ${d.short_id})`, d);
    },
  );

  server.tool(
    'tce_undo',
    'Take back a change. With no id it takes back the last thing changed in THIS call that can '
      + 'still be taken back. With an id (the change id a tool returned: an edit, a decision, a new '
      + 'script) it takes back exactly that one. Refuses, with the current text, if the same part was '
      + 'changed again since; the next undo without an id then goes to the change before it. When '
      + 'an undo of a new script says the script moved on and offers a version, restore_version '
      + '(with that change id) puts that version back.',
    {
      type: 'object',
      properties: {
        change_id: { type: 'string', description: 'Optional. The change id (or its first 8 characters).' },
        restore_version: {
          type: 'integer',
          description: 'Only when an undo offered it: the script version to put back, with change_id.',
        },
      },
    },
    async ({ change_id, restore_version }) => {
      let entry;
      if (change_id) {
        // Any change of this call by its id: an edit, a decision, a rewrite.
        entry = [...ledger.writes].reverse().find((w) => w.id && String(w.id).startsWith(change_id));
        if (!entry) {
          // One from earlier today, an edit or a decision, by its id in the voice log.
          const recent = await call('GET', '/editorial/voice/activity?hours=24');
          const hit = recent.ok && (recent.data.items || []).find((i) => String(i.id).startsWith(change_id));
          if (hit && hit.kind === 'decision') {
            entry = {
              kind: 'decision', id: hit.id, candidate_id: hit.candidate_id, title: hit.title,
            };
          } else if (hit) {
            entry = { kind: 'change', id: hit.id, title: hit.title };
          } else if (/^[0-9a-f-]{36}$/i.test(change_id)) {
            entry = { kind: 'change', id: change_id };
          } else {
            return reply(`I have no change ${change_id} from the last day.`, { ok: false });
          }
        }
      } else {
        if (restore_version !== undefined && restore_version !== null) {
          return reply('restore_version goes with the change id whose undo offered it. Nothing was changed.', { ok: false });
        }
        if (!ledger.writes.length) return lastVoiceChange();
        // A change whose undo was refused for good is passed over, so "undo"
        // again means the change before it rather than the same refusal.
        entry = [...ledger.writes].reverse().find((w) => !w.undone && !w.refused);
        if (!entry) {
          const refused = ledger.writes.filter((w) => w.refused && !w.undone);
          if (!refused.length) return reply('Nothing has been changed in this call, so there is nothing to undo.', { ok: false });
          const names = refused.map((w) => `${w.summary || w.title || 'a change'}${w.id ? ` (change ${shortId(w.id)})` : ''}`);
          return reply(
            `Everything else changed in this call is undone. These could not be undone when asked: ${names.join('; ')}. `
              + 'If he asks again, use the change id.',
            { ok: false, code: 'only_refused', refused: refused.map((w) => w.id ?? null) },
          );
        }
      }

      if (restore_version !== undefined && restore_version !== null) {
        // A version an undo offered after saying the script moved on: put back as
        // a change of this call, attributed and undoable like any other.
        const version = Number(restore_version);
        if (!entry.candidate_id || !Number.isInteger(version)) {
          return reply('That change is not on a script, so there is no version to put back. Nothing was changed.', { ok: false });
        }
        const result = await call('POST', `/editorial/candidates/${entry.candidate_id}/script/restore`, { version, by: 'voice' });
        if (!result.ok) return spokenError(result, `put back script version ${version}`);
        const d = result.data;
        entry.undone = true;
        entry.refused = false;
        if (d.change_set_id) {
          remember({ kind: 'change', id: d.change_set_id, title: entry.title, summary: d.said });
        } else {
          save();
        }
        return reply(d.said, d);
      }

      /*
       * A refusal is an answer. One that holds for good (it was changed again, it
       * was never saved) marks the entry, so the next plain undo moves on; one
       * that is only "not yet" (still being written, a take being recorded)
       * leaves it next in line. Either way it stays reachable by its id.
       */
      const NOT_YET = new Set(['still_writing', 'recording']);
      const refusedWith = (result, what) => {
        const detail = result.data?.detail;
        const code = detail?.code;
        if (result.status >= 400 && result.status < 500 && !NOT_YET.has(code)) {
          entry.refused = true;
          save();
          const id = entry.id ? ` by its id (change ${shortId(entry.id)})` : '';
          let more = `The next undo goes to the change before this one; this one can still be undone later${id}.`;
          if (code === 'replaced_since' && Number.isInteger(detail.previous_version)) {
            more = `To put a version back, call tce_undo with change_id ${shortId(entry.id)} and `
              + `restore_version ${detail.previous_version} (the one just before the current script)`
              + (Number.isInteger(detail.asked_version) && detail.asked_version !== detail.previous_version
                ? ` or restore_version ${detail.asked_version} (the one he had when he asked).`
                : '.')
              + ' The next undo without an id goes to the change before this one.';
          }
          return spokenError(result, what, more);
        }
        if (NOT_YET.has(code)) {
          // Skipping it would quietly undo an older change he did not mean.
          return spokenError(result, what, 'It stays the next thing undo takes back once that is finished; '
            + 'to take back an earlier change now, use that change\'s id.');
        }
        return spokenError(result, what);
      };
      const done = (result, said) => {
        entry.undone = true;
        entry.refused = false;
        save();
        return reply(said, result.data);
      };

      if (entry.kind === 'length') {
        const result = await call('POST', `/editorial/topics/${entry.candidate_id}/length`, {
          video_format: entry.previous, expect_video_format: entry.set, by: 'voice',
        });
        if (!result.ok) return refusedWith(result, 'put the previous length back');
        const previous = VIDEO_LENGTHS[entry.previous] || 'the suggested length';
        return done(result, `Undone. "${entry.title}" is back to ${previous}.`);
      }

      if (entry.kind === 'decision') {
        // The server holds what this write replaced and what it did to a week's
        // list, under its change id: the undo takes back exactly this write, from
        // whichever week's list it touched, in one transaction.
        const result = await call('POST', `/editorial/topics/${entry.candidate_id}/undo-decision`, {
          change_id: entry.id,
          by: 'voice',
        });
        if (!result.ok) return refusedWith(result, 'undo that decision');
        const d = result.data || {};
        if (d.already) return done(result, d.said);
        return done(result, d.said ? `Undone. ${d.said}` : `Undone. "${entry.title}" is back where it was.`);
      }

      if (entry.kind === 'openings') {
        // His list goes back to what it was, only if nobody changed it since; an
        // opening this change put on the video is swapped back for the one before.
        const result = await call('PUT', `/hooks/openings/${entry.candidate_id}`, {
          openings: entry.previous || [], by: 'voice', expect: entry.set || [],
        });
        if (!result.ok) return refusedWith(result, 'put the openings back');
        let back = result.data;
        if (entry.was_on) {
          const picked = await putOnVideo(entry.candidate_id, entry.was_on);
          if (!picked.ok) {
            return refusedWith(picked, 'put the earlier opening back on the video');
          }
          const again = await call('GET', `/hooks/openings/${entry.candidate_id}`);
          if (again.ok) back = again.data;
        }
        const list = back.openings || [];
        return done({ ...result, data: back }, `Undone. ${list.length
          ? `Openings for "${entry.title}": ${openingNames(list)}.`
          : `"${entry.title}" has no openings list again.`} ${onVideoWords(back)}`);
      }

      if (entry.kind === 'script') {
        // A rewrite he agreed to. What comes back is the script it replaced when
        // it was saved, edits made meanwhile included. That undo is not a new
        // step of this call: a second "undo" goes further back, it does not bring
        // the rewrite back.
        const result = entry.id
          ? await call('POST', `/editorial/candidates/${entry.candidate_id}/script/undo-rewrite`, {
            rewrite_id: entry.id, replaced_version: entry.replaced_version ?? null, by: 'voice',
          })
          : await call('POST', `/editorial/candidates/${entry.candidate_id}/script/restore`, { version: entry.replaced_version, by: 'voice' });
        if (!result.ok) return refusedWith(result, 'put the earlier script back');
        return done(result, result.data.said);
      }

      const result = await call('POST', `/editorial/change-sets/${entry.id}/undo`, { by: 'voice' });
      if (!result.ok) return refusedWith(result, 'undo that change');
      return done(result, result.data.said);
    },
  );

  server.tool(
    'tce_set_length',
    'Set the length of one unscripted owner topic, without starting a script or changing the week. '
      + 'For a new script or a rewrite in a chosen length, use tce_write_script directly. '
      + `Read back the title and chosen length first. ${FIND_FIRST}`,
    { type: 'object', required: ['topic', 'video_format'], properties: { topic: TOPIC_ID, video_format: LENGTH } },
    async ({ topic, video_format }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const words = VIDEO_LENGTHS[video_format];
      const previous = t.video_format || 'auto';
      if (previous === video_format) {
        return reply(`"${t.title}" is already set to ${words}.`, { candidate_id: t.candidate_id, video_format });
      }
      if (t.script) {
        return reply(`"${t.title}" has a script, version ${t.script.version}. Making it ${words} requires a rewrite. `
          + `Nothing changed. Ask if he wants to replace this script. After his yes use tce_write_script with replace true and video_format ${video_format}.`,
        { ok: false, code: 'has_script', candidate_id: t.candidate_id, version: t.script.version, expected_packet_id: t.script.packet_id, video_format });
      }
      if (rehearsing()) return reply(`Rehearsal. Would set "${t.title}" to ${words}. Nothing changed.`,
        { rehearsal: true, candidate_id: t.candidate_id, video_format });
      const result = await call('POST', `/editorial/topics/${t.candidate_id}/length`, {
        video_format, expect_video_format: previous, by: 'voice',
      });
      if (!result.ok) return spokenError(result, 'change the length');
      const id = randomUUID();
      remember({ kind: 'length', id, title: t.title, candidate_id: t.candidate_id, previous,
        set: video_format, summary: `the length of "${t.title}"` });
      return reply(`Set "${t.title}" to ${words}. No script started.`,
        { ...result.data, candidate_id: t.candidate_id, video_format, change_id: id });
    },
  );

  // ------------------------------------------------------------------ jobs

  server.tool(
    'tce_write_script',
    'Write or resize the script in the requested video_format. Omit it to keep the existing length. Takes a few minutes on his PC worker; this returns at '
      + 'once. Tell him it has started; tce_jobs says when it is ready. If the topic already has a '
      + 'script (tce_topic says "Script version N"), writing a new one replaces the current script '
      + 'when it finishes, together with any edits made to it meanwhile. So this refuses and reads '
      + 'that back unless replace is true: tell him ("X already has a script, version N; a new one '
      + 'replaces it") and call again with replace true only after he says yes. While it is being '
      + 'written the script itself cannot be changed. tce_undo (or its change id) puts back the '
      + `script it replaced once the new one is ready. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: {
        topic: TOPIC_ID,
        video_format: LENGTH,
        expected_packet_id: {
          type: 'string',
          description: 'On resize, the packet_id of the exact script version he agreed to replace. Take it from tce_topic or the read-back.',
        },
        replace: {
          type: 'boolean',
          description: 'Only after he agreed to replace the script the topic already has.',
        },
      },
      required: ['topic'],
    },
    async ({ topic, replace, video_format, expected_packet_id }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      // An owner who asks to write a suggestion from a filtered queue
      // expects the length they just heard. A new explicit choice wins.
      if (!video_format && !t.script && t.video_length_suggested && LENGTH.enum.includes(t.video_length)) {
        video_format = t.video_length;
      }
      const format = video_format ? { video_format } : {};
      const requested = video_format ? ` at ${VIDEO_LENGTHS[video_format]}` : '';
      if (replace && expected_packet_id && t.script?.packet_id !== expected_packet_id) {
        const latest = t.script ? `version ${t.script.version}` : 'no current script';
        return reply(`The script for "${t.title}" changed. It now has ${latest}. Nothing started. Read the topic again and ask before replacing it.`,
          { ok: false, code: 'changed', candidate_id: t.candidate_id });
      }
      const hasScript = (version, status, packet_id = t.script?.packet_id) => reply(
        `"${t.title}" already has a script (version ${version}, ${status}). A new one${requested} replaces it `
          + 'when it is written, together with any edits made to it meanwhile. Nothing was started. '
          + 'Ask him if he wants it rewritten. After his yes, call tce_write_script again with replace true'
          + (video_format ? ` and video_format ${video_format}.` : '.'),
        { ok: false, code: 'has_script', version, candidate_id: t.candidate_id, expected_packet_id: packet_id, ...format },
      );
      if (t.script && !replace) return hasScript(t.script.version, t.script.status);
      if (rehearsing()) return reply(`Rehearsal. Would write "${t.title}"${requested}. No script started.`,
        { rehearsal: true, started: false, candidate_id: t.candidate_id, ...format });
      const result = await call('POST', `/editorial/candidates/${t.candidate_id}/packet`, {
        replace: Boolean(replace), ...format,
        ...(replace && (expected_packet_id || video_format) && t.script?.packet_id
          ? { expected_packet_id: t.script.packet_id } : {}),
        by: 'voice',
      });
      const detail = result.data?.detail;
      if (result.status === 409 && detail?.code === 'has_script') return hasScript(detail.version, detail.status, detail.packet_id);
      const already = result.status === 409 && /already being written/.test(String(detail || ''));
      if (!result.ok && !already) return spokenError(result, 'start the script');
      if (already && video_format) {
        return reply(`A script for "${t.title}" is already being written. No new length was applied. Check it after the current job finishes.`,
          { started: false, code: 'already_running', candidate_id: t.candidate_id });
      }
      const replaces = already ? null : result.data?.replaces_version ?? null;
      const rewriteId = already ? null : result.data?.rewrite_id ?? null;
      track({
        kind: 'script', title: t.title, candidate_id: t.candidate_id, replaces_version: replaces, ...format,
      });
      if (Number.isInteger(replaces)) {
        // Undoable like any other change of this call, by the rewrite's id: the
        // server records it when the new script is saved, under that id.
        remember({
          kind: 'script',
          id: rewriteId,
          title: t.title,
          candidate_id: t.candidate_id,
          replaced_version: replaces,
          summary: `the new script for "${t.title}"`,
        });
      }
      const when = Number.isInteger(replaces) ? ` When it is ready it replaces version ${replaces}.` : '';
      const change = rewriteId ? ` (change ${shortId(rewriteId)}: once it is ready, undo puts back the script it replaced.)` : '';
      return reply(
        already
          ? `The script for "${t.title}" is already being written. I will say when it is ready.`
          : `Started ${replaces ? 'a new script' : 'the script'} for "${t.title}"${requested}. It takes a few minutes. I will say when it is ready.${when}${change}`,
        {
          started: !already, candidate_id: t.candidate_id, ...format, replaces_version: replaces, change_id: rewriteId,
        },
      );
    },
  );

  server.tool(
    'tce_more_hooks',
    'Ask for more opening options for a topic\'s script. Returns at once; tce_jobs says when they '
      + 'are ready. The script itself does not change. Refused while a new script for the topic is '
      + `being written or waits to be finished. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: { topic: TOPIC_ID },
      required: ['topic'],
    },
    async ({ topic }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      if (!t.script) return reply(`"${t.title}" has no script yet, so there are no openings to add to.`, { ok: false });
      const result = await call('POST', `/editorial/packets/${t.script.packet_id}/more-hooks`);
      if (!result.ok) return spokenError(result, 'ask for more openings');
      track({ kind: 'more_hooks', title: t.title, candidate_id: t.candidate_id, packet_id: t.script.packet_id });
      return reply(`Asked for more openings for "${t.title}". I will say when they are ready.`, result.data);
    },
  );

  server.tool(
    'tce_research',
    'Research one idea in the background: what TCE already holds from his calls and commits, plus a '
      + 'web search when one is set up (the result says plainly when it is not). Returns at once; '
      + `tce_jobs reports it. ${FIND_FIRST}`,
    {
      type: 'object',
      properties: { topic: TOPIC_ID },
      required: ['topic'],
    },
    async ({ topic }) => {
      const found = await byId(topic);
      if (found.stop) return found.stop;
      const t = found.topic;
      const result = await call('POST', `/editorial/candidates/${t.candidate_id}/research`, { by: 'voice' });
      if (!result.ok) return spokenError(result, 'start the research');
      track({ kind: 'research', title: t.title, candidate_id: t.candidate_id, research_id: result.data.research_id });
      return reply(
        result.data.already_running
          ? `Research on "${t.title}" is already running. I will say when it is ready.`
          : `Started research on "${t.title}". I will say when it is ready.`,
        result.data,
      );
    },
  );

  // ------------------------------------------------------------ new ideas

  /* 27-Oct (T-fa0f): the voice test call sets TCE_REHEARSAL=1 in its own voice
     service, and a call inherits it; a real call never has it. Then an idea is
     heard and answered but never kept, a hunt reads where it would start and
     stops, and nothing reaches his Topics page or his phone. */
  const rehearsing = () => String(process.env.TCE_REHEARSAL || '').trim() === '1';

  server.tool(
    'tce_new_idea',
    'Save a NEW video idea he says on the call, then (by default) start its script. Use it when he '
      + 'describes an idea that is not already a topic ("I want a video about X"). First call it with '
      + 'confirmed false: nothing is saved, and it returns one sentence to read back to him. Only after '
      + 'he says yes, call it again with confirmed true and the same words. The idea then goes through '
      + 'the same four checks as an idea from his calls: it is saved only if it passes, and a repeat of '
      + 'one already on his list is not saved twice. Returns at once; tce_jobs says whether it was '
      + 'saved, and why not if not, and then when its script is ready. Nothing on his week is removed.',
    {
      type: 'object',
      properties: {
        said: { type: 'string', description: 'His own words describing the idea, as close to verbatim as you have them.' },
        video_format: LENGTH,
        idea: { type: 'string', description: 'The idea in one plain line, the line you read back to him.' },
        angle: { type: 'string', description: 'Optional: the angle or example he gave, in his words.' },
        confirmed: { type: 'boolean', description: 'True only after he said yes to the read-back.' },
        write_script: { type: 'boolean', description: 'Start the script once it is saved. Default true; false if he only wants the idea kept.' },
      },
      required: ['said', 'idea'],
    },
    async ({ said, idea, angle, confirmed, write_script, video_format }) => {
      const format = video_format ? { video_format } : {};
      const length = video_format ? ` (${VIDEO_LENGTHS[video_format]})` : '';
      const words = String(said || '').trim();
      const line = String(idea || '').trim();
      if (words.length < 3 || line.length < 3) {
        return reply('Ask him to say the idea in a sentence; nothing was saved.', { ok: false, code: 'too_short' });
      }
      const scriptToo = write_script !== false;
      if (!confirmed) {
        return reply(
          `Read this back to him and ask if it is right: "${line}"${angle ? ` (angle: ${String(angle).trim()})` : ''}${length}. `
            + (scriptToo ? 'If he says yes it is checked, saved if it passes, and its script is started. ' : 'If he says yes it is checked and saved if it passes. ')
            + 'Nothing is saved until you call tce_new_idea again with confirmed true.',
          { ok: false, code: 'read_back', idea: line, ...format, saved: false },
        );
      }
      const callId = String(process.env.TCE_VOICE_CALL_ID || process.env.KMBOT_VOICE_SESSION || '').trim() || null;
      const rehearsal = rehearsing();
      const result = await call('POST', '/editorial/spoken-idea', {
        said: words, idea: line, angle: angle ? String(angle).trim() : null,
        call_id: callId, write_script: scriptToo, ...format, by: 'voice', ...(rehearsal ? { rehearsal: true } : {}),
      });
      if (!result.ok) return spokenError(result, 'save the idea');
      track({ kind: 'idea', title: line, ...format, run_id: result.data.run_id, write_script: scriptToo });
      return reply(
        `Checking "${line}"${length} against the four checks now${scriptToo ? '; if it passes its script starts by itself' : ''}. `
          + 'I will say how it went.',
        { started: true, run_id: result.data.run_id, ...format, ...(rehearsal ? { rehearsal: true } : {}) },
      );
    },
  );

  // The types a find can ask for: the owner's, then each lane profile's (29-Oct: Connie's
  // and Brant's lanes, which the API took but no call could ask for; 03-Nov: Tim's;
  // 05-Nov: Chris's; 17-Dec: Elad's). The API checks the workspace has the lane (idea_lane.kinds_for).
  const FIND_TYPES = ['news', 'coaching', 'build', 'any', 'trend_reaction', 'magic_clip', 'behind_scenes',
    'in_the_wild', 'from_teaching', 'practice_room', 'taming_fire', 'sacred_flame', 'keeper_of_flame',
    'smart_ideas', 'from_my_courses', 'coaching_room', 'parent_artist', 'creative_life', 'typewriter_poetry',
    'dance_floor_stories', 'wedding_news', 'party_craft', 'family_decision', 'why_israel_now',
    'family_questions', 'buying_steps', 'homes_they_love', 'after_the_keys', 'tasty_enough', 'hidden_calories',
    'consistency'];

  server.tool(
    'tce_find_ideas',
    'Start background research when the creator asks to generate new topics. To go over unapproved code ideas '
      + 'already available, use tce_week with subject=code first. He can say '
      + 'HOW MANY (count, 1-10; 3 if he does not say) and WHAT TYPE: "news" (things happening in AI and '
      + 'tools, found on the web), "coaching" (from his own recent calls), "build" (from his own recent '
      + 'commits), or "any". A performer\'s workspace has its own types instead: "trend_reaction" (event '
      + 'news from the web), "magic_clip" (from his saved clips) and "behind_scenes" (from his story seeds). '
      + 'A sales coach\'s workspace: "in_the_wild" (negotiation and sales moments in the news), '
      + '"from_teaching" (from her published teaching) and "practice_room" (from her practice-room prompts). '
      + 'A fire performer\'s: "taming_fire" (records and stunts in the news), "sacred_flame" (fire history) '
      + 'and "keeper_of_flame" (from his story prompts). A florist coach\'s: "smart_ideas" (other small '
      + 'shops\' sales ideas in the news), "from_my_courses" (from his own courses) and "coaching_room" '
      + '(from his coaching prompts). A clown and typewriter poet\'s: "creative_life" (creativity and play '
      + 'in the news), "parent_artist" (from his parent and artist prompts) and "typewriter_poetry" '
      + '(from typewriter and poem pages). A wedding emcee and coach\'s: "wedding_news" (weddings in the '
      + 'news), "dance_floor_stories" (from her dance floor prompts) and "party_craft" (from party craft '
      + 'pages). "news" on either is its news lane. A home-buying adviser\'s workspace has her three pillars: '
      + '"family_decision", "why_israel_now" and "family_questions", or "buying_steps", "homes_they_love" and '
      + '"after_the_keys"; "any" reads all three of hers. A weight-loss coach\'s: "hidden_calories" (food and '
      + 'drink in the news where the calories hide), "tasty_enough" (from food and nutrition pages) and '
      + '"consistency" (from his consistency prompts); "news" is his news lane. '
      + 'For owner video lengths use video_formats independently of type. Default to any type unless his seat says otherwise. '
      + 'Give the topic or angle he named; leave it out for "surprise me". Every idea goes through the '
      + 'four checks and is saved only if it passes; a repeat of one on his list is not saved twice. Takes '
      + 'several minutes and returns at once: tce_jobs reports it on this call, and if he hangs up the new '
      + 'topics wait on his Topics page and his phone gets a notification when they land. Nothing on his '
      + 'week is removed.',
    {
      type: 'object',
      properties: {
        topic: { type: 'string', description: 'The topic or angle he named. Leave out for "surprise me".' },
        count: { type: 'integer', minimum: 1, maximum: 10, description: 'How many new topics he wants. Default 3.' },
        video_formats: LENGTHS,
        type: { type: 'string', enum: FIND_TYPES, description: 'The type of video he asked for. Default any.' },
        days: { type: 'integer', minimum: 1, description: 'How far back in his calls or commits, in days ("last two weeks" = 14, "last three months" = 90). Up to 300 days for builds or 180 for calls. Longer windows are clipped and reported. Default 21.' },
      },
    },
    async ({ topic, count, type, days, video_formats }) => {
      const lengths = lengthList(video_formats);
      const formats = lengths.length ? { video_formats: lengths } : {};
      const about = String(topic || '').trim();
      const n = Math.max(1, Math.min(10, Number.isInteger(count) ? count : 3));
      const kind = FIND_TYPES.includes(type) ? type : 'any';
      const LANE_WORD = {
        trend_reaction: 'trend', magic_clip: 'clip', behind_scenes: 'behind-the-scenes',
        in_the_wild: 'negotiation', from_teaching: 'teaching', practice_room: 'practice-room',
        taming_fire: 'record', sacred_flame: 'fire history', keeper_of_flame: 'story',
        smart_ideas: 'smart idea', from_my_courses: 'course', coaching_room: 'coaching',
        parent_artist: 'parent and artist', creative_life: 'creative life', typewriter_poetry: 'typewriter poetry',
        dance_floor_stories: 'dance floor', wedding_news: 'wedding news', party_craft: 'party craft',
        family_decision: 'family decision', why_israel_now: 'why Israel now', family_questions: 'family question',
        buying_steps: 'buying step', homes_they_love: 'project', after_the_keys: 'after the keys',
        tasty_enough: 'plate', hidden_calories: 'hidden calories', consistency: 'consistency',
      };
      const PILLARS = ['family_decision', 'why_israel_now', 'family_questions', 'buying_steps', 'homes_they_love',
        'after_the_keys'];
      // T-27536 (Ziv, 5-Dec): "I need it to be 180 days." Past that, say so out loud.
      const MAX_DAYS = kind === 'build' ? 300 : 180;
      const asked = Number.isInteger(days) ? Math.max(1, days) : 21;
      const back = Math.min(MAX_DAYS, asked);
      const cut = asked > MAX_DAYS && (kind === 'coaching' || kind === 'build')
        ? ` (${MAX_DAYS} days is the furthest I look back, not the ${asked} you asked for)` : '';
      const rehearsal = rehearsing();
      const result = await call('POST', '/editorial/idea-research', {
        topic: about || null, by: 'voice', count: n, type: kind, days: back, ...formats,
        ...(rehearsal ? { rehearsal: true } : {}),
      });
      if (!result.ok) return spokenError(result, 'start the research');
      const title = about || 'what you have been working on';
      track({ kind: 'idea_research', idea_type: kind, ...formats, title, run_id: result.data.run_id });
      const word = LANE_WORD[kind] || kind;
      const what = `${n} new ${lengths.length ? lengthWords(lengths) + ' ' : ''}${kind === 'any' ? '' : `${word} `}topic${n === 1 ? '' : 's'}`;
      const where = kind === 'coaching' ? ` from your calls of the last ${back} days${cut}`
        : kind === 'build' ? ` from your commits of the last ${back} days${cut}`
        : kind === 'magic_clip' ? ' from your clips'
        : kind === 'behind_scenes' ? ' from your story seeds'
        : kind === 'from_teaching' ? ' from your teaching'
        : kind === 'practice_room' ? ' from your practice room'
        : kind === 'keeper_of_flame' ? ' from your story prompts'
        : kind === 'from_my_courses' ? ' from your courses'
        : kind === 'coaching_room' ? ' from your coaching prompts'
        : kind === 'parent_artist' ? ' from your parent and artist prompts'
        : kind === 'typewriter_poetry' ? ' from your typewriter and poem pages'
        : kind === 'dance_floor_stories' ? ' from your dance floor prompts'
        : kind === 'party_craft' ? ' from your party craft pages'
        : kind === 'tasty_enough' ? ' from your food and nutrition pages'
        : kind === 'consistency' ? ' from your consistency prompts'
        : PILLARS.includes(kind) ? ' from your pillar'
        : about ? ` about "${about}"` : ' about what you have been working on lately';
      return reply(
        `Started looking for ${what}${where}. It takes a few minutes; I will say what it found. `
          + 'If you hang up, they will be on your Topics page and your phone gets a notification.',
        { started: true, run_id: result.data.run_id, ...formats, ...(rehearsal ? { rehearsal: true } : {}) },
      );
    },
  );

  const JOB_WORDS = {
    script: 'The script', more_hooks: 'More openings', research: 'Research',
    idea: 'Your idea', idea_research: 'Looking for ideas',
    video_edit: 'The new version', video_undo: 'Going back to the version before the notes',
  };
  const FINISHED = new Set(['done', 'ready', 'failed', 'interrupted']);

  async function jobState(job) {
    if (job.kind === 'video_edit' || job.kind === 'video_undo') {
      const r = await call('GET', `/production/talk/${job.session_id}`);
      if (r.status === 404) return { state: 'interrupted', said: 'can no longer be found on this video' };
      if (!r.ok) return { state: 'unknown', said: 'could not be checked' };
      return videoJobState(job, r.data);
    }
    if (job.kind === 'script') {
      const r = await call('GET', `/editorial/candidates/${job.candidate_id}/packet-status`);
      if (!r.ok) return { state: 'unknown', said: 'could not be checked' };
      const j = r.data.job || {};
      // The version it really replaced is the one current when it was saved.
      if (j.state === 'done') return { state: 'done', said: 'is ready', replaced: j.result?.replaced_version ?? null };
      if (j.state === 'failed') return { state: 'failed', said: `stopped: ${j.detail || j.current_activity || 'an error'}` };
      // Written but never saved, or left queued by a restart: it waits for
      // someone to ask again, so "still going" would be waited on forever.
      if (j.state === 'interrupted') {
        return { state: 'interrupted', said: 'stopped before it was saved. Ask for it again (tce_write_script) and it picks up where it left off' };
      }
      return { state: j.state || 'running', said: `is still going (${j.current_activity || 'working'})` };
    }
    if (job.kind === 'more_hooks') {
      const r = await call('GET', `/editorial/packets/${job.packet_id}/more-hooks-status`);
      if (!r.ok) return { state: 'unknown', said: 'could not be checked' };
      if (r.data.state === 'done') return { state: 'done', said: 'are ready' };
      if (r.data.state === 'failed') return { state: 'failed', said: `stopped: ${r.data.detail || 'an error'}` };
      // The API keeps this job in memory only: after it restarts, a job we
      // started reads "idle, nothing asked for yet" and will never finish.
      if (r.data.state === 'idle') {
        return { state: 'interrupted', said: 'stopped when the server restarted. Ask for more openings again (tce_more_hooks)' };
      }
      return { state: r.data.state || 'running', said: `are still being written (${r.data.current_activity || 'working'})` };
    }
    if (job.kind === 'idea' || job.kind === 'idea_research') {
      const r = await call('GET', `/editorial/idea-runs/${job.run_id}`);
      if (r.status === 404) {
        return {
          state: 'interrupted',
          said: job.kind === 'idea'
            ? 'stopped when the server restarted. Your words are kept and the next weekly pick of ideas sees them'
            : 'stopped when the server restarted. Ask again (tce_find_ideas)',
        };
      }
      if (!r.ok) return { state: 'unknown', said: 'could not be checked' };
      const d = r.data;
      if (d.state === 'running' || d.state === 'waiting') {
        return { state: 'running', said: `is still going (${d.said || d.current_activity || 'working'})` };
      }
      if (d.state === 'failed') return { state: 'failed', said: d.said || 'stopped with an error' };
      const res = d.result || {};
      // A saved idea whose script was started: the script becomes its own job,
      // so tce_jobs says when it is ready like any other script.
      if (job.kind === 'idea' && res.saved && res.script_started && !job.script_tracked) {
        job.script_tracked = true;
        track({ kind: 'script', title: res.title || job.title, candidate_id: res.candidate_id,
          replaces_version: null, video_format: res.video_format || job.video_format });
      }
      if (job.kind === 'idea_research' && Array.isArray(res.ideas) && res.ideas.length) {
        const ideas = res.ideas.filter((t) => t.candidate_id && t.title)
          .map((t) => ({ candidate_id: t.candidate_id, title: t.title, ...videoDetails(t) }));
        if (ideas.length) return { state: 'done', ideas, idea_type: res.kind,
          said: (d.said || 'is done') + ' Open the first saved topic by id ' + shortId(ideas[0].candidate_id)
            + ' and discuss it before moving on.' };
      }
      return { state: 'done', said: d.said || 'is done', candidate_id: res.candidate_id ?? null, idea_type: res.kind };
    }
    const r = await call('GET', `/editorial/research/${job.research_id}`);
    if (!r.ok) return { state: 'unknown', said: 'could not be checked' };
    if (r.data.state === 'done') return { state: 'done', said: 'is ready', summary: r.data.summary };
    if (r.data.state === 'failed') return { state: 'failed', said: r.data.summary || 'stopped with an error' };
    return { state: 'running', said: 'is still going' };
  }

  server.tool(
    'tce_jobs',
    'What happened to the scripts, openings and research started in this call, and to a new version '
      + 'of a video made from his notes (or going back from one). Finished ones come first, so you can '
      + 'tell him "the new script for X is ready". Set new_only to hear only what finished since you '
      + 'last asked. For one-by-one code review use idea_type=build to stay with that search.',
    {
      type: 'object',
      properties: {
        new_only: { type: 'boolean', description: 'Only jobs that finished since the last check.' },
        idea_type: { type: 'string', enum: FIND_TYPES, description: 'Check only the requested idea research lane.' },
      },
    },
    async ({ new_only, idea_type }) => {
      if (!ledger.jobs.length) return reply('Nothing was started in this call.', { jobs: [] });
      const rows = [];
      for (const job of ledger.jobs) {
        if (idea_type && (job.kind !== 'idea_research' || (job.idea_type && job.idea_type !== idea_type))) continue;
        const s = await jobState(job);
        if (idea_type && (job.idea_type || s.idea_type) !== idea_type) continue;
        rows.push({ job, ...s });
      }
      if (idea_type && !rows.length) return reply(`No matching ${idea_type} search is tracked in this call.`, { jobs: [] });
      const finished = rows.filter((r) => FINISHED.has(r.state));
      const running = rows.filter((r) => !FINISHED.has(r.state));
      const fresh = finished.filter((r) => !r.job.announced);
      const shown = new_only ? fresh : [...finished, ...running];
      fresh.forEach((r) => { r.job.announced = true; });
      if (fresh.length) save();
      const jobs = rows.map((r) => ({
        kind: r.job.kind, title: r.job.title, candidate_id: r.candidate_id || r.job.candidate_id, state: r.state,
        ...(r.job.video_format ? { video_format: r.job.video_format } : {}),
        ...(r.job.video_formats ? { video_formats: r.job.video_formats } : {}),
        ...(r.ideas ? { ideas: r.ideas } : {}),
      }));
      if (!shown.length) return reply('Nothing new has finished yet.', { jobs });
      const lines = shown.map((r) => {
        const requested = r.job.video_formats ? ' (' + lengthWords(r.job.video_formats) + ')' : videoNote(r.job);
        const head = `${JOB_WORDS[r.job.kind]} for "${r.job.title}"${requested} ${r.said}`;
        // A state sentence can end in its own full stop (a new version's status does).
        const base = /[.!?]$/.test(head) ? head : `${head}.`;
        const version = Number.isInteger(r.replaced) ? r.replaced : r.job.replaces_version;
        const replaced = r.state === 'done' && Number.isInteger(r.job.replaces_version) && Number.isInteger(version)
          ? ` It replaced version ${version}; tce_undo puts that one back.`
          : '';
        return r.summary ? `${base}${replaced} ${r.summary}` : `${base}${replaced}`;
      });
      return reply(lines.join('\n'), { jobs });
    },
  );

  // ------------------------------------------------- recorded videos and posts
  //
  // 28-Sep call: "how many videos did I record today, where does each stand,
  // read me the posts once the edit is done, and let me approve one." Read from
  // the same Library the web screen shows, so the call and the screen agree.

  /** The library, or a reply to return instead. */
  async function library() {
    const result = await call('GET', '/production/library?filter=all');
    if (!result.ok) return { stop: failure(result, 'read your recordings') };
    return { items: result.data?.items || [] };
  }

  /** One recorded video by its id or short id; never by words. */
  async function videoById(video) {
    const id = idText(video);
    if (!ID_TEXT.test(id)) {
      return { stop: reply(`A video is named by its id, not by words ("${String(video ?? '')}" is not an id). `
        + 'Find it with tce_recordings, read its title back to him, then pass its id. Nothing was done.',
        { ok: false, code: 'id_required' }) };
    }
    const lib = await library();
    if (lib.stop) return lib;
    const hits = lib.items.filter((v) => String(v.upload_id).startsWith(id));
    if (hits.length !== 1) {
      return { stop: reply(hits.length ? `More than one video starts with "${id}"; use more of its id.`
        : `No recorded video has the id "${id}". Find it with tce_recordings.`, { ok: false, code: 'unknown_video' }) };
    }
    return { video: hits[0] };
  }

  server.tool(
    'tce_recordings',
    'The videos he recorded, and where each one stands: recording now, uploading, in editing, edited and '
      + 'waiting for his review, or editing done. Use it when he asks how many videos he recorded today, '
      + 'what is being edited, or what is ready. Defaults to today (his day, Israel time); pass when "all" '
      + 'for every recording in his library. Each video comes back with its title and its id; the id is '
      + 'for tce_video_posts and tce_publish and is never read out.',
    {
      type: 'object',
      properties: {
        when: { type: 'string', enum: ['today', 'all'], description: 'today (default) or all' },
      },
    },
    async ({ when }) => {
      const lib = await library();
      if (lib.stop) return lib.stop;
      const all = when === 'all';
      const today = localDay(new Date());
      const items = lib.items.filter((v) => all || localDay(v.recorded_at) === today);
      // A take still being recorded has no library row yet: it lives on the queue.
      const queue = await call('GET', '/production/recording-queue');
      const live = queue.ok ? (queue.data?.ideas || [])
        .filter((i) => ['recording', 'finalizing'].includes(i.active_session_status)) : [];
      // 3-Oct: a video Jennifer is holding says so, with her one line (it is in detail).
      const videos = items.map((v) => ({ id: shortId(v.upload_id), title: v.title,
        stage: v.qc && v.qc.state === 'held' ? 'edited, held by Jennifer' : stageOf(v.status),
        detail: v.state_sentence || '', edited: v.status === 'edited', recorded_at: v.recorded_at,
        check: v.qc ? v.qc.line || null : null }));
      const n = videos.length;
      const head = all
        ? `There ${n === 1 ? 'is one recording' : `are ${n} recordings`} in your library.`
        : n ? `You recorded ${n === 1 ? 'one video' : `${n} videos`} today.` : 'You have not recorded a video yet today.';
      const lines = videos.slice(0, 12).map((v) => `${v.title}: ${v.stage}.`);
      if (live.length) {
        lines.push(`Still recording: ${live.map((i) => i.title).join(', ')}.`);
      }
      if (n > 12) lines.push(`And ${n - 12} more.`);
      return reply([head, ...lines].join('\n'), { count: n, when: all ? 'all' : 'today', videos,
        recording_now: live.map((i) => ({ title: i.title, session: shortId(i.active_session_id) })) });
    },
  );

  server.tool(
    'tce_video_posts',
    'The posts planned for one recorded video, platform by platform, with the words of each and whether '
      + 'it is a draft, scheduled or already posted. Use it when he asks to hear the posts for a video. '
      + 'Posts exist once editing is done. Pass the video id from tce_recordings, never words.',
    {
      type: 'object',
      properties: { video: { type: 'string', description: 'The video id or short id from tce_recordings.' } },
      required: ['video'],
    },
    async ({ video }) => {
      const found = await videoById(video);
      if (found.stop) return found.stop;
      const v = found.video;
      if (v.status !== 'edited') {
        return reply(`"${v.title}" is ${stageOf(v.status)}, so its posts are not written yet.`,
          { ok: false, code: 'not_edited', stage: stageOf(v.status) });
      }
      const result = await call('GET', `/production/uploads/${v.upload_id}/publishing`);
      if (!result.ok) return failure(result, 'read the posts');
      const posts = result.data?.platforms || [];
      const rows = (Array.isArray(posts) ? posts : []).map((p) => ({ platform: p.platform, label: p.label || p.platform,
        status: p.status, words: postWords(p.platform, p.copy) }));
      const written = rows.filter((r) => r.status !== 'none' && r.words);
      if (!written.length) return reply(`No posts are written for "${v.title}" yet.`, { video: v.upload_id, posts: rows });
      const lines = written.map((r) => `${r.label}, ${POST_STATE[r.status] || r.status}: ${clip(r.words, 600)}`);
      return reply([`The posts for "${v.title}":`, ...lines].join('\n'), { video: v.upload_id, posts: rows });
    },
  );

  server.tool(
    'tce_publish',
    'Publish ONE post of a finished video to ONE platform, now. It really posts; there is no undo. '
      + 'First call it with confirmed false: nothing goes out, and it returns exactly which post, which '
      + 'platform and the words, plus a check code. Read that back to him and ask for a spoken yes. Only '
      + 'after he says yes, call it again with confirmed true and the same check code. If the post changed '
      + 'after you read it back, it refuses and gives you the new words to read.',
    {
      type: 'object',
      properties: {
        video: { type: 'string', description: 'The video id or short id from tce_recordings.' },
        platform: { type: 'string', enum: PLATFORMS, description: 'instagram, facebook, youtube or linkedin' },
        confirmed: { type: 'boolean', description: 'True only after he said yes to the read-back.' },
        check: { type: 'string', description: 'The check code the read-back returned.' },
      },
      required: ['video', 'platform'],
    },
    async ({ video, platform, confirmed, check }) => {
      const where = String(platform || '').toLowerCase().trim();
      if (!PLATFORMS.includes(where)) {
        return reply('Which platform: Instagram, Facebook, YouTube or LinkedIn? Nothing was published.', { ok: false, code: 'platform' });
      }
      const found = await videoById(video);
      if (found.stop) return found.stop;
      const v = found.video;
      if (v.status !== 'edited') {
        return reply(`"${v.title}" is ${stageOf(v.status)}; it can be published once editing is done. Nothing was published.`,
          { ok: false, code: 'not_edited' });
      }
      const result = await call('GET', `/production/uploads/${v.upload_id}/publishing`);
      if (!result.ok) return failure(result, 'read the post');
      const rows = result.data?.platforms || [];
      const post = (Array.isArray(rows) ? rows : []).find((p) => p.platform === where);
      const words = post ? postWords(where, post.copy) : '';
      const label = post?.label || where;
      if (!post || post.status === 'none' || !words) {
        return reply(`There is no ${label} post written for "${v.title}". Nothing was published.`, { ok: false, code: 'no_post' });
      }
      if (['posting', 'posted', 'scheduled', 'revising'].includes(post.status)) {
        return reply(`The ${label} post for "${v.title}" is already ${POST_STATE[post.status] || post.status}. Nothing was published.`,
          { ok: false, code: 'not_draft', status: post.status });
      }
      const code = createHash('sha256').update(JSON.stringify(post.copy || {})).digest('hex').slice(0, 12);
      const readBack = `Publish the ${label} post for "${v.title}" now. It says: "${clip(words, 900)}"`;
      if (!confirmed) {
        return reply(`Read this back to him and ask for a clear yes: ${readBack}. `
          + `Nothing goes out until you call tce_publish again with confirmed true and check ${code}.`,
        { ok: false, code: 'read_back', check: code, video: v.upload_id, platform: where, published: false });
      }
      if (String(check || '').trim() !== code) {
        return reply(`The ${label} post is not the one you read back (it changed, or no check code was given). `
          + `Read him the post as it is now and ask again: ${readBack}. Nothing was published.`,
        { ok: false, code: 'changed', check: code, published: false });
      }
      const sent = await call('POST', `/production/uploads/${v.upload_id}/publishing/publish`, { platforms: [where] });
      if (!sent.ok) return spokenError(sent, `publish the ${label} post`);
      return reply(`Publishing the ${label} post for "${v.title}" now. tce_video_posts will say when it is live.`,
        { published: true, video: v.upload_id, platform: where });
    },
  );
}

const PLATFORMS = ['instagram', 'facebook', 'youtube', 'linkedin'];
const POST_STATE = { draft: 'a draft', posting: 'going out now', scheduled: 'scheduled', posted: 'posted',
  failed: 'failed to post', revising: 'being rewritten', none: 'not written' };

/** The library's status in his words. */
export function stageOf(status) {
  if (status === 'uploaded') return 'uploading';
  // 3-Oct: 'checking' is Jennifer's check of a finished render (it may re-render once).
  if (['transcribing', 'transcribed', 'proofreading', 'planned', 'rendering', 'checking'].includes(status)) return 'in editing';
  if (status === 'needs_review') return 'edited, waiting for your review';
  if (status === 'edited') return 'editing done';
  if (['failed', 'interrupted', 'unavailable'].includes(status)) return 'stopped with a problem';
  return String(status || 'unknown');
}

/** The words of a post, whatever the platform keeps them in. */
export function postWords(platform, copy) {
  const c = copy || {};
  if (platform === 'instagram') return String(c.caption || '').trim();
  if (platform === 'youtube') return [c.title, c.description].filter(Boolean).join('. ').trim();
  if (platform === 'linkedin') {
    const tags = Array.isArray(c.hashtags) ? c.hashtags.join(' ') : String(c.hashtags || '');
    return [c.message, tags].filter(Boolean).join(' ').trim();
  }
  return String(c.message || c.caption || '').trim();
}

/** His calendar day (Israel), for a UTC timestamp the server may send without a zone. */
export function localDay(value) {
  if (!value) return '';
  const text = value instanceof Date ? value.toISOString() : String(value);
  const at = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text}Z`);
  if (Number.isNaN(at.getTime())) return '';
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Jerusalem', year: 'numeric', month: '2-digit', day: '2-digit' }).format(at);
}

function clip(text, max) {
  const t = String(text || '').replace(/\s+/g, ' ').trim();
  return t.length > max ? `${t.slice(0, max - 1)}...` : t;
}
