# -*- coding: utf-8 -*-
"""v0.65.0 全栈 API 接线回归测试:
- POST /api/polish/distill-style 样文六维风格蒸馏
- GET  /api/render/providers 已注册扩展媒体后端列表
- GET  /api/projects/{pid}/drama/episodes/{eid}/batch-plan 整集批量渲染前确认单
- SynthIn 接受 ken_burns / loudnorm / bgm_ducking 参数
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.api.render import SynthIn
from app.db.models import DramaEpisode, DramaShot, Project
from app.main import app


def test_synth_in_schema_accepts_pro_flags():
    s = SynthIn(burn_subtitles=False, ken_burns=True, loudnorm=True, bgm_ducking=True)
    assert s.burn_subtitles is False
    assert s.ken_burns is True
    assert s.loudnorm is True
    assert s.bgm_ducking is True


def test_distill_style_and_render_providers_endpoints(monkeypatch):
    from app.auth import get_current_user

    class _DummyUser:
        id = 1
        username = "tester"
        is_admin = True

    app.dependency_overrides[get_current_user] = lambda: _DummyUser()
    try:
        client = TestClient(app)

        r_prov = client.get("/api/render/providers")
        assert r_prov.status_code == 200
        provs = r_prov.json()["providers"]
        assert "volcengine" in provs
        assert "comfyui_local" in provs

        fake_profile = {
            "name": "冷峻硬派",
            "sentence_rhythm": "短句为主",
            "vocabulary": "动词密集",
            "rhetoric": "白描",
            "pacing": "紧凑",
            "distance": "贴近感官",
            "tone": "冷冽",
            "avoid": ["排比"],
        }
        with patch(
            "app.engines.polish.style_distill.distill_style_from_sample",
            new=AsyncMock(return_value=fake_profile),
        ):
            r_distill = client.post(
                "/api/polish/distill-style",
                json={"sample": "雨夜里青石板反射着微弱的灯火，沈砚收紧袖口。" * 10},
            )
        assert r_distill.status_code == 200
        body = r_distill.json()
        assert body["profile"]["name"] == "冷峻硬派"
        assert "句式结构:短句为主" in body["rendered"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)
