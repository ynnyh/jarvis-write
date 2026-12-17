# app/api/polish.py
# -*- coding: utf-8 -*-
"""润色接口:整章 / 选段,锁情节改文笔 + 去 AI 味。

POST /api/projects/{id}/polish/chapter/{n}   润色整章(不落库,返回润色稿供预览)
POST /api/projects/{id}/polish/chapter/{n}/apply  把上一次润色稿写回定稿
POST /api/projects/{id}/chapters/{n}/polish-fragment  阅读时点选段落润色(带用户方向)
POST /api/polish/segment                     润色任意选段(前端选中文本直接传)
POST /api/polish/ai-flavor                   只做 AI 味检测(不调 LLM,秒回)
"""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_project_or_404
from app.api.sse import STREAM_HEADERS, sse_event
from app.audit import record_gen_inputs
from app.auth import get_current_user
from app.chapter_versions import snapshot_chapter
from app.db.models import Chapter, Outline, WritingCard
from app.db.session import get_db
from app.engines.polish import (
    ai_flavor_report,
    craft_fragment,
    discuss_fragment,
    discuss_fragment_stream,
    polish_fragment,
    polish_text,
)
from app.engines.tendency.assembler import voice_block_of
from app.jobs import list_running, spawn_job
from app.schemas.tendency import Tendency

router = APIRouter(tags=["polish"], dependencies=[Depends(get_current_user)])


class SegmentPolishRequest(BaseModel):
    text: str = Field(min_length=1)
    tendency: Tendency = Field(default_factory=dict)


class ChapterPolishRequest(BaseModel):
    tendency: Tendency = Field(default_factory=dict)
    # ③档整章优化:AI 窄栏多轮对话蒸馏出的修改意见,透传进润色 prompt(锁情节铁律仍优先)。
    # 上限对齐 generate 的 revision(500):二者共用 revise-discuss 蒸馏出的同一份 directive。
    directive: str = Field(default="", max_length=500)


class PolishResult(BaseModel):
    polished: str
    locked_facts: list[str]
    violations: list[dict]
    flavor_before: dict
    flavor_after: dict


class ApplyPolishRequest(BaseModel):
    polished_text: str = Field(min_length=1)
    # 乐观并发:发起整章优化那一刻的正文基线。整章优化耗时数分钟,其间用户可能在正文里
    # 手改了某段(写进 final_content)。若不校验就整章覆盖,会静默吞掉这些手改。
    # 传了 base_content 且当前定稿已与之不一致 → 返回 409,由前端显性处理(重选/强制)。
    # None = 不校验(用户已在冲突提示里确认强制覆盖)。
    base_content: str | None = None


class FlavorRequest(BaseModel):
    text: str = Field(min_length=1)


class DistillStyleRequest(BaseModel):
    sample: str = Field(min_length=100, max_length=6000)


@router.post("/api/polish/distill-style")
async def distill_style_endpoint(req: DistillStyleRequest):
    """样文六维风格蒸馏:输入 100-6000 字参考样文,提炼六维可执行仿写指令。"""
    from app.engines.polish.style_distill import (
        distill_style_from_sample,
        render_distilled_style,
    )

    try:
        profile = await distill_style_from_sample(req.sample)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "profile": profile,
        "rendered": render_distilled_style(profile),
    }


def _chapter(db: Session, project_id: int, n: int) -> Chapter:
    ch = (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.chapter_number == n)
        .first()
    )
    if ch is None or not ch.final_content:
        raise HTTPException(status_code=404, detail=f"第 {n} 章尚无定稿正文")
    return ch


def _cards(db: Session, project_id: int) -> list[SimpleNamespace]:
    """本书的写作手法卡快照(含未启用的,渲染时按 enabled 过滤)。

    返回脱离 ORM 的普通对象:异步端点的 job 协程跑在请求 session 之外,
    直接带 ORM 实例过去,延迟取属性会撞上已关闭的 session(DetachedInstance)。
    """
    return [
        SimpleNamespace(title=c.title, body=c.body, enabled=c.enabled, sort=c.sort)
        for c in db.query(WritingCard)
        .filter(WritingCard.project_id == project_id)
        .all()
    ]


@router.post("/api/projects/{project_id}/polish/chapter/{n}", response_model=PolishResult)
async def polish_chapter(
    project_id: int, n: int, req: ChapterPolishRequest, db: Session = Depends(get_db)
):
    """润色整章(返回润色稿,不落库;满意后再调 /apply)。"""
    project = get_project_or_404(db, project_id)
    ch = _chapter(db, project_id, n)
    record_gen_inputs(
        kind="polish-chapter", project_id=project_id,
        payload={"chapter_number": n, "tendency": req.tendency, "directive": req.directive},
        db=db,
    )
    db.commit()
    try:
        result = await polish_text(
            ch.final_content,
            req.tendency,
            project.global_tendency,
            directive=req.directive,
            cards=_cards(db, project_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return PolishResult(**result)


@router.post("/api/projects/{project_id}/polish/chapter/{n}/async")
async def polish_chapter_async(
    project_id: int, n: int, req: ChapterPolishRequest, db: Session = Depends(get_db)
):
    """异步版整章润色:立即返回 job_id(整章 2-6 分钟,不再让前端死等)。"""
    project = get_project_or_404(db, project_id)
    ch = _chapter(db, project_id, n)
    # 同章润色任务已在跑 → 复用
    for jid, job in list_running(f"polish-{project_id}-"):
        if job["kind"] == f"polish-{project_id}-{n}":
            return {"job_id": jid}
    record_gen_inputs(
        kind="polish-chapter", project_id=project_id,
        payload={"chapter_number": n, "tendency": req.tendency, "directive": req.directive},
        db=db,
    )
    db.commit()
    text, global_tendency = ch.final_content, project.global_tendency
    cards = _cards(db, project_id)

    async def work(progress):
        progress(f"AI 正在润色第 {n} 章")
        return await polish_text(
            text, req.tendency, global_tendency, directive=req.directive, cards=cards
        )

    return {"job_id": spawn_job(f"polish-{project_id}-{n}", work)}


@router.post("/api/projects/{project_id}/polish/chapter/{n}/apply")
async def apply_chapter_polish(
    project_id: int, n: int, req: ApplyPolishRequest, db: Session = Depends(get_db)
):
    """把润色稿写回定稿(用户确认后)。

    带 base_content 时做乐观并发校验:整章优化耗时数分钟,其间用户可能手改了正文,
    此时整章覆盖会静默吞掉手改 → 返回 409,由前端提示「放弃重来」或用户显式强制覆盖
    (强制时旧内容已随下方 snapshot_chapter 存入版本历史,可回退,不会真丢)。
    """
    get_project_or_404(db, project_id)
    ch = _chapter(db, project_id, n)
    if (
        req.base_content is not None
        and (ch.final_content or "").strip() != req.base_content.strip()
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "正文在优化期间被改动过(可能你手改了某段)。为避免覆盖这些改动,"
                "请「放弃这版」后重新优化;若确认要用这版覆盖,可选择强制应用"
                "(被覆盖的内容已存入版本历史,可回退)。"
            ),
        )
    # 覆盖前留一版:润色不满意可回退到润色前
    snapshot_chapter(db, ch, source="polished")
    ch.final_content = req.polished_text.strip()
    ch.word_count = len(ch.final_content)
    db.commit()
    return {"status": "applied", "chapter_number": n, "word_count": ch.word_count}


@router.post("/api/projects/{project_id}/polish/segment", response_model=PolishResult)
async def polish_segment_in_project(
    project_id: int, req: SegmentPolishRequest, db: Session = Depends(get_db)
):
    """润色选段(带项目全局倾向)。"""
    project = get_project_or_404(db, project_id)
    record_gen_inputs(
        kind="polish-segment", project_id=project_id,
        payload={"text": req.text, "tendency": req.tendency},
        db=db,
    )
    db.commit()
    try:
        result = await polish_text(
            req.text, req.tendency, project.global_tendency, cards=_cards(db, project_id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return PolishResult(**result)


@router.post("/api/projects/{project_id}/polish/segment-async")
async def polish_segment_async(
    project_id: int, req: SegmentPolishRequest, db: Session = Depends(get_db)
):
    """异步版选段润色:立即返回 job_id。"""
    project = get_project_or_404(db, project_id)
    global_tendency = project.global_tendency
    cards = _cards(db, project_id)
    record_gen_inputs(
        kind="polish-segment", project_id=project_id,
        payload={"text": req.text, "tendency": req.tendency},
        db=db,
    )
    db.commit()

    async def work(progress):
        progress("AI 正在润色选段")
        return await polish_text(req.text, req.tendency, global_tendency, cards=cards)

    return {"job_id": spawn_job(f"polish-segment-{project_id}", work)}


@router.post("/api/polish/segment", response_model=PolishResult)
async def polish_segment(req: SegmentPolishRequest):
    """润色任意选段(无项目上下文)。"""
    record_gen_inputs(
        kind="polish-segment",
        payload={"text": req.text, "tendency": req.tendency},
    )
    try:
        result = await polish_text(req.text, req.tendency)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return PolishResult(**result)


# ---------- 阅读中片段润色(带润色方向) ----------

_MAX_FRAGMENT_CHARS = 2000


class FragmentPolishRequest(BaseModel):
    fragment: str = ""
    direction: str = Field(default="", max_length=200)


class FragmentPolishResult(BaseModel):
    polished: str
    notes: str | None = None


@router.post(
    "/api/projects/{project_id}/chapters/{n}/polish-fragment",
    response_model=FragmentPolishResult,
)
async def polish_chapter_fragment(
    project_id: int, n: int, req: FragmentPolishRequest, db: Session = Depends(get_db)
):
    """润色章节中的单个段落(阅读器点选):注入本章蓝图摘要作上下文,
    只改文笔不改情节,遵循用户润色方向。不落库,由前端确认后替换。"""
    project = get_project_or_404(db, project_id)
    ch = (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.chapter_number == n)
        .first()
    )
    if ch is None:
        raise HTTPException(status_code=404, detail=f"第 {n} 章尚未生成")

    fragment = req.fragment.strip()
    if not fragment:
        raise HTTPException(status_code=400, detail="待润色片段不能为空")
    if len(fragment) > _MAX_FRAGMENT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"片段最长 {_MAX_FRAGMENT_CHARS} 字,当前 {len(fragment)} 字",
        )
    record_gen_inputs(
        kind="polish-fragment", project_id=project_id,
        payload={"chapter_number": n, "fragment": fragment, "direction": req.direction},
        db=db,
    )
    db.commit()

    outline = (
        db.query(Outline)
        .filter(Outline.project_id == project_id, Outline.chapter_number == n)
        .first()
    )
    try:
        result = await polish_fragment(
            fragment,
            req.direction,
            outline.summary if outline else "",
            voice_block=voice_block_of(project.global_tendency),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FragmentPolishResult(**result)


# ---------- 阅读/写作中的选区 craft 微工具(描写/扩写/头脑风暴) ----------


class FragmentCraftRequest(BaseModel):
    fragment: str = ""
    mode: str = Field(default="describe")  # describe / expand / brainstorm
    note: str = Field(default="", max_length=200)  # 作者补充要求(可空)


class FragmentCraftResult(BaseModel):
    mode: str
    rewrite: str | None = None  # describe/expand:改写后片段(走 diff 替换)
    ideas: list[str] | None = None  # brainstorm:点子列表(不改正文)
    notes: str | None = None


@router.post(
    "/api/projects/{project_id}/chapters/{n}/craft-fragment",
    response_model=FragmentCraftResult,
)
async def craft_chapter_fragment(
    project_id: int, n: int, req: FragmentCraftRequest, db: Session = Depends(get_db)
):
    """对章节中选中的片段做 craft 微工具处理(描写/扩写/头脑风暴):注入本章蓝图摘要作上下文。
    describe/expand 返回改写稿(前端 diff 后确认替换,与润色同一写回链路),brainstorm 返回点子列表。
    不落库。"""
    project = get_project_or_404(db, project_id)
    ch = (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.chapter_number == n)
        .first()
    )
    if ch is None:
        raise HTTPException(status_code=404, detail=f"第 {n} 章尚未生成")

    fragment = req.fragment.strip()
    if not fragment:
        raise HTTPException(status_code=400, detail="待处理片段不能为空")
    if len(fragment) > _MAX_FRAGMENT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"片段最长 {_MAX_FRAGMENT_CHARS} 字,当前 {len(fragment)} 字",
        )

    outline = (
        db.query(Outline)
        .filter(Outline.project_id == project_id, Outline.chapter_number == n)
        .first()
    )
    try:
        result = await craft_fragment(
            fragment,
            req.mode,
            req.note,
            outline.summary if outline else "",
            voice_block=voice_block_of(project.global_tendency),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FragmentCraftResult(**result)


# ---------- 阅读中就选段与 AI 对话(可解释 / 可给改写建议) ----------

_MAX_DISCUSS_MESSAGES = 40


class DiscussMessage(BaseModel):
    role: str = Field(description="user / assistant")
    content: str = Field(min_length=1)


class DiscussRequest(BaseModel):
    # 置空 = 无选段的整章自由问答(AI 窄栏「随便问」),只答不改,不产出 suggestion
    target: str = Field(default="", description="选中、正在讨论的段落原文;空=整章自由问答")
    messages: list[DiscussMessage] = Field(default_factory=list)


class DiscussResult(BaseModel):
    reply: str
    # 非空 = 模型给出的改写后完整段落;前端浮出「采用此改写」,走替换+同步链路
    suggestion: str | None = None


@router.post(
    "/api/projects/{project_id}/chapters/{n}/discuss",
    response_model=DiscussResult,
)
async def discuss_chapter_fragment(
    project_id: int, n: int, req: DiscussRequest, db: Session = Depends(get_db)
):
    """就选中段落与 AI 多轮对话:读不懂可问、不对味可聊着改。

    注入本章蓝图摘要 + 选段在定稿正文中的上下文(前后各一段),
    模型给出改写建议时返回 suggestion,由前端确认后替换(复用润色链路)。
    target 置空 = 无选段的整章自由问答(AI 窄栏):注入整章正文节选,只答不改。
    """
    get_project_or_404(db, project_id)
    ch = (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.chapter_number == n)
        .first()
    )
    if ch is None:
        raise HTTPException(status_code=404, detail=f"第 {n} 章尚未生成")

    target = req.target.strip()
    if len(target) > _MAX_FRAGMENT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"选段最长 {_MAX_FRAGMENT_CHARS} 字,当前 {len(target)} 字",
        )
    if len(req.messages) > _MAX_DISCUSS_MESSAGES:
        raise HTTPException(
            status_code=400, detail="对话过长,请开新的讨论"
        )
    record_gen_inputs(
        kind="polish-discuss", project_id=project_id,
        payload={
            "chapter_number": n, "target": target,
            "messages": [m.model_dump() for m in req.messages],
        },
        db=db,
    )
    db.commit()

    # 定位选段在定稿正文中的上下文(前后各一段窗口,仅供模型理解);无选段则跳过
    before = after = ""
    source = ch.final_content or ""
    if target:
        at = source.find(target)
        if at >= 0:
            before = source[:at]
            after = source[at + len(target):]

    outline = (
        db.query(Outline)
        .filter(Outline.project_id == project_id, Outline.chapter_number == n)
        .first()
    )
    try:
        result = await discuss_fragment(
            [m.model_dump() for m in req.messages],
            target,
            chapter_summary=outline.summary if outline else "",
            before=before,
            after=after,
            chapter_excerpt=source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"对话失败: {exc}") from exc
    return DiscussResult(**result)


@router.post("/api/projects/{project_id}/chapters/{n}/discuss-stream")
async def discuss_chapter_fragment_stream(
    project_id: int, n: int, req: DiscussRequest, db: Session = Depends(get_db)
):
    """discuss 的真流式版(SSE 打字机):逐字吐 reply,收尾给 suggestion。

    校验/上下文定位在请求上下文内完成(缺章走 HTTP 404、选段超长/对话超长走 400);
    进入 LLM 阶段后的错误(对话为空/上游失败)改走 SSE `error` 帧——此时 HTTP 头已
    200 发出,无法再改状态码。与同步 discuss 并存:前端优先走流式,老端点做回退/测试基线。
    """
    get_project_or_404(db, project_id)
    ch = (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.chapter_number == n)
        .first()
    )
    if ch is None:
        raise HTTPException(status_code=404, detail=f"第 {n} 章尚未生成")

    target = req.target.strip()
    if len(target) > _MAX_FRAGMENT_CHARS:
        raise HTTPException(
            status_code=400,
            detail=f"选段最长 {_MAX_FRAGMENT_CHARS} 字,当前 {len(target)} 字",
        )
    if len(req.messages) > _MAX_DISCUSS_MESSAGES:
        raise HTTPException(status_code=400, detail="对话过长,请开新的讨论")

    # 定位选段上下文(前后各一段,仅供模型理解);无选段则跳过。脱离请求上下文前拍平成普通值。
    before = after = ""
    source = ch.final_content or ""
    if target:
        at = source.find(target)
        if at >= 0:
            before = source[:at]
            after = source[at + len(target):]
    outline = (
        db.query(Outline)
        .filter(Outline.project_id == project_id, Outline.chapter_number == n)
        .first()
    )
    summary = outline.summary if outline else ""
    messages = [m.model_dump() for m in req.messages]
    record_gen_inputs(
        kind="polish-discuss", project_id=project_id,
        payload={"chapter_number": n, "target": target, "messages": messages},
        db=db,
    )
    db.commit()

    async def gen():
        try:
            async for kind, data in discuss_fragment_stream(
                messages, target, chapter_summary=summary,
                before=before, after=after, chapter_excerpt=source,
            ):
                if kind == "token":
                    yield sse_event("token", {"text": data})
                else:  # "done"
                    yield sse_event("done", data)
        except ValueError as exc:
            yield sse_event("error", {"detail": str(exc)})
        except Exception as exc:  # noqa: BLE001
            yield sse_event("error", {"detail": f"对话失败: {exc}"})

    return StreamingResponse(gen(), media_type="text/event-stream", headers=STREAM_HEADERS)


@router.post("/api/polish/ai-flavor")
async def check_ai_flavor(req: FlavorRequest):
    """只做 AI 味检测(纯规则,不调 LLM,即时返回)。含分类得分与命中明细。"""
    record_gen_inputs(kind="polish-flavor", payload={"text": req.text})
    return ai_flavor_report(req.text).to_dict()
