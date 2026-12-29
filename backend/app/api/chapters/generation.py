# app/api/chapters/generation.py
# -*- coding: utf-8 -*-
"""章节生成:单章生成(同步/异步)与连写队列。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_project_or_404
from app.audit import record_gen_inputs
from app.db.models import Chapter, ChapterOrder, Outline, Project
from app.db.session import SessionLocal, get_db
from app.engines.pipeline.chapter import generate_chapter
from app.jobs import create_job, finish_job, fire_and_track, list_running, normalize_job_error, update_stage
from app.schemas.tendency import Tendency

from ._common import ChapterDetail, _fill_handoff, _flavor_dict, _gate_payload
from ._job import run_chapter_job

router = APIRouter()


class GenerateChapterRequest(BaseModel):
    tendency: Tendency = Field(default_factory=dict)
    # 重写时的修改意见(可选,最长 500 字;首次生成传了也会被引擎忽略)
    revision: str = Field(default="", max_length=500)


class GenerateChapterResponse(ChapterDetail):
    """生成结果:正文 + 一致性检查问题 + 圣经抽取统计 + AI 味指数 + 字数守卫结果 + 审校把关结果。"""

    consistency_issues: list[dict] = []
    extraction_stats: dict = {}
    # AI 味指数:纯规则统计(不调 LLM,零额外耗时),生成完成即给出
    ai_flavor: dict = {}
    # 字数守卫:none / compressed / split
    word_guard_action: str = "none"
    split_info: dict = {}
    # 编辑部审校把关:scores(四维+continuity)/comment/suggestions/passed/
    # revision_rounds/threshold/repair_rounds/repairs(门禁定点修复明细)
    review: dict = {}
    # 一致性门禁结果(docs/08 §5.4):{"status": "passed"|"quarantined", "blockers": [...]}
    gate: dict = {}
    # 写前审核警告(docs/08 §5.3):{"warnings": [...]},severity 一律 major,只警告不阻断
    preflight: dict = {}
    # 章节订单(docs/20):按确认订单生成时回填订单版本号;None = 按蓝图行生成
    order_version: int | None = None


def _confirmed_order_version(db: Session, project_id: int, chapter_number: int) -> int | None:
    """确认订单的版本号;无确认订单返回 None(前端据此刻「按单/按蓝图行」标签)。"""
    row = (
        db.query(ChapterOrder)
        .filter(
            ChapterOrder.project_id == project_id,
            ChapterOrder.chapter_number == chapter_number,
            ChapterOrder.status == "confirmed",
        )
        .first()
    )
    return row.version if row is not None else None


@router.post("/{chapter_number}/generate", response_model=GenerateChapterResponse)
async def generate(
    project_id: int,
    chapter_number: int,
    req: GenerateChapterRequest,
    db: Session = Depends(get_db),
):
    """生成一章(草稿/定稿/检查/抽取/摘要,多次 LLM 调用,耗时较长)。"""
    project = get_project_or_404(db, project_id)
    if req.revision.strip():
        record_gen_inputs(
            kind="chapter-revision", project_id=project_id,
            payload={"chapter_number": chapter_number, "revision": req.revision.strip()},
            db=db,
        )
    else:
        record_gen_inputs(
            kind="chapter-generate", project_id=project_id,
            payload={"chapter_number": chapter_number, "tendency": req.tendency},
            db=db,
        )
    db.commit()
    try:
        chapter, issues, stats, guard_result, review_result, preflight = (
            await generate_chapter(
                db, project, chapter_number, req.tendency,
                revision=req.revision.strip(),
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    resp = GenerateChapterResponse.model_validate(chapter, from_attributes=True)
    resp.consistency_issues = issues
    resp.extraction_stats = stats
    resp.ai_flavor = _flavor_dict(chapter.final_content)
    resp.word_guard_action = guard_result.action
    resp.split_info = guard_result.split_info
    resp.review = review_result
    resp.gate = _gate_payload(chapter, issues)
    resp.preflight = {"warnings": preflight}
    resp.order_version = _confirmed_order_version(db, project_id, chapter_number)
    _fill_handoff(db, chapter, resp)
    return resp


@router.post("/{chapter_number}/generate-async")
async def generate_async(
    project_id: int,
    chapter_number: int,
    req: GenerateChapterRequest,
    db: Session = Depends(get_db),
):
    """异步生成:立即返回 job_id,前端轮询 /api/jobs/{job_id} 看五段进度。"""
    get_project_or_404(db, project_id)  # 先校验存在
    # 防重复提交:同一项目同时只跑一个章节任务(生成/队列/一致性同步/翻新/样稿链)。
    # 同章已在生成 → 直接复用该任务(前端接上轮询);他章/队列在跑 → 明确拒绝。
    busy_other = (
        list_running(f"refresh-{project_id}-")
        + list_running(f"sample-chain-{project_id}")
        + list_running(f"continuation-scan-{project_id}")
        + list_running(f"continuation-analyze-{project_id}")
        + list_running(f"continuation-outline-{project_id}")
        + list_running(f"continuation-sample-{project_id}")
    )
    if busy_other:
        raise HTTPException(
            status_code=409,
            detail=f"项目有其他写章任务在进行中({busy_other[0][1]['stage']}),请等它完成再发起生成。",
        )
    for jid, job in list_running(f"chapter-{project_id}-") + list_running(f"re-extract-{project_id}-"):
        tail = job["kind"].rsplit("-", 1)[1]
        if not tail.isdigit():
            raise HTTPException(
                status_code=409,
                detail=f"连写队列还在进行中({job['stage']}),请等它完成再单独生成。",
            )
        running_num = int(tail)
        if job["kind"].startswith("chapter-") and running_num == chapter_number:
            return {"job_id": jid}
        raise HTTPException(
            status_code=409,
            detail=f"第 {running_num} 章的任务还在进行中({job['stage']}),请等它完成再发起新的生成。",
        )
    job_id = create_job(f"chapter-{project_id}-{chapter_number}")
    # 任务体与「按问题修订」共用一份(见 _job.py),此处只声明本路径的差异项
    fire_and_track(run_chapter_job(
        job_id=job_id,
        project_id=project_id,
        chapter_number=chapter_number,
        tendency=req.tendency,
        revision=req.revision.strip(),
    ))
    return {"job_id": job_id}


class GenerateQueueRequest(BaseModel):
    chapter_numbers: list[int] = Field(min_length=1, max_length=50)
    tendency: dict = Field(default_factory=dict)


@router.post("/generate-queue")
async def generate_queue(
    project_id: int,
    req: GenerateQueueRequest,
    db: Session = Depends(get_db),
):
    """连写队列:勾选多章排队,后台按章号顺序串行生成(滚动摘要链依赖顺序)。

    一个 job 跑到底;某章失败即停止(后续章依赖它的前情摘要),已完成的章保留。
    """
    get_project_or_404(db, project_id)
    nums = sorted(set(req.chapter_numbers))
    # 校验:每章都得有蓝图
    have = {
        o.chapter_number
        for o in db.query(Outline.chapter_number).filter(Outline.project_id == project_id)
    }
    missing = [n for n in nums if n not in have]
    if missing:
        raise HTTPException(
            status_code=400, detail=f"第 {missing} 章还没有大纲蓝图,先去「大纲」生成。"
        )
    # 互斥:项目下任何章节任务(单章/队列/同步/翻新/样稿链)在跑都拒绝
    busy = (
        list_running(f"chapter-{project_id}-")
        + list_running(f"re-extract-{project_id}-")
        + list_running(f"refresh-{project_id}-")
        + list_running(f"sample-chain-{project_id}")
        + list_running(f"continuation-scan-{project_id}")
        + list_running(f"continuation-analyze-{project_id}")
        + list_running(f"continuation-outline-{project_id}")
        + list_running(f"continuation-sample-{project_id}")
    )
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"已有章节任务在进行中({busy[0][1]['stage']}),等它完成再排队。",
        )
    record_gen_inputs(
        kind="chapter-queue", project_id=project_id,
        payload={"chapter_numbers": req.chapter_numbers, "tendency": req.tendency},
        db=db,
    )
    db.commit()
    job_id = spawn_chapter_queue(project_id, nums, req.tendency)
    return {"job_id": job_id}


def spawn_chapter_queue(
    project_id: int, nums: list[int], tendency: dict | None = None
) -> str:
    """连写队列的统一入口:建任务 → 后台按章号顺序串行生成。

    老排队端点与续写修复线(write-queue,docs/38)共用;调用方各自做校验与留痕。
    """
    job_id = create_job(f"chapter-{project_id}-queue")
    fire_and_track(run_chapter_queue_job(job_id, project_id, nums, tendency or {}))
    return job_id


async def run_chapter_queue_job(
    job_id: str, project_id: int, nums: list[int], tendency: dict
) -> None:
    """连写队列执行体(从 generate-queue 端点抽出,行为逐行保持不变):
    续写修复线的门禁连写也走这里——两条入口一个执行体,修一处即修两处。"""
    completed: list[dict] = []
    pending = list(nums)
    total = len(pending)
    for i in range(1, total + 1):
        n = pending[i - 1]
        session = SessionLocal()
        try:
            project = session.get(Project, project_id)
            # 严格连写模式(docs/08 §5.5,queue_require_approved=True):
            # 下一章生成前要求上一章已人工审核通过(approved),否则队列暂停。
            # 宽松模式(默认)维持现状——仅 quarantined 暂停(见下方生成后判断)。
            if project.queue_require_approved and n > 1:
                prev = (
                    session.query(Chapter)
                    .filter(
                        Chapter.project_id == project_id,
                        Chapter.chapter_number == n - 1,
                    )
                    .first()
                )
                if prev is not None and prev.final_content and prev.status != "approved":
                    done = "、".join(str(c["chapter_number"]) for c in completed) or "无"
                    # 结构化中断(对齐 heavy refresh):remaining 从待生成章起,
                    # 前端据此挂「一键续跑」,用户不必手动重选区间
                    finish_job(job_id, {
                        "completed": completed, "total": total,
                        "stopped_at": n, "remaining": pending[i - 1:],
                        "quarantined": False,
                        "error": (
                            f"严格连写模式:第 {n - 1} 章尚未人工审核通过"
                            f"(当前状态:{prev.status}),已暂停(已完成:{done};"
                            "请先在章节列表审核通过该章,或关闭项目设置里的"
                            "「连写要求审核通过」后再继续)"
                        ),
                    })
                    return
            chapter, issues, _stats, guard_result, _review, _preflight = (
                await generate_chapter(
                    session, project, n, tendency,
                    progress=lambda s, _n=n, _i=i: update_stage(
                        job_id, f"[{_i}/{total}] 第 {_n} 章:{s}"
                    ),
                )
            )
            session.commit()
            # 若本章触发字数守卫拆章(N 拆成 N 和 N+1),后续所有未写章号整体顺移 +1,
            # 避免队列下一轮拿旧章号 N+1 把刚拆出的后半章静默覆盖重写。
            if getattr(guard_result, "action", None) == "split":
                for k in range(i, len(pending)):
                    if pending[k] > n:
                        pending[k] += 1
            # 一致性门禁拦截(quarantined):与"失败即停"同语义——该章未走章后
            # 抽取/摘要,后续章没有可靠的前情摘要可用,必须停下等人工处理。
            if chapter.status == "quarantined":
                blockers = [i for i in issues if i.get("severity") == "blocker"]
                desc = ";".join(
                    (i.get("description") or "")[:60] for i in blockers[:3]
                ) or "详见该章问题清单"
                done = "、".join(str(c["chapter_number"]) for c in completed) or "无"
                # 该章正文已生成(只是被拦),用户去写作页就地处理它;
                # remaining 从下一章起,不把本章塞回去重跑(否则"忽略放行后续跑又被拦"死循环)
                finish_job(job_id, {
                    "completed": completed, "total": total,
                    "stopped_at": n, "remaining": pending[i:],
                    "quarantined": True,
                    "error": (
                        f"第 {n} 章被一致性门禁拦截(quarantined):{desc}"
                        f"(已完成:{done};该章未抽取进圣经、未更新摘要,已停止。"
                        "请重写该章或确认忽略放行后再继续连写)"
                    ),
                })
                return
            completed.append({
                "chapter_number": n, "word_count": chapter.word_count,
            })
        except Exception as exc:  # noqa: BLE001 — 断链即停,保留已完成
            session.rollback()
            done = "、".join(str(c["chapter_number"]) for c in completed) or "无"
            # 结构化中断:剩余章(含失败的本章,重跑即续)交给前端一键续跑。
            # 402 欠费场景尤其重要——充值后点一下就接着写,不用手动重选区间。
            finish_job(job_id, {
                "completed": completed, "total": total,
                "stopped_at": n, "remaining": pending[i - 1:],
                "quarantined": False,
                "error": (
                    f"第 {n} 章生成失败:{normalize_job_error(exc)[:500]}"
                    f"(已完成:{done};后续章节依赖本章摘要,已停止)"
                ),
            })
            return
        finally:
            session.close()
    finish_job(job_id, {
        "completed": completed, "total": total,
        "stopped_at": None, "remaining": [],
        "quarantined": False, "error": None,
    })


def spawn_continuation_sample(project_id: int, chapter_number: int) -> str:
    """续写样张(docs/38 拍板③):走完整生成管线+全套门禁写一章,
    任务 kind 挂续写域(与章节任务互斥口径一致)。"""
    job_id = create_job(f"continuation-sample-{project_id}")
    fire_and_track(run_chapter_job(
        job_id=job_id,
        project_id=project_id,
        chapter_number=chapter_number,
        tendency={},
        revision="",
    ))
    return job_id
