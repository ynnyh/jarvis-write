# -*- coding: utf-8 -*-
"""v0.68.0 小说转漫剧爆点密度体检与一键爆点加压回归测试。"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import DramaEpisode, Project
from app.engines.drama.punch_up import diagnose_episode_punch, punch_up_episode_script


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


def test_diagnose_episode_punch_detects_flat_vs_hot():
    flat_script = {
        "mode": "dialogue",
        "lines": [
            {"speaker": "旁白", "text": "清晨的阳光洒在青石板街道上，微风轻轻吹过，沈砚慢慢走在去往当铺的路上思考人生。", "action": "走过长街"},
            {"speaker": "旁白", "text": "他回想起三年前离开江州府时的往事，心中百感交集，不知不觉就到了门口。", "action": "停下脚步"},
            {"speaker": "沈砚", "text": "今天天气还不错，我先去柜台看看情况再做打算吧。", "action": "推门"},
            {"speaker": "老朝奉", "text": "原来是沈师爷，请先喝杯茶慢慢聊。", "action": "倒茶"},
        ],
        "payoff_map": {},
    }
    flat_res = diagnose_episode_punch(flat_script, duration_target_s=60)
    assert flat_res["score"] < 60
    assert flat_res["level"] == "flat"
    assert any("前 3 秒" in x for x in flat_res["issues"])
    assert any("旁白" in x for x in flat_res["issues"])

    hot_script = {
        "mode": "dialogue",
        "lines": [
            {"speaker": "老朝奉", "text": "这东西死当，押五十两！", "action": "紫檀木匣推过柜台"},
            {"speaker": "沈砚", "text": "大理寺玉玺？谁送来的！", "action": "掀开匣盖瞳孔骤缩"},
            {"speaker": "老朝奉", "text": "三更天一个瘸腿汉子。", "action": "眼神闪烁"},
            {"speaker": "沈砚", "text": "他现在人在哪？", "action": "按住算盘逼近"},
            {"speaker": "老朝奉", "text": "天亮不赎就让我报官！", "action": "后退半步"},
            {"speaker": "林青", "text": "不好了！渡口捞出尸首！", "action": "踹门闯入"},
            {"speaker": "沈砚", "text": "是谁？", "action": "反手合匣"},
            {"speaker": "林青", "text": "判你流放的陆大人！", "action": "闪电照亮残玺"},
            {"speaker": "沈砚", "text": "周明动手这么快！", "action": "握紧木匣"},
            {"speaker": "林青", "text": "衙役已经围住当铺了，快逃！", "action": "刀柄出鞘"},
        ],
        "payoff_map": {
            "opening_hook": "木匣死当残玺",
            "small_payoff": "逼问出瘸腿人",
            "big_payoff": "揭晓渡口浮尸是陆大人",
            "cliffhanger": "衙役合围当铺",
        },
    }
    hot_res = diagnose_episode_punch(hot_script, duration_target_s=60)
    assert hot_res["score"] >= 85
    assert hot_res["level"] == "hot"


def test_punch_up_episode_script_improves_and_saves_version(db_session):
    proj = Project(title="青衫断案", genre="古风悬疑", target_chapters=10, target_words_per_chapter=2000)
    db_session.add(proj)
    db_session.flush()

    ep = DramaEpisode(
        project_id=proj.id,
        ep_index=1,
        title="暴雨当铺",
        source_chapter=1,
        duration_target_s=45,
        mode="dialogue",
        script={
            "mode": "dialogue",
            "synopsis": "慢热原版",
            "lines": [
                {"speaker": "旁白", "text": "今天下雨了，沈砚慢慢走向当铺打算办点事。", "action": "走路"},
                {"speaker": "旁白", "text": "当铺里很安静，老朝奉正在打盹。", "action": "坐着"},
                {"speaker": "沈砚", "text": "你好，请问有人在吗。", "action": "站着"},
                {"speaker": "老朝奉", "text": "在的，你看看这个盒子吧。", "action": "递盒子"},
            ],
            "payoff_map": {},
        },
    )
    db_session.add(ep)
    db_session.flush()

    punched_json = {
        "synopsis": "暴雨夜当铺惊现残玺，渡口浮尸引爆杀局",
        "scenes": [
            {
                "slug": "内·永昌当铺·暴雨夜",
                "characters": ["沈砚", "老朝奉", "林青"],
                "purpose": "冷开场+断崖卡点",
                "lines": [
                    {"speaker": "老朝奉", "text": "这半块玉玺死当，押五十两！", "action": "木匣重重拍在柜台"},
                    {"speaker": "沈砚", "text": "大理寺私印？谁送来的！", "action": "指尖按住残玺瞳孔骤缩"},
                    {"speaker": "老朝奉", "text": "三更天瘸腿汉子，天亮不赎就报官！", "action": "颤声后退"},
                    {"speaker": "林青", "text": "沈砚！渡口捞上陆大人的尸首了！", "action": "踹门闯入浑身滴水"},
                    {"speaker": "沈砚", "text": "周明这是要杀人灭口！", "action": "反手合匣目光冷硬"},
                    {"speaker": "林青", "text": "官兵已经封街了，怎么办？", "action": "窗外火把逼近"},
                ],
            }
        ],
        "payoff_map": {
            "opening_hook": "木匣拍柜死当残玺",
            "small_payoff": "沈砚一眼辨出大理寺私印",
            "big_payoff": "渡口浮尸身份揭晓",
            "cliffhanger": "官兵火把合围当铺",
        },
    }

    class _FakeAdapter:
        async def ask(self, prompt: str, system: str | None = None) -> str:
            return json.dumps(punched_json, ensure_ascii=False)

    with patch("app.engines.drama.punch_up.get_adapter_for", return_value=_FakeAdapter()):
        res = asyncio.run(punch_up_episode_script(db_session, proj, ep))

    assert res["after_punch"]["score"] > res["before_punch"]["score"]
    assert res["after_punch"]["score"] >= 85
    # 验证旧版已留快照可回退
    assert len(ep.script.get("_versions") or []) == 1
