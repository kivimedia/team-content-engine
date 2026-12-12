#!/bin/bash
# Put the TCE call seat (deploy/voice-seat) where the voice service reads it.
#
# 27-Sep: the repo's seat allowed 15 tools, the live seat 13. tce_find_ideas and
# tce_new_idea were built, tested and deployed, but no step ever copied the seat,
# so on a real call TCE said "I can't run that here" when Ziv asked for new topics.
# deploy-restart.sh runs this on every deploy; it is safe to run any time.
#
# 1-Oct (talk to the editor): the seat's contexts are synced too, or the "video"
# context never reaches the box and the same drift happens again. The repo's
# tce.json owns every context kind it names (default, week, topic, video); a kind
# only the live seat has is kept and named, never deleted.
#
# A seat the voice service refuses is dropped from the file whole, and then every
# TCE call fails. So the new seat is checked first, by the same rules the service
# applies (KM BOT bin/kmbot-voice-seats.mjs validateSeat), and then by that module
# itself when it is on this box. Nothing is written unless both pass, and the live
# file is replaced in one rename, with a dated copy of the old one kept beside it.
#
# 1-Oct final review: the "video" context is what lets the notes sheet open a call.
# Before KM BOT's voice client has the call's own mute and quiet (K1), that call
# would be unmuted, greet over the video and hear everything. So "video" goes in
# only when /opt/kmbot/web/voice-client.js on this box has them; until then the
# box's contexts are kept and the reason is printed. (The sheet checks too.)
#
# 29-Oct (Connie): a client's own seat, deploy/voice-seat/tce-<client>.json with its
# brief beside it, is synced the same way after the tce seat. Its entry on the box
# (its MCP signs in to TCE as the client) is set up once by hand; until it is there,
# the client seat is skipped and named, never created by a deploy.
#
# 23-Nov (wait-less F13): a seat's "readAhead" (the read tool a call opened on the week,
# a topic or a video reads while it is being set up) is carried the way KM BOT's
# bin/kmbot-deploy-tce.sh carries it: when the repo seat names one it replaces the box's
# whole, and when it names none the box's is left exactly as it is. An entry KM BOT's
# loader would leave out is refused, so nothing is written; an entry whose screen waits
# (the video context, above) waits with it.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
SEATS=/etc/kmbot/voice-seats.json
KMBOT_SEATS_JS=/opt/kmbot/bin/kmbot-voice-seats.mjs
VOICE_CLIENT_JS=/opt/kmbot/web/voice-client.js

if [ ! -f "$SEATS" ]; then
  echo "[voice-seat] no $SEATS on this box; nothing to install"
  exit 0
fi

stamp=$(date -u +%Y%m%dT%H%M%SZ)

# sync_seat <seat id> <repo seat json> <repo brief> <box brief>
sync_seat() {
local id="$1" repo_json="$2" brief_src="$3" BRIEF="$4"
local cand="$SEATS.candidate-$stamp-$id"

# Exit 0: a new seat file is written to the candidate path. 3: already current,
# nothing written. 2: refused, nothing written. 4: a client seat not on this box yet,
# skipped. tests/unit/test_mcp_voice_tools.py
# runs this exact block against copies of the live file.
set +e
sudo python3 - "$SEATS" "$repo_json" "$cand" "$VOICE_CLIENT_JS" "$id" <<'PY'
import json
import os
import re
import sys

# The voice service's rules for a seat's tools and contexts (KM BOT
# bin/kmbot-voice-seats.mjs, validateSeat).
KIND = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
TOOL = re.compile(r"^mcp__([a-z][a-z0-9_]{0,31})__([A-Za-z0-9_-]{1,64})$")
MAX_TOOLS = 64
MAX_TEXT = 2000
# And for its read-ahead (readAheadOf and readAheadArgsWhy there; at most 16 kinds as
# KM BOT bin/kmbot-deploy-tce.sh carries it). Named by position, never by value: a
# value in the wrong slot can be a pasted key.
ARG = re.compile(r"[a-z][a-z0-9_]{0,31}")
CTL = re.compile(r"[\x00-\x1f\x7f]")
MAX_READ_AHEAD = 16
MAX_ARGS = 8


def problems(entry, tools, contexts):
    out = []
    if not isinstance(tools, list) or len(tools) > MAX_TOOLS:
        out.append(f"allowedTools must be a list of at most {MAX_TOOLS}")
        tools = []
    servers = entry.get("mcpServers") or {}
    for n, tool in enumerate(tools, 1):
        m = TOOL.match(tool) if isinstance(tool, str) else None
        if not m:
            out.append(f"allowedTools entry {n} is not an mcp__<server>__<tool> name")
        elif m.group(1) not in servers:
            out.append(f"allowedTools entry {n} names a server the live seat does not define")
    if not isinstance(contexts, dict):
        out.append("contexts must be an object of kinds")
        return out
    for kind, text in contexts.items():
        if not (kind == "default" or KIND.match(kind)):
            out.append(f"context {kind!r} has a kind that is not a short lowercase word")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            out.append(f"context {kind!r} must be text of at most {MAX_TEXT} characters")
    return out


def args_problem(args):
    if args is None:
        return ""
    if not isinstance(args, dict):
        return "has args that are not an object"
    if len(args) > MAX_ARGS:
        return f"has more than {MAX_ARGS} args"
    for key, value in args.items():
        if not ARG.fullmatch(key):
            return "has an arg name that is not a short word"
        if (
            not isinstance(value, str)
            or not value
            or len(value) > 200
            or CTL.search(value)
            or re.search(r"[{}]", value.replace("{id}", ""))
        ):
            return "has an arg that is not short text (with {id} for the call's id)"
    return ""


def read_ahead_problems(read_ahead, tools, kinds):
    if not isinstance(read_ahead, dict) or len(read_ahead) > MAX_READ_AHEAD:
        return [f"readAhead must be an object of at most {MAX_READ_AHEAD} kinds"]
    tools = tools if isinstance(tools, list) else []
    out = []
    for n, (kind, spec) in enumerate(read_ahead.items(), 1):
        entry = f"readAhead entry {n}"
        if not (kind == "default" or KIND.fullmatch(kind)):
            out.append(f"{entry} has a kind that is not a short lowercase word")
        elif kind not in kinds:
            out.append(f"{entry} names a kind the seat has no context for")
        elif not isinstance(spec, dict):
            out.append(f"{entry} must be an object")
        elif not isinstance(spec.get("tool"), str) or spec["tool"] not in tools:
            out.append(f"{entry} names a tool that is not in the seat's allowedTools")
        else:
            why = args_problem(spec.get("args"))
            if why:
                out.append(f"{entry} {why}")
    return out


def voice_client_has_k1(path):
    """KM BOT's voice client on this box gives a call its own mute and quiet, and
    starts it muted (K1). Without them a notes sheet's call is open and greets."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    return (
        "startMuted" in text
        and re.search(r"^\s*mute: function", text, re.M) is not None
        and re.search(r"^\s*quiet: function", text, re.M) is not None
    )


seats_path, repo_path, out_path = sys.argv[1:4]
voice_client = sys.argv[4] if len(sys.argv) > 4 else None
seat_id = sys.argv[5] if len(sys.argv) > 5 else "tce"
TAG = "[voice-seat]" if seat_id == "tce" else f"[voice-seat {seat_id}]"
with open(seats_path) as f:
    seats = json.load(f)
with open(repo_path) as f:
    repo = json.load(f)
listed = seats if isinstance(seats, list) else (seats or {}).get("seats") or []
entry = next((s for s in listed if isinstance(s, dict) and s.get("id") == seat_id), None)
if entry is None:
    if seat_id != "tce":
        print(f"{TAG} not on this box yet (its entry and login are set up once by hand); skipped")
        sys.exit(4)
    print("[voice-seat] REFUSED, nothing written: the seat file has no tce seat")
    sys.exit(2)
want_tools = repo.get("allowedTools")
want_ctx = dict(repo.get("contexts") or {})
if voice_client is not None and "video" in want_ctx and not voice_client_has_k1(voice_client):
    del want_ctx["video"]
    print(
        f"[voice-seat] the video context waits: {voice_client} on this box has no mute and quiet "
        "for the call (KM BOT K1), so a notes sheet would open an unmuted call that greets over the "
        "video. Deploy KM BOT first; the box's own contexts are kept."
    )
bad = problems(entry, want_tools, want_ctx)
# None: the repo seat names no read-ahead, and the box's is left as it is.
want_ra = repo.get("readAhead")
if want_ra is not None:
    # Checked against every kind the seat will declare, before a context waits (above).
    kinds = set()
    for ctx in (entry.get("contexts"), repo.get("contexts")):
        if isinstance(ctx, dict):
            kinds.update(ctx)
    bad += read_ahead_problems(want_ra, want_tools, kinds)
if bad:
    for why in bad:
        print(f"{TAG} REFUSED, nothing written: {why}")
    sys.exit(2)

before_tools = entry.get("allowedTools") or []
before_ctx = entry.get("contexts") or {}
merged = dict(before_ctx)
merged.update(want_ctx)
before_ra = entry.get("readAhead")
ra = before_ra
if want_ra is not None:
    # A screen whose context waits reads nothing ahead until its context goes in.
    ra = {kind: spec for kind, spec in want_ra.items() if kind in merged}
    waiting = sorted(set(want_ra) - set(ra))
    if waiting:
        print(f"{TAG} the read-ahead for {waiting} waits with its context")
if before_tools == want_tools and merged == before_ctx and ra == before_ra:
    print(f"{TAG} tools ({len(want_tools)}) and contexts ({', '.join(merged)}) already current")
    sys.exit(3)

entry["allowedTools"] = want_tools
entry["contexts"] = merged
if want_ra is not None:
    entry["readAhead"] = ra
with open(out_path, "w") as f:
    json.dump(seats, f, indent=2)
os.chmod(out_path, 0o644)

if before_tools == want_tools:
    print(f"{TAG} tools already current ({len(want_tools)})")
else:
    added = sorted(set(want_tools) - set(before_tools))
    removed = sorted(set(before_tools) - set(want_tools))
    print(f"{TAG} tools {len(before_tools)} -> {len(want_tools)}; added {added}; removed {removed}")
new = sorted(set(want_ctx) - set(before_ctx))
changed = sorted(k for k in want_ctx if k in before_ctx and before_ctx[k] != want_ctx[k])
kept = sorted(set(before_ctx) - set(want_ctx))
print(f"{TAG} contexts: added {new}; changed {changed}; kept as they are on this box {kept}")
if want_ra is not None:
    old_ra = before_ra if isinstance(before_ra, dict) else {}
    if ra == before_ra:
        print(f"{TAG} read ahead already current ({', '.join(ra) or 'none'})")
    else:
        added = sorted(set(ra) - set(old_ra))
        moved = sorted(k for k in ra if k in old_ra and old_ra[k] != ra[k])
        gone = sorted(set(old_ra) - set(ra))
        print(f"{TAG} read ahead: added {added}; changed {moved}; removed {gone}")
sys.exit(0)
PY
rc=$?
set -e

# The voice service's own check, run on the candidate before it goes live. Exit 2
# means it would refuse the seat; anything else but 0 means it could not run here.
NODE_CHECK='
import fs from "node:fs";
import { pathToFileURL } from "node:url";
const [, mod, file, id = "tce"] = process.argv;
let seats;
try { seats = await import(pathToFileURL(mod).href); }
catch (e) { console.log(`could not load it: ${e.message}`); process.exit(4); }
const loaded = seats.loadSeats(file);
const seat = loaded.seats.get(id);
if (!seat) { console.log(`it would leave out the ${id} seat: ${loaded.errors.join("; ") || "no reason given"}`); process.exit(2); }
const doc = JSON.parse(fs.readFileSync(file, "utf8"));
const raw = (Array.isArray(doc) ? doc : doc.seats).find((s) => s && s.id === id);
const missing = Object.keys(raw.contexts || {}).filter((k) => !Object.hasOwn(seat.contexts, k));
if (missing.length) { console.log(`it would leave out the contexts ${missing.join(", ")}`); process.exit(2); }
// A KM BOT from before read-ahead keeps no seat.readAhead: its calls read nothing ahead.
const ahead = seat.readAhead && typeof seat.readAhead === "object" ? seat.readAhead : null;
const wanted = raw.readAhead && typeof raw.readAhead === "object" ? Object.keys(raw.readAhead) : [];
const dropped = ahead ? wanted.filter((k) => !Object.hasOwn(ahead, k)) : [];
if (dropped.length) { console.log(`it would leave out the read-ahead for ${dropped.join(", ")}`); process.exit(2); }
const reads = ahead ? Object.keys(ahead).join(", ") || "nothing" : "nothing (this KM BOT has no read-ahead)";
console.log(`it loads the ${id} seat with ${seat.allowedTools.length} tools and the contexts ${Object.keys(seat.contexts).join(", ")}, and reads ahead ${reads}`);
'

if [ "$rc" -eq 4 ]; then
  return 0
elif [ "$rc" -eq 3 ]; then
  :
elif [ "$rc" -ne 0 ]; then
  sudo rm -f "$cand"
  echo "[voice-seat] the seat was NOT changed; the live one is untouched"
  return 1
else
  if [ -f "$KMBOT_SEATS_JS" ] && command -v node >/dev/null 2>&1; then
    set +e
    verdict=$(node --input-type=module -e "$NODE_CHECK" "$KMBOT_SEATS_JS" "$cand" "$id" 2>&1)
    vrc=$?
    set -e
    if [ "$vrc" -eq 0 ]; then
      echo "[voice-seat] the voice service's own check passed: $verdict"
    elif [ "$vrc" -eq 2 ]; then
      sudo rm -f "$cand"
      echo "[voice-seat] REFUSED by the voice service's own check, nothing written: $verdict"
      echo "[voice-seat] the seat was NOT changed; the live one is untouched"
      return 1
    else
      echo "[voice-seat] the voice service's own check could not run ($verdict); the repo's checks passed"
    fi
  else
    echo "[voice-seat] no $KMBOT_SEATS_JS on this box to check against; the repo's checks passed"
  fi
  sudo cp -p "$SEATS" "$SEATS.bak-$stamp"
  sudo mv -f "$cand" "$SEATS"
  echo "[voice-seat] installed; the previous seat file is $SEATS.bak-$stamp"
fi

if ! sudo cmp -s "$brief_src" "$BRIEF"; then
  if [ -f "$BRIEF" ]; then sudo cp -p "$BRIEF" "$BRIEF.bak-$stamp"; fi
  sudo install -m 644 -o ziv -g ziv "$brief_src" "$BRIEF"
  echo "[voice-seat] $id brief updated"
else
  echo "[voice-seat] $id brief already current"
fi
}

sync_seat tce "$REPO/deploy/voice-seat/tce.json" "$REPO/deploy/voice-seat/tce-brief.md" /etc/kmbot/seats/tce-brief.md
# Keep the creative pilot separate. KM Bot opts into it only on the owner's
# week and topic screens. Shared briefs and every client seat stay unchanged.
studio_src="$REPO/deploy/voice-seat/tce-studio.md"
studio_dest=/etc/kmbot/seats/tce-studio.md
if ! sudo cmp -s "$studio_src" "$studio_dest"; then
  if [ -f "$studio_dest" ]; then sudo cp -p "$studio_dest" "$studio_dest.bak-$stamp"; fi
  sudo install -m 644 -o ziv -g ziv "$studio_src" "$studio_dest.next-$stamp"
  sudo mv -f "$studio_dest.next-$stamp" "$studio_dest"
  echo "[voice-seat] owner creative brief updated"
fi
for client_json in "$REPO"/deploy/voice-seat/tce-*.json; do
  [ -f "$client_json" ] || continue
  client_id=$(basename "$client_json" .json)
  sync_seat "$client_id" "$client_json" "${client_json%.json}-brief.md" "/etc/kmbot/seats/$client_id-brief.md"
done
# The voice service re-reads the seats on every call: no restart needed.
