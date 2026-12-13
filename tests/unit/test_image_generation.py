"""Tests for image generation pipeline (PRD Section 41)."""

from tce.services.image_generation import (
    DEFAULT_FAL_MODEL,
    DEFAULT_RESOLUTION,
    PLATFORM_CROPS,
    ImageGenerationService,
)


def test_default_fal_model():
    """Should use Flux Pro."""
    assert "flux" in DEFAULT_FAL_MODEL.lower()


def test_default_resolution():
    assert DEFAULT_RESOLUTION == "1024x1024"


def test_platform_crops():
    """PRD Section 41.5: platform crop presets."""
    assert "facebook_link" in PLATFORM_CROPS
    assert "facebook_square" in PLATFORM_CROPS
    assert "linkedin_link" in PLATFORM_CROPS
    assert "linkedin_square" in PLATFORM_CROPS
    assert PLATFORM_CROPS["facebook_link"] == "1200x630"
    assert PLATFORM_CROPS["linkedin_link"] == "1200x627"


def test_service_exists():
    service = ImageGenerationService(api_key="test")
    assert service.api_key == "test"


def test_service_no_key():
    """Service should work without API key (returns skip status)."""
    service = ImageGenerationService(api_key="")
    assert service.api_key == ""


def test_get_platform_crops():
    crops = ImageGenerationService.get_platform_crops()
    assert len(crops) == 6


def test_service_has_methods():
    import asyncio

    assert asyncio.iscoroutinefunction(ImageGenerationService.generate_image)
    assert asyncio.iscoroutinefunction(ImageGenerationService.generate_batch)


# ── Nano Banana 3 for the "gemini" tag (9-Dec-2026) ─────────────────────────


def test_gemini_tag_routes_to_nano_banana_3():
    """Words-in-the-picture prompts go to Google's Nano Banana 3 on fal, not Flux."""
    from tce.services.image_generation import NANO_BANANA_3_FAL_MODEL, _resolve_model_for

    assert NANO_BANANA_3_FAL_MODEL == "google/nano-banana-3"
    assert _resolve_model_for("gemini") == "google/nano-banana-3"
    assert _resolve_model_for(" Gemini ") == "google/nano-banana-3"
    # The other tags keep their models.
    assert _resolve_model_for("midjourney") == DEFAULT_FAL_MODEL
    assert _resolve_model_for("fal_ai") == DEFAULT_FAL_MODEL


def test_nano_banana_3_failure_falls_back_to_flux():
    from tce.services.image_generation import _alternate_model_for

    assert _alternate_model_for("google/nano-banana-3") == DEFAULT_FAL_MODEL
    assert _alternate_model_for("fal-ai/flux-pro/v1.1") == "gpt-image-2.5-sunburst"


def test_nano_banana_payload_shape():
    """fal's google/nano-banana-3 takes aspect_ratio + resolution, not Flux's image_size,
    and has no negative prompt field."""
    from tce.services.image_generation import _nano_banana_payload

    p = _nano_banana_payload("A quote card that says SHIP IT", "blurry text", "4:5")
    assert p["aspect_ratio"] == "4:5"
    assert p["resolution"] == "1K"
    assert p["output_format"] == "png"
    assert "image_size" not in p
    assert "negative_prompt" not in p
    assert p["prompt"].endswith("Avoid: blurry text")
    assert _nano_banana_payload("x", None, "square")["aspect_ratio"] == "1:1"
    assert _nano_banana_payload("x", None, None)["aspect_ratio"] == "16:9"
    assert _nano_banana_payload("x", None, "7:3")["aspect_ratio"] == "16:9"


async def test_generate_image_calls_fal_nano_banana_3(monkeypatch):
    """One call end to end against a fake fal: the right endpoint, body and cost line."""
    import json

    import httpx

    from tce.services import storage

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"images": [{"url": "https://fal.media/x.png"}], "request_id": "r1"}
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setattr(storage.StorageService, "configured", False)

    out = await ImageGenerationService(api_key="k").generate_image(
        "A quote card that says SHIP IT", aspect_ratio="1:1", model="google/nano-banana-3"
    )
    assert seen["url"] == "https://fal.run/google/nano-banana-3"
    assert seen["body"]["aspect_ratio"] == "1:1"
    assert "image_size" not in seen["body"]
    assert out["fal_model_used"] == "google/nano-banana-3"
    assert out["image_url"] == "https://fal.media/x.png"
    assert out["generation_cost_usd"] == 0.04


async def test_generate_image_flux_body_unchanged(monkeypatch):
    import json

    import httpx

    from tce.services import storage

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"images": [{"url": "https://fal.media/f.png"}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setattr(storage.StorageService, "configured", False)

    out = await ImageGenerationService(api_key="k").generate_image(
        "A dramatic stage", aspect_ratio="16:9", model="fal-ai/flux-pro/v1.1"
    )
    assert seen["url"] == "https://fal.run/fal-ai/flux-pro/v1.1"
    assert seen["body"]["image_size"] == "landscape_16_9"
    assert out["generation_cost_usd"] == 0.03
