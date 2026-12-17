# -*- coding: utf-8 -*-
"""Batch 3 (V1.2 + V3) 回归测试:
- MediaProvider 注册表与 Volcengine / OpenAIMedia / LocalComfyUI 适配器
- synthesis.build_command 支持 ken_burns / loudnorm / bgm_ducking
- jianying_export.build_jianying_draft_zip 打包本地已渲染 clip/still/bgm 进 assets/
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.engines.drama.jianying_export import build_jianying_draft_zip
from app.engines.render.providers import (
    LocalComfyUIProvider,
    MediaProviderConfig,
    OpenAIMediaProvider,
    VolcengineProvider,
    create_media_provider,
    list_media_providers,
)
from app.engines.render.synthesis import SynthItem, SynthPlan, build_command


def test_media_provider_registry():
    names = list_media_providers()
    assert {"comfyui_local", "openai_media", "volcengine"}.issubset(set(names))

    assert isinstance(create_media_provider(MediaProviderConfig(name="volcengine")), VolcengineProvider)
    assert isinstance(create_media_provider(MediaProviderConfig(name="openai_media")), OpenAIMediaProvider)
    assert isinstance(create_media_provider(MediaProviderConfig(name="comfyui_local")), LocalComfyUIProvider)

    with pytest.raises(ValueError):
        create_media_provider(MediaProviderConfig(name="unknown-vendor"))


def test_synthesis_pro_filters_ken_burns_loudnorm_ducking(tmp_path: Path):
    plan = SynthPlan(
        items=[
            SynthItem(kind="still", path=tmp_path / "s1.png", duration_s=4.0, text="旁白", has_audio=False),
            SynthItem(kind="clip", path=tmp_path / "c2.mp4", duration_s=5.0, text="对白", has_audio=True),
        ],
        width=720,
        height=1280,
    )
    cmd = build_command(
        plan,
        burn_subtitles=False,
        bgm_path=tmp_path / "bgm.mp3",
        out_path=tmp_path / "ep1.mp4",
        ken_burns=True,
        loudnorm=True,
        bgm_ducking=True,
    )
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "zoompan=" in fc
    assert "loudnorm=I=-16" in fc
    assert "sidechaincompress=" in fc


def test_jianying_export_bundles_local_assets_and_bgm(monkeypatch, tmp_path: Path):
    import sys

    class _FakeScriptFile:
        def __init__(self, *args, **kwargs):
            pass

        def import_srt(self, path, track):
            pass

        def dump(self, out_path):
            Path(out_path).write_text("{}", encoding="utf-8")

    monkeypatch.setitem(sys.modules, "pyJianYingDraft", SimpleNamespace(ScriptFile=_FakeScriptFile))
    monkeypatch.setattr("app.storage.upload_root", lambda: tmp_path)
    (tmp_path / "render").mkdir()
    clip_file = tmp_path / "render" / "r1.mp4"
    clip_file.write_bytes(b"fake-mp4-bytes")
    bgm_file = tmp_path / "bgm.mp3"
    bgm_file.write_bytes(b"fake-mp3-bytes")

    ep = SimpleNamespace(ep_index=1, title="第一集")
    shots = [
        SimpleNamespace(
            seq=1,
            duration_s=4,
            shot_type="近景",
            action_desc="沈砚推门",
            dialogue="你终于来了。",
            clip_ref="render/r1.mp4",
            still_ref="",
        ),
    ]
    data = build_jianying_draft_zip("测试剧", ep, shots, include_assets=True, bgm_path=bgm_file)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
    assert any(n.endswith("draft_content.json") for n in names)
    assert any(n.endswith("assets/shot_001_clip.mp4") for n in names)
    assert any(n.endswith("assets/bgm.mp3") for n in names)
    assert any(n.endswith("素材清单.txt") for n in names)
