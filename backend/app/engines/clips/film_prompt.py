# app/engines/clips/film_prompt.py
# -*- coding: utf-8 -*-
"""整片提示词(情绪短片/灵感工坊/故事工坊,单条版):选中本子 + 风格卡 → 一条合并的整片提示词。

原料来自 mood_clips 行内:clip.shots(分镜,字段名与 drama_shots 同)、clip.lines
(台词,供说话人反查)、风格卡三列、theme/inspiration(命题或点子)。15/30 秒短片
装得进外部端到端模型单次生成上限,所以产物是**一条**把分镜合并成连续场景的完整
提示词,整段复制贴出去一次出片——不再切分段文档;逐段出片仍走 clip.chunks 喂出片
引擎那条链,两不耽误。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.engines.media.text import clip as _clip, speaker_of, strip_fences
from app.llm.router import Task, get_adapter_for
from app.prompts.film_prompt import (
    CLIP_FRAMINGS,
    LENGTH_RULE_COMPACT,
    LENGTH_RULE_LEGACY,
    WHOLE_CLIP_PROMPT_TEMPLATE,
)
from app.engines.skills.packs import CLIPS_COMPACT_PACK_KEY, active_packs, render_skill_block


def _length_rule(db: Session, total_s: int, length_guide: str) -> str:
    """按「紧凑封顶渲染包」的开关选字数口径。

    为什么要有这条分支:旧口径「不少于 N 字、上不封顶」对文本模型成立,对视频模型
    恰恰相反——它对长提示词是抽样执行,写得越满丢得越多。这条改动会影响存量用户
    的出片,所以做成包控开关而不是直接换掉,用户可自己 A/B(作者 2026-09-28 拍板甲方案)。
    """
    compact = any(p.pack_key == CLIPS_COMPACT_PACK_KEY
                  for p in active_packs(db, scope="clips", node="render"))
    tpl = LENGTH_RULE_COMPACT if compact else LENGTH_RULE_LEGACY
    return tpl.format(total_s=total_s, length_guide=length_guide)

_MODE_LABELS = {"mood": "情绪短片", "play": "灵感玩法短片", "free": "故事短片"}


class ClipFilmPromptError(ValueError):
    """整片提示词生成的业务性错误(信息直接上屏)。"""


def _theme_line(row) -> str:
    """命题/点子一行:灵感工坊与故事工坊以用户点子为主轴,必须进原料。"""
    parts = [str(row.custom_theme or "").strip()]
    insp = str(row.inspiration or "").strip()
    if insp:
        parts.append(f"点子:{insp}")
    return " / ".join(p for p in parts if p) or "未填写命题,按分镜内容自行归纳"


def _punchline_block(clip: dict) -> str:
    punch = str(clip.get("punchline") or "").strip()
    return f"【金句/收束(最后一段要接住它)】{punch}\n" if punch else ""


def _characters_block(clip: dict) -> str:
    names: list[str] = []
    for shot in clip.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        for name in shot.get("characters") or []:
            if name and name not in names:
                names.append(name)
    if not names:
        return "本片没有人物卡:若有固定出镜人物,外貌/服饰自行定死并全片一致;空镜则写画面主体。"
    return "\n".join(f"- {n}(没有角色卡:外貌/服饰自行定死,全片完全一致)" for n in names)


def _storyboard_block(shots: list[dict], lines: list) -> str:
    """分镜原料:一行一镜,时间码按时长累计,台词带说话人(按 lines 文本反查)。"""
    rows = []
    t = 0
    for s in shots:
        try:
            seq = int(s.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        dur = int(s.get("duration_s") or 0)
        row = (
            f"- {t}—{t + dur}秒|镜头{seq}|{str(s.get('shot_type') or '中景').strip()}"
            f"|运镜:{str(s.get('camera') or '固定').strip()}"
            f"|画面:{_clip(str(s.get('action_desc') or '').strip(), 80) or '未写'}"
        )
        t += dur
        d = str(s.get("dialogue") or "").strip()
        if d:
            sp = speaker_of(d, lines)
            row += f"|台词{f'({sp})' if sp else ''}:{d}"
        rows.append(row)
    return "\n".join(rows)


async def build_clip_film_prompt(db: Session, row, progress=lambda s: None) -> dict:
    """把分镜合并生成一条整片提示词,整体覆盖 row.film_prompt。返回字数与全片时长。"""
    clip = row.clip or {}
    shots = [s for s in (clip.get("shots") or []) if isinstance(s, dict)]
    if not shots:
        raise ClipFilmPromptError(
            "这条短片还没有可用分镜:先在工坊里选定一个本子,再来生成整片提示词。"
        )
    lines = clip.get("lines") or []

    mode = row.mode if row.mode in CLIP_FRAMINGS else "mood"
    total_s = sum(int(s.get("duration_s") or 0) for s in shots) or int(row.duration_s or 15)
    # 篇幅只设下限(用户明确要求不压缩):细节量决定下限高度,上不封顶
    length_guide = "600 字" if total_s <= 15 else "1000 字"

    progress("AI 正在把分镜合并成一条整片提示词…")
    adapter = get_adapter_for(Task.CLIPS_BATCH, timeout=300)
    prompt = WHOLE_CLIP_PROMPT_TEMPLATE.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_skill_block(db, scope="clips", node="render"),

        workshop_label=_MODE_LABELS[mode],
        title_line=_theme_line(row),
        total_s=total_s,
        ratio="9:16 竖屏",
        framing=CLIP_FRAMINGS[mode],
        style_block=row.style_cn or "(未定画风,按题材自行设定视觉质感)",
        extra_blocks=_punchline_block(clip),
        characters_block=_characters_block(clip),
        storyboard_block=_storyboard_block(shots, lines),
        length_guide=length_guide,
        # 字数口径二选一(docs/25 §3.2):紧凑封顶包开着就用封顶口径,
        # 关掉逐字回落旧口径——这是「不挂包=今天的行为」承诺的兑现点。
        length_rule=_length_rule(db, total_s, length_guide),
    )
    text = ""
    last_err = ""
    for attempt in range(1, 3):
        # 整片提示词是这条线最贵的一次输出:网络抖动/空回包不该让用户整发重摇
        try:
            raw = await adapter.ask(prompt)
        except Exception as exc:  # noqa: BLE001 — 重试一次,再失败才上屏
            last_err = f"调用失败({str(exc)[:150]})"
            continue
        text = strip_fences(raw)
        if text:
            break
        last_err = f"模型返回空内容(回包 {len(raw or '')} 字符)"
    if not text:
        raise ClipFilmPromptError(f"整片提示词没生成({last_err}),请重试一次。")
    row.film_prompt = text
    db.commit()
    return {"chars": len(row.film_prompt), "duration_s": total_s}
