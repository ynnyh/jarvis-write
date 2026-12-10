# app/engines/drama/voice.py
# -*- coding: utf-8 -*-
"""声线选型卡:给角色卡补 TTS 平台选型建议与朗读指示(阶段 2 配音环节的入口)。

locked 的卡跳过(与角色卡批量生成同一语义:锁定即冻结整卡)。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import DramaCharacterCard, Project
from app.engines.common import parse_llm_json_checked
from app.engines.drama.characters import DramaAssetError
from app.engines.drama.common import character_card_dict, clip, style_card
from app.engines.drama.gender import gender_tag
from app.llm.router import Task, get_adapter_for
from app.prompts.drama import VOICE_CAST_PROMPT

_MAX_CHARACTERS = 12


class DramaVoiceError(ValueError):
    """声线选型的业务性错误(信息直接上屏)。"""


async def generate_voice_cast(
    db: Session, project: Project, progress=lambda s: None
) -> dict:
    """为全部角色卡(locked 除外)批量补 tts_hint / reading_notes。"""
    cards = (
        db.query(DramaCharacterCard)
        .filter(DramaCharacterCard.project_id == project.id)
        .order_by(DramaCharacterCard.id)
        .limit(_MAX_CHARACTERS)
        .all()
    )
    if not cards:
        raise DramaVoiceError("还没有角色卡——先在上方「AI 生成资产卡」。")

    style = style_card(db, project.id)
    unlocked = [c for c in cards if not c.locked]
    if not unlocked:
        return {
            "cards": [character_card_dict(c, style) for c in cards],
            "skipped_locked": len(cards),
        }

    # 性别显式下发:声线选型最容易踩的坑就是给女角色推了个男声
    lines = [
        f"【{c.name}】{gender_tag(c.gender) or '性别:未定'}"
        f"|声线:{c.voice_desc or '未定'}|身份线索:{c.outfit_cn or ''}"
        for c in unlocked
    ]
    progress(f"AI 正在为 {len(unlocked)} 个角色配声线选型…")
    adapter = get_adapter_for(Task.DRAMA_ASSET, timeout=300)
    prompt = VOICE_CAST_PROMPT.format(
        title=project.title,
        genre=project.genre.strip() or "不限",
        cards_block="\n".join(lines),
    )
    raw = await adapter.ask(prompt)
    data, parse_err = parse_llm_json_checked(raw)
    if parse_err:
        raise DramaAssetError(f"声线选型没出成(输出解析失败:{parse_err}),请重试。")

    # 名字宽容匹配(与 characters._norm_name 同口径):模型爱写「沈砚(男主)」
    # 这类带注脚的名字,精确匹配会整批落空。归一化后再对;0 命中说明模型
    # 给的全是陌生名字——烧了一次调用还零写入,必须报错带双方名单,不能静默成功。
    import re as _re

    def _norm_name(v: str) -> str:
        return _re.sub(r"[\s()（）\[\]【】—·-]", "", str(v or "")).lower()

    by_exact = {c.name: c for c in unlocked}
    by_norm = {_norm_name(c.name): c for c in unlocked}
    matched = 0
    model_names: list[str] = []
    for item in (data.get("casts") or []):
        if not isinstance(item, dict):
            continue
        name = clip(item.get("name"), 200)
        if name:
            model_names.append(name)
        target = by_exact.get(name) or by_norm.get(_norm_name(name))
        if target is None:
            continue
        matched += 1
        target.tts_hint = clip(item.get("tts_hint"), 300)
        target.reading_notes = clip(item.get("reading_notes"), 200)
    if not matched and unlocked and model_names:
        raise DramaAssetError(
            f"声线选型没对上任何角色(模型报的名字:{'、'.join(model_names[:6])};"
            f"待选角色:{'、'.join(c.name for c in unlocked[:6])}),请重试。"
        )

    db.commit()
    return {
        "cards": [character_card_dict(c, style) for c in cards],
        "skipped_locked": len(cards) - len(unlocked),
    }
