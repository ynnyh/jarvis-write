# app/engines/drama/punch_up.py
# -*- coding: utf-8 -*-
"""漫剧爆点密度体检(确定性零 LLM) + 一键「爆点加压」改写引擎。

痛点根因:小说天然是慢节奏长铺垫(3000 字才推一个高潮),直接照搬写成漫剧剧本往往
「前 15 秒平淡、台词太长像朗诵、旁白堆砌、中段没有二次反转、结尾收太平」,
在短视频 3 秒滑走规律下完播率极差。

本模块分两层:
1. `diagnose_episode_punch(script, duration_target_s)` — 零 LLM 秒回 0-100 爆点密度体检:
   - 3 秒冷开场检查(前 2 句是否有冲突/动作/短句钩子,而非长旁白铺陈)
   - 台词短促度(漫剧台词均值应 ≤ 18 字,>24 字标红「念稿感」)
   - 爆点/爽点地图完备度(opening_hook / small_payoff / big_payoff / cliffhanger 4 项)
   - 旁白占比检查(对白模式下旁白占比 > 25% 标红「解说味太重」)
   - 场次节奏密度(每 15-20 秒至少一次情绪/冲突转折)
2. `punch_up_episode_script(db, project, episode)` — 一键「爆点加压」:
   基于体检诊断结果 + 保留原集核心事实不偏离原著,对剧本做定向短剧化重压:
   砍过场水戏、前置 3 秒冷开场、压短台词、强化中段小反转与断崖卡点,并自动 push_version 留档可回退。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import DramaEpisode, Project
from app.engines.common import parse_llm_json_checked
from app.engines.drama.common import clip, episode_dict
from app.engines.drama.quality import push_version, validate_drama_script
from app.llm.router import Task, get_adapter_for

_HOOK_SIGNALS = re.compile(
    r"[？！?!…]|慢着|住手|不可能|死了|杀人|退婚|滚|跪|秘密|真相|证据|账本|玉玺|休书|敢|凭什么|抓|逃|血|刀|剑"
)


def diagnose_episode_punch(script: dict | None, duration_target_s: int = 60) -> dict[str, Any]:
    """零 LLM 确定性漫剧爆点密度体检。返回 {score, level, metrics, issues}。"""
    s = script if isinstance(script, dict) else {}
    lines = [ln for ln in (s.get("lines") or []) if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
    if not lines:
        return {
            "score": 0,
            "level": "empty",
            "metrics": {"line_count": 0, "avg_line_chars": 0.0, "narration_ratio": 0.0, "payoff_filled": 0},
            "issues": ["尚未生成剧本"],
        }

    mode = str(s.get("mode") or "dialogue")
    texts = [str(ln.get("text") or "").strip() for ln in lines]
    avg_len = round(sum(len(t) for t in texts) / len(texts), 1)
    long_lines = sum(1 for t in texts if len(t) > 25)
    narr_count = sum(1 for ln in lines if str(ln.get("speaker") or "").strip() in ("旁白", "解说", ""))
    narr_ratio = round(narr_count / len(lines), 2)

    payoff = s.get("payoff_map") if isinstance(s.get("payoff_map"), dict) else {}
    payoff_keys = ("opening_hook", "small_payoff", "big_payoff", "cliffhanger")
    payoff_filled = sum(1 for k in payoff_keys if str(payoff.get(k) or "").strip())

    # 3 秒冷开场检测:前 2 条至少有一条含钩子信号(短促/疑问/冲突词/强烈动作)
    head_text = " ".join(texts[:2]) + " " + " ".join(str(ln.get("action") or "") for ln in lines[:2])
    cold_open_ok = bool(_HOOK_SIGNALS.search(head_text)) and len(texts[0]) <= 26

    # 尾句断崖感检测
    tail_text = texts[-1] + " " + str(lines[-1].get("action") or "")
    cliff_ok = bool(_HOOK_SIGNALS.search(tail_text))

    score = 100
    issues: list[str] = []

    if not cold_open_ok:
        score -= 22
        issues.append("前 3 秒不够炸：开场前两句偏平或过长，建议直接切入冲突/亮底牌/倒叙最炸一句")

    if avg_len > 22:
        score -= 18
        issues.append(f"台词偏长（均值 {avg_len} 字）：有小说朗诵感，漫剧建议压到 12–18 字/句")
    elif long_lines >= 3:
        score -= 10
        issues.append(f"有 {long_lines} 句超过 25 字的超长台词，建议拆短句提速")

    if mode != "narration" and narr_ratio > 0.25:
        score -= 16
        issues.append(f"旁白占比偏高（{int(narr_ratio * 100)}%）：建议把说明性旁白改成角色当面对峙")

    if payoff_filled < 4:
        missing = 4 - payoff_filled
        score -= missing * 7
        issues.append(f"爆点地图缺少 {missing} 项（需齐备：开场钩/小爆点/大爆点/断崖卡点）")

    if not cliff_ok:
        score -= 12
        issues.append("结尾卡点偏软：最后一句缺少未完悬念或突发变故，建议停在刀锋/反转瞬间")

    if len(lines) < 10 and duration_target_s >= 45:
        score -= 10
        issues.append(f"对白密度偏低（仅 {len(lines)} 条/{duration_target_s}s）：中段可能出现空镜头冷场")

    score = max(0, min(100, score))
    level = "hot" if score >= 80 else ("warm" if score >= 60 else "flat")
    return {
        "score": score,
        "level": level,
        "metrics": {
            "line_count": len(lines),
            "avg_line_chars": avg_len,
            "long_lines": long_lines,
            "narration_ratio": narr_ratio,
            "payoff_filled": payoff_filled,
            "cold_open_ok": cold_open_ok,
            "cliff_ok": cliff_ok,
        },
        "issues": issues,
    }


PUNCH_UP_PROMPT = """\
你是顶级爆款竖屏漫剧（抖音/红果/快手漫剧）的节奏改编总监。
下面这一集剧本是从小说改编来的，但**小说节奏太慢、爆点密度不够**。请在**严守原集核心剧情事实、不篡改人物关系**的前提下，做一次「漫剧爆点加压」改写：

【作品】《{title}》 第 {ep_index} 集《{ep_title}》| 目标时长 {duration_target_s} 秒
【当前体检问题（必须逐条解决）】
{issues_block}

【改写铁律】
1. **3 秒冷开场**：第 1–2 句必须直接甩出冲突、生死危机、反常画面或反转金句（允许把本集最炸的一幕倒叙放最前 3 秒），删掉一切慢热铺垫和寒暄。
2. **每 15 秒一个小转折**：全集必须清晰落地「开场钩 → 小反击/小反转 → 大爆点/亮底牌 → 断崖卡点」四拍，删掉解释性水戏。
3. **短句有刺**：每句台词尽量压在 10–18 字，口语化、情绪外化，action 全是可拍摄的强张力动作（拍案/逼近/亮物证/瞳孔骤缩）。
4. **断崖收尾**：最后一句停在最揪心的未完瞬间，让观众立刻想点下一集。

【原剧本（JSON）】
{script_json}

严格按同结构 JSON 输出（不要 markdown 围栏，不要解释）：
{{
  "synopsis": "加压后的本集梗概(80字内)",
  "scenes": [
    {{
      "slug": "内/外·地点·时辰",
      "characters": ["角色1"],
      "purpose": "开场冷钩/压迫升级/大反转/断崖卡点",
      "lines": [
        {{"speaker": "角色名", "text": "短促带刺的台词", "action": "高张力可拍动作(30字内)"}}
      ]
    }}
  ],
  "payoff_map": {{
    "opening_hook": "开场3秒炸点 + 场次",
    "small_payoff": "中段小反击/小反转 + 场次",
    "big_payoff": "核心大爆点 + 场次",
    "cliffhanger": "断崖卡点动作/台词 + 场次"
  }}
}}"""


async def punch_up_episode_script(
    db: Session,
    project: Project,
    episode: DramaEpisode,
    progress=lambda s: None,
) -> dict[str, Any]:
    """一键「爆点加压」:把小说感慢热剧本重压为高频爽点漫剧剧本,旧版自动存快照可回退。"""
    import json

    script = episode.script if isinstance(episode.script, dict) else {}
    if not (script.get("lines") or script.get("scenes")):
        raise ValueError("这一集还没有剧本，请先生成剧本再做爆点加压。")

    before_diag = diagnose_episode_punch(script, episode.duration_target_s)
    issues_text = (
        "\n".join(f"- {it}" for it in before_diag["issues"])
        if before_diag["issues"]
        else "- 进一步压缩台词长度，强化前 3 秒钩子、中段小反转与结尾断崖卡点"
    )
    compact_script = {
        "synopsis": script.get("synopsis", ""),
        "scenes": script.get("scenes") or [{"slug": "主场景", "lines": script.get("lines") or []}],
        "payoff_map": script.get("payoff_map") or {},
    }

    progress(f"AI 正在对第 {episode.ep_index} 集剧本做漫剧爆点加压（原体检 {before_diag['score']} 分）…")
    adapter = get_adapter_for(Task.DRAMA_SCRIPT, timeout=300)
    raw = await adapter.ask(
        PUNCH_UP_PROMPT.format(
            title=project.title,
            ep_index=episode.ep_index,
            ep_title=episode.title,
            duration_target_s=episode.duration_target_s,
            issues_block=issues_text,
            script_json=json.dumps(compact_script, ensure_ascii=False)[:6000],
        )
    )
    data, err = parse_llm_json_checked(raw)
    if err:
        raise ValueError(f"爆点加压输出解析失败：{err}")
    ok, reason = validate_drama_script(data)
    if not ok:
        raise ValueError(f"爆点加压剧本未通过格式门禁：{reason}")

    # 归一化场次与平铺 lines
    scenes_out: list[dict] = []
    lines_out: list[dict] = []
    for sc in data.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        sc_lines = []
        for ln in sc.get("lines") or []:
            if not isinstance(ln, dict) or not str(ln.get("text") or "").strip():
                continue
            row = {
                "speaker": clip(ln.get("speaker") or "旁白", 30),
                "text": clip(ln.get("text"), 300),
                "action": clip(ln.get("action"), 120),
            }
            sc_lines.append(row)
            lines_out.append(row)
        if sc_lines:
            scenes_out.append({
                "slug": clip(sc.get("slug"), 40),
                "characters": [clip(c, 30) for c in (sc.get("characters") or []) if str(c or "").strip()][:8],
                "purpose": clip(sc.get("purpose"), 40),
                "lines": sc_lines,
            })

    if not lines_out:
        raise ValueError("爆点加压未产出有效台词。")

    # 自动留档旧版，改不满意可随时一键回退
    push_version(episode, source="before-punch-up")

    payoff_raw = data.get("payoff_map") if isinstance(data.get("payoff_map"), dict) else {}
    payoff_out = {
        k: clip(payoff_raw.get(k), 200)
        for k in ("opening_hook", "small_payoff", "big_payoff", "cliffhanger")
        if str(payoff_raw.get(k) or "").strip()
    }

    next_script = dict(episode.script) if isinstance(episode.script, dict) else {}
    next_script["mode"] = episode.mode
    next_script["synopsis"] = clip(data.get("synopsis"), 200) or script.get("synopsis", "")
    next_script["lines"] = lines_out
    next_script["scenes"] = scenes_out
    next_script["payoff_map"] = payoff_out
    episode.script = next_script
    db.commit()

    after_diag = diagnose_episode_punch(next_script, episode.duration_target_s)
    return {
        "episode": episode_dict(episode),
        "before_punch": before_diag,
        "after_punch": after_diag,
    }
