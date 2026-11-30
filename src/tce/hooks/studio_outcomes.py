"""Link creator-entered platform analytics to the exact on-disk edit that was published."""

import hashlib
from datetime import date

from sqlalchemy import select

from tce.editorial.common import open_session
from tce.hooks import library, studio_research as research
from tce.models.editorial import PublicationReceipt, RecordingUpload


def revision(upload, ref):
    opening = ((upload.edit_plan or {}).get("studio_revisions") or {}).get(ref)
    if (
        not isinstance(opening, dict)
        or opening.get("state") != "applied"
        or not opening.get("hook_id")
    ):
        return None
    return {
        "upload_id": str(upload.id),
        "render_ref": ref,
        "opening_version": ref,
        "hook_id": opening["hook_id"],
        "candidate_id": str(opening.get("candidate_id") or upload.candidate_id or ""),
        "packet_id": str(opening.get("packet_id") or upload.packet_id or ""),
        "recipe_version": opening.get("recipe_version"),
    }


async def add(sm, ws, body):
    platform, metric = body["platform"], body["metric"]
    if platform not in research.PLATFORMS or metric not in research.PLATFORMS[platform]:
        research._fail("Choose a metric reported by this platform.")
    value = body["value"]
    if metric in research.RATES - {"average_percentage_viewed"} and value > 100:
        research._fail("That percentage must be between zero and 100.")
    if metric not in research.COMPARABLE and not float(value).is_integer():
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
        "origin": "creator-entered platform insights",
        "attribution": "TCE publication receipt" if known else "creator-linked post",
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
        receipts = await db.scalars(
            select(PublicationReceipt)
            .where(PublicationReceipt.workspace_id == ws)
            .order_by(PublicationReceipt.published_at.desc())
            .limit(120)
        )
        for r in receipts:
            bound = (r.outcome or {}).get("studio_opening")
            if bound and r.url and r.published_at:
                posts.append(
                    {
                        **bound,
                        "platform": r.platform,
                        "post_url": r.url,
                        "published_on": r.published_at.date().isoformat(),
                    }
                )
    comparisons = research.compare(rows)
    next_step = (
        comparisons[-1]["next_experiment"]
        if comparisons
        else "Try a second opening on the same topic. Compare one native metric after the same number of days on the same platform."
    )
    return {
        "profile": research.profile(ws),
        "signals": research.signals(ws),
        "outcomes": rows,
        "comparisons": comparisons,
        "openings": opens,
        "posts": posts,
        "metrics": {k: sorted(v) for k, v in research.PLATFORMS.items()},
        "next_experiment": next_step,
    }
