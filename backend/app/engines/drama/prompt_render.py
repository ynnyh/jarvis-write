# app/engines/drama/prompt_render.py
# -*- coding: utf-8 -*-
"""分镜三轨提示词:画风锚 + 角色锚 + 场景锚注入每一格(中文六层/英文/负面)。

一致性双保险:
1. 提示词要求锚段「逐字保留」;
2. 引擎兜底检查——LLM 漏了画风锚/角色锚,确定性前置拼接,保证注入永不落空。
分块调用(每块 8 格)防单次输出过长,块内风格上下文一致。
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.models import DramaEpisode, DramaShot, DramaStyleCard, Project
from app.engines.common import parse_llm_json_checked
from app.engines.drama.common import (
    character_anchor_maps,
    clip,
    episode_dict,
    match_character,
    scene_anchor_map,
    shots_payload,
)
from app.engines.drama.gender import gender_paren, gender_tag
from app.engines.drama.video import motion_fallback
from app.engines.media.anchors import ensure_style_anchors, merge_negative
from app.engines.media.negative import ensure_base
from app.llm.router import Task, get_adapter_for
from app.prompts.drama import SHOT_PROMPT_PROMPT
from app.engines.skills.packs import render_project_skill_block

logger = logging.getLogger("jarvis-write.drama.prompt_render")

_CHUNK = 8


class DramaPromptError(ValueError):
    """提示词渲染的业务性错误(信息直接上屏)。"""


def _shots_block(shots: list[DramaShot], extra: str = "") -> str:
    lines = []
    for s in shots:
        who = "、".join(s.characters or []) or "(无角色)"
        lines.append(
            f"- seq {s.seq}|场景:{s.scene_name or '(未指定)'}|角色:{who}"
            f"|景别:{s.shot_type}|运镜:{s.camera}|时长:{s.duration_s}s\n"
            f"  画面:{s.action_desc}\n"
            f"  台词:{s.dialogue or '(无)'}"
            + (f"\n  本格额外要求(必须照做):{extra}" if extra else "")
        )
    return "\n".join(lines)


def _anchor_blocks(
    shots: list[DramaShot], char_by_name, char_by_alias, scene_by_name
) -> tuple[str, str]:
    """收集本块镜头实际用到的角色/场景锚段,渲染成提示词块(中英一起给)。"""
    chars: dict[str, object] = {}
    scenes: dict[str, object] = {}
    for s in shots:
        for name in s.characters or []:
            card = match_character(name, char_by_name, char_by_alias)
            if card is not None:
                chars[card.name] = card
        if s.scene_name:
            card = scene_by_name.get(s.scene_name)
            if card is not None:
                scenes[card.name] = card

    # 性别写进角色锚:模型看着锚段写提示词,性别缺一栏它就自己猜,一猜就出岔
    char_lines = [
        f"【{c.name}】"
        + (f"{gender_tag(c.gender)};" if gender_tag(c.gender) else "")
        + f"{c.appearance_cn}\n  EN: {c.appearance_en}"
        for c in chars.values()
    ] or ["(本块镜头无角色卡命中,按分镜描述自行合理设计人物)"]
    scene_lines = [
        f"【{sc.name}】{sc.appearance_cn}\n  EN: {sc.appearance_en}"
        for sc in scenes.values()
    ] or ["(本块镜头无场景卡命中,按分镜场景名自行合理设计环境)"]
    return "\n".join(char_lines), "\n".join(scene_lines)


def _ensure_character_anchors(
    shot: DramaShot, prompt_cn: str, char_by_name, char_by_alias
) -> str:
    """角色锚兜底:出场角色的锁定外貌段缺失时前置补齐(每角色一次)。"""
    missing = []
    for name in shot.characters or []:
        card = match_character(name, char_by_name, char_by_alias)
        if card and card.appearance_cn and card.appearance_cn not in prompt_cn and card.name not in prompt_cn:
            # 带上「(女性)」:兜底拼进去的这段是生图站唯一能看到的性别线索
            missing.append(f"{card.name}{gender_paren(card.gender)}:{card.appearance_cn}")
    if not missing:
        return prompt_cn
    return "【角色锚】" + ";".join(missing) + "。" + prompt_cn


def _require_style(db: Session, project_id: int) -> DramaStyleCard:
    style = (
        db.query(DramaStyleCard)
        .filter(DramaStyleCard.project_id == project_id)
        .first()
    )
    if style is None or not (style.style_cn or style.style_en):
        raise DramaPromptError("先生成「美术风格卡」,全片画风统一靠它。")
    return style


def _write_prompts(
    shot: DramaShot,
    item: dict,
    style: DramaStyleCard,
    char_by_name,
    char_by_alias,
) -> bool:
    """把 LLM 给这一格的三轨提示词写进 shot(含锚段兜底注入)。

    返回是否真的写了:LLM 漏了这一格就保留旧提示词,不写空。
    """
    prompt_cn = clip(item.get("prompt_cn"), 1200)
    prompt_en = clip(item.get("prompt_en"), 800)
    negative = clip(item.get("negative"), 500)
    if not prompt_cn and not prompt_en:
        return False
    # 兜底注入:画风锚 + 角色锚(中文);英文画风锚;负面词基座(口径见 media.anchors)
    prompt_cn, prompt_en = ensure_style_anchors(prompt_cn, prompt_en, style.style_cn, style.style_en)
    prompt_cn = _ensure_character_anchors(shot, prompt_cn, char_by_name, char_by_alias)
    # 缺了才补共享基座(media/negative.ensure_base):风格卡里作者自己写的
    # 负面词更贴合这片子,不该被基座覆盖或加权(重复否定会过度压制主体)。
    negative = ensure_base(merge_negative(negative, style.negative), "drama")
    shot.prompt_cn = prompt_cn
    shot.prompt_en = prompt_en
    shot.negative = negative
    # 运动轨(图生视频用):模型漏给就按运镜栏兜底拼一条,这一栏空着 i2v 就没输入了
    motion_cn = clip(item.get("motion_cn"), 300)
    motion_en = clip(item.get("motion_en"), 300)
    fb_cn, fb_en = motion_fallback(shot)
    shot.motion_cn = motion_cn or fb_cn
    shot.motion_en = motion_en or fb_en
    return True


def _by_seq(data: dict) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for item in (data.get("shots") or []):
        if isinstance(item, dict) and item.get("seq") is not None:
            try:
                out[int(item["seq"])] = item
            except (TypeError, ValueError):  # seq 非数字:该条标注跳过
                continue
    return out


async def render_shot_prompts(
    db: Session, project: Project, episode: DramaEpisode, progress=lambda s: None
) -> dict:
    style = _require_style(db, project.id)

    shots = (
        db.query(DramaShot)
        .filter(DramaShot.episode_id == episode.id)
        .order_by(DramaShot.seq)
        .all()
    )
    if not shots:
        raise DramaPromptError("这一集还没有分镜,先「拆分镜」再出提示词。")

    char_by_name, char_by_alias = character_anchor_maps(db, project.id)
    scene_by_name = scene_anchor_map(db, project.id)

    adapter = get_adapter_for(Task.DRAMA_PROMPT, timeout=300)
    total = len(shots)
    failed_seqs: list[int] = []
    for start in range(0, total, _CHUNK):
        chunk = shots[start : start + _CHUNK]
        progress(f"AI 正在出提示词({start + 1}-{min(start + _CHUNK, total)}/{total} 格)…")
        char_anchor, scene_anchor = _anchor_blocks(
            chunk, char_by_name, char_by_alias, scene_by_name
        )
        prompt = SHOT_PROMPT_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_project_skill_block(db, project, "render", scope="drama"),

            style_cn=style.style_cn,
            style_en=style.style_en,
            style_negative=style.negative,
            character_anchors=char_anchor,
            scene_anchors=scene_anchor,
            shots_block=_shots_block(chunk),
        )
        # 逐块容错:一块失败(网络/解析崩)不能蒸发前面块已花的 token——
        # 每块成功即落库,失败块记下 seq 最后统一补打一轮(2026-12 排查:
        # 尾块失败 → 整集上万 token 白烧、重摇从零开始)。
        by_seq: dict[int, dict] = {}
        try:
            raw = await adapter.ask(prompt)
            data, err = parse_llm_json_checked(raw)
            if err:
                raise ValueError(err)
            by_seq = _by_seq(data)
        except Exception as exc:  # noqa: BLE001 — 失败块降级,最后补打
            logger.warning("提示词第 %d-%d 格块失败(%s),稍后补打",
                           chunk[0].seq, chunk[-1].seq, str(exc)[:150])
            failed_seqs.extend(s.seq for s in chunk)
            db.commit()  # 先保住前面块的成果
            continue
        for shot in chunk:
            _write_prompts(
                shot, by_seq.get(shot.seq) or {}, style, char_by_name, char_by_alias
            )
        db.commit()  # 逐块落库:断点续传,后面块失败不烧前面的钱

    if failed_seqs:
        # 补打一轮(各块一次):把失败块单独重问,仍失败才如实报格号
        retry = [s for s in shots if s.seq in failed_seqs]
        progress(f"补打 {len(retry)} 格(首轮块失败)…")
        still_failed: list[int] = []
        for start in range(0, len(retry), _CHUNK):
            chunk = retry[start : start + _CHUNK]
            char_anchor, scene_anchor = _anchor_blocks(
                chunk, char_by_name, char_by_alias, scene_by_name
            )
            prompt = SHOT_PROMPT_PROMPT.format(
                skill_block=render_project_skill_block(db, project, "render", scope="drama"),
                style_cn=style.style_cn,
                style_en=style.style_en,
                style_negative=style.negative,
                character_anchors=char_anchor,
                scene_anchors=scene_anchor,
                shots_block=_shots_block(chunk),
            )
            try:
                raw = await adapter.ask(prompt)
                data, err = parse_llm_json_checked(raw)
                if err:
                    raise ValueError(err)
                by_seq = _by_seq(data)
                for shot in chunk:
                    _write_prompts(
                        shot, by_seq.get(shot.seq) or {}, style, char_by_name, char_by_alias
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("提示词补打仍失败(第 %d-%d 格):%s",
                               chunk[0].seq, chunk[-1].seq, str(exc)[:150])
                still_failed.extend(s.seq for s in chunk)
        if still_failed:
            raise DramaPromptError(
                f"{len(still_failed)} 格提示词没出成(第 {'、'.join(map(str, still_failed[:20]))} 格,"
                f"共 {total} 格;其余格已保存)——再点一次「出提示词」只补这些格。"
            )

    if all(s.prompt_cn or s.prompt_en for s in shots):
        episode.status = "ready"
    db.commit()
    return {
        "episode": episode_dict(episode),
        "shots": shots_payload(db, project.id, shots),
    }


async def render_single_shot_prompt(
    db: Session,
    project: Project,
    episode: DramaEpisode,
    shot: DramaShot,
    note: str = "",
    progress=lambda s: None,
) -> dict:
    """只重出一格的三轨提示词(其余格不动),note 是这一格的额外要求。

    一部剧上百格,总有几十格不满意——整集重跑既慢又会覆盖别的格改动,
    所以单格重生成是这一层最高频的操作。
    """
    style = _require_style(db, project.id)
    char_by_name, char_by_alias = character_anchor_maps(db, project.id)
    scene_by_name = scene_anchor_map(db, project.id)

    progress(f"AI 正在重出第 {shot.seq} 格提示词…")
    char_anchor, scene_anchor = _anchor_blocks(
        [shot], char_by_name, char_by_alias, scene_by_name
    )
    adapter = get_adapter_for(Task.DRAMA_PROMPT, timeout=300)
    prompt = SHOT_PROMPT_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_project_skill_block(db, project, "render", scope="drama"),

        style_cn=style.style_cn,
        style_en=style.style_en,
        style_negative=style.negative,
        character_anchors=char_anchor,
        scene_anchors=scene_anchor,
        shots_block=_shots_block([shot], extra=clip(note, 300)),
    )
    try:
        raw = await adapter.ask(prompt)
        data, err = parse_llm_json_checked(raw)
        if err:
            raise ValueError(err)
        by_seq = _by_seq(data)
    except Exception as exc:  # noqa: BLE001 — 解析/网络失败都归到「这一格」,带原因
        raise DramaPromptError(
            f"第 {shot.seq} 格没出结果(输出解析失败:{str(exc)[:150]}),请重试。"
        ) from exc
    # LLM 偶发把 seq 写错:单格场景下只有一条结果,取到就用
    item = by_seq.get(shot.seq) or (next(iter(by_seq.values()), {}) if len(by_seq) == 1 else {})
    if not _write_prompts(shot, item, style, char_by_name, char_by_alias):
        raise DramaPromptError(
            f"第 {shot.seq} 格没出结果(模型没返回可用提示词),请重试或换个说法描述要求。"
        )

    siblings = (
        db.query(DramaShot)
        .filter(DramaShot.episode_id == episode.id)
        .order_by(DramaShot.seq)
        .all()
    )
    if all(s.prompt_cn or s.prompt_en for s in siblings):
        episode.status = "ready"
    db.commit()
    return {
        "episode": episode_dict(episode),
        "shot": shots_payload(db, project.id, [shot])[0],
    }
