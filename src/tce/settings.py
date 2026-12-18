"""Application settings loaded from environment variables."""

import tempfile
from decimal import Decimal
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_TMPDIR = Path(tempfile.gettempdir())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TCE_", env_file=".env", hide_input_in_errors=True)

    # Database
    database_url: str = "postgresql+asyncpg://tce:tce@localhost:5432/tce"

    # Anthropic
    anthropic_api_key: SecretStr = SecretStr("")

    # Model tiers (per PRD Section 37)
    default_model: str = "claude-sonnet-5"
    opus_model: str = "claude-opus-5-5"
    haiku_model: str = "claude-haiku-4-5-20251001"
    script_model: str = "claude-sonnet-5"  # Model for ScriptAgent narration

    # Budget controls (per PRD Section 36.5)
    daily_budget_usd: Decimal = Decimal("40.00")
    monthly_budget_usd: Decimal = Decimal("800.00")

    # fal.ai
    fal_api_key: str = ""

    # Image generation provider/model
    # Default routes to OpenAI's gpt-image-2; fal.ai is the fallback for
    # photoreal/cinematic prompts the creative_director flags as fal_ai.
    default_image_model: str = "gpt-image-2.5-sunburst"

    # Local disk fallback when S3 isn't configured. OpenAI returns b64 by
    # default; we write it here and serve via /api/v1/images/<file> so the
    # database stays clean and the dashboard doesn't ship megabytes of
    # base64 inline.
    image_storage_dir: str = str(_TMPDIR / "tce-images")
    image_public_base: str = (
        ""  # If set (e.g. "https://tce.example.com"), prefixed; otherwise relative URL.
    )

    # Logging
    log_level: str = "INFO"

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    # Pipeline
    max_pipeline_concurrency: int = 5

    # Web search (GAP-01)
    search_api_key: str = ""

    # YouTube Data API v3 â€” viral video demand signals for trend_scout.
    # Quota: 10000 units/day default, search costs 100 units, videos.list 1 unit.
    # A typical trend_scout run uses ~600 units (6 queries Ã— 100), so daily budget
    # caps to roughly 16 runs/day. trend_scout fetches gracefully degrade when
    # this is unset or quota-exceeded.
    youtube_api_key: str = ""
    # When youtube_api_key is unset, the trending video studio reads a key from the
    # first of these files that holds TCE_YOUTUBE_API_KEY or YOUTUBE_API_KEY (T-25711):
    # a key of TCE's own pasted in the app, then the owner's Karaoke Madness key (same
    # owner, same YouTube Data API). Read on each lookup, so no restart is needed.
    youtube_key_files: str = "/opt/kmbot-secrets/tce-youtube.env,/home/ziv/karaoke-madness/.env"

    # S3-compatible storage (GAP-04)
    s3_endpoint: str = ""
    s3_bucket: str = "tce-assets"
    s3_access_key: str = ""
    s3_secret_key: str = ""

    # Social platform tokens (GAP-03)
    facebook_page_token: str = ""
    facebook_verify_token: str = "tce_webhook_verify"
    linkedin_access_token: str = ""

    # Notifications (GAP-09)
    resend_api_key: str = ""
    slack_webhook_url: str = ""
    notification_email: str = ""

    # Per-agent cost cap (GAP-14)
    per_agent_daily_cap_usd: Decimal = Decimal("10.00")

    # Video rendering (Remotion)
    remotion_project_path: str = ""  # Auto-detected from repo root if empty
    video_output_dir: str = str(_TMPDIR / "tce-video")
    video_default_codec: str = "h264"
    video_max_render_seconds: int = 120

    # Audio / Narration (word timings for alignment)
    openai_api_key: str = ""
    # Who times the words of a recorded narration: "deepgram" or "openai" (whisper-1,
    # which OpenAI retires on 26-Feb-2027). Deepgram since 27-Oct-2026: on a reading
    # timed with both (POST /api/v1/narration/word-timings/compare) whisper-1 ended two
    # sentences up to a second before the speaker did. TCE_WORD_TIMINGS_PROVIDER=openai
    # puts the old engine back.
    word_timings_provider: str = "deepgram"
    deepgram_api_key: SecretStr = SecretStr("")
    deepgram_model: str = "nova-3"

    # OpenAI images through the ChatGPT-plan proxy (codex-image-proxy, 18-Oct-26).
    # Set TCE_IMAGE_SUB_URL=http://127.0.0.1:8962 + TCE_IMAGE_SUB_KEY to bill the plan;
    # the proxy falls back to api.openai.com only with our own Bearer key. Empty = off.
    image_sub_url: str = ""
    image_sub_key: str = ""
    image_sub_caller: str = "team-content-engine"
    audio_upload_dir: str = str(_TMPDIR / "tce-audio")

    # ElevenLabs TTS (voiceover generation)
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""  # Default voice ID for narrations
    elevenlabs_model: str = "eleven_multilingual_v2"
    # T-29310 (Ziv, 15-Dec-2026): the interviewer's voice a trend edit adds before each round
    # of good, better, best. A stock voice already used on this account (the book's); a few
    # short questions per video, each made once and kept beside the recording. Empty = no voice.
    interviewer_voice_id: str = "pNInz6obpgDQGcFmaJgB"
    interviewer_max_chars: int = 160  # one question; a longer one is left out, never bought

    # Multi-tenancy / service auth
    service_key: str = ""  # Shared secret for km-worker -> TCE calls

    # Repo-based content (Start From Repo feature)
    # Unconfigured portfolio workers use metadata-only proof for private repositories.
    github_metadata_only_repo_ids: str | None = None
    portfolio_enabled: bool = True  # also read by the installed cron wrapper
    github_pat: str = ""  # Personal access token for private repos + higher rate limits
    repo_cache_dir: str = str(_TMPDIR / "tce-repo-cache")
    repo_brief_ttl_hours: int = 6  # How long a cached RepoBrief survives before re-fetch
    repo_commit_window_days: int = 30  # How far back repo_scout looks for commits

    # CutSense VPS HTTP shim (weekly walking-video pipeline)
    cutsense_api_url: str = "http://localhost:8300"
    cutsense_service_key: str = ""  # Matches CUTSENSE_SERVICE_KEY on VPS; empty = no auth

    # Feature flags
    weekly_walking_pipeline: bool = False  # TCE_WEEKLY_WALKING_PIPELINE=1 to enable

    # The third lane ("News that excites Ziv"). Off by default and shipped off:
    # with this false nothing fetches a feed, nothing builds an anchor index and
    # the selector sees no news moments, so turning it off is the whole rollback.
    # The daily-news schedule ships disabled separately.
    news_lane: bool = False  # TCE_NEWS_LANE=1 to enable

    # Recurring generation schedules. Off by default so a restart can never spend.
    scheduler_enabled: bool = False

    # Content-run schedule ownership. The VPS cron calls
    # POST /api/v1/content-runs/schedule/tick (scripts/tce-schedule-tick.sh) and
    # is the only owner of occurrence creation. The in-process poller exists for
    # a box with no cron and is OFF by default: two owners are one too many.
    content_run_poller: bool = False  # TCE_CONTENT_RUN_POLLER=1 to enable

    # Read by start.sh (uvicorn --host). Declared so .env validation accepts it.
    bind_host: str = "127.0.0.1"

    # Subscription-only LLM policy. "subscription" is the only accepted value;
    # anything else fails closed. Jobs run on a Claude Code worker, never a metered API.
    llm_provider: str = "subscription"
    llm_job_wait_timeout_s: float = 900.0
    llm_job_lease_seconds: int = 600

    # Private evidence / editorial / production routes (see api/private_access.py)
    private_access_key: SecretStr = SecretStr("")
    editor_default_workspace_id: str = ""
    # The seeded, fictional demo creator pilots the studios before clients opt in.
    trend_pilots: str = "{}"  # Public queries for explicitly enabled studio pilots only.
    studio_pilot_workspaces: str = "6e9faea3-412b-4839-90e7-77b67f654808"
    # Internal team test workspaces that may use the owner's story recorder, each in its own
    # store (comma list; a scoped login also needs its workspace on studio_pilot_workspaces to
    # pass the fence). Empty = owner only, as before. Never a client workspace.
    story_test_workspaces: str = ""
    # A client's own login (comma list of <editor key>:<workspace uuid>). The proxy
    # injects that key for that client's Basic Auth user; the key is bound to its
    # one workspace and fenced off every other route (api/private_access.py).
    # Empty = no client logins, every request behaves exactly as before.
    editor_workspace_keys: SecretStr = SecretStr("")
    # Owner workspaces (comma list). A profile pick with no workspace context reads
    # only these and NULL-workspace rows, never a client workspace. Empty = the
    # editor default workspace plus the original owner workspace.
    owner_workspace_ids: str = ""
    # Per-workspace content language (comma list of <workspace uuid>:<code>), e.g.
    # TCE_WORKSPACE_LANGUAGES=40c0f179-7d5e-4397-b4de-b0b2f3e96fc2:he. A workspace not
    # listed is "en" and behaves exactly as before. Only "he" changes anything today.
    workspace_languages: str = ""
    # 9-Dec (IH4U, T-14573): names and brand words the recogniser listens for, per
    # workspace (<workspace uuid>:<words>;<workspace uuid>:<words>), e.g.
    # TCE_ASR_HINT_WORDS=9e22bd8d-...:Malki Joanne IH4U. Sent as faster-whisper hotwords
    # with every recording of that workspace. A workspace not listed is asked as before.
    asr_hint_words: str = ""
    # Per-workspace idea lanes (comma list of <workspace uuid>:<profile>), e.g.
    # TCE_WORKSPACE_LANE_PROFILES=40c0f179-7d5e-4397-b4de-b0b2f3e96fc2:performer.
    # A workspace not listed keeps the owner selector exactly as before.
    workspace_lane_profiles: str = ""
    # A client login's own voice call (comma list of <workspace uuid>:<KM BOT seat id>),
    # e.g. TCE_CLIENT_VOICE_SEATS=<connie's workspace>:tce-connie. Its pages show every
    # Talk button and open that seat, which reads only that workspace (its MCP signs in
    # as the client). A workspace not listed keeps no mic, exactly as before.
    client_voice_seats: str = ""
    # 7-Dec (T-28066, The Integral Approach): one login for two people. Groups of
    # client workspaces whose pages show a person switch at the top, separated by ";",
    # each a comma list of <slug>:<Label>:<workspace uuid>, e.g.
    # TCE_PERSON_SWITCH_GROUPS=leor:Leor:<uuid>,faye:Faye:<uuid>. The switch only sets a
    # cookie (tce_person=<slug>); the proxy maps that cookie to the person's own scoped
    # key, so every key stays fenced to its one workspace. It is drawn only when the
    # proxy also sends X-TCE-Person-Switch: on. Empty = no switch anywhere, as before.
    person_switch_groups: str = ""
    # 8-Dec (T-28067, The Integral Approach): client workspaces (comma list of uuids) whose
    # Settings show "Connect Hootsuite". The owner of the Hootsuite account signs in once;
    # the connection serves every person in the workspace's person-switch group. A
    # workspace not listed sees nothing of it, exactly as before.
    hootsuite_workspaces: str = ""
    # 9-Dec (T-28067, design review point 7): one line per post that did not go into a
    # client's Hootsuite, and once when Hootsuite stops accepting the connection, goes to
    # the account's KM BOT agent through the fleet's own send command (never a QA tester).
    # A command that is empty or not on this machine sends nothing.
    hootsuite_alert_command: str = "/opt/kmbot/bin/kmbot-send.sh"
    hootsuite_alert_agent: str = "dev"
    # Read by scripts/tce-schedule-tick.sh (comma list); declared so the API accepts the .env line.
    schedule_workspaces: str = ""
    # Per-workspace aside names (comma list of <workspace uuid>:Name|Name), the people or
    # pets a client talks to off camera, e.g. his dog. Owner workspaces keep
    # production_aside_names. A client workspace not listed has none.
    workspace_aside_names: str = ""

    # Web push. Absent keys simply mean no notifications are sent; nothing else
    # in the app depends on them, and the reconciler stays asleep.
    vapid_public_key: str = ""
    vapid_private_key: SecretStr = SecretStr("")
    vapid_subject: str = "mailto:ziv@kivimedia.co"

    # Evidence intake
    fathom_api_key: SecretStr = SecretStr("")
    fathom_api_base: str = "https://api.fathom.ai/external/v1"
    evidence_repo_cache_dir: str = str(_TMPDIR / "tce-evidence-repos")
    evidence_upload_dir: str = str(_TMPDIR / "tce-recordings")
    # Sources extracted at once. Each waits on one queued subscription job, so this
    # only helps when that many workers are leasing; extra jobs simply stay queued.
    evidence_extract_concurrency: int = 3

    # Recording and production (package 4). Every step here is local or free.
    production_max_upload_bytes: int = 4_000_000_000
    production_allowed_media_types: str = (
        "video/mp4,video/quicktime,video/webm,video/x-m4v,audio/mpeg,audio/mp4,"
        "audio/x-m4a,audio/m4a,audio/wav,audio/x-wav,audio/webm,audio/ogg"
    )
    # Self-hosted faster-whisper worker (ws://127.0.0.1:8765/transcribe on the VPS).
    # Empty = transcription shows as unavailable. No paid transcription fallback.
    production_transcribe_ws_url: str = ""
    production_transcribe_language: str = ""  # empty = auto-detect
    # 29-Oct (Connie: "dont cut out her laughs!"): the laugh detector's own Python and its
    # model checkout, both built by scripts/setup-laughs.sh. Empty = no laugh check, and
    # pauses are cut exactly as before.
    production_laugh_python: str = ""
    production_laugh_dir: str = ""
    production_pause_threshold_s: float = 1.2
    # 10-Nov: the per-video Pill or Creatorz style. Which workspaces see the choice (comma list
    # of workspace ids, or "*"); empty = nobody, and every video renders as Pill. The music beds
    # live on the server, not in this public repo; no folder means no music.
    production_creatorz_workspaces: str = ""
    production_creatorz_beds_dir: str = ""
    # Its own venv (numpy, Pillow, OpenCV, rembg, python-bidi), like the laugh detector's, so
    # rembg's dependencies can never move what TCE imports. Empty: this Python.
    production_creatorz_python: str = ""
    production_creatorz_timeout_s: float = 3600.0
    # 18-Nov: new backgrounds for a walking video (Creatorz style only). A PAID video model
    # redraws every other scene so the speaker walks through other parts of their village.
    # Off for every video until its owner switches it on, and offered only where it can
    # work: this folder holds a set of looks per workspace (<dir>/<workspace id>/looks.json
    # and its stills) and the key is set. No folder or no key: nobody sees the switch.
    production_backdrop_dir: str = ""
    production_backdrop_key: str = ""
    production_backdrop_model: str = "gemini-omni-1.2-flash"
    production_backdrop_judge_model: str = "gemini-flash-latest"
    production_backdrop_resolution: str = "1080p"
    # Dollars: the most one render may spend, and the most all renders may spend in 24 hours.
    production_backdrop_max_usd: float = 8.0
    production_backdrop_day_usd: float = 25.0
    # 23-Nov (wait-less F12): scenes redrawn at once (at most 3; 1 = one at a time). The
    # limits above hold the same either way: each try books its cost under one lock first.
    production_backdrop_parallel: int = 3
    production_backdrop_timeout_s: float = 1800.0
    # 25-Sep: a finished session edits itself and editing requests run themselves,
    # on the subscription worker. Off = the old click-each-step flow.
    production_auto_edit: bool = True
    # 12-Oct: "Record without a script". Owner first: a client workspace gets the button
    # only when this is on, which waits for Ziv's own go.
    production_solo_for_clients: bool = False
    # 9-Nov (T-19730): the book app. The manuscript imported on first open; the voice
    # that reads it (a stock ElevenLabs voice until he picks his own); how many
    # characters of new narration may be bought before he is asked again. 0 = none: the
    # page reads with the device's own voice, which costs nothing. Narration already
    # bought is cached and replayed free. The call seat he talks to when he pauses.
    # 9-Nov 21:14 Israel: Ziv approved the paid voice for chapter one (6,655 characters),
    # so 6,700 may be bought in all; reading more waits for his next yes.
    # 30-Nov (T-19730): the 10-Nov voice samples used 1,237 of it, so chapter one stopped at
    # paragraph 37 of 44; 7,900 finishes it (1,313 more). Ships only on his money yes.
    book_source_path: str = "/opt/kmbot-files/doni/book/book2-the-other-half.txt"
    book_voice_id: str = "pNInz6obpgDQGcFmaJgB"
    # 10-Nov-2026 (T-19955): the Book's own model; empty reads with elevenlabs_model. Ziv's
    # voice pick (POST /book/voice) overrides both without a release.
    book_tts_model: str = ""
    book_tts_char_budget: int = 7900
    book_editor_seat: str = "tce"
    # 9-Nov (T-19824): the book editor's own record is the one source of truth (the
    # newest chNN-vM.md per entry, his Approve written back into it). Chapters up to
    # book_written_through are the ones he wrote himself, folded below the new episodes.
    book_editor_record: str = "/opt/kmbot-files/book-editor/book2/chapters.json"
    book_written_through: int = 11
    # 12-Nov-2026 (T-20758): the layouts drawn up for the new chapters before the editor's
    # record carries its own. A layout in the record always wins over this file.
    book_layout_seed: str = "/opt/kmbot-files/doni/book/book2-layouts-v1.json"
    # 23-Nov (wait-less B10): his write ask, layout note or layout approval wakes the book
    # editor in KM BOT at once, through KM BOT's own fleet mail command on this box (the
    # message lands in the agent's inbox; KM BOT starts its turn). Empty = no wake. Taps on
    # the same chapter and the same word inside book_editor_wake_gap_s send one wake.
    book_editor_wake: str = "/opt/kmbot/bin/kmbot-send.sh"
    book_editor_agent: str = "book-editor"
    book_editor_wake_gap_s: float = 120.0
    # 28-Sep: his dogs. A short line with their name in it is talk to them, not to the
    # viewer, and is cut ("If I call my dogs maple, rain ... that needs to be edited out").
    production_aside_names: str = "Maple,Rain"
    # How long a late editor review is still waited for after the edit rendered without it.
    production_review_wait_h: float = 12.0
    # 3-Oct: Jennifer checks every edit after it renders (pauses, leftover asides, every
    # word heard, captions, loudness). "fix" = she fixes what a cut can fix with one
    # re-render and holds what she cannot; "report" = she only measures and says;
    # "off" = no check. A pause longer than production_pause_threshold_s is a gap.
    production_qc: str = "fix"
    # How long her check waits for the subscription worker to read the words for
    # leftover asides before it goes on without that reading (and says so on the card).
    production_qc_asides_wait_s: float = 600.0
    # Transcribe the finished video again on the local recogniser, to find words that
    # cannot be heard. Off = she relies on the level reading at each cut.
    production_qc_listen: bool = True
    # A note of his that was applied becomes a rule for every next video (or is
    # recorded as only about that video), decided by one subscription job.
    production_learn_rules: bool = True
    # 26-Sep: TCE publishes the edited video through the schedule-* skills on this box.
    production_skills_dir: str = "/home/ziv/skills"
    production_linkedin_env_file: str = "/home/ziv/.kmboards-li.env"
    # 23-Nov (wait-less B10): the upload copy is made when an edit ends ready, so Post does
    # not wait for it. Off = it is made on the tap, as before.
    production_social_preencode: bool = True
    # 15-Dec-2026: choosing a topic for the week starts its script (owner workspaces).
    # Off = the script waits for the Write script button, as before.
    editorial_auto_script: bool = True
    # His own 15-minute booking page (memory: ziv-booking-link).
    tce_booking_url: str = "https://kivimedia.co/15"
    # Where this server answers itself; LinkedIn fetches the video from a URL.
    production_self_url: str = "http://127.0.0.1:8200"
    # "gws" = create Google Docs with the gws CLI on this host; "off" = private .docx only
    production_google_export: str = "off"
    production_gws_binary: str = "gws"
    production_doc_team_emails: str = ""  # comma list shared as writers; never link sharing


settings = Settings()
