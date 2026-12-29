# app/engines/continuation/common.py
# -*- coding: utf-8 -*-
"""续写修复线(docs/38)公共件:常量 / 采样 / 切分质量 / 批次规划 / 预算记账。

核心纪律(docs/38 §4.1 超长书防坑):**成本与章数解耦**——伏笔扫描按字符预算
切批(~7000 字/批,对齐 consistency checker 的分块量级),远期摘要按窗口切层;
无标题书兜底切出几千碎章时,批次数随**字数**线性增长而不是随章数,成本预估
先行、每批 checkpoint、超预算即暂停。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import Chapter, ContinuationBatch, ContinuationState, LlmUsage

logger = logging.getLogger("jarvis-write.continuation")

# ---- 规模常量(docs/38 §4.1) ----
NEAR_CHAPTERS = 30        # 近段精修章数:滚动摘要链/契约/圣经事实的回填范围(续写硬依赖)
FAR_WINDOW_CHARS = 60000  # 远期分层摘要窗口(字):全书粗总览的切层粒度
PIT_BATCH_CHARS = 7000    # 伏笔扫描批次(字):对齐 checker._split_fact_block 量级
SCAN_CONCURRENCY = 3      # 远期/伏笔批次的并发闸:压墙钟时间,同时不触发限流雪崩
MAX_SCAN_CANDIDATES = 250 # 坑汇总喂给 LLM 的候选上限(超出截断,防 prompt 爆炸)

# 中文 ≈2 字/token(与 live.py 流式估算同口径);偏保守(高估输入)是安全方向
CHARS_PER_TOKEN = 2
# 每次调用的固定 prompt 开销(模板+指令+ JSON 骨架)的粗估
_PER_CALL_OVERHEAD_TOKENS = 600


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_or_create_state(db: Session, project_id: int) -> ContinuationState:
    """续写域状态行(1:1),首次进入续写域时创建。"""
    row = (
        db.query(ContinuationState)
        .filter(ContinuationState.project_id == project_id)
        .first()
    )
    if row is None:
        row = ContinuationState(project_id=project_id)
        db.add(row)
        db.flush()
    return row


def chapter_rows(db: Session, project_id: int) -> list[Chapter]:
    """有正文的章,按章号升序——续写域一切规模计算的底表。"""
    return (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.final_content != "")
        .order_by(Chapter.chapter_number)
        .all()
    )


def split_quality(chapters: list[Chapter]) -> dict:
    """切分质量信号(docs/38 防坑表):兜底章占比/超短章占比/中位章长。

    无标题书按 ~4000 字兜底切章,题录信息全空——占比高说明这本书没有章结构,
    批次扫描照跑(按字数切批不受影响),但要提示用户「章界是切的,不是原生的」。
    """
    if not chapters:
        return {"chapters": 0}
    sizes = sorted(len(c.final_content) for c in chapters)
    titled = sum(1 for c in chapters if (c.title or "").strip())
    short = sum(1 for s in sizes if s < 500)
    median = sizes[len(sizes) // 2] if sizes else 0
    fallback_ratio = 1 - titled / len(chapters)
    return {
        "chapters": len(chapters),
        "total_chars": sum(sizes),
        "median_words": median,
        "titled_ratio": round(titled / len(chapters), 3),
        "fallback_ratio": round(fallback_ratio, 3),
        "short_ratio": round(short / len(chapters), 3),
        # 任一信号超标都算「切分存疑」:诊断卡上提示重导,但不阻断(照跑不炸)
        "suspicious": fallback_ratio > 0.95 and len(chapters) > 50 or short / len(chapters) > 0.3,
    }


def sample_chapters(
    db: Session, project_id: int, slice_count: int = 6, slice_chars: int = 2500
) -> tuple[str | None, list[int]]:
    """全书均匀分层采样(与 sequel._sample_source 同口径):首/1/3/中/2/3/尾各采一段。

    常数开销,与书的体量无关——300 万字和 3000 万字的快速体检成本一样。
    (不直接 import sequel:它在 api 层,引擎层反向 import 是分层倒挂;
    口径必须一致,改一边时另一边同步。)
    """
    chapters = chapter_rows(db, project_id)
    if not chapters:
        return None, []
    n = len(chapters)
    if n <= slice_count:
        picked = chapters
    else:
        idxs = sorted({round(i * (n - 1) / (slice_count - 1)) for i in range(slice_count)})
        picked = [chapters[i] for i in idxs]
    samples = "\n\n".join(
        f"【第{c.chapter_number}章(节选)】{c.final_content[:slice_chars]}" for c in picked
    )
    sizes = [len(c.final_content) for c in chapters]
    return samples, sizes


def _range_windows(
    chapters: list[Chapter], start_n: int, end_n: int, window_chars: int
) -> list[dict]:
    """把 [start_n, end_n] 的章按累计字数切窗口(窗口不跨出范围)。"""
    windows: list[dict] = []
    cur: list[Chapter] = []
    size = 0
    for c in chapters:
        if c.chapter_number < start_n or c.chapter_number > end_n:
            continue
        cur.append(c)
        size += len(c.final_content)
        if size >= window_chars:
            windows.append(
                {
                    "chapter_start": cur[0].chapter_number,
                    "chapter_end": cur[-1].chapter_number,
                    "chars": size,
                }
            )
            cur, size = [], 0
    if cur:
        windows.append(
            {
                "chapter_start": cur[0].chapter_number,
                "chapter_end": cur[-1].chapter_number,
                "chars": size,
            }
        )
    return windows


def _range_pit_batches(
    chapters: list[Chapter], start_n: int, end_n: int, batch_chars: int
) -> list[dict]:
    """伏笔扫描批次:同窗口切法,粒度更细(~7000 字)。"""
    return _range_windows(chapters, start_n, end_n, batch_chars)


def compute_plan(
    chapters: list[Chapter], *, include_far: bool = True, near_chapters: int = NEAR_CHAPTERS
) -> dict[str, list[dict]]:
    """纯计算:完整梳理档的批次规划(far/near/pit/merge),不落库。

    - near = 最近 near_chapters 章(逐章一行,idx=章号)——续写硬依赖的回填范围
    - far / pit 覆盖 [1, last-near]:远期不需要逐章精度,伏笔扫描与近段抽取
      (extract_and_apply 自带伏笔闭环)天然互补,不重复烧钱
    """
    plan: dict[str, list[dict]] = {"far": [], "near": [], "pit": [], "merge": []}
    if not chapters:
        return plan
    last = chapters[-1].chapter_number
    far_end = max(0, last - near_chapters)
    if include_far and far_end >= 1:
        plan["far"] = _range_windows(chapters, 1, far_end, FAR_WINDOW_CHARS)
    near_start = max(1, last - near_chapters + 1)
    for c in chapters:
        if c.chapter_number >= near_start:
            plan["near"].append(
                {
                    "idx": c.chapter_number,
                    "chapter_start": c.chapter_number,
                    "chapter_end": c.chapter_number,
                    "chars": len(c.final_content),
                }
            )
    if far_end >= 1:
        plan["pit"] = _range_pit_batches(chapters, 1, far_end, PIT_BATCH_CHARS)
    plan["merge"] = [{"idx": 1, "chapter_start": None, "chapter_end": None, "chars": 0}]
    return plan


def plan_batches(
    db: Session,
    project_id: int,
    *,
    include_far: bool = True,
    near_chapters: int = NEAR_CHAPTERS,
) -> dict[str, int]:
    """把规划落成批次行(幂等):只补缺失的 (kind, idx),绝不重置已有行状态——
    重跑/续跑时 done 的行原样保留,pending/failed 的行由 runner 重跑。"""
    plan = compute_plan(
        chapter_rows(db, project_id), include_far=include_far, near_chapters=near_chapters
    )
    existing = {
        (b.kind, b.idx)
        for b in db.query(ContinuationBatch)
        .filter(ContinuationBatch.project_id == project_id)
        .all()
    }
    counts = {"far": 0, "near": 0, "pit": 0, "merge": 0}
    for kind, units in plan.items():
        for unit in units:
            counts[kind] += 1
            if (kind, unit["idx"]) in existing:
                continue
            db.add(
                ContinuationBatch(
                    project_id=project_id,
                    kind=kind,
                    idx=unit["idx"],
                    chapter_start=unit.get("chapter_start"),
                    chapter_end=unit.get("chapter_end"),
                    chars=unit.get("chars", 0),
                    status="pending",
                )
            )
    db.commit()
    return counts


def batch_text(db: Session, project_id: int, batch: ContinuationBatch) -> str:
    """拼批次正文:远期窗口/伏笔批次都是跨章连续段,带【第N章】标记供定位。"""
    rows = (
        db.query(Chapter)
        .filter(
            Chapter.project_id == project_id,
            Chapter.chapter_number >= (batch.chapter_start or 0),
            Chapter.chapter_number <= (batch.chapter_end or 0),
            Chapter.final_content != "",
        )
        .order_by(Chapter.chapter_number)
        .all()
    )
    return "\n\n".join(f"【第{c.chapter_number}章】\n{c.final_content}" for c in rows)


def spent_of_job(job_id: str) -> dict:
    """一个任务已烧掉的 token/金额(LlmUsage 按 job_id 聚合,硬预算上限的依据)。"""
    from app.llm.pricing import estimate_cost

    rows = (
        db_query_usage(job_id)
    )
    tokens = 0
    cost = 0.0
    cost_known = True
    for model, p, c in rows:
        tokens += (p or 0) + (c or 0)
        piece = estimate_cost(model, p or 0, c or 0)
        if piece is None:
            cost_known = False
        else:
            cost += piece
    return {
        "tokens": tokens,
        "cost_cny": round(cost, 4),
        "cost_known": cost_known,  # 模型无定价表时金额不可知,只能按 token 报
    }


def db_query_usage(job_id: str) -> list[tuple[str, int, int]]:
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        rows = (
            session.query(LlmUsage.model, func.sum(LlmUsage.prompt_tokens), func.sum(LlmUsage.completion_tokens))
            .filter(LlmUsage.job_id == job_id)
            .group_by(LlmUsage.model)
            .all()
        )
        return [(r[0], int(r[1] or 0), int(r[2] or 0)) for r in rows]
    finally:
        session.close()


def estimate_scan_cost(
    chapters: list[Chapter], *, include_far: bool = True, near_chapters: int = NEAR_CHAPTERS
) -> dict:
    """零 LLM 成本预估(docs/38 预估先行):按规划的批次数与字数折算 token,
    用各档当前配置模型的定价表折钱(模型无定价则金额未知,如实标注)。"""
    plan = compute_plan(chapters, include_far=include_far, near_chapters=near_chapters)
    per_stage: list[dict] = []

    def _stage(kind: str, task: str, calls: int, in_chars: int, out_chars: int) -> dict:
        in_tok = in_chars // CHARS_PER_TOKEN + calls * _PER_CALL_OVERHEAD_TOKENS
        out_tok = out_chars // CHARS_PER_TOKEN
        per_stage.append(
            {"stage": kind, "task": task, "calls": calls,
             "prompt_tokens": in_tok, "completion_tokens": out_tok}
        )
        return {"in": in_tok, "out": out_tok, "calls": calls}

    total_in = total_out = 0
    total_calls = 0
    far = plan["far"]
    if far:
        r = _stage("far 远期分层摘要", "summary", len(far),
                   sum(w["chars"] for w in far), len(far) * 600)
        total_in += r["in"]; total_out += r["out"]; total_calls += r["calls"]
    near = plan["near"]
    if near:
        n_chars = sum(u["chars"] for u in near)
        # 每章 4 次调用:滚动摘要+章脉络(快档×2)+圣经抽取+契约(强档×2)
        r = _stage("near 近段精修(快档部分)", "summary", len(near) * 2,
                   n_chars * 2, len(near) * 2 * 500)
        total_in += r["in"]; total_out += r["out"]; total_calls += r["calls"]
        r = _stage("near 近段精修(强档抽取)", "fact_extract", len(near) * 2,
                   n_chars * 2, len(near) * 2 * 400)
        total_in += r["in"]; total_out += r["out"]; total_calls += r["calls"]
    pit = plan["pit"]
    if pit:
        r = _stage("pit 伏笔全扫", "foreshadow_scan", len(pit),
                   sum(b["chars"] for b in pit), len(pit) * 400)
        total_in += r["in"]; total_out += r["out"]; total_calls += r["calls"]
    r = _stage("merge 汇总(坑台账+名册)", "blueprint", 2, 20000, 4000)
    total_in += r["in"]; total_out += r["out"]; total_calls += r["calls"]

    cost, cost_known = _stage_cost(per_stage)
    return {
        "far_windows": len(far),
        "near_chapters": len(near),
        "pit_batches": len(pit),
        "total_calls": total_calls,
        "prompt_tokens": total_in,
        "completion_tokens": total_out,
        "est_cost_cny": round(cost, 2) if cost_known else None,
        "cost_known": cost_known,
        "per_stage": per_stage,
    }


def _stage_cost(per_stage: list[dict]) -> tuple[float, bool]:
    """按各档当前配置模型的定价折钱;拿不到模型/定价则金额不可知。"""
    from app.llm.pricing import estimate_cost
    from app.llm.router import Task, get_adapter_for

    task_map = {"summary": Task.SUMMARY, "fact_extract": Task.FACT_EXTRACT,
                "foreshadow_scan": Task.FORESHADOW_SCAN, "blueprint": Task.BLUEPRINT}
    model_cache: dict[str, str | None] = {}
    cost = 0.0
    known = True
    for row in per_stage:
        task_key = row["task"]
        if task_key not in model_cache:
            try:
                adapter = get_adapter_for(task_map[task_key])
                model_cache[task_key] = getattr(adapter, "model_name", "") or None
            except Exception:  # noqa: BLE001 — 未配置渠道时预估退化为纯 token 数
                model_cache[task_key] = None
        model = model_cache[task_key]
        piece = estimate_cost(model, row["prompt_tokens"], row["completion_tokens"]) if model else None
        if piece is None:
            known = False
        else:
            cost += piece
    return cost, known


_PIT_ID_RE = re.compile(r"#(\d+)\b")


def parse_payoff_ids(text: str) -> set[int]:
    """从未来大纲的 foreshadowing 文本里提取「回收:#<坑id>」标记。"""
    return {int(m) for m in _PIT_ID_RE.findall(text or "")}
