# app/engines/continuation/analyze.py
# -*- coding: utf-8 -*-
"""续写修复线·快速体检档(docs/38 §4.1):近零成本的全书诊断。

一次 BLUEPRINT 调用(分层采样 ≈1.5 万字,常数成本)+ 一堆零 LLM 聚合:
- 前情提要 → ChapterSummary 第 0 章行(远期总览;完整档跑完前它就是滚动摘要链的头)
- 六维文风画像 → style_profile(profile_from_analysis,与续集分析同一落点)
- 人物名册 / 坑预览 / 烂尾点停点 → ContinuationState.diagnosis 快照

原则:快速档只出「先看后买单」的诊断,不做任何重活——完整梳理另有其 job,
坑清单以完整档全扫为准,诊断里的坑预览只是粗筛(如实标注)。
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.models import ChapterSummary
from app.engines.continuation.common import (
    chapter_rows,
    get_or_create_state,
    sample_chapters,
    split_quality,
    utcnow,
)

logger = logging.getLogger("jarvis-write.continuation")

# 停点对比窗口:末 3 章的对话密度 vs 全书中位数——「断更断在高潮还是断在低谷」
_TAIL_WINDOW = 3


def _dialogue_ratio(text: str) -> float:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return 0.0
    dlg = sum(1 for ln in lines if ln.lstrip().startswith(("「", '"', "“", "『", "—", "-")))
    return dlg / len(lines)


def build_live_stats(db: Session, project_id: int) -> dict:
    """零 LLM 的全书统计(诊断卡的底座,GET 端点与诊断任务共用)。"""
    chapters = chapter_rows(db, project_id)
    quality = split_quality(chapters)
    stats: dict = {"split": quality, "at": utcnow()}
    if not chapters:
        return stats
    sizes = sorted(len(c.final_content) for c in chapters)
    median_words = sizes[len(sizes) // 2] if sizes else 0
    ratios = sorted(_dialogue_ratio(c.final_content) for c in chapters)
    median_dlg = ratios[len(ratios) // 2] if ratios else 0.0
    tail = chapters[-_TAIL_WINDOW:]
    stats.update(
        {
            "median_words": median_words,
            "stop_point": {
                "last_chapter": chapters[-1].chapter_number,
                "tail_chapters": [c.chapter_number for c in tail],
                "tail_dialogue_ratio": round(
                    sum(_dialogue_ratio(c.final_content) for c in tail) / len(tail), 3
                ),
                "median_dialogue_ratio": round(median_dlg, 3),
                "tail_excerpt": chapters[-1].final_content[-600:],
            },
        }
    )
    return stats


async def run_diagnose_job(job_id: str, project_id: int, progress) -> dict:
    """快速体检档任务体:采样 → BLUEPRINT 一次出提要/名册/坑预览/文风画像 → 落库。"""
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        progress("统计全书规模与切分质量")
        live = build_live_stats(session, project_id)
        chapters = chapter_rows(session, project_id)
        if not chapters:
            return {"error": "这本书还没有正文,无法诊断"}
        progress("分层采样全书内容")
        samples, sizes = sample_chapters(session, project_id)
        median_words = sorted(sizes)[len(sizes) // 2] if sizes else 0
        progress("AI 分析前情、名册与文风")
        from app.engines.consistency.extractor import parse_llm_json
        from app.llm.router import Task, get_adapter_for

        prompt = "\n".join(
            [
                "你是一部长篇小说的编辑部主编。这本书烂尾了,作者要续写补完,需要你先做一次快速诊断。",
                "只输出 JSON,不要解释:",
                "{",
                '"digest": "前情提要,800-1200 字:主要人物及关系现状、主线事件链、'
                "未收束的伏笔与悬念、结尾停在何处、章回节奏与每章大致篇幅;只陈述事实\"",
                '"cast": [{"name": "人物名", "note": "一句话现状(30字内)"}],  # 主要人物 5-15 个',
                '"pits_preview": [{"desc": "疑似未回收的伏笔(40字内)", "chapter_hint": 章号或null}],'
                '  # 只基于采样粗筛,标注不清就留空,完整扫描会补全',
                '"ending_sense": "对结尾停点的判断:断更悬停/强行收束/剧情崩坏/平稳停更(30字内)"',
                '"style_profile": {"perspective": "叙事视角(40-80字)", "rhythm": "句式节奏", '
                '"dialogue": "对话密度", "rhetoric": "修辞惯用", "mood": "氛围基调", "hook": "起势与钩法"}',
                "}",
                "",
                f"【全书规模】约 {len(chapters)} 章 / {live.get('split', {}).get('total_chars', 0)} 字,"
                f"每章中位约 {median_words} 字",
                "",
                "【正文采样(全书均匀分层节选)】",
                samples or "",
            ]
        )
        raw = await get_adapter_for(Task.BLUEPRINT).ask(prompt)
        data = parse_llm_json(raw)
        if not isinstance(data, dict):
            data = {}
        digest = str(data.get("digest") or "").strip() or raw.strip()[:3000]

        # ---- 落库:远期总览(第 0 章行)+ 文风画像 ----
        row = (
            session.query(ChapterSummary)
            .filter(
                ChapterSummary.project_id == project_id,
                ChapterSummary.chapter_number == 0,
            )
            .first()
        )
        if row is None:
            row = ChapterSummary(project_id=project_id, chapter_number=0)
            session.add(row)
        row.rolling_summary = digest
        style = data.get("style_profile")
        if isinstance(style, dict):
            from app.engines.style_profile import normalize_profile, profile_from_analysis

            new_profile = profile_from_analysis({"style_profile": style})
            if any(d["text"] for d in new_profile["dims"].values()):
                project = session.get(_project_model(), project_id)
                if project is not None:
                    old = normalize_profile(project.style_profile)
                    new_profile["version"] = old["version"] + 1
                    new_profile["history"] = old["history"]
                    project.style_profile = new_profile
        session.commit()

        # ---- 诊断快照(只存结论不存全文) ----
        state = get_or_create_state(session, project_id)
        state.diagnosis = {
            **live,
            "digest_chars": len(digest),
            "cast": [
                {
                    "name": str(c.get("name") or "").strip()[:30],
                    "note": str(c.get("note") or "").strip()[:60],
                }
                for c in (data.get("cast") or [])
                if isinstance(c, dict) and str(c.get("name") or "").strip()
            ][:15],
            "pits_preview": [
                {
                    "desc": str(p.get("desc") or "").strip()[:80],
                    "chapter_hint": p.get("chapter_hint"),
                }
                for p in (data.get("pits_preview") or [])
                if isinstance(p, dict) and str(p.get("desc") or "").strip()
            ][:30],
            "ending_sense": str(data.get("ending_sense") or "").strip()[:60],
            "at": utcnow(),
        }
        session.commit()
        progress("诊断完成")
        return {
            "chapters": len(chapters),
            "digest_chars": len(digest),
            "cast": len(state.diagnosis["cast"]),
            "pits_preview": len(state.diagnosis["pits_preview"]),
            "split_suspicious": live.get("split", {}).get("suspicious", False),
        }
    finally:
        session.close()


def _project_model():
    from app.db.models import Project

    return Project
