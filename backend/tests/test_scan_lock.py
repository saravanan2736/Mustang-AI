"""A slow model scan must not hold the database's write lock (agent chats failed with "database is locked")."""

import asyncio
import sqlite3
import time

import pytest

from app.core import model_library
from app.core.gguf_parser import GGUFMetadata
from app.db import database


def _fake_meta(path, *_args, **_kwargs) -> GGUFMetadata:
    if "slow" in str(path):
        time.sleep(1.2)  # parsing a multi-GB model takes seconds
    return GGUFMetadata(
        architecture="qwen2", block_count=4, total_layers=5, context_length=4096, embedding_dim=64,
        head_count=2, head_count_kv=1, attention_type="GQA", quantization="Q4_K_M", file_type_id=15,
        tensor_count=1, file_size_bytes=10,
    )


@pytest.mark.asyncio
async def test_other_writers_are_not_blocked_while_a_scan_parses(tmp_path, monkeypatch):
    models = tmp_path / "models"
    models.mkdir()
    # "a-known" is already indexed (the scan updates its row first, which starts a write transaction);
    # "z-slow" is new and takes a long time to parse after that.
    (models / "a-known.gguf").write_bytes(b"x" * 10)
    monkeypatch.setattr(model_library, "parse_gguf_metadata", _fake_meta)
    await model_library.scan_models_directory(models)
    (models / "z-slow.gguf").write_bytes(b"x" * 11)

    scan = asyncio.create_task(model_library.scan_models_directory(models))
    await asyncio.sleep(0.4)  # the scan is now inside the slow parse

    # A second connection tries to take the write lock with almost no patience.
    def take_write_lock() -> None:
        conn = sqlite3.connect(str(database.DB_PATH), timeout=0.2)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.rollback()
        finally:
            conn.close()

    await asyncio.to_thread(take_write_lock)  # raises "database is locked" if the scan holds the lock
    result = await scan
    assert result["added"] == 1 and result["total"] >= 2
