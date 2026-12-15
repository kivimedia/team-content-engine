"""Link creator-entered platform analytics to the exact on-disk edit that was published."""

import hashlib
from datetime import date

from sqlalchemy import select

from tce.editorial.common import open_session
from tce.hooks import hook_learning, library, spoken_results, studio_research as research
from tce.models.editorial import PublicationReceipt, RecordingUpload, VideoPublication


def revision(upload, ref):
    opening = ((upload.edit_plan or {}).get("studio_revisions") or {}).get(ref)
    if not isinstance(opening, dict):
        return None
    applied = opening.get("state") == "applied" and opening.get("hook_id")
    if not applied and not opening.get("spoken"):
        return None
    return {
        "upload_id": str(upload.id),
        "render_ref": ref,
        "opening_version": ref,
        "hook_id": applied or spoken_results.PLAIN,
        **({"spoken": opening["spoken"]} if opening.get("spoken") else {}),
        "candidate_id": str(opening.get("candidate_id") or upload.candidate_id or ""),
        "packet_id": str(opening.get("packet_id") or upload.packet_id or ""),
        "recipe_version": opening.get("recipe_version"),
        "body_signature": opening.get("body_signature"),
        "rendered_at": opening.get("rendered_at"),
    }


def pin(upload, pub, ref):
    """Remember the bytes the scheduler received, independently of subsequent edits."""
    if not pub.external_id or pub.upload_id != upload.id or not revision(upload, ref):
        return
    plan = dict(upload.edit_plan or {})
    revisions = dict(plan["studio_revisions"])
    entry = dict(revisions[ref])
    posts = dict(entry.get("submitted_posts") or {})
    posts[str(pub.id)] = {"platform": pub.platform, "external_id": str(pub.external_id)}
    revisions[ref] = {**entry, "submitted_posts": posts}
    upload.edit_plan = {**plan, "studio_revisions": revisions}


def published(upload, pub):
    """A scheduled item or guessed post without a public permalink is not evidence."""
    if (
        pub.status != "posted"
        or not pub.posted_at
        or not pub.url
        or not pub.external_id
        or pub.platform not in research.PLATFORMS
        or upload.id != pub.upload_id
        or getattr(pub, "workspace_id", None) != getattr(upload, "workspace_id", None)
    ):
        return None
    try:
        canonical = research.clean_url(pub.url, pub.platform)
    except library.HookError:
        return None
    for ref, saved in ((upload.edit_plan or {}).get("studio_revisions") or {}).items():
        binding = (saved.get("submitted_posts") or {}).get(str(pub.id))
        if binding != {"platform": pub.platform, "external_id": str(pub.external_id)}:
            continue
        opening = revision(upload, ref)
        if opening:
            return {
                **opening,
                "post_url": canonical,
                "platform": pub.platform,
                "published_on": pub.posted_at.date().isoformat(),
            }
    return None


async def _published_versions(db, ws, platform=None):
    query = (
        select(VideoPublication, RecordingUpload)
        .join(RecordingUpload, RecordingUpload.id == VideoPublication.upload_id)
        .where(
            VideoPublication.workspace_id == ws,
            RecordingUpload.workspace_id == ws,
            VideoPublication.status == "posted",
            VideoPublication.url.is_not(None),
            VideoPublication.posted_at.is_not(None),
        )
    )
    if platform:
        query = query.where(VideoPublication.platform == platform)
    items = await db.execute(query.order_by(VideoPublication.posted_at.desc()).limit(240))
    return [post for pub, upload in items if (post := published(upload, pub))]


async def add(sm, ws, body):
    platform, metric = body["platform"], body["metric"]
    if platform not in research.PLATFORMS or metric not in research.PLATFORMS[platform]:
        research._fail("Choose a metric reported by this platform.")
    value = body["value"]
    if metric in research.RATES - {"average_percentage_viewed"} and value > 100:
        research._fail("That percentage must be between zero and 100.")
    if metric in research.PER_THOUSAND and not body.get("exposures"):
        research._fail("Enter views for the same measurement window to compare rates.")
    if (
        metric not in research.RATES | {"average_watch_seconds", "creator_minutes"}
        and not float(value).is_integer()
    ):
        research._fail("Enter a whole number for this count.")
    published, observed = (
        date.fromisoformat(str(body[k])) for k in ("published_on", "observed_on")
    )
    if not published <= observed <= research._day():
        research._fail("The observation must fall between publication and today.")
    url = research.clean_url(body["post_url"], platform)
    async with open_session(sm) as db:
        row = (
            await db.execute(
                select(RecordingUpload).where(
                    RecordingUpload.workspace_id == ws, RecordingUpload.id == body["upload_id"]
                )
            )
        ).scalar_one_or_none()
        ver = revision(row, body["render_ref"]) if row else None
        if not ver:
            research._fail(
                "Choose an applied opening from a finished render in this workspace.", 404
            )
        # Native sharing links can carry mobile hosts, trailing slashes or tracking.
        # Narrow by the public post identifier, then compare canonical public URLs.
        slug = url.rsplit("/", 1)[-1]
        candidates = await db.scalars(
            select(PublicationReceipt).where(
                PublicationReceipt.workspace_id == ws,
                PublicationReceipt.platform == platform,
                PublicationReceipt.url.contains(slug, autoescape=True),
            )
        )
        receipt = None
        for record in candidates:
            try:
                same_post = research.clean_url(record.url, platform) == url
            except library.HookError:
                continue
            if same_post:
                receipt = record
                break
        if receipt and receipt.published_at and published != receipt.published_at.date():
            research._fail("Use the publication date recorded for this post.")
        known = (receipt.outcome or {}).get("studio_opening") if receipt else None
        for scheduled in await _published_versions(db, ws, platform):
            if scheduled["post_url"] != url:
                continue
            if scheduled["published_on"] != str(published):
                research._fail("Use the publication date recorded for this post.")
            if (
                scheduled["upload_id"] != ver["upload_id"]
                or scheduled["render_ref"] != ver["render_ref"]
            ):
                research._fail("The scheduled post used a different rendered opening.", 409)
            known = known or scheduled
        if known and (
            known.get("upload_id") != ver["upload_id"]
            or known.get("render_ref") != ver["render_ref"]
        ):
            research._fail("The publication receipt refers to a different rendered opening.", 409)
        if receipt and str(receipt.candidate_id) != ver["candidate_id"]:
            research._fail("That published post belongs to another video.", 409)
    observation = {
        **ver,
        "platform": platform,
        "post_url": url,
        "published_on": str(published),
        "observed_on": str(observed),
        "metric": metric,
        "value": value,
        "exposures": body.get("exposures"),
        "organic": body["organic"],
        "origin": "creator-entered business result"
        if metric in {"qualified_inquiries", "bookings", "creator_minutes"}
        else "creator-entered platform insights",
        "attribution": "TCE publication receipt"
        if known
        else "creator-confirmed version"
        if body.get("confirmed_version")
        else "creator-linked post",
    }
    async with library._LOCK:
        data = library.read_store(ws)
        rows = data.setdefault("studio_research", {}).setdefault("outcomes", {})
        for old in rows.values():
            if old["post_url"] == url and (
                old["render_ref"] != ver["render_ref"] or old["upload_id"] != ver["upload_id"]
            ):
                research._fail("That post already belongs to another rendered version.", 409)
        key = hashlib.sha256(
            f"{url}|{platform}|{observed}|{metric}|{body['organic']}".encode()
        ).hexdigest()[:24]
        rows[key] = observation
        library.write_store(ws, data)
    return observation


async def page(sm, ws):
    rows = list(research.stored(ws).get("outcomes", {}).values())
    opens, posts = [], []
    async with open_session(sm) as db:
        uploads = await db.scalars(
            select(RecordingUpload)
            .where(RecordingUpload.workspace_id == ws, RecordingUpload.edited_path.is_not(None))
            .order_by(RecordingUpload.created_at.desc())
            .limit(120)
        )
        for upload in uploads:
            for ref in (upload.edit_plan or {}).get("studio_revisions") or {}:
                if v := revision(upload, ref):
                    opens.append({**v, "title": upload.original_filename})
        posts.extend(await _published_versions(db, ws))
        receipts = await db.scalars(
            select(PublicationReceipt)
            .where(PublicationReceipt.workspace_id == ws)
            .order_by(PublicationReceipt.published_at.desc())
            .limit(120)
        )
        for r in receipts:
            bound = (r.outcome or {}).get("studio_opening")
            if bound and r.url and r.published_at and r.platform in research.PLATFORMS:
                try:
                    url = research.clean_url(r.url, r.platform)
                except library.HookError:
                    continue
                if any(p["post_url"] == url for p in posts):
                    continue
                posts.append(
                    {
                        **bound,
                        "platform": r.platform,
                        "post_url": url,
                        "published_on": r.published_at.date().isoformat(),
                    }
                )
    openings = {(v["upload_id"], v["render_ref"]): v for v in opens}
    posts = [
        {**openings[key], **post}
        for post in posts
        if (key := (post.get("upload_id"), post.get("render_ref"))) in openings
    ]
    from tce.hooks import hook_readbacks

    hook_readbacks.prefill(ws, posts, research._day())
    comparisons = research.compare([r for r in rows if r["hook_id"] != spoken_results.PLAIN])
    next_step = (
        comparisons[-1]["next_experiment"]
        if comparisons
        else "Try a second opening on the same topic. Compare one native metric after the same number of days on the same platform."
    )
    return {
        "profile": research.profile(ws),
        "spoken": spoken_results.summary(opens, rows) if ws in research.owner_workspace_ids() else None,
        "pilot": hook_learning.pilot([o for o in opens if o["hook_id"] != spoken_results.PLAIN], posts, rows)
        if ws in research.owner_workspace_ids()
        else None,
        "learning": hook_learning.ranking(ws),
        "signals": research.signals(ws),
        "outcomes": rows,
        "comparisons": comparisons,
        "openings": opens,
        "posts": posts,
        "metrics": {k: sorted(v) for k, v in research.PLATFORMS.items()},
        "next_experiment": next_step,
    }
