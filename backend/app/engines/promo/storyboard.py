# app/engines/promo/storyboard.py
# -*- coding: utf-8 -*-
"""宣传片分镜:解说词 → 镜头清单(场景关联地标卡,覆盖式重生成)。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import PromoPlan, PromoShot
from app.engines.common import parse_llm_json_checked, retime_to_target
from app.engines.media.text import coerce_int
from app.engines.promo.common import shot_dict
from app.llm.router import Task, get_adapter_for
from app.prompts.promo import PROMO_STORYBOARD_PROMPT
from app.engines.skills.packs import render_skill_block

_MAX_SHOTS = 24


class PromoStoryboardError(ValueError):
    """分镜的业务性错误(信息直接上屏)。"""


async def build_storyboard(db: Session, plan: PromoPlan, progress=lambda s: None) -> dict:
    script = plan.script or {}
    lines = script.get("lines") if isinstance(script, dict) else None
    if not lines:
        raise PromoStoryboardError("还没有解说词,先「写解说词」再拆分镜。")

    landmark_names = [str(l.get("name")) for l in (plan.landmarks or []) if isinstance(l, dict) and l.get("name")]
    lines_block = "\n".join(
        f"  {i}. {l.get('text', '')}" + (f"  (画面:{l.get('action')})" if l.get("action") else "")
        for i, l in enumerate(lines, start=1)
        if isinstance(l, dict)
    )
    estimate = max(6, round(plan.duration_s / 4))
    progress(f"AI 正在拆分镜(预计 {estimate} 格左右,覆盖旧分镜)…")

    adapter = get_adapter_for(Task.PROMO_STORYBOARD, timeout=300)
    prompt = PROMO_STORYBOARD_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_skill_block(db, scope="promo", node="shots"),

        duration_s=plan.duration_s,
        landmark_names="、".join(landmark_names) or "(暂无地标卡,按解说词 action 自拟简短场景名)",
        lines_block=lines_block,
    )
    data: dict = {}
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
        usable = [
            x for x in (data.get("shots") or [])
            if isinstance(x, dict) and str(x.get("action_desc") or "").strip()
        ]
        if usable:
            last_err = ""
            break
        raw_n = len(data.get("shots") or [])
        last_err = f"分镜格不可用(返回 {raw_n} 条,全部缺画面描述或格式不对)"
    if last_err:
        raise PromoStoryboardError(f"分镜没拆好:{last_err}")

    # 先归一化进内存(总时长要在落库前调平)
    specs: list[dict] = []
    dropped = 0
    for item in (data.get("shots") or []):
        if not isinstance(item, dict):
            continue
        action = str(item.get("action_desc") or "").strip()
        if not action:
            continue
        if len(specs) >= _MAX_SHOTS:
            dropped += 1
            continue
        specs.append(
            {
                "scene_name": str(item.get("scene_name") or "").strip()[:200],
                "characters": [str(c).strip() for c in (item.get("characters") or []) if str(c or "").strip()][:4],
                "action_desc": action[:300],
                "shot_type": str(item.get("shot_type") or "").strip()[:20],
                "camera": str(item.get("camera") or "").strip()[:20],
                "dialogue": str(item.get("dialogue") or "").strip()[:400],
                "duration_s": coerce_int(item.get("duration_s"), 4, lo=1, hi=10),
            }
        )

    # 总时长确定性调平(与动画/漫剧同口径):单镜 1—10s,偏离目标 >15% 就
    # 按比例缩放+水位微调到目标带内;调不平才如实提示(旧逻辑 60s 片拆出 200s
    # 静默通过,直到出片包的 totals 才被动暴露)
    target_s = int(plan.duration_s or 0)
    total = sum(s["duration_s"] for s in specs)
    notice = ""
    if target_s and specs:
        tol = max(3, round(target_s * 0.15))
        if abs(total - target_s) > tol:
            scale = target_s / total
            scaled = [min(10, max(1, round(s["duration_s"] * scale))) for s in specs]
            retimed = retime_to_target(scaled, [10] * len(specs), target_s, tol)
            if retimed is not None:
                for s, d in zip(specs, retimed):
                    s["duration_s"] = d
                notice = (
                    f"分镜总时长已从 {total} 秒调平到目标 {target_s} 秒"
                    "(画面与台词未动)"
                )

    db.query(PromoShot).filter(PromoShot.promo_id == plan.id).delete(
        synchronize_session=False
    )
    for i, spec in enumerate(specs, start=1):
        db.add(PromoShot(promo_id=plan.id, seq=i, **spec))
    plan.status = "storyboarded"
    db.commit()
    if dropped:
        notice = (notice + f";AI 多给了 {dropped} 格,已按上限 {_MAX_SHOTS} 格截断").lstrip(";")
    return {"shots": [shot_dict(s) for s in (
        db.query(PromoShot).filter(PromoShot.promo_id == plan.id).order_by(PromoShot.seq).all()
    )], "notice": notice}
