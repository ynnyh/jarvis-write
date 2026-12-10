# app/engines/promo/script.py
# -*- coding: utf-8 -*-
"""解说词:按锁定的创作简报写旁白脚本(素材点硬约束——史实/数据只可引用,不可编造)。"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.models import PromoPlan
from app.engines.common import parse_llm_json_checked
from app.engines.promo.assets import _brief_block
from app.engines.promo.common import clip
from app.llm.router import Task, get_adapter_for
from app.prompts.promo import PROMO_SCRIPT_PROMPT
from app.engines.skills.packs import render_skill_block

_MAX_LINES = 24


logger = logging.getLogger("jarvis-write.promo.script")


class PromoScriptError(ValueError):
    """解说词生成的业务性错误(信息直接上屏)。"""


async def write_script(db: Session, plan: PromoPlan, progress=lambda s: None) -> dict:
    if not (plan.brief or {}).get("positioning"):
        raise PromoScriptError("先研讨并「收敛简报」——解说词按简报的契约执行。")

    progress("AI 正在按简报写解说词(事实只用素材点)…")
    adapter = get_adapter_for(Task.PROMO_SCRIPT, timeout=300)
    prompt = PROMO_SCRIPT_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_skill_block(db, scope="promo", node="draft"),

        duration_s=plan.duration_s,
        subject=plan.subject.strip() or "(未定)",
        brief_block=_brief_block(plan),
        material_block=(plan.material_notes or "").strip() or "(无素材点——提醒:文案只能写意象,不得出现任何数字与史实)",
    )
    data: dict = {}
    lines: list[dict] = []
    last_err = ""
    for attempt in range(1, 3):
        if attempt > 1 and last_err:
            # 盲重试治不了同一种错:把上一枪带数字的失败原因喂回去
            prompt = f"{prompt}\n上一版的问题:{last_err}。请修正后重新输出完整JSON。"
        try:
            raw = await adapter.ask(prompt)
        except Exception as exc:  # noqa: BLE001 — 重试一次,再失败才上屏
            last_err = f"调用失败({str(exc)[:150]})"
            continue
        data, err = parse_llm_json_checked(raw)
        if err:
            last_err = f"输出解析失败({err})"
            continue
        lines = []
        for item in (data.get("lines") or []):
            if not isinstance(item, dict):
                continue
            text = clip(item.get("text"), 200)
            if not text:
                continue
            lines.append(
                {
                    "speaker": clip(item.get("speaker"), 60) or "旁白",
                    "text": text,
                    "action": clip(item.get("action"), 120),
                }
            )
            if len(lines) >= _MAX_LINES:
                break
        if lines:
            last_err = ""
            break
        raw_n = len(data.get("lines") or [])
        last_err = f"解说词不可用(返回 {raw_n} 条,全部为空或格式不对)"
    if not lines:
        raise PromoScriptError(f"解说词没写成({last_err}),请重试。")

    plan.script = {"synopsis": clip(data.get("synopsis"), 300), "lines": lines}
    plan.status = "scripted"
    db.commit()
    return {"script": plan.script}
