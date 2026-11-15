"""A model listed by the selector (from disk) but not yet in the library must still get a recommendation."""

import pytest



@pytest.mark.asyncio
async def test_recommendation_for_unscanned_model(async_client):
    listed = (await async_client.get("/api/models")).json()
    small = [m for m in listed if m["filename"].startswith("qwen2.5-0.5b")]
    if not small:
        pytest.skip("small test model not present")
    # Nothing has scanned the folder in this test database yet.
    res = await async_client.get(f"/api/models/{small[0]['filename']}/context_recommendation")
    assert res.status_code == 200, res.text
    assert res.json()["filename"] == small[0]["filename"]


@pytest.mark.asyncio
async def test_recommendation_for_missing_model_is_404(async_client):
    res = await async_client.get("/api/models/no-such-model.gguf/context_recommendation")
    assert res.status_code == 404
