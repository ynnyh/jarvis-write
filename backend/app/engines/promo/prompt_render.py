# app/engines/promo/prompt_render.py
# -*- coding: utf-8 -*-
"""宣传片三轨提示词:画风锚 + 地标锚逐字注入每一格,LLM 漏注入时引擎兜底(同漫剧纪律)。"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.models import PromoPlan, PromoShot
from app.engines.common import parse_llm_json_checked
from app.engines.media.anchors import ensure_style_anchors, merge_negative
from app.engines.media.negative import ensure_base
from app.engines.media.text import clip
from app.llm.router import Task, get_adapter_for
from app.prompts.promo import PROMO_SHOT_PROMPT_PROMPT
from app.engines.skills.packs import render_skill_block

_CHUNK = 8
logger = logging.getLogger("jarvis-write.promo.prompt_render")


class PromoPromptError(ValueError):
    """提示词渲染的业务性错误(信息直接上屏)。"""


def _landmark_anchor_block(shots: list[PromoShot], landmarks: list[dict]) -> str:
    names = {s.scene_name.strip() for s in shots if s.scene_name.strip()}
    by_name = {str(l.get("name")): l for l in landmarks if isinstance(l, dict) and l.get("name")}
    lines = [
        f"【{by_name[n]['name']}】{by_name[n].get('appearance_cn')}\n  EN: {by_name[n].get('appearance_en')}"
        for n in names
        if n in by_name
    ]
    return "\n".join(lines) or "(本块镜头无地标卡命中,按场景名自行合理设计环境)"


def _shots_block(shots: list[PromoShot]) -> str:
    rows = []
    for s in shots:
        rows.append(
            f"- seq {s.seq}|{s.shot_type}/{s.camera}/{s.duration_s}s"
            f"|场景:{s.scene_name or '(未指定)'}\n"
            f"  画面:{s.action_desc}\n"
            f"  解说词:{s.dialogue or '(无)'}"
        )
    return "\n".join(rows)


def _apply_chunk(db: Session, chunk, data: dict, plan: PromoPlan) -> list[int]:
    """把一块的返回写进镜头;返回本块没写出提示词的 seq(报告与补打用)。"""
    by_seq: dict[int, dict] = {}
    for item in (data.get("shots") or []):
        if isinstance(item, dict) and item.get("seq") is not None:
            try:
                by_seq[int(item["seq"])] = item
            except (TypeError, ValueError):  # seq 非数字:该条标注跳过
                continue
    empty: list[int] = []
    for shot in chunk:
        item = by_seq.get(shot.seq) or {}
        prompt_cn = clip(item.get("prompt_cn"), 1200)
        prompt_en = clip(item.get("prompt_en"), 800)
        negative = clip(item.get("negative"), 500)
        if not prompt_cn and not prompt_en:
            empty.append(shot.seq)
            continue
        # 兜底注入:画风锚(中英)与负面基座,与漫剧同纪律(负面词合并只走 media.anchors 一处)
        prompt_cn, prompt_en = ensure_style_anchors(prompt_cn, prompt_en, plan.style_cn, plan.style_en)
        negative = ensure_base(merge_negative(negative, plan.negative), "promo")
        shot.prompt_cn = prompt_cn
        shot.prompt_en = prompt_en
        shot.negative = negative
    db.commit()  # 逐块落库:断点续传,后面块失败不烧前面的钱
    return empty


async def render_shot_prompts(db: Session, plan: PromoPlan, progress=lambda s: None) -> dict:
    if not plan.style_cn and not plan.style_en:
        raise PromoPromptError("先生成「视觉风格」,全片画风统一靠它。")
    shots = (
        db.query(PromoShot).filter(PromoShot.promo_id == plan.id).order_by(PromoShot.seq).all()
    )
    if not shots:
        raise PromoPromptError("还没有分镜,先「拆分镜」再出提示词。")

    adapter = get_adapter_for(Task.PROMO_PROMPT, timeout=300)
    total = len(shots)
    failed_seqs: list[int] = []
    for start in range(0, total, _CHUNK):
        chunk = shots[start : start + _CHUNK]
        progress(f"AI 正在出提示词({start + 1}-{min(start + _CHUNK, total)}/{total} 格)…")
        prompt = PROMO_SHOT_PROMPT_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_skill_block(db, scope="promo", node="render"),

            style_cn=plan.style_cn,
            style_en=plan.style_en,
            style_negative=plan.negative,
            landmark_anchors=_landmark_anchor_block(chunk, plan.landmarks or []),
            shots_block=_shots_block(chunk),
        )
        # 逐块容错(与漫剧同口径):一块网络/解析失败只降级本块,先 commit 保住
        # 前面块已花的 token,失败的格最后统一补打一轮
        try:
            raw = await adapter.ask(prompt)
            data, err = parse_llm_json_checked(raw)
            if err:
                raise ValueError(err)
            failed_seqs.extend(_apply_chunk(db, chunk, data, plan))
        except Exception as exc:  # noqa: BLE001
            logger.warning("提示词第 %d-%d 格块失败(%s),稍后补打",
                           chunk[0].seq, chunk[-1].seq, str(exc)[:150])
            failed_seqs.extend(s.seq for s in chunk)
            db.commit()

    if failed_seqs:
        retry = [s for s in shots if s.seq in failed_seqs]
        progress(f"补打 {len(retry)} 格(首轮失败/缺提示词)…")
        still_failed: list[int] = []
        for start in range(0, len(retry), _CHUNK):
            chunk = retry[start : start + _CHUNK]
            prompt = PROMO_SHOT_PROMPT_PROMPT.format(
                skill_block=render_skill_block(db, scope="promo", node="render"),
                style_cn=plan.style_cn,
                style_en=plan.style_en,
                style_negative=plan.negative,
                landmark_anchors=_landmark_anchor_block(chunk, plan.landmarks or []),
                shots_block=_shots_block(chunk),
            )
            try:
                raw = await adapter.ask(prompt)
                data, err = parse_llm_json_checked(raw)
                if err:
                    raise ValueError(err)
                still_failed.extend(_apply_chunk(db, chunk, data, plan))
            except Exception as exc:  # noqa: BLE001
                logger.warning("提示词补打仍失败(第 %d-%d 格):%s",
                               chunk[0].seq, chunk[-1].seq, str(exc)[:150])
                still_failed.extend(s.seq for s in chunk)
        if still_failed:
            raise PromoPromptError(
                f"{len(still_failed)} 格提示词没出成(第 {'、'.join(map(str, still_failed[:20]))} 格,"
                f"共 {total} 格;其余格已保存)——再点一次「出提示词」只补这些格。"
            )

    from app.engines.promo.common import shot_dict as _sd

    if all(s.prompt_cn or s.prompt_en for s in shots):
        plan.status = "ready"
    db.commit()
    shots = (
        db.query(PromoShot).filter(PromoShot.promo_id == plan.id).order_by(PromoShot.seq).all()
    )
    return {"shots": [_sd(s) for s in shots]}
