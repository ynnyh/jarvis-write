# -*- coding: utf-8 -*-
"""Batch 4 (N3 + V2) 回归测试:
- 进化记忆实时注入 (render_live_memory_block)
- 样文六维风格蒸馏 (distill_style_from_sample + render_distilled_style)
- 视频方言扩展 (seedance-2 / wan-2.5)
- 整集批量渲染前确认单 (plan_episode_batch 智能跳过已有与末帧接力)
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import EvolutionMemory
from app.engines.evolution.inject import render_live_memory_block
from app.engines.media.dialects import TARGET_MODELS, valid_target
from app.engines.polish.style_distill import distill_style_from_sample, render_distilled_style
from app.engines.render.batch_plan import plan_episode_batch


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def test_live_evolution_memory_injection(db_session):
    assert render_live_memory_block(db_session, None) == ""
    db_session.add(
        EvolutionMemory(
            user_id=7,
            project_id=1,
            kind="lesson",
            content="段尾停在动作上，不做抒情总结",
            evidence="第5章手改",
            confidence="high",
            status="confirmed",
        )
    )
    db_session.add(
        EvolutionMemory(
            user_id=7,
            project_id=1,
            kind="style",
            content="未确认条目不应注入",
            evidence="草稿",
            confidence="low",
            status="pending",
        )
    )
    db_session.flush()

    block = render_live_memory_block(db_session, 7)
    assert "段尾停在动作上，不做抒情总结" in block
    assert "未确认条目不应注入" not in block


def test_style_distill_six_dimensions():
    fake_json = {
        "name": "冷峻硬派",
        "sentence_rhythm": "短句为主，偶插长句加速",
        "vocabulary": "多动词少形容词",
        "rhetoric": "白描为主，慎用比喻",
        "pacing": "场切干脆，不写过场",
        "distance": "贴近主角感官",
        "tone": "克制冷冽",
        "avoid": ["排比抒情", "心理独白"],
    }
    with patch("app.engines.polish.style_distill.ask_llm_json", return_value=(fake_json, None)):
        with patch("app.engines.polish.style_distill.get_adapter_for", return_value=object()):
            profile = asyncio.run(distill_style_from_sample("雨夜青石板上的脚步声越来越近。" * 10))
    rendered = render_distilled_style(profile)
    assert "冷峻硬派" in rendered
    assert "句式结构:短句为主" in rendered
    assert "禁写:排比抒情、心理独白" in rendered


def test_dialects_include_seedance2_and_wan25():
    assert valid_target("seedance-2")
    assert valid_target("wan-2.5")
    assert "Seedance" in TARGET_MODELS["seedance-2"]["label"]


def test_episode_batch_plan_skips_done_and_chains_last_frame():
    shots = [
        SimpleNamespace(seq=1, duration_s=4, clip_ref="render/r1.mp4", still_ref=""),
        SimpleNamespace(seq=2, duration_s=5, clip_ref="", still_ref=""),  # 可末帧接力
        SimpleNamespace(seq=3, duration_s=3, clip_ref="", still_ref="drama/s3.png"),
    ]
    plan = plan_episode_batch(shots, chain_last_frame=True)
    assert plan.total_shots == 3
    assert plan.skip_done == 1
    assert plan.ready_video == 2
    assert plan.need_still == 0
    assert plan.estimated_video_s == 8

    plan_no_chain = plan_episode_batch(shots, chain_last_frame=False)
    assert plan_no_chain.need_still == 1
