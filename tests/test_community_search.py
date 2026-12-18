def test_malformed_optional_audio_does_not_break_preset_search(monkeypatch):
    from api.routers import community

    item = community.validate_item({
        "type": "preset", "id": "reader", "name": "Reader",
        "use_case": next(iter(community._USE_CASE_IDS)),
        "instruct": "female", "audio": "unexpected",
    })
    assert item is not None
    monkeypatch.setattr(community, "_load", lambda refresh: (None, [item], [], None))
    page = community.community_items(q="Reader", item_type=None, offset=0, limit=20)
    assert page["items"] == [item]
