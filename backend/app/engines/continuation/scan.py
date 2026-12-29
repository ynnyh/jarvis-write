# app/engines/continuation/scan.py
# -*- coding: utf-8 -*-
"""续写修复线·完整梳理档(docs/38 §4.1):把旧书反向回填进五张现有表。

逆向梳理 = 把正向管线的「章后链路」反向对旧书跑一遍,产物全部物化进现有表,
生成管线零改动即可续写:

- far 远期分层摘要:全书按 ~6 万字切窗逐窗压缩 → 归并成远期总览,写
  ChapterSummary 第 0 章行(_rolling_summary 的「全书远期总览」层)
- near 近段精修(最近 30 章逐章):滚动摘要链(ChapterSummary)+ 章脉络
  (Outline.summary)+ 圣经事实/人物(extract_and_apply)+ 章末契约
  (extract_handoff_contract)——续写的四张硬依赖表
- pit 伏笔全扫:按 ~7000 字批次快档扫「埋了没兑现的坑」,候选逐批落台账行,
  中断不丢;收尾汇总去重后写 Foreshadowing 正式台账
- merge 收尾:名册补齐(诊断名册里缺实体档的补 stub)+ 近段声音种子
  (update_style_memo)

防坑纪律(docs/38 §4.1):每批 checkpoint(行级状态机)、单批失败隔离续跑、
硬预算上限超限暂停(LlmUsage 按 job 聚合计账)、远期/伏笔批次并发闸 3。
"""
from __future__ import annotations

import asyncio
import json
import logging

from sqlalchemy.orm import Session

from app.db.models import Chapter, ContinuationBatch, Entity, Foreshadowing
from app.engines.continuation.common import (
    MAX_SCAN_CANDIDATES,
    SCAN_CONCURRENCY,
    batch_text,
    chapter_rows,
    get_or_create_state,
    plan_batches,
    spent_of_job,
    utcnow,
)

logger = logging.getLogger("jarvis-write.continuation")


# ---------------------------------------------------------------------------
# 任务体
# ---------------------------------------------------------------------------

async def run_scan_job(
    job_id: str,
    project_id: int,
    *,
    budget_cap: float | None,
    include_far: bool,
    progress,
) -> dict:
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        # 上一次扫描被杀/崩掉留下的 running 行:不可能还活着(同一项目同时只有
        # 一个梳理任务在跑,互斥在 API 层保证),复位成 pending 让本轮重跑。
        (
            session.query(ContinuationBatch)
            .filter(
                ContinuationBatch.project_id == project_id,
                ContinuationBatch.status == "running",
            )
            .update({"status": "pending"}, synchronize_session=False)
        )
        session.commit()

        counts = plan_batches(session, project_id, include_far=include_far)
        state = get_or_create_state(session, project_id)
        scan_state = dict(state.scan or {})
        scan_state.update(
            {
                "status": "running",
                "job_id": job_id,
                "budget_cap": budget_cap,
                "include_far": include_far,
                "started_at": utcnow(),
                "paused_reason": None,
            }
        )
        state.scan = scan_state
        session.commit()

        stats: dict = {}
        for kind, label in (("far", "远期分层摘要"), ("near", "近段精修"), ("pit", "伏笔全扫")):
            if kind == "far" and not include_far:
                continue
            done = await _run_stage(
                job_id, session, project_id, kind, label, budget_cap, progress
            )
            stats[kind] = done
            if done.get("paused"):
                return _finish_paused(session, project_id, job_id, stats, done.get("reason") or "")
        # ---- merge 收尾:坑台账汇总 + 名册补齐 + 声音种子 ----
        progress("汇总坑台账与名册")
        merge_stats = await _run_merge(job_id, session, project_id, progress, budget_cap)
        stats["merge"] = merge_stats
        if merge_stats.get("paused"):
            return _finish_paused(session, project_id, job_id, stats, merge_stats.get("reason") or "")

        scan_state = dict(state.scan or {})
        scan_state.update({"status": "done", "finished_at": utcnow(), "spent": spent_of_job(job_id)})
        state.scan = scan_state
        session.commit()
        progress("梳理完成")
        return {
            "paused": False,
            "counts": counts,
            "stats": stats,
            "ledger_pits": merge_stats.get("ledger_pits", 0),
            "spent": spent_of_job(job_id),
        }
    finally:
        session.close()


def _finish_paused(session: Session, project_id: int, job_id: str, stats: dict, reason: str) -> dict:
    """预算超限:状态落 paused,任务以结构化结果收尾(不是失败——已完成的批都保留)。"""
    from app.db.models import ContinuationState

    state = (
        session.query(ContinuationState)
        .filter(ContinuationState.project_id == project_id)
        .first()
    )
    if state is not None:
        scan_state = dict(state.scan or {})
        scan_state.update(
            {
                "status": "paused",
                "paused_reason": reason,
                "paused_at": utcnow(),
                "spent": spent_of_job(job_id),
            }
        )
        state.scan = scan_state
        session.commit()
    return {"paused": True, "reason": reason, "stats": stats, "spent": spent_of_job(job_id)}


async def _budget_paused(job_id: str, budget_cap: float | None) -> tuple[bool, str]:
    """硬预算闸:cost_cny 超上限即暂停。模型无定价表时金额不可知,不硬拦(如实放行)。"""
    if budget_cap is None:
        return False, ""
    spent = spent_of_job(job_id)
    if not spent["cost_known"]:
        return False, ""
    if spent["cost_cny"] > budget_cap:
        return True, (
            f"已达预算上限 ¥{budget_cap:.2f}(已用 ¥{spent['cost_cny']:.2f})。"
            "已完成的批次都已保存,加预算后可从断点继续。"
        )
    return False, ""


async def _run_stage(
    job_id: str,
    session: Session,
    project_id: int,
    kind: str,
    label: str,
    budget_cap: float | None,
    progress,
) -> dict:
    """跑一个阶段:far/pit 并发(闸 3),near 顺序(摘要链有先后依赖)。
    单批失败标记 failed 继续下一批(失败隔离);每批完成即提交(checkpoint)。"""
    from app.db.session import SessionLocal

    batches = (
        session.query(ContinuationBatch)
        .filter(
            ContinuationBatch.project_id == project_id,
            ContinuationBatch.kind == kind,
            ContinuationBatch.status.in_(["pending", "failed"]),
        )
        .order_by(ContinuationBatch.idx)
        .all()
    )
    batch_ids = [b.id for b in batches]
    total_batches = (
        session.query(ContinuationBatch)
        .filter(ContinuationBatch.project_id == project_id, ContinuationBatch.kind == kind)
        .count()
    )
    done = {"total": total_batches, "ran": 0, "failed": 0, "paused": False, "reason": ""}
    if not batch_ids:
        return done

    runner = _run_near_chapter if kind == "near" else _run_llm_batch
    lock = asyncio.Lock()
    counter = {"i": 0}

    async def _one(batch_id: int) -> None:
        async with lock:
            counter["i"] += 1
            i = counter["i"]
        over, reason = await _budget_paused(job_id, budget_cap)
        if over:
            done["paused"] = True
            done["reason"] = reason
            return
        ok, err = await runner(job_id, project_id, batch_id)
        async with lock:
            done["ran"] += 1
            if not ok:
                done["failed"] += 1
        progress(f"[{i}/{len(batch_ids)}] {label}:{'完成' if ok else f'失败({(err or '')[:40]})'}")

    if kind == "near":
        # 滚动摘要链是「上一章喂下一章」,必须顺序
        for bid in batch_ids:
            await _one(bid)
            if done["paused"]:
                break
    else:
        sem = asyncio.Semaphore(SCAN_CONCURRENCY)

        async def _guarded(bid: int) -> None:
            async with sem:
                await _one(bid)

        await asyncio.gather(*[_guarded(b) for b in batch_ids])
    if kind == "far" and not done["paused"]:
        # far 阶段收尾:窗口摘要归并成远期总览,写第 0 章行(滚动摘要链的头)
        await _reduce_far_overview(session, project_id, progress)
    return done


# ---------------------------------------------------------------------------
# far / pit:无状态 LLM 批次(独立短会话,并发安全)
# ---------------------------------------------------------------------------

async def _run_llm_batch(job_id: str, project_id: int, batch_id: int) -> tuple[bool, str]:
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        batch = session.get(ContinuationBatch, batch_id)
        if batch is None:
            return False, "批次行不存在"
        batch.status = "running"
        session.commit()
        text = batch_text(session, project_id, batch)
        try:
            if batch.kind == "far":
                result = await _far_window_digest(text, batch.chapter_start, batch.chapter_end)
            elif batch.kind == "pit":
                result = await _pit_batch_scan(text)
            else:
                return False, f"未知批次类型 {batch.kind}"
        except Exception as exc:  # noqa: BLE001 — 单批失败隔离
            session.rollback()
            batch = session.get(ContinuationBatch, batch_id)
            batch.status = "failed"
            batch.error = str(exc)[:300]
            session.commit()
            return False, str(exc)[:200]
        batch = session.get(ContinuationBatch, batch_id)
        batch.status = "done"
        batch.result = result
        batch.error = ""
        session.commit()
        return True, ""
    finally:
        session.close()


async def _far_window_digest(text: str, start: int | None, end: int | None) -> dict:
    from app.llm.router import Task, get_adapter_for

    adapter = get_adapter_for(Task.SUMMARY)
    raw = await adapter.ask(
        "\n".join(
            [
                "压缩以下长篇连续片段(第%s至第%s章)为剧情脉络,600 字以内。"
                % (start or "?", end or "?"),
                "保留:主线事件因果链、人物关系变化、埋下或兑现的伏笔、重要设定。",
                "只输出正文,不要解释。",
                "",
                text,
            ]
        )
    )
    return {"digest": (raw or "").strip()[:3000]}


async def _pit_batch_scan(text: str) -> dict:
    from app.engines.consistency.extractor import parse_llm_json
    from app.llm.router import Task, get_adapter_for

    adapter = get_adapter_for(Task.FORESHADOW_SCAN)
    raw = await adapter.ask(
        "\n".join(
            [
                "你是资深小说编辑,在为续写做「未回收伏笔」排查(这本书烂尾了,续写前要把",
                "作者埋了没兑现的坑全部找出来,漏一个坑续写就会二次烂尾)。",
                "下面是长篇的连续片段,章界用【第N章】标记。找出其中作者明显埋设、且在",
                "本片段内没有兑现的伏笔/悬念;若某伏笔在本片段内已兑现,标 status=paid_off",
                "并附 payoff_chapter。宁多勿漏,但不要把普通情节推进当伏笔。",
                '只输出 JSON: {"pits": [{"desc": "≤60字", "chapter": 首现章号, '
                '"importance": "critical|major|minor", "status": "planted|paid_off", '
                '"payoff_chapter": 章号或null}]}',
                "没有则输出 {\"pits\": []}。不要解释。",
                "",
                text,
            ]
        )
    )
    data = parse_llm_json(raw)
    pits = data.get("pits") if isinstance(data, dict) else None
    if not isinstance(pits, list):
        pits = []
    clean = []
    for p in pits:
        if not isinstance(p, dict) or not str(p.get("desc") or "").strip():
            continue
        clean.append(
            {
                "desc": str(p.get("desc")).strip()[:80],
                "chapter": int(p["chapter"]) if str(p.get("chapter") or "").strip().isdigit() else None,
                "importance": p.get("importance") if p.get("importance") in ("critical", "major", "minor") else "major",
                "status": "paid_off" if p.get("status") == "paid_off" else "planted",
                "payoff_chapter": int(p["payoff_chapter"]) if str(p.get("payoff_chapter") or "").strip().isdigit() else None,
            }
        )
    return {"pits": clean}


# ---------------------------------------------------------------------------
# near:近段逐章精修(顺序;复用正向管线的同一批函数,语义与线上完全一致)
# ---------------------------------------------------------------------------

async def _run_near_chapter(job_id: str, project_id: int, batch_id: int) -> tuple[bool, str]:
    from app.db.session import SessionLocal
    from app.engines.consistency.extractor import extract_and_apply
    from app.engines.pipeline.chapter_context import _rolling_summary
    from app.engines.pipeline.chapter_maintenance import summarize_rolling
    from app.engines.pipeline.handoff import extract_handoff_contract
    from app.llm.router import Task, get_adapter_for

    session = SessionLocal()
    try:
        batch = session.get(ContinuationBatch, batch_id)
        if batch is None:
            return False, "批次行不存在"
        n = batch.idx
        batch.status = "running"
        session.commit()

        ch = (
            session.query(Chapter)
            .filter(Chapter.project_id == project_id, Chapter.chapter_number == n)
            .first()
        )
        if ch is None or not (ch.final_content or "").strip():
            batch.status = "skipped"
            batch.error = "章不存在或无正文"
            session.commit()
            return True, ""
        text = ch.final_content
        outline = (
            session.query(_outline_model())
            .filter(
                _outline_model().project_id == project_id,
                _outline_model().chapter_number == n,
            )
            .first()
        )
        title = outline.title if outline is not None else ""

        # ① 滚动摘要链:上一章的摘要喂本章(与 rebuild_summaries_after 同口径)
        prev = _rolling_summary(session, project_id, n)
        # 读完即提交,释放读快照(LLM 调用期间别的连接要提交,别拿旧快照升写锁)
        session.commit()
        rolling = await summarize_rolling(prev, n, title, text)
        row = (
            session.query(_summary_model())
            .filter(
                _summary_model().project_id == project_id,
                _summary_model().chapter_number == n,
            )
            .first()
        )
        if row is None:
            row = _summary_model()(project_id=project_id, chapter_number=n)
            session.add(row)
        row.rolling_summary = rolling.strip()
        session.flush()

        # ② 本章脉络(≤120 字)回填 Outline.summary——近10章逐章脉络的米
        brief = ""
        try:
            adapter = get_adapter_for(Task.SUMMARY)
            raw = await adapter.ask(
                "用不超过120字概括这一章的剧情脉络:发生了什么、谁的状态变了、"
                "章末留下什么悬念。只输出正文,不要解释。\n\n" + text[:8000]
            )
            brief = (raw or "").strip()[:200]
        except Exception as exc:  # noqa: BLE001 — 脉络失败不拖垮摘要链
            logger.warning("近段脉络失败(第%d章): %s", n, exc)
        if outline is not None and brief and not outline.locked:
            outline.summary = brief
        session.commit()

        # ③ 圣经事实/人物/伏笔闭环(extract_and_apply 自管事务,幂等)
        await extract_and_apply(session, project_id, n, text)

        # ④ 章末交接契约(失败只留痕,不拖垮主链)
        try:
            ch = (
                session.query(Chapter)
                .filter(Chapter.project_id == project_id, Chapter.chapter_number == n)
                .first()
            )
            await extract_handoff_contract(
                session, ch, n, text, get_adapter_for(Task.HANDOFF_EXTRACT)
            )
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            logger.warning("近段契约失败(第%d章): %s", n, exc)

        batch = session.get(ContinuationBatch, batch_id)
        batch.status = "done"
        batch.result = {"brief": brief, "rolling_chars": len(rolling)}
        session.commit()
        return True, ""
    except Exception as exc:  # noqa: BLE001 — 单章失败隔离
        session.rollback()
        try:
            batch = session.get(ContinuationBatch, batch_id)
            if batch is not None:
                batch.status = "failed"
                batch.error = str(exc)[:300]
                session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()
        return False, str(exc)[:200]
    finally:
        session.close()


# ---------------------------------------------------------------------------
# merge 收尾
# ---------------------------------------------------------------------------

async def _reduce_far_overview(session: Session, project_id: int, progress) -> None:
    """far 窗口摘要 → 归并成远期总览 → ChapterSummary 第 0 章行。"""
    from app.db.session import SessionLocal
    from app.db.models import ChapterSummary
    from app.llm.router import Task, get_adapter_for

    reader = SessionLocal()
    try:
        rows = (
            reader.query(ContinuationBatch)
            .filter(
                ContinuationBatch.project_id == project_id,
                ContinuationBatch.kind == "far",
                ContinuationBatch.status == "done",
            )
            .order_by(ContinuationBatch.idx)
            .all()
        )
        digests = [
            f"【第{r.chapter_start}-{r.chapter_end}章】{(r.result or {}).get('digest', '')}"
            for r in rows
            if (r.result or {}).get("digest")
        ]
    finally:
        reader.close()
    if not digests:
        return
    progress("归并远期总览")
    adapter = get_adapter_for(Task.SUMMARY)
    overview = await adapter.ask(
        "\n".join(
            [
                "以下是同一部长篇小说分段压缩出的各段剧情脉络,请归并成一份"
                "「全书远期总览」,900 字以内:主线因果链、人物关系现状、未回收伏笔清单、"
                "世界规则要点。只输出正文,不要解释。",
                "",
                "\n\n".join(digests),
            ]
        )
    )
    overview = (overview or "").strip()[:3000]
    if not overview:
        return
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
    row.rolling_summary = overview
    session.commit()


async def _run_merge(
    job_id: str, session: Session, project_id: int, progress, budget_cap: float | None
) -> dict:
    over, reason = await _budget_paused(job_id, budget_cap)
    if over:
        return {"paused": True, "reason": reason}
    ledger_pits = await _consolidate_pits(session, project_id, progress)
    roster = await _merge_roster(session, project_id, progress)
    memo = await _seed_recent_memo(session, project_id, progress)
    return {"ledger_pits": ledger_pits, "roster_added": roster, "memo_seeded": memo}


async def _consolidate_pits(session: Session, project_id: int, progress) -> int:
    """坑候选汇总 → 去重 → 写正式伏笔台账。

    候选两个来源:pit 批次产物(远/中段)+ 近段 extract_and_apply 已写入台账的行。
    代码级精确去重 + LLM 语义归并;与已有台账行重复的候选直接丢弃(近段行是
    正向管线写的,语义最准,以它为准)。
    """
    from app.engines.consistency.extractor import parse_llm_json
    from app.llm.router import Task, get_adapter_for

    progress("汇总伏笔候选")
    reader_rows = (
        session.query(ContinuationBatch)
        .filter(
            ContinuationBatch.project_id == project_id,
            ContinuationBatch.kind == "pit",
            ContinuationBatch.status == "done",
        )
        .all()
    )
    candidates: list[dict] = []
    for r in reader_rows:
        for p in (r.result or {}).get("pits", []):
            candidates.append(p)
    existing = (
        session.query(Foreshadowing)
        .filter(Foreshadowing.project_id == project_id)
        .all()
    )
    existing_norms = {_norm_desc(f.description) for f in existing}

    def _norm_key(p: dict) -> str:
        return _norm_desc(str(p.get("desc") or ""))

    # 代码级去重:同描述候选合并(保留最早章号/最高重要级)
    merged: dict[str, dict] = {}
    for p in candidates:
        if not _norm_key(p) or _norm_key(p) in existing_norms:
            continue
        cur = merged.get(_norm_key(p))
        if cur is None:
            merged[_norm_key(p)] = dict(p)
        else:
            cur["chapter"] = _min_chapter(cur.get("chapter"), p.get("chapter"))
            if p.get("importance") == "critical":
                cur["importance"] = "critical"
            if p.get("status") == "paid_off":
                cur["status"] = "paid_off"
                cur["payoff_chapter"] = p.get("payoff_chapter")
    uniq = list(merged.values())[:MAX_SCAN_CANDIDATES]
    if not uniq:
        return 0

    progress("LLM 归并坑台账")
    adapter = get_adapter_for(Task.CONSISTENCY)
    payload = "\n".join(
        f"- [{i}] {p['desc']}(首现第{p.get('chapter') or '?'}章, {p.get('importance')}, "
        f"{'片段内已兑现' if p.get('status') == 'paid_off' else '未见兑现'})"
        for i, p in enumerate(uniq)
    )
    raw = await adapter.ask(
        "\n".join(
            [
                "下面是从一部烂尾长篇里扫出的未回收伏笔候选(可能大量同物异名重复)。",
                "请归并:同一坑只留一条,语义合并描述;判断整书口径的重要性;",
                "剔除明显不是伏笔的(普通情节推进/已在该候选描述中兑现的)。",
                '只输出 JSON: {"pits": [{"i": 候选序号数组(合并了哪些), "desc": "≤60字", '
                '"chapter": 首现章号或null, "importance": "critical|major|minor"}]}',
                "没有可保留的则输出 {\"pits\": []}。不要解释。",
                "",
                payload,
            ]
        )
    )
    data = parse_llm_json(raw)
    pits = data.get("pits") if isinstance(data, dict) else None
    if not isinstance(pits, list):
        pits = []
    added = 0
    for p in pits:
        if not isinstance(p, dict):
            continue
        desc = str(p.get("desc") or "").strip()[:200]
        if not desc or _norm_desc(desc) in existing_norms:
            continue
        src_chapter = None
        for i in p.get("i") or []:
            try:
                c = uniq[int(i)].get("chapter")
                src_chapter = _min_chapter(src_chapter, c)
            except (ValueError, TypeError, IndexError):
                continue
        session.add(
            Foreshadowing(
                project_id=project_id,
                description=desc,
                chapter_planted=int(src_chapter or 1),
                importance=p.get("importance") if p.get("importance") in ("critical", "major", "minor") else "major",
                status="planted",
                notes="续写修复线全扫录入",
            )
        )
        existing_norms.add(_norm_desc(desc))
        added += 1
    session.commit()
    return added


async def _merge_roster(session: Session, project_id: int, progress) -> int:
    """名册补齐:诊断名册里有、实体表里没有的人物 → 建最小实体档(供圣经注入)。"""
    from app.db.models import ContinuationState
    from app.engines.consistency.extractor import parse_llm_json
    from app.llm.router import Task, get_adapter_for

    state = (
        session.query(ContinuationState)
        .filter(ContinuationState.project_id == project_id)
        .first()
    )
    cast = (state.diagnosis or {}).get("cast") if state else None
    if not cast:
        return 0
    have = {
        e.name
        for e in session.query(Entity).filter(Entity.project_id == project_id).all()
    }
    missing = [c for c in cast if c.get("name") and c["name"] not in have]
    if not missing:
        return 0
    progress("补齐人物名册")
    adapter = get_adapter_for(Task.BLUEPRINT)
    payload = "\n".join(f"- {c['name']}:{c.get('note', '')}" for c in missing[:20])
    raw = await adapter.ask(
        "\n".join(
            [
                "以下是一本长篇小说的主要人物(来自全书诊断),请给每人写一段档案:",
                "身份/追求/与主角关系/当前状态,80 字内,只依据给定信息不编造。",
                '只输出 JSON: {"profiles": [{"name": "人物名", "profile": "80字内档案"}]}',
                "",
                payload,
            ]
        )
    )
    data = parse_llm_json(raw)
    profiles = data.get("profiles") if isinstance(data, dict) else None
    if not isinstance(profiles, list):
        return 0
    added = 0
    for p in profiles:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()[:50]
        profile = str(p.get("profile") or "").strip()[:300]
        if not name or name in have:
            continue
        session.add(
            Entity(
                project_id=project_id,
                entity_type="character",
                name=name,
                aliases=[],
                base_profile={"one_line": profile},
            )
        )
        have.add(name)
        added += 1
    session.commit()
    return added


async def _seed_recent_memo(session: Session, project_id: int, progress) -> bool:
    """近段声音种子:文风备忘为空时,用**末 6 章**(最近的声音)增量累积。

    与 refresh.seed_style_memo 的差异只在采样方向:续写要接的是断点处的声音,
    不是开篇的声音。
    """
    from app.db.models import Project
    from app.engines.pipeline.chapter_maintenance import update_style_memo

    project = session.get(Project, project_id)
    if project is None or (project.style_memo or "").strip():
        return False
    chapters = (
        session.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.final_content != "")
        .order_by(Chapter.chapter_number.desc())
        .limit(6)
        .all()
    )
    chapters.reverse()
    if not chapters:
        return False
    progress("从近段正文积累文风备忘")
    memo = None
    for ch in chapters:
        memo = await update_style_memo(session, project, ch.chapter_number, ch.final_content)
    return bool(memo)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _norm_desc(text: str) -> str:
    """坑描述归一化键:去空白与标点,小写——代码级精确去重用。"""
    import re as _re

    return _re.sub(r"[\s,。;:、!?'\"「」()（）#-]+", "", (text or "").lower())


def _min_chapter(a: int | None, b: int | None) -> int | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _outline_model():
    from app.db.models import Outline

    return Outline


def _summary_model():
    from app.db.models import ChapterSummary

    return ChapterSummary


def scan_status(session: Session, project_id: int) -> dict:
    """批次台账聚合(GET /scan/status 的底座):各阶段完成度+失败清单。"""
    rows = (
        session.query(ContinuationBatch)
        .filter(ContinuationBatch.project_id == project_id)
        .all()
    )
    by_kind: dict[str, dict] = {}
    failed: list[dict] = []
    for r in rows:
        slot = by_kind.setdefault(r.kind, {"total": 0, "done": 0, "failed": 0, "pending": 0})
        slot["total"] += 1
        if r.status == "done":
            slot["done"] += 1
        elif r.status == "failed":
            slot["failed"] += 1
            failed.append({"kind": r.kind, "idx": r.idx, "error": (r.error or "")[:120]})
        elif r.status == "pending":
            slot["pending"] += 1
    return {"by_kind": by_kind, "failed": failed[:50], "failed_total": len(failed)}


def dumps(obj) -> str:  # pragma: no cover — 调试用
    return json.dumps(obj, ensure_ascii=False)
