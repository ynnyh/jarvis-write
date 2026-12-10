# app/engines/clips/batch.py
# -*- coding: utf-8 -*-
"""情绪短片批产:两段式产三个不同切入的本子(通用版/小说衍生版同一入口)。

为什么两段:一次要吐「风格卡 + 3 个本子 × 最多 7 格 × 三轨提示词」是全站最大的
单次输出,被 max_tokens 砍断就三个本子一起白跑。改成
①一发定风格卡 + 三条切入(小输出),②三发并行各自展开分镜(各自重试)。
一发失败还剩两个可用本子——`_MIN_CANDIDATES` 是「算成功」的下限。
风格卡在①定死后原样传进②:三个本子共用一套画风是产品红线(三选一后提示词口径一致)。

确定性部分:归一化(镜头数/时长收敛)、切段分组(复用 common.group_chunks)、
画风锚兜底、小说衍生版的金句溯源校验(quote_source 必须能在提供的正文节选里找到,
找不到进 cautions——聊天窗口给不了的纪律)。
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy.orm import Session

from app.db.models import Chapter, DramaCharacterCard, MoodClip, Project
from app import live
from app.engines.common import parse_llm_json_checked, retime_to_target
from app.engines.clips.common import group_chunks, shot_hint, steering_block, theme_label
from app.engines.media.anchors import ensure_style_anchors, merge_negative
from app.engines.media.negative import ensure_base
from app.engines.media.directions import direction_directive
from app.engines.media.text import coerce_int, fold_character_span, split_character_desc
from app.llm.router import Task, get_adapter_for
from app.engines.skills.packs import render_skill_block
from app.prompts.clips import (
    CLIPS_CLICHE_BLACKLIST,
    CLIPS_EXPAND_PROMPT,
    CLIPS_FREE_CONTEXT,
    CLIPS_GENERIC_CONTEXT,
    CLIPS_GROUNDING_RULE,
    CLIPS_NOVEL_CONTEXT,
    CLIPS_PLAY_STRUCTURE_RULES,
    CLIPS_PLAY_CONTEXT,
    CLIPS_PROMPT_DETAILS,
    CLIPS_STRUCTURE_RULES,
    CLIPS_TAKES_PROMPT,
    expand_feedback_block,
    takes_feedback_block,
    takes_rule,
)

logger = logging.getLogger(__name__)

_MAX_SHOTS = 7
_MAX_LINES = 10
# 小说衍生:节选最多取几章、每章截多长(字符)
_EXCERPT_CHAPTERS = 3
_EXCERPT_CHARS = 1200
# 产品口径:三选一。少于 2 个没得选,算失败
_TAKES = 3
_MIN_CANDIDATES = 2
# 单条切入展开失败后再试一次(整发重来:LLM 上一次可能吐了半截 JSON)
_EXPAND_ATTEMPTS = 2
# 通用入口的 quote_hint 占位文案:模型常把它逐字回填进 quote_source,
# 原样入库会跟着导出手卡印出「金句原句:(通用入口留空)」,归一化时摘掉。
_GENERIC_QUOTE_PLACEHOLDER = "(通用入口留空)"


def _play_beat_count(raw: object, duration_s: int) -> int:
    """把模型给的看点数收敛到动画短剧的产品范围。"""
    value = coerce_int(raw, 0, lo=0, hi=5)
    lo, hi = (1, 2) if duration_s <= 15 else (3, 4)
    if value <= 0:
        return 2 if duration_s <= 15 else 3
    return max(lo, min(hi, value))


def _normalize_play_beats(candidate: dict, duration_s: int) -> None:
    """归一化看点元数据,不改镜头内容,只修复不可执行的结构标记。"""
    candidate["beat_count"] = _play_beat_count(candidate.get("beat_count"), duration_s)
    count = candidate["beat_count"]
    for shot in candidate.get("shots") or []:
        index = coerce_int(shot.get("beat_index"), 0, lo=0, hi=5)
        shot["beat_index"] = index if 1 <= index <= count else 0


class ClipBatchError(ValueError):
    """批产的业务性错误(信息直接上屏)。"""


# =============== 小说素材拼装 ===============

def _novel_context(db: Session, project: Project) -> tuple[str, str, str]:
    """返回 (正文节选块, 角色锚块, 既有事实块)。节选取最新定稿章;角色锚优先用漫剧角色卡。"""
    rows = (
        db.query(Chapter.chapter_number, Chapter.final_content)
        .filter(Chapter.project_id == project.id, Chapter.status == "approved")
        .order_by(Chapter.chapter_number.desc())
        .limit(_EXCERPT_CHAPTERS)
        .all()
    )
    if not rows:
        raise ClipBatchError("这本书还没有已定稿章节——先写几章再来出投流短视频。")
    nums = [n for n, _ in rows]
    parts = []
    for n, content in sorted(rows):
        text = (content or "").strip()
        if text:
            parts.append(f"【第{n}章 节选】\n{text[:_EXCERPT_CHARS]}")
    excerpts = "\n\n".join(parts)

    cards = (
        db.query(DramaCharacterCard)
        .filter(DramaCharacterCard.project_id == project.id)
        .order_by(DramaCharacterCard.id)
        .limit(4)
        .all()
    )
    char_lines = [
        f"【{c.name}】{c.appearance_cn}" + (f"\n  EN: {c.appearance_en}" if c.appearance_en else "")
        for c in cards
        if c.appearance_cn
    ]
    characters = "\n".join(char_lines) if char_lines else "(无角色卡,按节选中人物自行合理设计并保持一致)"
    # §5.1:补「节选里读不出来的此刻状态」——节选是原文片段,断章取义时最容易
    # 把「左臂已断」写成「左臂完好」。事实块按最新定稿章的时刻取(见 adapt.chapter_facts)。
    from app.engines.adapt import facts_block

    facts = facts_block(db, project.id, nums)
    return excerpts, characters, facts


def _concept_line(project: Project) -> str:
    c = project.concept if isinstance(project.concept, dict) else {}
    logline = str(c.get("logline") or "").strip()
    return f"【一句话故事】{logline}\n" if logline else ""


# =============== 归一化 ===============

def _norm_character_cards(shots: list[dict], style_note: str = "") -> list[dict]:
    """从分镜聚合角色定妆卡:按角色名切分外貌描段、跨镜头合并,并入统一画风。

    从 shots 聚合而不是信展开的顶层字段:编辑保存(PUT /clip)只回传
    {"lines","shots"} 再走 `_build_candidate`,顶层字段会在那里丢;从 character_desc
    重建,存了一段时间后再编辑也不会没角色卡。
    角色切分走 media.text.split_character_desc:模型常把多角色混写进一段
    (实测连第一个角色的冒号都会吞),按镜头笼统塞给每个角色,卡就互相串了。
    """
    merged: dict[str, list[str]] = {}
    order: list[str] = []
    for s in shots:
        names = [str(x).strip() for x in (s.get("characters") or []) if str(x or "").strip()]
        desc = str(s.get("character_desc") or "").strip()
        if not desc:
            continue
        spans = split_character_desc(desc, names)
        for name in names:
            if name in ("", "旁白"):
                continue
            span = (spans.get(name) or "").strip()
            if not span:
                continue
            if name not in merged:
                merged[name] = []
                order.append(name)
            if span not in merged[name]:
                # 每格引用同一套定妆描述、尾部追加当格状态(『;此刻…』)是常态,
                # 整串精确匹配挡不住这种微差 → 先试收敛成纯定妆描述;
                # 分叉处各有实质内容(真新信息)时 fold 返回 None,照旧追加
                folded = (
                    fold_character_span(merged[name][-1], span, name)
                    if merged[name] else None
                )
                if folded:
                    merged[name][-1] = folded
                else:
                    merged[name].append(span)
    cards = []
    for name in order:
        desc = "\n".join(merged[name])[:1200]
        if style_note:
            desc = f"{desc}\n{style_note}" if desc else style_note
        cards.append({"name": name[:40], "desc": desc})
    return cards


def _norm_shots(raw, style: dict, max_seq_cap: int) -> list[dict]:
    out = []
    for item in (raw or []):
        if not isinstance(item, dict):
            continue
        action = str(item.get("action_desc") or "").strip()
        if not action:
            continue
        prompt_cn = str(item.get("prompt_cn") or "").strip()[:1200]
        prompt_en = str(item.get("prompt_en") or "").strip()[:800]
        negative = str(item.get("negative") or "").strip()[:500]
        character_desc = str(item.get("character_desc") or "").strip()[:600]
        environment_desc = str(item.get("environment_desc") or "").strip()[:240]
        atmosphere = str(item.get("atmosphere") or "").strip()[:180]
        continuity = str(item.get("continuity") or "").strip()[:120]
        beat_index = coerce_int(item.get("beat_index"), 0, lo=0, hi=5)
        # LLM 漏写画面提示词时用分镜自身的景别/运镜/动作拼一条确定性兜底——
        # 空着交给画风锚,会产出一条「只有风格锚、没有画面内容」的提示词
        if not prompt_cn:
            prompt_cn = (
                f"{str(item.get('shot_type') or '').strip()}"
                f"/{str(item.get('camera') or '').strip()}:{action}"
            )
        # 结构化环境字段是动画短剧的最低保障。模型有时把它写在 JSON 字段里,
        # 却漏进 prompt_cn;确定性补回,避免复制提示词时环境信息丢失。
        if environment_desc or atmosphere:
            env_block = "；".join(
                x for x in (
                    f"具体环境:{environment_desc}" if environment_desc else "",
                    f"氛围光线:{atmosphere}" if atmosphere else "",
                ) if x
            )
            if env_block not in prompt_cn:
                prompt_cn = f"{env_block}。{prompt_cn}"[:1200]
        # 画风锚/负面词兜底(与漫剧、宣传片同一口径,见 media.anchors)
        prompt_cn, prompt_en = ensure_style_anchors(
            prompt_cn, prompt_en, style.get("style_cn") or "", style.get("style_en") or ""
        )
        negative = ensure_base(merge_negative(negative, style.get("negative") or ""), "clips")
        out.append(
            {
                "seq": len(out) + 1,
                "scene_name": str(item.get("scene_name") or "").strip()[:200],
                "characters": [
                    str(c).strip() for c in (item.get("characters") or []) if str(c or "").strip()
                ][:2],
                "character_desc": character_desc,
                "environment_desc": environment_desc,
                "atmosphere": atmosphere,
                "beat_index": beat_index,
                "continuity": continuity,
                "action_desc": action[:200],
                "shot_type": str(item.get("shot_type") or "").strip()[:20],
                "camera": str(item.get("camera") or "").strip()[:20],
                "dialogue": str(item.get("dialogue") or "").strip()[:200],
                "duration_s": coerce_int(item.get("duration_s"), 3, lo=1, hi=8),
                "prompt_cn": prompt_cn,
                "prompt_en": prompt_en,
                "negative": negative,
            }
        )
        if len(out) >= max_seq_cap:
            break
    return out


def _norm_style(data: dict) -> dict:
    """风格卡归一化:①的产出,三个本子共用。"""
    return {
        "style_name": str(data.get("style_name") or "").strip()[:60],
        "style_cn": str(data.get("style_cn") or "").strip()[:400],
        "style_en": str(data.get("style_en") or "").strip()[:400],
        "negative": str(data.get("negative") or "").strip()[:300],
    }


def _norm_takes(data: dict) -> list[dict]:
    """三条切入归一化。take 缺失就补序号名,logline 空的丢掉(没内容没法展开)。"""
    takes = []
    for item in (data.get("takes") or []):
        if not isinstance(item, dict):
            continue
        logline = str(item.get("logline") or "").strip()[:200]
        if not logline:
            continue
        quote_source = str(item.get("quote_source") or "").strip()[:300]
        if quote_source == _GENERIC_QUOTE_PLACEHOLDER:
            quote_source = ""
        takes.append(
            {
                "take": str(item.get("take") or "").strip()[:60] or f"切入{len(takes) + 1}",
                "logline": logline,
                "emotion_curve": str(item.get("emotion_curve") or "").strip()[:120],
                "punchline": str(item.get("punchline") or "").strip()[:60],
                "hook_text": str(item.get("hook_text") or "").strip()[:60],
                "beat_count": coerce_int(item.get("beat_count"), 0, lo=0, hi=5),
                "beat_plan": str(item.get("beat_plan") or "").strip()[:240],
                "quote_source": quote_source,
            }
        )
        if len(takes) >= _TAKES:
            break
    return takes


def _norm_lines(raw) -> list[dict]:
    lines = []
    for item in (raw or []):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()[:120]
        if text:
            lines.append(
                {
                    "speaker": str(item.get("speaker") or "旁白").strip()[:40],
                    "text": text,
                    "action": str(item.get("action") or "").strip()[:100],
                }
            )
        if len(lines) >= _MAX_LINES:
            break
    return lines


def _quote_grounded(quote: str, excerpts: str) -> bool:
    """金句溯源:原句(去空白)需能在节选(去空白)里找到。"""
    q = "".join(str(quote or "").split())
    if not q:
        return False
    body = "".join(excerpts.split())
    return q in body


def _build_candidate(
    take: dict, expanded: dict, style: dict, duration_s: int, excerpts: str = ""
) -> dict | None:
    """①的一条切入 + ②的展开结果 → 一个完整候选本子。展开没给出分镜就返回 None。"""
    max_shots = 5 if duration_s <= 15 else _MAX_SHOTS
    shots = _norm_shots(expanded.get("shots"), style, max_shots)
    if not shots:
        return None

    cautions = []
    quote_source = take.get("quote_source") or ""
    if excerpts:
        # 小说衍生才校验:金句必须能在正文节选里找到,编造的引用要显式警示
        if not quote_source:
            cautions.append("未给出金句原句,请人工核对是否出自正文")
        elif not _quote_grounded(quote_source, excerpts):
            cautions.append(f"金句原句未在正文节选中找到,请核实:{quote_source[:60]}")
    total = sum(s["duration_s"] for s in shots)
    # 总时长确定性调平:每格已钳 [1, 8],偏离目标超容差就按比例缩放+水位微调,
    # 画面与台词一字不动(零 LLM)。调不平(格数太少铺不满)才如实警示,带差值。
    tol = max(4, duration_s // 4)
    if abs(total - duration_s) > tol:
        n = len(shots)
        scale = duration_s / total
        scaled = [min(8, max(1, round(s["duration_s"] * scale))) for s in shots]
        retimed = retime_to_target(scaled, [8] * n, duration_s, tol)
        if retimed is not None:
            for s, d in zip(shots, retimed):
                s["duration_s"] = d
            total = sum(retimed)
        else:
            cautions.append(
                f"分镜总时长 {total}s 与目标 {duration_s}s 差 {abs(total - duration_s)}s"
                f"且 {n} 格调不动(每格 1—8s),拼接时注意"
            )

    # 定妆卡并入画风锚:定妆照与正片同受一条风格卡约束,文生图时一并贴上,
    # 出来的参考图才和正片一个气质(单靠角色描段出图,风格必漂)
    sn = (style.get("style_name") or "").strip()
    sc = (style.get("style_cn") or "").strip()
    style_note = f"【定妆照画风】{sn}:{sc}" if (sn or sc) else ""

    return {
        "take": take["take"],
        "logline": take["logline"],
        "emotion_curve": take.get("emotion_curve", ""),
        "beat_count": take.get("beat_count", 0),
        "beat_plan": take.get("beat_plan", ""),
        "lines": _norm_lines(expanded.get("lines")),
        "shots": shots,
        "character_cards": _norm_character_cards(shots, style_note=style_note),
        "punchline": take.get("punchline", ""),
        "chunks": group_chunks(shots, 15),
        "hook_text": take.get("hook_text", ""),
        "quote_source": quote_source,
        "cautions": cautions,
    }


# =============== 批产入口 ===============

def _build_context(db: Session, clip: MoodClip) -> tuple[str, str, str]:
    """按入口拼背景块。返回 (背景块, 正文节选, 金句红线块)。

    节选只在小说衍生入口非空——它同时是「要不要做金句溯源校验」的开关。
    steering_block(台词风格/节奏/情绪浓度/氛围关键词)对两段提示词同时生效。
    """
    inspiration_block = (
        f"【用户灵感种子(三个本子都要围着它生长,不可偏离)】{clip.inspiration.strip()}\n"
        if clip.inspiration.strip()
        else ""
    )
    steering = steering_block(clip)
    directive = direction_directive(clip.direction or "live")

    if clip.source_project_id:
        project = db.get(Project, clip.source_project_id)
        if project is None:
            raise ClipBatchError("源项目不存在(可能已删除)。")
        excerpts, characters, facts = _novel_context(db, project)
        context = CLIPS_NOVEL_CONTEXT.format(
            title=project.title,
            genre=project.genre or "不限",
            topic=(project.topic or "").strip() or "(未定)",
            concept_block=_concept_line(project),
            facts_block=facts,
            excerpts_block=excerpts,
            characters_block=characters,
            duration_s=clip.duration_s,
            direction_directive=directive,
            steering_block=steering,
            inspiration_block=inspiration_block,
        )
        return context, excerpts, CLIPS_GROUNDING_RULE

    mode = getattr(clip, "mode", "mood") or "mood"
    if mode == "free":
        # 故事工坊:点子(inspiration)是本子的主轴,必填;标题(custom_theme)可选
        if not clip.inspiration.strip():
            raise ClipBatchError("先把你的点子写下来(一句话到一段话都行)。")
        context = CLIPS_FREE_CONTEXT.format(
            theme_label=theme_label(clip),
            duration_s=clip.duration_s,
            direction_directive=directive,
            steering_block=steering,
            inspiration_block=inspiration_block,
        )
        return context, "", ""

    if not (clip.theme or clip.custom_theme.strip()):
        raise ClipBatchError("先选一个主题(或填自定义主题)。")
    context_tpl = CLIPS_PLAY_CONTEXT if mode == "play" else CLIPS_GENERIC_CONTEXT
    context = context_tpl.format(
        theme_label=theme_label(clip),
        duration_s=clip.duration_s,
        direction_directive=directive,
        steering_block=steering,
        inspiration_block=inspiration_block,
    )
    return context, "", ""


async def _expand_one(
    take: dict, style: dict, duration_s: int, context: str, grounding: str, excerpts: str,
    feedback: str = "", structure_rules: str = CLIPS_STRUCTURE_RULES,
    prompt_details: str = CLIPS_PROMPT_DETAILS,
    skill_block: str = "",
) -> dict | None:
    """把一条切入展开成完整本子。整发重试 `_EXPAND_ATTEMPTS` 次,仍不成返回 None。

    **每次都自己 `get_adapter_for` 拿新适配器**:`complete_text_with_budget` 会
    临时改写 `adapter.max_tokens` 再在 finally 里还原,三发共用一个实例会互相
    篡改预算(A 翻倍时 B 把翻倍后的值当原值存下来再还原回去)。

    只收普通值、不收 ORM 行:并发协程里碰 ORM 属性,一旦属性已过期就会三条一起
    触发懒加载查询打同一个 session——`database is locked` 的老根因就是这么来的。

    feedback:单条重拍时的用户意见,注入提示词(切入与画风不变,只重展开)。
    """
    prompt = CLIPS_EXPAND_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        # 由 generate_batch 算好传进来:这个内部辅助函数自己不持有 Session,不去查库。
        skill_block=skill_block,

        context_block=context,
        structure_rules=structure_rules,
        cliche_blacklist=CLIPS_CLICHE_BLACKLIST,
        prompt_details=prompt_details,
        style_cn=style["style_cn"] or "(未给出,请自行统一并保持三条一致)",
        style_en=style["style_en"],
        negative=style["negative"],
        take=take["take"],
        logline=take["logline"],
        emotion_curve=take.get("emotion_curve") or "(未给出)",
        beat_count=take.get("beat_count") or "按时长自定",
        beat_plan=take.get("beat_plan") or "先建立场景,再升级,最后回收",
        punchline=take.get("punchline") or "(未给出,请自拟一句戳心收尾)",
        duration_s=duration_s,
        shot_hint=shot_hint(duration_s),
        feedback_block=expand_feedback_block(feedback),
        grounding_rule=grounding,
    )
    last_err = ""
    for attempt in range(1, _EXPAND_ATTEMPTS + 1):
        if attempt > 1 and last_err:
            # 盲重试治不了同一种错:把上一枪带数字的失败原因喂回去
            prompt = f"{prompt}\n上一版的问题:{last_err}。请修正后重新输出完整JSON。"
        try:
            adapter = get_adapter_for(Task.CLIPS_BATCH, timeout=300)
            raw = await adapter.ask(prompt)
            data, err = parse_llm_json_checked(raw)
            if err:
                last_err = f"输出解析失败({err})"
                logger.warning("本子「%s」%s(第 %d/%d 次)", take["take"], last_err, attempt, _EXPAND_ATTEMPTS)
                continue
            cand = _build_candidate(take, data, style, duration_s, excerpts=excerpts)
            if cand is not None:
                return cand
            last_err = "没拿到分镜(shots 缺失或全缺画面描述)"
            logger.warning("本子「%s」展开没拿到分镜(第 %d/%d 次)", take["take"], attempt, _EXPAND_ATTEMPTS)
        except Exception as exc:  # noqa: BLE001 — 一条失败不许拖垮另外两条
            last_err = str(exc)[:200]
            logger.warning(
                "本子「%s」展开失败(第 %d/%d 次): %s", take["take"], attempt, _EXPAND_ATTEMPTS, exc
            )
    return None


async def generate_batch(
    db: Session, clip: MoodClip, progress=lambda s: None, feedback: str = ""
) -> dict:
    """两段式产三个本子:①定风格 + 三条切入,②三发并行展开。

    feedback:换一批时的用户意见——连同上一批三条切入的摘要进①的提示词,
    这批要避开旧方向、落实意见;首跑传空。
    """
    # 创作 Skill 包注入(docs/25 §2.4):本子生成与逐条展开同属 draft 节点,
    # 在这里算一次块往下传——避免每个辅助函数各自查一次库。
    skill_block = render_skill_block(db, scope="clips", node="draft")
    context, excerpts, grounding = _build_context(db, clip)
    is_play = (getattr(clip, "mode", "mood") or "mood") == "play"
    structure_rules = CLIPS_PLAY_STRUCTURE_RULES if is_play else CLIPS_STRUCTURE_RULES
    prompt_details = CLIPS_PROMPT_DETAILS
    if is_play:
        prompt_details += "\n**动画短剧额外要求**:environment_desc/atmosphere/continuity/beat_index 是必填字段;environment_desc 至少包含空间、两件关键陈设和相对位置;atmosphere 至少包含时段、光源方向、冷暖色温和空气感;同一主场景内保持空间连续,不要每格换背景。"

    # ---- ① 风格卡 + 三条切入(小输出;整单的必经一步,失败全链路重烧——给重试+带原因)----
    progress("AI 正在定画风、想 3 个不同切入…" if not feedback.strip()
             else "AI 正在按你的意见想 3 个新切入…")
    adapter = get_adapter_for(Task.CLIPS_BATCH, timeout=300)
    head_prompt = CLIPS_TAKES_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):用本函数开头算好的块。
        skill_block=skill_block,
        context_block=context,
        structure_rules=structure_rules,
        cliche_blacklist=CLIPS_CLICHE_BLACKLIST,
        feedback_block=takes_feedback_block(clip.candidates or [], feedback),
        takes_rule=takes_rule(getattr(clip, "mode", "mood") or "mood"),
        quote_hint=(
            "本子核心金句在正文里的原句(逐字摘自节选;轻度改写时原句也照抄在此)"
            if excerpts
            else _GENERIC_QUOTE_PLACEHOLDER
        ),
        grounding_rule=grounding,
    )
    head: dict = {}
    style: dict = {}
    takes: list[dict] = []
    last_err = ""
    for attempt in range(1, _EXPAND_ATTEMPTS + 1):
        prompt = head_prompt
        if attempt > 1 and last_err:
            prompt = f"{head_prompt}\n上一版的问题:{last_err}。请修正后重新输出完整JSON。"
        try:
            raw = await adapter.ask(prompt)
        except Exception as exc:  # noqa: BLE001
            last_err = f"调用失败({str(exc)[:150]})"
            continue
        data, err = parse_llm_json_checked(raw)
        if err:
            last_err = f"输出解析失败({err})"
            continue
        head = data
        style = _norm_style(head)
        takes = _norm_takes(head)
        if len(takes) >= _MIN_CANDIDATES:
            last_err = ""
            break
        last_err = f"切入方向只有 {len(takes)} 个(至少要 {_MIN_CANDIDATES} 个)"
    if len(takes) < _MIN_CANDIDATES:
        raise ClipBatchError(f"AI 没给出足够的切入方向({last_err}),请重试。")

    # ---- ② 三发并行展开(各自重试;一发失败不影响其他)----
    duration_s = clip.duration_s  # 先取出来:并发协程里不碰 ORM 行(见 _expand_one)
    done = 0

    job_id = live.current_job_id.get() or ""

    async def run(take: dict, idx: int) -> dict | None:
        nonlocal done
        # step_key 用切入序号:三条并行协程的检查点此前全写 "take:0" 互相覆盖,
        # 失败条会把成功条的状态盖成 failed(观测数据丢 2/3)
        step_key = f"take:{idx}"
        cand = await _expand_one(
            take, style, duration_s, context, grounding, excerpts,
            structure_rules=structure_rules, prompt_details=prompt_details,
            skill_block=skill_block,
        )
        if job_id:
            from app.jobs import record_step
            if cand:
                record_step(job_id, step_key, "done", output={
                    "hook": str(cand.get("hook_text") or "")[:60],
                    "shots": len(cand.get("shots") or []),
                })
            else:
                record_step(job_id, step_key, "failed", error="展开失败(详见日志)")
        if cand and is_play:
            _normalize_play_beats(cand, duration_s)
            missing = [
                str(s.get("seq"))
                for s in cand.get("shots") or []
                if not str(s.get("environment_desc") or "").strip()
                or not str(s.get("atmosphere") or "").strip()
            ]
            if missing:
                cand.setdefault("cautions", []).append(
                    f"第{','.join(missing)}格缺少环境或氛围字段,建议重拍/手动补齐"
                )
        done += 1
        # 完成计数式进度:并发下「第几个」没有意义,报「已出几个」才对得上用户看到的卡片数
        progress(f"已出 {done}/{len(takes)} 个本子…")
        return cand

    results = await asyncio.gather(*(run(t, i) for i, t in enumerate(takes)))
    candidates = [c for c in results if c]
    if len(candidates) < _MIN_CANDIDATES:
        dead = [
            f"「{t['take']}」:{last_err or '未知原因'}"
            for t, c in zip(takes, results) if not c
        ]
        raise ClipBatchError(
            f"候选本子过少(要 {_MIN_CANDIDATES} 个,只成了 {len(candidates)} 个;"
            f"失败切入:{';'.join(dead[:3])}),请重试。"
        )
    if len(candidates) < len(takes):
        logger.warning("%d/%d 条切入展开失败,按现有候选交付", len(takes) - len(candidates), len(takes))

    clip.style_name = style["style_name"]
    clip.style_cn = style["style_cn"]
    clip.style_en = style["style_en"]
    clip.negative = style["negative"]
    clip.candidates = candidates
    clip.chosen = -1
    clip.clip = {}
    clip.status = "generated"
    db.commit()
    return {"candidates": candidates, "style_name": clip.style_name}


async def reexpand_batch(
    db: Session, clip: MoodClip, index: int, feedback: str, progress=lambda s: None
) -> dict:
    # 创作 Skill 包注入:与 generate_batch 同一个 draft 节点的口径(docs/25 §2.4)。
    skill_block = render_skill_block(db, scope="clips", node="draft")
    """单条重拍:保持风格卡与该条切入不变,只重新展开分镜(可带用户意见)。

    换一批(整批重来)与单条重拍的分工:切入方向不对 → 换一批带意见;
    方向对但执行差(分镜平/台词多/提示词弱)→ 重拍这条。
    重拍的是已选定的那条时,chosen 重置为未选——内容变了必须重新确认,不静默替换手卡。
    """
    candidates = list(clip.candidates or [])
    if not (0 <= index < len(candidates)):
        raise ClipBatchError(f"候选序号无效:{index}(共 {len(candidates)} 个)")
    old = candidates[index]
    take = {
        "take": old.get("take") or f"切入{index + 1}",
        "logline": old.get("logline") or "",
        "emotion_curve": old.get("emotion_curve") or "",
        "punchline": old.get("punchline") or "",
        "hook_text": old.get("hook_text") or "",
        "beat_count": old.get("beat_count") or 0,
        "beat_plan": old.get("beat_plan") or "",
        "quote_source": old.get("quote_source") or "",
    }
    style = {
        "style_cn": clip.style_cn or "",
        "style_en": clip.style_en or "",
        "negative": clip.negative or "",
    }
    context, excerpts, grounding = _build_context(db, clip)
    is_play = (getattr(clip, "mode", "mood") or "mood") == "play"
    structure_rules = CLIPS_PLAY_STRUCTURE_RULES if is_play else CLIPS_STRUCTURE_RULES
    prompt_details = CLIPS_PROMPT_DETAILS
    if is_play:
        prompt_details += "\n**动画短剧额外要求**:environment_desc/atmosphere/continuity/beat_index 是必填字段;environment_desc 至少包含空间、两件关键陈设和相对位置;atmosphere 至少包含时段、光源方向、冷暖色温和空气感;同一主场景内保持空间连续,不要每格换背景。"
    progress(f"AI 正在重拍「{take['take']}」…")
    cand = await _expand_one(
        take, style, clip.duration_s, context, grounding, excerpts, feedback=feedback,
        structure_rules=structure_rules, prompt_details=prompt_details,
        skill_block=skill_block,
    )
    if cand is None:
        raise ClipBatchError(
            f"「{take['take']}」重拍失败(分镜没出来),原候选保持不变,请重试。"
        )
    if is_play:
        _normalize_play_beats(cand, clip.duration_s)
        missing = [
            str(s.get("seq"))
            for s in cand.get("shots") or []
            if not str(s.get("environment_desc") or "").strip()
            or not str(s.get("atmosphere") or "").strip()
        ]
        if missing:
            cand.setdefault("cautions", []).append(
                f"第{','.join(missing)}格缺少环境或氛围字段,建议重拍/手动补齐"
            )
    candidates[index] = cand
    clip.candidates = candidates
    if clip.chosen == index:
        # 重拍的是已选定条:旧手卡对应的内容已被替换,必须重新三选一
        clip.chosen = -1
        clip.clip = {}
        clip.status = "generated"
    db.commit()
    return {"candidates": candidates}


def pick_clip(db: Session, clip: MoodClip, index: int) -> dict:
    """选定第 index 个候选(0 起)为最终本子。"""
    candidates = clip.candidates or []
    if not (0 <= index < len(candidates)):
        raise ClipBatchError(f"候选序号无效:{index}(共 {len(candidates)} 个)")
    clip.chosen = index
    clip.clip = candidates[index]
    clip.status = "picked"
    db.commit()
    from app.engines.clips.common import clip_dict

    return clip_dict(clip)
