# app/api/projects/blueprint.py
# -*- coding: utf-8 -*-
"""章节蓝图:分块生成全书目录(同步/异步)+ 滚动规划(卷纲 / 展开下一卷)+ 目录查询。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.audit import record_gen_inputs
from app.db.models import Outline, Project
from app.db.session import SessionLocal, get_db
from app.engines.intent import render_intent_block
from app.engines.pipeline.blueprint import generate_blueprint, save_blueprint
from app.engines.skills.packs import render_project_skill_block
from app.engines.tendency import assemble_tendency
from app.engines.tendency.assembler import dna_block_of, render_style_block
from app.engines.title_style import resolve_title_directive
from app.jobs import create_job, fail_job, finish_job, fire_and_track, list_running, normalize_job_error, update_stage
from app.llm.router import Task, get_adapter_for
from app.schemas.project import (
    GenerateBlueprintRequest,
    GenerateBlueprintResponse,
    OutlineOut,
)

from ._common import _get_project_or_404

router = APIRouter()


def _core_premise_text(db: Session, project_id: int) -> str:
    """主梗卡 → 蓝图注入文本(无梗卡/梗卡为空返回空串,prompt 零变化)。"""
    from app.db.models import Premise

    row = (
        db.query(Premise)
        .filter(Premise.project_id == project_id, Premise.kind == "main")
        .first()
    )
    if row is None or not (row.high_concept or "").strip():
        return ""
    lines = [f"高概念:{row.high_concept.strip()}"]
    if (row.payoff or "").strip():
        lines.append(f"兑现机制:{row.payoff.strip()}")
    beats = [str(b).strip() for b in (row.beats or []) if str(b).strip()]
    if beats:
        lines.append("兑现节拍:" + "、".join(f"第{i + 1}拍·{b}" for i, b in enumerate(beats)))
    bounds = [str(b).strip() for b in (row.boundaries or []) if str(b).strip()]
    if bounds:
        lines.append("边界禁忌(违反即崩梗,蓝图不得规划这些走向):" + "、".join(bounds))
    return "\n".join(lines)


@router.post("/{project_id}/blueprint", response_model=GenerateBlueprintResponse)
async def generate_project_blueprint(
    project_id: int,
    req: GenerateBlueprintRequest,
    db: Session = Depends(get_db),
):
    """基于已有架构,分块生成全书章节蓝图并落库。"""
    project = _get_project_or_404(db, project_id)
    if project.architecture is None:
        raise HTTPException(
            status_code=400, detail="请先生成顶层架构(POST .../architecture)"
        )

    from app.engines.pipeline.architecture import ArchitectureResult

    arch_text = ArchitectureResult(
        core_seed=project.architecture.core_seed,
        character_dynamics=project.architecture.character_dynamics,
        world_building=project.architecture.world_building,
        plot_architecture=project.architecture.plot_architecture,
    ).full_text
    from app.engines.common import constitution_block

    arch_text += constitution_block(project)

    chapters, warnings = await generate_blueprint(
        novel_architecture=arch_text,
        core_premise=_core_premise_text(db, project.id),
        skill_block=render_project_skill_block(db, project, "outline"),
        number_of_chapters=project.target_chapters,
        tendency=req.tendency,
        global_tendency=project.global_tendency,
        title_directive=resolve_title_directive(req.title_style, req.title_directive),
        word_number=project.target_words_per_chapter,
        directive=req.directive,
        intent_block=render_intent_block(project),
    )
    outlines = save_blueprint(db, project, chapters)
    db.commit()
    return GenerateBlueprintResponse(
        outlines=[OutlineOut.model_validate(o) for o in outlines],
        warnings=warnings,
    )


async def run_blueprint_pipeline(
    session: Session,
    p: Project,
    *,
    tendency: dict | None = None,
    title_style: str = "",
    title_directive: str = "",
    directive: str = "",
    report=None,
    end_chapter_limit: int | None = None,
    start_chapter: int = 1,
    extra_block: str = "",
) -> dict:
    """全书蓝图流水线:滚动规划(长书先出卷纲)→ 分块生成 → 落库,返回 job 载荷。

    从端点 runner 抽出来给「一键铺章」与「全链后台」(chain.py)共用——滚动规划
    纪律只有一套,两条路不许分叉(docs/32 §2.2)。
    end_chapter_limit:只铺到这一章为止(先小后大:样稿阶段先出前三章)。
    start_chapter:从第几章开始铺(全链接着样稿章往下铺,已成文的前几章不重铺)。
    extra_block:追加的硬约束块(如「已写前三章是既成事实」),空串零变化。
    """
    intent_block = render_intent_block(p) + (extra_block or "")
    arch_text = _arch_text(p) + _sequel_prev_block(session, p.id)
    end_chapter = end_chapter_limit
    if end_chapter_limit is None and p.target_chapters > ROLLING_THRESHOLD:
        style_block = render_style_block(
            assemble_tendency("outline", tendency, p.global_tendency)
        ) + dna_block_of(p.dna)
        if report:
            report("生成全书卷纲(指南针)")
        segments = await _ensure_macro_plan(session, p, style_block + intent_block)
        end_chapter = min(segments[0]["end"], p.target_chapters)

    record_gen_inputs(
        kind="blueprint", project_id=p.id,
        payload={
            "directive": directive, "title_style": title_style,
            "title_directive": title_directive, "end_chapter": end_chapter,
            "start_chapter": start_chapter, "target_chapters": p.target_chapters,
        },
        db=session,
    )
    chapters, warnings = await generate_blueprint(
        core_premise=_core_premise_text(session, p.id),
        skill_block=render_project_skill_block(session, p, "outline"),
        novel_architecture=arch_text,
        number_of_chapters=p.target_chapters,
        tendency=tendency,
        global_tendency=p.global_tendency,
        progress=report,
        start_chapter=start_chapter,
        end_chapter=end_chapter,
        title_directive=resolve_title_directive(title_style, title_directive),
        word_number=p.target_words_per_chapter,
        directive=directive,
        intent_block=intent_block,
    )
    if report:
        report("落库中")
    outlines = save_blueprint(session, p, chapters)
    return {
        "outlines": [OutlineOut.model_validate(o).model_dump() for o in outlines],
        "warnings": warnings,
    }


@router.post("/{project_id}/blueprint-async")
async def generate_project_blueprint_async(
    project_id: int,
    req: GenerateBlueprintRequest,
    db: Session = Depends(get_db),
):
    """异步生成蓝图:立即返回 job_id,前端轮询 /api/jobs/{job_id} 看分块进度。"""
    project = _get_project_or_404(db, project_id)
    if project.architecture is None:
        raise HTTPException(
            status_code=400, detail="请先生成顶层架构(POST .../architecture)"
        )
    # 防重复提交:同项目蓝图任务已在跑 → 复用
    for jid, _job in list_running(f"blueprint-{project_id}"):
        if _job["kind"] == f"blueprint-{project_id}":
            return {"job_id": jid}
    job_id = create_job(f"blueprint-{project_id}")

    async def runner() -> None:
        session = SessionLocal()
        try:
            p = session.get(Project, project_id)
            result = await run_blueprint_pipeline(
                session, p,
                tendency=req.tendency,
                title_style=req.title_style,
                title_directive=req.title_directive,
                directive=req.directive,
                report=lambda s: update_stage(job_id, s),
            )
            session.commit()
            finish_job(job_id, result)
        except Exception as exc:  # noqa: BLE001 — 任务失败进 job 状态
            session.rollback()
            fail_job(job_id, normalize_job_error(exc)[:500])
        finally:
            session.close()

    fire_and_track(runner())
    return {"job_id": job_id}


# ---------- 滚动规划:卷纲 + 分段蓝图 ----------

# 每卷章数与启用阈值:目标超过阈值的书走滚动规划(先出卷纲,首铺一卷,写到卷尾再展开)。\n# 150 以内一次铺完体验更好(量不大);超过才分卷——超长篇的章级细节一次铺既贵又质量差
SEGMENT_SIZE = 30
ROLLING_THRESHOLD = 150
# 开放式连载自动续订步长:铺满当前批次后再「展开下一卷」,体量顺延这么多章继续写
_SERIAL_EXTEND_CHAPTERS = 30


def _sequel_prev_block(session, project_id: int) -> str:
    """续集前情块(docs/20 同批):第 0 章摘要行(开续集时写入)→ 拼进架构文本。

    普通书没有第 0 章摘要行 → 空串,蓝图 prompt 字节级不变。
    """
    from app.db.models import ChapterSummary

    row = (
        session.query(ChapterSummary)
        .filter(ChapterSummary.project_id == project_id, ChapterSummary.chapter_number == 0)
        .first()
    )
    text = (row.rolling_summary if row else "").strip()
    if not text:
        return ""
    return (
        "\n【前情提要(本书是续集,以下是上一部的全部前情。蓝图必须无缝衔接"
        "这些人物、事件与未收束的线,不得矛盾或重讲)】\n" + text + "\n"
    )


def _arch_text(p: Project) -> str:
    from app.engines.pipeline.architecture import ArchitectureResult

    from app.engines.common import constitution_block

    return ArchitectureResult(
        core_seed=p.architecture.core_seed,
        character_dynamics=p.architecture.character_dynamics,
        world_building=p.architecture.world_building,
        plot_architecture=p.architecture.plot_architecture,
    ).full_text + constitution_block(p)


async def _ensure_macro_plan(
    session, p: Project, style_block: str, planned_upto: int = 0
) -> list[dict]:
    """卷纲缺失时生成一次(指南针,全书方向锚点)。幂等。

    planned_upto:已规划到的章号(续订场景用)——开放式连载重出卷纲时,让前段
    卷目标与已成文蓝图相容,模型重点规划新段。
    """
    import math

    from app.engines.consistency.extractor import parse_llm_json
    from app.prompts.rolling import MACRO_PLAN_PROMPT

    if p.macro_plan:
        return p.macro_plan
    segment_count = math.ceil(p.target_chapters / SEGMENT_SIZE)
    # 模板本体是评测基线指纹(rolling.MACRO_PLAN_PROMPT),连载式的差异全走
    # style_directives 里的 hard_note 注入,模板一字不动。
    if p.open_ended:
        hard_note = (
            f"\n注意:本书为开放式连载(全书结局未定),卷纲只规划当前批次的 "
            f"{p.target_chapters} 章;模板里「最后一卷完成架构中的终局」对本书不适用,"
            "最后一段的卷目标写成「本批次收束点:悬念半解、留最大钩子」,不是全书结局。"
        )
        if planned_upto > 0:
            hard_note += (
                f"\n注意:第 1-{planned_upto} 章蓝图已成文,前段卷目标必须与已定走向相容,"
                f"重点规划第 {planned_upto + 1} 章到当前批次结尾。"
            )
    else:
        hard_note = (
            f"\n注意:全书共 {p.target_chapters} 章是作者拍板的体量承诺,"
            "分卷与节奏必须按这个总章数规划,不得擅自压缩或膨胀总章数。"
        )
    prompt = MACRO_PLAN_PROMPT.format(
        number_of_chapters=p.target_chapters,
        novel_architecture=_arch_text(p),
        style_directives=style_block + hard_note,
        segment_count=segment_count,
        segment_size=SEGMENT_SIZE,
    )
    raw = await get_adapter_for(Task.BLUEPRINT).ask(prompt)
    data = parse_llm_json(raw)
    segments = []
    cursor = 1
    for seg in (data.get("segments") or [])[:segment_count]:
        if not isinstance(seg, dict) or not str(seg.get("goal") or "").strip():
            continue
        end = min(int(seg.get("end") or (cursor + SEGMENT_SIZE - 1)), p.target_chapters)
        if end < cursor:
            continue
        segments.append({"start": cursor, "end": end, "goal": str(seg["goal"]).strip()})
        cursor = end + 1
    # 模型没铺满目标章数:兜底补一卷到结尾
    if cursor <= p.target_chapters:
        segments.append({
            "start": cursor, "end": p.target_chapters,
            "goal": (
                "本批次收束:悬念半解、留最大钩子(非全书结局,连载式)。"
                if p.open_ended
                else "收束全部主线与伏笔,完成架构中的终局。"
            ),
        })
    if not segments:
        raise RuntimeError("卷纲生成失败(模型输出无法解析),请重试。")
    p.macro_plan = segments
    session.commit()
    return segments


def _segment_for(segments: list[dict], chapter: int) -> tuple[dict, dict | None]:
    """chapter 所在卷及下一卷(无则 None)。"""
    for i, seg in enumerate(segments):
        if seg["start"] <= chapter <= seg["end"]:
            return seg, segments[i + 1] if i + 1 < len(segments) else None
    return segments[-1], None


def _next_goal_text(next_seg: dict | None, open_ended: bool) -> str:
    """展开段的「下一卷预告」注入文本。

    契约式最后一段=收束全书;连载式最后一段=本批次收束点(留钩子,不是结局)——
    否则模板「本卷结尾要为下一卷埋好势能」会把模型往写结局上带,违背连载式设计。
    """
    if next_seg is not None:
        return next_seg["goal"]
    if open_ended:
        return (
            "(本书为开放式连载,下一卷尚未规划:把本卷结尾写成「本批次收束点:"
            "悬念半解、留最大钩子」,不是全书结局,势能留给续订后的下一卷)"
        )
    return "(已是最终卷,收束全书)"


def _written_state_block(session, p: Project, seg: dict, next_seg: dict | None) -> str:
    """展开下一卷时注入的已成文状态(前情摘要 + 未回收伏笔 + 卷目标)。"""
    from app.db.models import Chapter, Foreshadowing
    from app.db.models.summary import ChapterSummary
    from app.prompts.rolling import ROLLING_CONTEXT_BLOCK

    last_written = (
        session.query(Chapter)
        .filter(Chapter.project_id == p.id, Chapter.final_content != "")
        .order_by(Chapter.chapter_number.desc())
        .first()
    )
    written_upto = last_written.chapter_number if last_written else 0
    srow = (
        session.query(ChapterSummary)
        .filter(
            ChapterSummary.project_id == p.id,
            ChapterSummary.chapter_number == written_upto,
        )
        .first()
        if written_upto
        else None
    )
    rolling = (srow.rolling_summary if srow else "") or "(尚无成文,按蓝图衔接上下卷)"
    fores = (
        session.query(Foreshadowing)
        .filter(
            Foreshadowing.project_id == p.id,
            Foreshadowing.status.in_(("planted", "reinforced")),
        )
        .order_by(Foreshadowing.chapter_planted)
        .limit(20)
        .all()
    )
    fore_lines = "\n".join(
        f"- 「{f.description}」(第{f.chapter_planted}章埋,预期第{f.expected_payoff_chapter or '?'}章收)"
        for f in fores
    ) or "(无)"
    return ROLLING_CONTEXT_BLOCK.format(
        start=seg["start"], end=seg["end"], segment_goal=seg["goal"],
        next_goal=_next_goal_text(next_seg, p.open_ended),
        written_upto=written_upto, rolling_summary=rolling[:2500],
        open_foreshadows=fore_lines,
    )


@router.post("/{project_id}/blueprint-extend-async")
async def extend_blueprint_async(project_id: int, db: Session = Depends(get_db)):
    """展开下一卷蓝图:按卷纲 + 已成文状态规划下一段章节。滚动规划核心。"""
    project = _get_project_or_404(db, project_id)
    if project.architecture is None:
        raise HTTPException(status_code=400, detail="请先生成顶层架构")
    max_outline = (
        db.query(Outline.chapter_number)
        .filter(Outline.project_id == project_id)
        .order_by(Outline.chapter_number.desc())
        .first()
    )
    planned_upto = max_outline[0] if max_outline else 0
    if planned_upto == 0:
        raise HTTPException(status_code=400, detail="还没有首卷蓝图,请先「生成蓝图」")
    # 去重必须先于任何写库变更:防并发连点导致 target_chapters 被重复 +30
    for jid, _job in list_running(f"blueprint-{project_id}"):
        if _job["kind"] == f"blueprint-{project_id}":
            return {"job_id": jid}
    renewed_to: int | None = None
    if planned_upto >= project.target_chapters:
        if not project.open_ended:
            raise HTTPException(status_code=400, detail="全书蓝图已铺满,无需展开")
        # 开放式连载:铺满当前批次 → 自动续订(体量顺延;若有已锁定骨架段则保留锁定段,
        # 不整块清空,避免违背「锁定段绝不被覆盖」铁律)。
        project.target_chapters += _SERIAL_EXTEND_CHAPTERS
        if isinstance(project.macro_plan, list):
            locked_only = [s for s in project.macro_plan if isinstance(s, dict) and s.get("locked")]
            project.macro_plan = locked_only or None
        else:
            project.macro_plan = None
        db.commit()
        renewed_to = project.target_chapters
    # 触发即记:请求体没有用户输入,记触发时的规划状态(含连载自动续订)
    record_gen_inputs(
        kind="blueprint-extend", project_id=project_id,
        payload={
            "planned_upto": planned_upto, "renewed_to": renewed_to,
            "target_chapters": project.target_chapters, "open_ended": project.open_ended,
        },
    )
    job_id = create_job(f"blueprint-{project_id}")

    async def runner() -> None:
        session = SessionLocal()
        try:
            p = session.get(Project, project_id)
            style_block = render_style_block(
                assemble_tendency("outline", {}, p.global_tendency)
            ) + dna_block_of(p.dna)
            update_stage(job_id, "读取卷纲与前情状态")
            segments = await _ensure_macro_plan(session, p, style_block, planned_upto)
            start = planned_upto + 1
            seg, next_seg = _segment_for(segments, start)
            end = min(seg["end"], p.target_chapters)
            context = _written_state_block(session, p, seg, next_seg)
            # 上一卷蓝图尾部:衔接用
            tail_outlines = (
                session.query(Outline)
                .filter(Outline.project_id == project_id)
                .order_by(Outline.chapter_number.desc())
                .limit(4)
                .all()
            )
            prev_tail = "\n".join(
                f"第{o.chapter_number}章 {o.title}:{o.summary}"
                for o in reversed(tail_outlines)
            )
            chapters, warnings = await generate_blueprint(
                core_premise=_core_premise_text(session, p.id),
                skill_block=render_project_skill_block(session, p, "outline"),
                novel_architecture=_arch_text(p) + _sequel_prev_block(session, p.id) + context,
                number_of_chapters=p.target_chapters,
                global_tendency=p.global_tendency,
                progress=lambda s: update_stage(job_id, s),
                start_chapter=start,
                end_chapter=end,
                previous_tail=prev_tail,
                word_number=p.target_words_per_chapter,
                intent_block=render_intent_block(p),
            )
            update_stage(job_id, "落库中")
            outlines = save_blueprint(session, p, chapters)
            session.commit()
            finish_job(job_id, {
                "outlines": [OutlineOut.model_validate(o).model_dump() for o in outlines],
                "warnings": warnings,
                "planned_range": [start, end],
                # 非空 = 本次触发了连载续订(体量已顺延到这个章数)
                "renewed_to": renewed_to,
            })
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            fail_job(job_id, normalize_job_error(exc)[:500])
        finally:
            session.close()

    fire_and_track(runner())
    return {"job_id": job_id}


@router.get("/{project_id}/outlines", response_model=list[OutlineOut])
async def list_outlines(
    project_id: int, db: Session = Depends(get_db)
) -> list[Outline]:
    _get_project_or_404(db, project_id)
    return list(
        db.query(Outline)
        .filter(Outline.project_id == project_id)
        .order_by(Outline.chapter_number)
    )
