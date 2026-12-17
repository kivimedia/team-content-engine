from tce.hooks import format_edit, formats


def test_prices_are_attached_only_to_an_unambiguous_item_picture():
    fmt = formats.BY_ID["what-it-costs"]
    shots = [{"pick": 1, "text": "The flower arch was $65. The balloon frame was $20. Total $85."}]
    pictures = [{"id": "arch", "note": "Flower arch"}, {"id": "stand", "note": "Balloon frame"}]
    rows = format_edit.ensure_beats([], shots, fmt)[0]
    pairs = format_edit.price_cards(rows, shots, pictures)
    assert [(r["text"], r.get("price_picture")) for r in pairs] == [
        ("$65", "arch"),
        ("$20", "stand"),
        ("TOTAL $85", None),
    ]
    assert not format_edit.price_cards(
        rows, shots, pictures + [{"id": "second", "note": "Flower arch"}]
    )[0].get("price_picture")
    assert not format_edit.price_cards(rows, shots, [])[0].get("price_picture")
    assert format_edit.receipt(fmt, shots, rows)["state"] == "applied"


def test_conflicting_total_cannot_be_verified():
    fmt = formats.BY_ID["what-it-costs"]
    shots = [{"pick": 1, "text": "Frame $45. Delivery $25. Total $90."}]
    rows = format_edit.ensure_beats([], shots, fmt)[0]
    assert format_edit.receipt(fmt, shots, rows)["state"] == "needs_input"
    assert rows[-1]["text"] == "TOTAL $90"


def test_only_a_current_attachment_can_resolve_to_a_local_price_photo(tmp_path):
    from PIL import Image
    from tce.production.creatorz import reels

    photo = tmp_path / "frame.png"
    Image.new("RGB", (240, 360), "red").save(photo)
    rows = [
        {"type": "headline", "text": "$25", "price_picture": "frame", "price_image": "/outside"}
    ]
    resolved, missing = reels.with_picture_files(
        rows, [{"id": "frame", "file": "frame.png"}], tmp_path
    )
    assert not missing and resolved[0]["price_image"] == str(photo.resolve())
    clean, missing = reels.with_picture_files(rows, [], tmp_path)
    assert "price_image" not in clean[0] and missing == ["frame"]
