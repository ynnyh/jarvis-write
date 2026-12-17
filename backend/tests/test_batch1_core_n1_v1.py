# -*- coding: utf-8 -*-
"""Batch 1 (N1 + V1.1) 回归测试:
- synthesis.build_command 使用 ffmpeg_bin() 而非裸 "ffmpeg"
- AnthropicAdapter 长 system 前缀自动挂载 cache_control=ephemeral & 解析 cached_tokens
- OpenAICompatibleAdapter 解析 cached_tokens / prompt_cache_hit_tokens
- retrieval 2 字中文词 LIKE 兜底、1-hop 关系扩展、伏笔原章回读、retrieve_for_chapter
- scene_write 注入 tail_excerpts / resource_ledger / known_roster / foreshadow_reminders / personas
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Chapter, Entity, Fact, Foreshadowing, Outline, Project, Relationship, Scene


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
from app.engines.pipeline.retrieval import (
    _extract_short_cjk_terms,
    _foreshadow_origin_excerpts,
    _graph_1hop_entity_ids,
    _like_short_facts,
    retrieve_for_chapter,
    retrieve_for_scene,
)
from app.engines.render.synthesis import SynthItem, SynthPlan, build_command
from app.llm.anthropic import AnthropicAdapter
from app.llm.base import LLMMessage
from app.llm.openai_compatible import OpenAICompatibleAdapter


def test_synthesis_uses_ffmpeg_bin(monkeypatch, tmp_path: Path):
    fake_bin = str(tmp_path / "custom-ffmpeg.exe")
    monkeypatch.setattr("app.engines.render.synthesis.ffmpeg_bin", lambda: fake_bin)
    plan = SynthPlan(
        items=[SynthItem(kind="still", path=tmp_path / "a.png", duration_s=3.0, text="", has_audio=False)]
    )
    cmd = build_command(plan, burn_subtitles=False, bgm_path=None, out_path=tmp_path / "out.mp4")
    assert cmd[0] == fake_bin


def test_anthropic_prompt_caching_payload_and_usage():
    adapter = AnthropicAdapter(api_key="k", model_name="claude-sonnet-4-5")
    short_sys = "短系统提示"
    p_short = adapter._payload(
        [LLMMessage(role="system", content=short_sys), LLMMessage(role="user", content="hi")],
        stream=False,
    )
    assert p_short["system"] == short_sys

    long_sys = "全书架构与人物设定" * 300
    p_long = adapter._payload(
        [LLMMessage(role="system", content=long_sys), LLMMessage(role="user", content="hi")],
        stream=False,
    )
    assert isinstance(p_long["system"], list)
    assert p_long["system"][0]["cache_control"] == {"type": "ephemeral"}

    resp = adapter._parse_message(
        {
            "content": [{"type": "text", "text": "正文"}],
            "usage": {
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_read_input_tokens": 2000,
                "cache_creation_input_tokens": 500,
            },
            "stop_reason": "end_turn",
        }
    )
    assert resp.cached_tokens == 2000
    assert resp.cache_creation_tokens == 500


def test_openai_compatible_parses_cached_tokens():
    adapter = OpenAICompatibleAdapter(api_key="k", model_name="deepseek-chat")
    resp = adapter._parse_completion(
        {
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 500,
                "completion_tokens": 20,
                "prompt_tokens_details": {"cached_tokens": 420},
            },
        }
    )
    assert resp.cached_tokens == 420


def test_retrieval_short_cjk_graph_1hop_and_foreshadow_origin(db_session):
    proj = Project(title="测检索", genre="悬疑", target_chapters=20, target_words_per_chapter=2000)
    db_session.add(proj)
    db_session.flush()

    e1 = Entity(project_id=proj.id, entity_type="character", name="沈砚")
    e2 = Entity(project_id=proj.id, entity_type="character", name="林青")
    db_session.add_all([e1, e2])
    db_session.flush()

    db_session.add(
        Relationship(
            project_id=proj.id,
            from_entity_id=e1.id,
            to_entity_id=e2.id,
            relation="师徒",
            valid_from=1,
        )
    )
    db_session.add(
        Fact(
            project_id=proj.id,
            entity_id=e1.id,
            content="沈砚怀里藏着半块玉玺",
            fact_type="possession",
            importance="major",
            valid_from=1,
        )
    )
    db_session.add(
        Chapter(
            project_id=proj.id,
            chapter_number=1,
            final_content="雨夜里，沈砚从暗格里摸出那半块刻着篆文的玉玺，低声嘱咐林青不可外传。",
            status="approved",
        )
    )
    db_session.add(
        Foreshadowing(
            project_id=proj.id,
            description="暗格里的半块玉玺",
            chapter_planted=1,
            expected_payoff_chapter=3,
            status="planted",
            importance="critical",
        )
    )
    db_session.flush()

    short_terms = _extract_short_cjk_terms("沈砚带着玉玺进客栈")
    assert "沈砚" in short_terms or "玉玺" in short_terms

    hits = _like_short_facts(db_session, proj.id, ["玉玺"], chapter_number=3)
    assert any("玉玺" in h["content"] for h in hits)

    hop1 = _graph_1hop_entity_ids(db_session, proj.id, {e1.id})
    assert e2.id in hop1

    fs_excerpts = _foreshadow_origin_excerpts(db_session, proj.id, chapter_number=3)
    assert len(fs_excerpts) == 1
    assert "玉玺" in fs_excerpts[0]

    outline = Outline(
        project_id=proj.id,
        chapter_number=3,
        title="第三章",
        summary="沈砚拿出玉玺对质",
        characters_involved=["沈砚"],
        key_items=["玉玺"],
        foreshadowing="回收玉玺",
    )
    ch_ctx = retrieve_for_chapter(db_session, proj.id, outline, 3)
    assert ch_ctx.stats["foreshadow_origins"] == 1
    assert ch_ctx.stats["graph_1hop"] >= 1
    assert any("玉玺" in f["content"] for f in ch_ctx.facts)


def test_scene_write_injects_tail_and_constraints(db_session):
    from app.engines.pipeline.scene_write import write_scene

    proj = Project(title="测场景", genre="悬疑", target_chapters=10, target_words_per_chapter=2000)
    db_session.add(proj)
    db_session.flush()

    outline = Outline(project_id=proj.id, chapter_number=2, title="第二章", summary="简述")
    db_session.add(outline)
    db_session.flush()

    scene = Scene(
        project_id=proj.id,
        outline_id=outline.id,
        chapter_number=2,
        seq=1,
        title="客栈对质",
        location="客栈",
        characters=["沈砚"],
        goal="揭开玉玺秘密",
        conflict="对方否认",
        emotion_target="冷硬",
        tension_level=4,
        target_words=1000,
    )
    db_session.add(scene)
    db_session.flush()

    captured: dict = {}

    class FakeAdapter:
        async def ask(self, prompt: str, system: str | None = None) -> str:
            captured["prompt"] = prompt
            captured["system"] = system
            return "沈砚推开门，雨水顺着檐角砸在青石板上。"

    with patch("app.engines.pipeline.scene_write.get_adapter_for", return_value=FakeAdapter()):
        with patch(
            "app.engines.pipeline.scene_write.render_tail_block",
            return_value="\n\n【前文相关片段 1】\n雨夜暗格玉玺\n",
        ):
            out = asyncio.run(
                write_scene(
                    db_session,
                    proj,
                    scene,
                    chapter_number=2,
                    scene_total=2,
                    style_block="冷峻白描",
                    deai_rules="禁套话",
                    rolling_summary="前情",
                    recent_tail="上章尾",
                    handoff_block="交接",
                    scene_anchor="戏核",
                    chapter_summary="简述",
                    chapter_title="第二章",
                    known_roster="【已知人物】沈砚",
                    foreshadow_reminders="【伏笔】玉玺",
                    personas="· 沈砚——说话:短句",
                )
            )
    assert "沈砚推开门" in out
    assert "雨夜暗格玉玺" in captured["prompt"]
    assert "【已知人物】沈砚" in captured["prompt"]
    assert "【伏笔】玉玺" in captured["prompt"]
    assert "沈砚——说话:短句" in captured["prompt"]
    assert captured["system"] is not None
    assert "冷峻白描" in captured["system"]
