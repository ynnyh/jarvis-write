# app/api/projects/continuation.py
# -*- coding: utf-8 -*-
"""续写修复线(docs/38)HTTP 接口。

三道显式拍板门(409 硬拦,对齐确认链纪律):
  ① direction/confirm   续写方向(结局卡+坑回收优先级+目标章数)
  ② outline/confirm     未来大纲(坑回收覆盖校验不过不许拍板)
  ③ sample/confirm      样张过目(过了才放连写)

上游内容一变,下游拍板自动复位(对齐 brief_confirmed 的「重新上锁」语义):
方向一改 → 大纲/样张拍板清零;重出大纲 → 大纲/样张拍板清零。

互斥:续写域任务与章节任务互斥(同表写入,SQLite 不容并发写),复用
章节线的忙清单口径 + 续写自有 kind。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.audit import record_gen_inputs
from app.db.session import get_db
from app.jobs import cancel_running_job, list_running, spawn_job

from ._common import _get_project_or_404
from app.engines.continuation.common import (
    chapter_rows,
    estimate_scan_cost,
    get_or_create_state,
    spent_of_job,
)
from app.engines.continuation.scan import scan_status

router = APIRouter()


# ---------------------------------------------------------------------------
# 互斥与门禁
# ---------------------------------------------------------------------------

def _busy_jobs(project_id: int) -> list[tuple[str, dict]]:
    """章节线 + 续写域全部互斥 kind(同一本书同时只允许一个重活)。"""
    prefixes = (
        f"chapter-{project_id}-",
        f"re-extract-{project_id}-",
        f"refresh-{project_id}-",
        f"sample-chain-{project_id}",
        f"continuation-scan-{project_id}",
        f"continuation-analyze-{project_id}",
        f"continuation-outline-{project_id}",
        f"continuation-sample-{project_id}",
        f"continuation-queue-{project_id}",
    )
    out: list[tuple[str, dict]] = []
    for p in prefixes:
        out.extend(list_running(p))
    return out


def _busy_409(project_id: int) -> None:
    busy = _busy_jobs(project_id)
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"这本书已有任务在进行中({busy[0][1].get('stage') or busy[0][0]}),等它完成再操作。",
        )


def _require_scan_done(state) -> None:
    scan = (state.scan or {}).get("status")
    if scan != "done":
        if scan == "paused":
            raise HTTPException(
                status_code=409,
                detail="完整梳理还没跑完(预算暂停),先加预算续跑完成梳理,"
                "否则续写会缺前情摘要/圣经/契约(静默降级)。",
            )
        raise HTTPException(
            status_code=409,
            detail="先跑完整梳理档(诊断只是快速体检,不给续写喂上下文),"
            "否则续写会缺前情摘要/圣经/契约(静默降级)。",
        )


# ---------------------------------------------------------------------------
# 状态与诊断
# ---------------------------------------------------------------------------

@router.get("/{project_id}/continuation/state")
async def continuation_state(project_id: int, db: Session = Depends(get_db)):
    """续写域总状态:三道拍板门 + 诊断快照 + 梳理进度 + 坑覆盖。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    chapters = chapter_rows(db, project.id)
    last = chapters[-1].chapter_number if chapters else 0
    from app.engines.continuation.future_outline import validate_payoff_coverage

    coverage = validate_payoff_coverage(db, project.id, last)
    return {
        "last_chapter": last,
        "target_chapters": project.target_chapters,
        "direction": state.direction,
        "direction_confirmed": state.direction_confirmed,
        "outline_confirmed": state.outline_confirmed,
        "sample_confirmed": state.sample_confirmed,
        "sample_chapter": state.sample_chapter,
        "diagnosis": state.diagnosis,
        "scan": state.scan,
        "scan_batches": scan_status(db, project.id) if state.scan else None,
        "coverage": coverage,
        "busy": [{"kind": k, "stage": j.get("stage")} for k, j in _busy_jobs(project.id)],
    }


@router.post("/{project_id}/continuation/diagnose-async")
async def diagnose_async(project_id: int, db: Session = Depends(get_db)):
    """快速体检档:采样诊断(近零成本),出诊断卡——先看后买单。"""
    project = _get_project_or_404(db, project_id)
    if not chapter_rows(db, project.id):
        raise HTTPException(status_code=400, detail="这本书还没有正文,无法诊断")
    _busy_409(project.id)
    record_gen_inputs(kind="continuation-diagnose", project_id=project.id, payload={}, db=db)
    db.commit()

    from app.engines.continuation.analyze import run_diagnose_job

    job_id = spawn_job(
        f"continuation-analyze-{project.id}",
        lambda progress: run_diagnose_job(_current_job_id(), project.id, progress),
    )
    return {"job_id": job_id}


# ---------------------------------------------------------------------------
# 拍板①:续写方向
# ---------------------------------------------------------------------------

@router.post("/{project_id}/continuation/direction-cards-async")
async def direction_cards_async(
    project_id: int,
    req: _CardsRequest,
    db: Session = Depends(get_db),
):
    """AI 出 3 张结局方向卡(兜底,作者可改可手填;avoid 防重复)。"""
    project = _get_project_or_404(db, project_id)
    _busy_409(project.id)
    from app.engines.continuation.future_outline import run_direction_cards_job

    return {
        "job_id": spawn_job(
            f"continuation-cards-{project.id}",
            lambda progress: run_direction_cards_job(
                _current_job_id(), project.id, [a.strip() for a in req.avoid if a.strip()], progress
            ),
        )
    }


class _CardsRequest(BaseModel):
    avoid: list[str] = Field(default_factory=list, max_length=20)


class DirectionIn(BaseModel):
    card: dict | None = Field(default=None, description="{title, desc} 结局方向卡(选卡或手写)")
    pit_priority: str = Field(default="", max_length=200, description="坑回收优先级(自由文本)")
    target_chapters: int = Field(ge=1, le=2000, description="续写目标章数")


@router.put("/{project_id}/continuation/direction")
async def save_direction(
    project_id: int,
    req: DirectionIn,
    db: Session = Depends(get_db),
):
    """保存续写方向。方向内容一变 → 大纲/样张拍板自动复位(重新上锁)。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    old = state.direction or {}
    new = {
        "card": req.card,
        "pit_priority": req.pit_priority.strip(),
        "target_chapters": req.target_chapters,
    }
    changed = (
        old.get("target_chapters") != new["target_chapters"]
        or old.get("pit_priority") != new["pit_priority"]
        or (old.get("card") or {}).get("title") != (new["card"] or {}).get("title")
        or (old.get("card") or {}).get("desc") != (new["card"] or {}).get("desc")
    )
    state.direction = new
    if changed:
        state.outline_confirmed = False
        state.sample_confirmed = False
        state.sample_chapter = None
        state.direction_confirmed = False
    db.commit()
    return {"ok": True, "direction": new, "resets": changed}


@router.post("/{project_id}/continuation/direction/confirm")
async def confirm_direction(project_id: int, db: Session = Depends(get_db)):
    """拍板①:方向定了。未保存过方向 → 409。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    if not state.direction:
        raise HTTPException(status_code=409, detail="先保存续写方向,再拍板")
    state.direction_confirmed = True
    record_gen_inputs(
        kind="continuation-direction-confirm", project_id=project.id,
        payload={"target_chapters": (state.direction or {}).get("target_chapters")}, db=db,
    )
    db.commit()
    return {"ok": True, "direction_confirmed": True}


# ---------------------------------------------------------------------------
# 完整梳理档:预估 / 启动 / 进度 / 暂停续跑
# ---------------------------------------------------------------------------

class ScanStartIn(BaseModel):
    include_far: bool = Field(default=True, description="是否跑远期分层摘要(近段必跑)")
    max_cost_cny: float | None = Field(
        default=None, ge=0, description="硬预算上限(¥);None=不限。超限自动暂停,断点可续"
    )


@router.post("/{project_id}/continuation/scan/estimate")
async def scan_estimate(
    project_id: int,
    req: ScanStartIn,
    db: Session = Depends(get_db),
):
    """零 LLM 成本预估确认单:批次规划 + 各档调用/token/金额(定价表缺失时如实标注)。"""
    project = _get_project_or_404(db, project_id)
    chapters = chapter_rows(db, project.id)
    if not chapters:
        raise HTTPException(status_code=400, detail="这本书还没有正文")
    est = estimate_scan_cost(chapters, include_far=req.include_far)
    est["suggestion"] = (
        "预算建议留两成余量;模型无定价表时金额不可知,预算上限不会生效,只按批次暂停点运行。"
        if not est["cost_known"]
        else ""
    )
    return est


@router.post("/{project_id}/continuation/scan/start-async")
async def scan_start_async(
    project_id: int,
    req: ScanStartIn,
    db: Session = Depends(get_db),
):
    """启动完整梳理档(逆向梳理,喂五张表)。断点续跑:done 批次不重跑。"""
    project = _get_project_or_404(db, project_id)
    if not chapter_rows(db, project.id):
        raise HTTPException(status_code=400, detail="这本书还没有正文")
    _busy_409(project.id)
    record_gen_inputs(
        kind="continuation-scan", project_id=project.id,
        payload={"include_far": req.include_far, "max_cost_cny": req.max_cost_cny}, db=db,
    )
    db.commit()

    from app.engines.continuation.scan import run_scan_job

    return {
        "job_id": spawn_job(
            f"continuation-scan-{project.id}",
            lambda progress: run_scan_job(
                _current_job_id(), project.id,
                budget_cap=req.max_cost_cny, include_far=req.include_far, progress=progress,
            ),
        )
    }


@router.get("/{project_id}/continuation/scan/status")
async def scan_status_api(project_id: int, db: Session = Depends(get_db)):
    """梳理进度:各阶段批次完成度 + 失败清单 + 本轮已烧 token/金额。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    out = scan_status(db, project.id)
    scan = state.scan or {}
    job_id = scan.get("job_id")
    out.update(
        {
            "scan": scan,
            "spent": spent_of_job(job_id) if job_id and scan.get("status") == "running" else scan.get("spent"),
        }
    )
    return out


@router.post("/{project_id}/continuation/scan/cancel")
async def scan_cancel(project_id: int, db: Session = Depends(get_db)):
    """终止运行中的梳理(已完成的批次保留,可随时续跑)。"""
    project = _get_project_or_404(db, project_id)
    running = list_running(f"continuation-scan-{project.id}")
    ok = bool(running) and cancel_running_job(running[0][0])
    state = get_or_create_state(db, project.id)
    scan = dict(state.scan or {})
    if scan.get("status") == "running":
        scan.update({"status": "paused", "paused_reason": "手动终止,可续跑", "paused_at": None})
        state.scan = scan
        db.commit()
    return {"ok": ok}


class ScanResumeIn(BaseModel):
    include_far: bool = Field(default=True)
    max_cost_cny: float | None = Field(default=None, ge=0, description="本轮允许再花的预算(¥);None=不限")


@router.post("/{project_id}/continuation/scan/resume-async")
async def scan_resume_async(
    project_id: int,
    req: ScanResumeIn,
    db: Session = Depends(get_db),
):
    """断点续跑:done 的批次不重跑,只跑 pending/failed;预算按本轮新算。"""
    return await scan_start_async(
        project_id,
        ScanStartIn(include_far=req.include_far, max_cost_cny=req.max_cost_cny),
        db,
    )


# ---------------------------------------------------------------------------
# 拍板②:未来大纲
# ---------------------------------------------------------------------------

@router.post("/{project_id}/continuation/outline/plan-async")
async def outline_plan_async(project_id: int, db: Session = Depends(get_db)):
    """生成未来大纲(卷纲续写段+未来章纲+坑回收计划)。需拍板①+梳理完成。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    if not state.direction_confirmed:
        raise HTTPException(status_code=409, detail="先拍板续写方向(拍板①),再生成未来大纲")
    _require_scan_done(state)
    _busy_409(project.id)
    record_gen_inputs(kind="continuation-outline-plan", project_id=project.id, payload={}, db=db)
    # 重出大纲 = 下游全部重新上锁(拍板永远对着看过的那版)
    state.outline_confirmed = False
    state.sample_confirmed = False
    state.sample_chapter = None
    db.commit()

    from app.engines.continuation.future_outline import run_plan_future_outline_job

    return {
        "job_id": spawn_job(
            f"continuation-outline-{project.id}",
            lambda progress: run_plan_future_outline_job(
                _current_job_id(), project.id, progress
            ),
        )
    }


@router.get("/{project_id}/continuation/outline/coverage")
async def outline_coverage(project_id: int, db: Session = Depends(get_db)):
    """坑回收覆盖校验:每个未回收的坑是否都安排了回收位(missing 非空不许拍板②)。"""
    project = _get_project_or_404(db, project_id)
    chapters = chapter_rows(db, project.id)
    last = chapters[-1].chapter_number if chapters else 0
    from app.engines.continuation.future_outline import validate_payoff_coverage

    return validate_payoff_coverage(db, project.id, last)


@router.post("/{project_id}/continuation/outline/confirm")
async def outline_confirm(project_id: int, db: Session = Depends(get_db)):
    """拍板②:未来大纲定了。坑回收覆盖不过 → 409 带缺失清单。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    _require_scan_done(state)
    chapters = chapter_rows(db, project.id)
    last = chapters[-1].chapter_number if chapters else 0
    from app.engines.continuation.future_outline import validate_payoff_coverage

    coverage = validate_payoff_coverage(db, project.id, last)
    if coverage["missing"]:
        miss = ";".join(f"#{m['id']} {m['desc'][:30]}" for m in coverage["missing"][:5])
        raise HTTPException(
            status_code=409,
            detail=f"还有 {len(coverage['missing'])} 个坑没安排回收位({miss}"
            f"{'…' if len(coverage['missing']) > 5 else ''})。"
            "请重出大纲补齐回收计划,或在伏笔台账里把不打算回收的坑标为「放弃」。",
        )
    state.outline_confirmed = True
    state.sample_confirmed = False
    state.sample_chapter = None
    # 目标章数顺延:完本门槛/篇幅口径跟随续写后的全书规模
    if project.target_chapters < last + coverage["future_chapters"]:
        project.target_chapters = last + coverage["future_chapters"]
    record_gen_inputs(
        kind="continuation-outline-confirm", project_id=project.id,
        payload={"future_chapters": coverage["future_chapters"]}, db=db,
    )
    db.commit()
    return {"ok": True, "outline_confirmed": True, "target_chapters": project.target_chapters}


# ---------------------------------------------------------------------------
# 拍板③:样张 → 连写
# ---------------------------------------------------------------------------

@router.post("/{project_id}/continuation/sample-async")
async def sample_async(project_id: int, db: Session = Depends(get_db)):
    """写续写第一章样张(走完整生成管线+全套门禁)。需拍板②+梳理完成。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    if not state.outline_confirmed:
        raise HTTPException(status_code=409, detail="先拍板未来大纲(拍板②),再写样张")
    _require_scan_done(state)
    _busy_409(project.id)
    chapters = chapter_rows(db, project.id)
    n = chapters[-1].chapter_number + 1
    outline = (
        db.query(_outline_model())
        .filter(
            _outline_model().project_id == project.id,
            _outline_model().chapter_number == n,
        )
        .first()
    )
    if outline is None:
        raise HTTPException(
            status_code=409, detail=f"第 {n} 章还没有未来大纲,先重出未来大纲"
        )
    record_gen_inputs(
        kind="continuation-sample", project_id=project.id, payload={"chapter_number": n}, db=db
    )
    db.commit()

    from app.api.chapters.generation import spawn_continuation_sample

    job_id = spawn_continuation_sample(project.id, n)
    state = get_or_create_state(db, project.id)
    state.sample_chapter = n
    db.commit()
    return {"job_id": job_id, "chapter_number": n}


@router.post("/{project_id}/continuation/sample/confirm")
async def sample_confirm(project_id: int, db: Session = Depends(get_db)):
    """拍板③:样张过目。确认后才放连写。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    if not state.outline_confirmed:
        raise HTTPException(status_code=409, detail="先拍板未来大纲(拍板②)")
    if not state.sample_chapter:
        raise HTTPException(status_code=409, detail="还没有样张,先写样张再确认")
    state.sample_confirmed = True
    db.commit()
    return {"ok": True, "sample_confirmed": True}


class QueueIn(BaseModel):
    count: int = Field(ge=1, le=50, description="连写章数")


@router.post("/{project_id}/continuation/write-queue-async")
async def write_queue_async(
    project_id: int,
    req: QueueIn,
    db: Session = Depends(get_db),
):
    """门禁续写:三拍板齐全才放连写队列(复用章节线队列执行体,行为完全一致)。"""
    project = _get_project_or_404(db, project_id)
    state = get_or_create_state(db, project.id)
    if not (state.direction_confirmed and state.outline_confirmed and state.sample_confirmed):
        raise HTTPException(
            status_code=409,
            detail="三道拍板(方向/大纲/样张)齐全才能连写;这是防批量翻车的硬门。",
        )
    _busy_409(project.id)
    chapters = chapter_rows(db, project.id)
    last = chapters[-1].chapter_number if chapters else 0
    nums = list(range(last + 1, last + 1 + req.count))
    have = {
        o.chapter_number
        for o in db.query(_outline_model().chapter_number).filter(
            _outline_model().project_id == project.id
        )
    }
    missing = [n for n in nums if n not in have]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"第 {missing[:5]} 章还没有未来大纲,先重出未来大纲再连写。",
        )
    record_gen_inputs(
        kind="continuation-queue", project_id=project.id,
        payload={"chapter_numbers": nums}, db=db,
    )
    db.commit()

    from app.api.chapters.generation import spawn_chapter_queue

    job_id = spawn_chapter_queue(project.id, nums)
    return {"job_id": job_id, "chapter_numbers": nums}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _current_job_id() -> str:
    """spawn_job 已把 job_id 放进 live.current_job_id,runner 里读回来用。"""
    from app.live import current_job_id

    return current_job_id.get()


def _outline_model():
    from app.db.models import Outline

    return Outline
