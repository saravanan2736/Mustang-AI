"""Free-RAM check for the part of a model that runs on the CPU."""

import pytest

from app.config import settings
from app.core.memory_estimator import assess_ram_fit, estimate_model_memory


def test_plenty_of_ram_is_ok():
    status, headroom, note = assess_ram_fit(cpu_part_mb=4000, available_ram_mb=12000)
    assert status == "OK" and headroom > 0 and note == ""


def test_just_enough_is_tight():
    status, headroom, note = assess_ram_fit(cpu_part_mb=10000, available_ram_mb=11800)
    assert status == "TIGHT" and 0 <= headroom < 1000 and "Close other programs" in note


def test_not_enough_will_page():
    # The 27B Q4_K_M case measured on the test PC: about 12 GB on the CPU, 10.6 GB free.
    status, headroom, note = assess_ram_fit(cpu_part_mb=12000, available_ram_mb=10600)
    assert status == "WILL_PAGE" and headroom < 0
    assert "very slow" in note and "smaller" in note


@pytest.mark.parametrize("free_mb,expected", [(30000, "OK"), (500, "WILL_PAGE")])
def test_estimate_reports_ram_status(monkeypatch, free_mb, expected):
    real = settings.MODELS_DIR / "qwen2.5-0.5b-instruct-q4_k_m.gguf"
    if not real.exists():
        pytest.skip("test model not present")

    class _VM:
        available = free_mb * 1024 * 1024

    monkeypatch.setattr("app.core.memory_estimator.psutil.virtual_memory", lambda: _VM())
    res = estimate_model_memory(real, requested_gpu_layers=0, target_ctx=2048)
    assert res.estimate_available
    # Nothing on the GPU: the whole file runs from RAM.
    assert res.expected_gpu_layers == 0
    assert res.cpu_weights_mb == pytest.approx(res.file_size_mb, abs=1)
    assert res.available_ram_mb == pytest.approx(free_mb, abs=1)
    if expected == "OK":
        assert res.ram_status == "OK"
    else:
        assert res.ram_status in ("WILL_PAGE", "TIGHT")
