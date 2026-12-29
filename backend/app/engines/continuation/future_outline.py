# app/engines/continuation/future_outline.py
# -*- coding: utf-8 -*-
"""续写修复线·大纲补全(docs/38 §4.3):方向卡 / 未来大纲生成 / 坑回收覆盖校验。

烂尾书多数根本没有大纲;导入逆向出的「已写部分大纲」也只有 80 字摘要。
补全分两半:

- 逆向半:近段精修时已把 Outline.summary 回填成真脉络(scan.near);
- 未来半:本模块——按用户拍板的续写方向,生成「续写段卷纲 + 未来章纲
  (含伏笔回收计划)」。**坑回收完整性是硬门**:每个非 abandoned 的坑必须
  映射到未来某章的回收位(大纲 foreshadowing 文本里的「#<坑id>」标记),
  映射不全 → 大纲不许拍板(coverage 端点给出缺失清单)——防「修复变二次烂尾」。
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.models import Chapter, ContinuationState, Foreshadowing, Outline, Project
from app.engines.continuation.common import (
    chapter_rows,
    get_or_create_state,
    parse_payoff_ids,
    utcnow,
)

logger = logging.getLogger("jarvis-write.continuation")


# ---------------------------------------------------------------------------
# 拍板①前置:AI 出结局方向卡(兜底,作者可改可手填)
# ---------------------------------------------------------------------------

async def run_direction_cards_job(job_id: str, project_id: int, avoid: list[str], progress) -> dict:
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        progress("读取诊断与坑台账")
        state = get_or_create_state(session, project_id)
        diagnosis = state.diagnosis or {}
        pits = [
            f"- {f.description}(第{f.chapter_planted}章埋设)"
            for f in session.query(Foreshadowing)
            .filter(
                Foreshadowing.project_id == project_id,
                Foreshadowing.status.notin_(("paid_off", "abandoned")),
            )
            .limit(20)
            .all()
        ]
        from app.engines.consistency.extractor import parse_llm_json
        from app.llm.router import Task, get_adapter_for

        digest = ""
        row = (
            session.query(_summary_model())
            .filter(
                _summary_model().project_id == project_id,
                _summary_model().chapter_number == 0,
            )
            .first()
        )
        if row is not None:
            digest = (row.rolling_summary or "").strip()[:2000]
        prompt = "\n".join(
            [
                "你是一部长篇小说的编辑部主编。这本书烂尾了,读者非常喜欢,作者要续写补完。",
                "请依据全书内容与未回收的坑,出 3 个**彼此明显不同**的续写结局方向卡,",
                "覆盖不同取向(如:主线大团圆/悲壮收束/留白开放式等,按本书实际情况设计)。",
                "每个方向给:title(4-10 字)和 desc(80-150 字:结局走向、回收哪些关键坑、",
                "需要多少章的体量感)。方向必须长在已有的人物与坑上,是「这本书自然长出来的结局」。",
                "只输出 JSON,不要解释:",
                '{"cards": [{"title": "…", "desc": "…"}, …]}',
            ]
        )
        if digest:
            prompt += "\n\n【全书前情提要】\n" + digest
        if pits:
            prompt += "\n\n【未回收的坑(必须被这些结局方向覆盖回收)】\n" + "\n".join(pits)
        if diagnosis.get("ending_sense"):
            prompt += f"\n\n【停点判断】{diagnosis['ending_sense']}"
        if avoid:
            prompt += (
                "\n\n【已出过的方向(这次一个都不要重复,也不要换皮重出)】\n"
                + "\n".join(f"- {a}" for a in avoid[:20])
            )
        progress("AI 出结局方向卡")
        raw = await get_adapter_for(Task.BLUEPRINT).ask(prompt)
        data = parse_llm_json(raw)
        cards = []
        for c in (data.get("cards") or []) if isinstance(data, dict) else []:
            if isinstance(c, dict) and str(c.get("title") or "").strip():
                cards.append(
                    {
                        "title": str(c.get("title")).strip()[:20],
                        "desc": str(c.get("desc") or "").strip()[:300],
                    }
                )
        return {"cards": cards[:3]}
    finally:
        session.close()


# ---------------------------------------------------------------------------
# 拍板②:未来大纲生成(卷纲续写段 + 未来章纲含坑回收计划)
# ---------------------------------------------------------------------------

async def run_plan_future_outline_job(
    job_id: str, project_id: int, progress
) -> dict:
    """生成未来大纲并落库。前置(方向已拍板+梳理已完成)由 API 层硬门保证。

    重跑语义:重出未来大纲时,未写且有锁的章纲保留(作者锁定=作者权威),
    其余未写旧章纲删除重建;macro_plan 追加「续写段」。
    """
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        state = get_or_create_state(session, project_id)
        direction = state.direction or {}
        if not direction:
            return {"error": "请先拍板续写方向"}
        target = int(direction.get("target_chapters") or 0)
        if target <= 0:
            return {"error": "续写方向里没有目标章数"}

        progress("收集逆向产物")
        chapters = chapter_rows(session, project_id)
        if not chapters:
            return {"error": "这本书还没有正文"}
        last = chapters[-1].chapter_number
        sizes = sorted(len(c.final_content) for c in chapters)
        median_words = sizes[len(sizes) // 2] if sizes else 3000

        digest = ""
        row = (
            session.query(_summary_model())
            .filter(
                _summary_model().project_id == project_id,
                _summary_model().chapter_number == 0,
            )
            .first()
        )
        if row is not None:
            digest = (row.rolling_summary or "").strip()[:2400]
        near_outlines = (
            session.query(Outline)
            .filter(
                Outline.project_id == project_id,
                Outline.chapter_number > last - 15,
                Outline.chapter_number <= last,
            )
            .order_by(Outline.chapter_number)
            .all()
        )
        near_lines = [
            f"· 第{o.chapter_number}章《{o.title or ''}》:{(o.summary or '').strip()[:120]}"
            for o in near_outlines
            if (o.summary or "").strip()
        ]
        tail_excerpt = chapters[-1].final_content[-800:]
        open_pits = (
            session.query(Foreshadowing)
            .filter(
                Foreshadowing.project_id == project_id,
                Foreshadowing.status.notin_(("paid_off", "abandoned")),
            )
            .order_by(Foreshadowing.importance.desc(), Foreshadowing.id)
            .all()
        )
        pits_block = "\n".join(
            f"- #{f.id} {f.description}(第{f.chapter_planted}章埋设,{f.importance})"
            for f in open_pits[:60]
        ) or "(暂无——完整梳理档扫出的坑台账为空,或坑都已在近段回收)"

        progress("AI 生成续写段与未来章纲")
        from app.engines.common import ask_llm_json
        from app.llm.router import Task, get_adapter_for

        prompt = "\n".join(
            [
                "你是一部长篇小说的编辑部主编。这本书烂尾了,作者已拍板续写方向,",
                "现在要出「续写大纲」:卷纲续写段 + 逐章章纲,并给每个未回收的坑安排回收位。",
                "只输出 JSON,不要解释:",
                "{",
                '"segments": [{"start": 起章, "end": 止章, "goal": "这一段的主线目标(60字内)", '
                '"conflict": "核心冲突(40字内)", "start_state": "进段时主角状态(30字内)", '
                '"end_state": "出段时主角状态(30字内)"}],  # 2-4 段',
                '"chapters": [{"number": 章号, "title": "章题", "role": "章节定位(如 铺垫/推进/高潮/回收)", '
                '"purpose": "本章目的(50字内)", "summary": "剧情脉络(≤120字)", '
                '"beats": ["场景节拍", …],  # 3-5 个',
                '"tone": "情绪基调", "suspense": "悬念等级", '
                '"payoffs": ["#<坑id> <回收方式(40字内)>", …]}  # 本章回收的坑,格式严格为 #id 开头',
                "}",
                "",
                f"【续写范围】第 {last + 1} 章起,共 {target} 章(第 {last + 1} 至第 {last + target} 章,章号连续)",
                f"【每章目标字数】约 {median_words} 字(与原书一致)",
                direction.get("card") and f"【已拍板的续写方向】{direction['card'].get('title', '')}:{direction['card'].get('desc', '')}" or "",
                direction.get("pit_priority") and f"【坑回收优先级】{direction['pit_priority']}" or "",
                "【回收硬约束】每个未回收的坑都必须被某一章的 payoffs 覆盖,一个不许漏;",
                "critical/major 的坑优先安排在中前段,细枝末节的 minor 坑可合并回收。",
                "",
                "【全书前情提要】",
                digest or "(未诊断,仅有近段脉络)",
                "",
                "【近段章纲脉络(衔接的接点)】",
                "\n".join(near_lines) or "(无)",
                "",
                "【最后一章结尾(从这里接着写)】",
                tail_excerpt,
                "",
                "【未回收的坑(全部要安排回收位,#id 必须原样保留)】",
                pits_block,
            ]
        )
        adapter = get_adapter_for(Task.BLUEPRINT)
        data, err = await ask_llm_json(
            adapter, prompt, label="续写大纲", contract={"segments": list, "chapters": list}
        )
        if err or not isinstance(data, dict):
            return {"error": f"续写大纲生成失败:{err or '输出无法解析'}"}

        # ---- 落库:清旧(未写且未锁)→ 写新 ----
        progress("落库未来大纲")
        removed = _clear_future_outlines(session, project_id, last)
        written = 0
        for ch in data.get("chapters") or []:
            n = _safe_int(ch.get("number"))
            if n is None or n <= last or n > last + target:
                continue
            payoffs = ch.get("payoffs") or []
            foreshadow_text = "\n".join(
                str(p).strip()[:120] for p in payoffs if str(p or "").strip()
            )
            beats = [str(b).strip()[:200] for b in (ch.get("beats") or []) if str(b or "").strip()][:5]
            existing = (
                session.query(Outline)
                .filter(
                    Outline.project_id == project_id,
                    Outline.chapter_number == n,
                )
                .first()
            )
            if existing is not None:  # 被作者锁定的章纲:保留,只补回收标记
                if foreshadow_text and not existing.foreshadowing:
                    existing.foreshadowing = foreshadow_text
                continue
            session.add(
                Outline(
                    project_id=project_id,
                    chapter_number=n,
                    title=str(ch.get("title") or "").strip()[:200],
                    chapter_role=str(ch.get("role") or "").strip()[:100],
                    chapter_purpose=str(ch.get("purpose") or "").strip()[:300],
                    suspense_level=str(ch.get("suspense") or "").strip()[:50],
                    emotional_tone=str(ch.get("tone") or "").strip()[:100],
                    foreshadowing=foreshadow_text,
                    summary=str(ch.get("summary") or "").strip()[:300],
                    beats=beats,
                    current_version=1,
                )
            )
            written += 1

        # ---- macro_plan 追加续写段 ----
        project = session.get(Project, project_id)
        macro = list(project.macro_plan or []) if project is not None else []
        for seg in data.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            macro.append(
                {
                    "start": _safe_int(seg.get("start")) or (last + 1),
                    "end": _safe_int(seg.get("end")) or (last + target),
                    "goal": str(seg.get("goal") or "").strip()[:200],
                    "conflict": str(seg.get("conflict") or "").strip()[:120],
                    "start_state": str(seg.get("start_state") or "").strip()[:80],
                    "end_state": str(seg.get("end_state") or "").strip()[:80],
                    "continuation": True,
                }
            )
        if project is not None:
            project.macro_plan = macro

        session.commit()

        # ---- 坑回收覆盖校验(结果给前端;拍板②在 confirm 端点再硬拦) ----
        session.expire_all()
        coverage = validate_payoff_coverage(session, project_id, last)
        return {
            "last_chapter": last,
            "planned": written,
            "removed_old": removed,
            "segments": len(data.get("segments") or []),
            "coverage": coverage,
        }
    finally:
        session.close()


def _clear_future_outlines(session: Session, project_id: int, last: int) -> int:
    """删未写的旧未来章纲(作者锁定的保留);已写正文的章绝不碰(不改原文红线)。"""
    futures = (
        session.query(Outline)
        .filter(Outline.project_id == project_id, Outline.chapter_number > last)
        .all()
    )
    removed = 0
    for o in futures:
        has_body = (
            session.query(Chapter.id)
            .filter(
                Chapter.project_id == project_id,
                Chapter.chapter_number == o.chapter_number,
                Chapter.final_content != "",
            )
            .first()
            is not None
        )
        if o.locked or has_body:
            continue
        session.delete(o)
        removed += 1
    return removed


def validate_payoff_coverage(session: Session, project_id: int, last: int | None = None) -> dict:
    """坑回收覆盖校验(纯代码,硬门):每个非 abandoned/paid_off 的坑,
    必须出现在某个未来章纲的 foreshadowing 文本「#<id>」标记里。"""
    if last is None:
        chapters = chapter_rows(session, project_id)
        last = chapters[-1].chapter_number if chapters else 0
    open_pits = (
        session.query(Foreshadowing)
        .filter(
            Foreshadowing.project_id == project_id,
            Foreshadowing.status.notin_(("paid_off", "abandoned")),
        )
        .all()
    )
    futures = (
        session.query(Outline)
        .filter(Outline.project_id == project_id, Outline.chapter_number > last)
        .order_by(Outline.chapter_number)
        .all()
    )
    covered: dict[int, int] = {}
    for o in futures:
        for pit_id in parse_payoff_ids(o.foreshadowing):
            covered.setdefault(pit_id, o.chapter_number)
    missing = [
        {"id": f.id, "desc": f.description[:80], "importance": f.importance}
        for f in open_pits
        if f.id not in covered
    ]
    return {
        "open_pits": len(open_pits),
        "covered": len(covered),
        "missing": missing,
        "future_chapters": len(futures),
        "checked_at": utcnow(),
    }


def _safe_int(v) -> int | None:
    try:
        n = int(v)
        return n
    except (TypeError, ValueError):
        return None


def _summary_model():
    from app.db.models import ChapterSummary

    return ChapterSummary
