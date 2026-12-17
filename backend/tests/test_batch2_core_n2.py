# -*- coding: utf-8 -*-
"""Batch 2 (N2) 回归测试:
- 3 层自适应前情记忆 (_rolling_summary: ≤15 章保持原口径, 16+ 章拆远期总览+近10章脉络)
- POV 视角防剧透红线 (pov_guard_block 过滤掉当前 POV 已知事实, 保留未披露底牌)
- 机械保真守卫 (mechanical_fidelity_ok 拦截数字丢失/实体名消失/段落剧变)
- 段落级定点去 AI 味 (deai_patch_paragraphs 只改命中段且受机械保真保护)
"""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import ChapterSummary, Entity, Fact, KnowledgeState, Outline, Project
from app.engines.consistency.reader_knowledge import pov_guard_block
from app.engines.pipeline.chapter_context import _rolling_summary
from app.engines.polish import ai_flavor_report
from app.engines.polish.polisher import deai_patch_paragraphs, mechanical_fidelity_ok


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


def test_rolling_summary_3layer_adaptive(db_session):
    proj = Project(title="长篇测试", genre="玄幻", target_chapters=100, target_words_per_chapter=2000)
    db_session.add(proj)
    db_session.flush()

    for n in range(1, 20):
        db_session.add(
            ChapterSummary(
                project_id=proj.id,
                chapter_number=n,
                rolling_summary=f"截至第{n}章的全书总览",
            )
        )
        db_session.add(
            Outline(
                project_id=proj.id,
                chapter_number=n,
                title=f"章{n}",
                summary=f"第{n}章发生了关键事件{n}",
            )
        )
    db_session.flush()

    early = _rolling_summary(db_session, proj.id, 5)
    assert early == "截至第4章的全书总览"

    late = _rolling_summary(db_session, proj.id, 20)
    assert "【全书远期总览】" in late
    assert "截至第19章的全书总览" in late
    assert "【近 10 章逐章脉络" in late
    assert "第10章《章10》:第10章发生了关键事件10" in late
    assert "第19章《章19》:第19章发生了关键事件19" in late


def test_pov_guard_block_filters_known_by_pov(db_session):
    proj = Project(title="悬疑测试", genre="悬疑", target_chapters=20, target_words_per_chapter=2000)
    db_session.add(proj)
    db_session.flush()

    e1 = Entity(project_id=proj.id, entity_type="character", name="沈砚")
    db_session.add(e1)
    db_session.flush()

    f_secret = Fact(
        project_id=proj.id,
        entity_id=e1.id,
        content="幕后黑手其实是县令周明",
        fact_type="event",
        importance="critical",
        valid_from=1,
    )
    f_known = Fact(
        project_id=proj.id,
        entity_id=e1.id,
        content="沈砚知道暗格里有半块玉玺",
        fact_type="event",
        importance="major",
        valid_from=1,
    )
    db_session.add_all([f_secret, f_known])
    db_session.flush()

    db_session.add(
        KnowledgeState(
            project_id=proj.id,
            fact_id=f_known.id,
            knower=str(e1.id),
            known_from_chapter=1,
            knower_state="known",
        )
    )
    db_session.flush()

    block = pov_guard_block(db_session, proj.id, 3, pov_characters=["沈砚"])
    assert "幕后黑手其实是县令周明" in block
    assert "暗格里有半块玉玺" not in block


def test_mechanical_fidelity_guard():
    ok, _ = mechanical_fidelity_ok(
        "沈砚在1998年花了300两银子买了5匹马。",
        "沈砚在1998年掏出300两银子，牵走了5匹马。",
        required_names=["沈砚"],
    )
    assert ok is True

    bad_num, reason = mechanical_fidelity_ok(
        "沈砚在1998年花了300两银子买了5匹马。",
        "沈砚花了一些银子买了几匹马。",
        required_names=["沈砚"],
    )
    assert bad_num is False
    assert "数字" in reason

    bad_name, reason = mechanical_fidelity_ok(
        "沈砚推门走了进去。",
        "他推门走了进去。",
        required_names=["沈砚"],
    )
    assert bad_name is False
    assert "沈砚" in reason


def test_deai_patch_paragraphs_replaces_only_dirty_paragraph():
    clean_p1 = "雨点砸在瓦片上，发出密集的脆响。沈砚把账本塞进袖口，转身吹灭了油灯。"
    dirty_p2 = "他的眼中闪过一丝难以言喻的复杂情绪，嘴角勾起一抹弧度，空气仿佛凝固了一般。"
    clean_p3 = "门外传来两声轻叩，林青低声报了暗号。"
    full = f"{clean_p1}\n\n{dirty_p2}\n\n{clean_p3}"

    rep = ai_flavor_report(full)
    assert rep.hits

    class FakeAdapter:
        async def ask(self, prompt: str, system: str | None = None) -> str:
            return "他停住手，指节在桌沿敲了两下，屋里只剩灯芯噼啪一声。"

    with patch("app.engines.polish.polisher.get_adapter_for", return_value=FakeAdapter()):
        patched, count = asyncio.run(deai_patch_paragraphs(full, rep))

    assert count == 1
    assert clean_p1 in patched
    assert clean_p3 in patched
    assert "眼中闪过一丝" not in patched
    assert "指节在桌沿敲了两下" in patched
