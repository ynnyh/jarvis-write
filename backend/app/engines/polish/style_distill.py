# app/engines/polish/style_distill.py
# -*- coding: utf-8 -*-
"""样文六维风格蒸馏(借鉴 sigpanic/goink):一段参考样文 → 结构化六维仿写指令。

六个维度:
1. sentence_rhythm  句式结构与长短句节奏
2. vocabulary       用词习惯与意象偏好
3. rhetoric         修辞手法(比喻/白描/留白)
4. pacing           叙事推进速度与转场习惯
5. distance         叙事距离与视角贴近度
6. tone             氛围语调与情绪表达方式

产物可直接渲染成 `style_block` 片段或落为书级/用户级 Skill,不再只是模糊的“学某作家”。
"""
from __future__ import annotations

from typing import Any

from app.engines.common import ask_llm_json
from app.llm.router import Task, get_adapter_for

_DIMS = (
    ("sentence_rhythm", "句式结构"),
    ("vocabulary", "用词习惯"),
    ("rhetoric", "修辞手法"),
    ("pacing", "节奏控制"),
    ("distance", "叙事距离"),
    ("tone", "氛围语调"),
)

DISTILL_PROMPT = """\
你是资深文学风格分析师。请从下面这段样文中，按六个维度提炼**可直接执行的仿写指令**（不要空泛赞美，要写清楚“怎么下笔”）：
1. sentence_rhythm（句式结构）
2. vocabulary（用词习惯）
3. rhetoric（修辞手法）
4. pacing（节奏控制）
5. distance（叙事距离）
6. tone（氛围语调）

【参考样文】
{sample}

严格输出 JSON（不要 markdown 围栏，不要解释）：
{{
  "name": "3-8字风格命名",
  "sentence_rhythm": "一句话可执行指令（50字内）",
  "vocabulary": "一句话可执行指令（50字内）",
  "rhetoric": "一句话可执行指令（50字内）",
  "pacing": "一句话可执行指令（50字内）",
  "distance": "一句话可执行指令（50字内）",
  "tone": "一句话可执行指令（50字内）",
  "avoid": ["该风格绝不出现的写法1", "写法2"]
}}"""


def render_distilled_style(profile: dict[str, Any]) -> str:
    """将蒸馏后的六维风格 JSON 渲染为可直接注入写作 prompt 的指令块。"""
    if not isinstance(profile, dict):
        return ""
    lines: list[str] = []
    for key, label in _DIMS:
        val = str(profile.get(key) or "").strip()
        if val:
            lines.append(f"- {label}:{val[:80]}")
    avoid = [str(x).strip() for x in (profile.get("avoid") or []) if str(x).strip()]
    if avoid:
        lines.append(f"- 禁写:{'、'.join(avoid[:5])}")
    if not lines:
        return ""
    title = str(profile.get("name") or "定制文风").strip()
    return f"\n【样文蒸馏文风·{title}(严格照此笔法下笔)】\n" + "\n".join(lines) + "\n"


async def distill_style_from_sample(sample: str) -> dict[str, Any]:
    """从 200-4000 字样文提炼六维风格卡。"""
    text = (sample or "").strip()
    if len(text) < 100:
        raise ValueError("样文至少需要 100 字才能稳定提炼风格")
    prompt = DISTILL_PROMPT.format(sample=text[:4000])
    data, err = await ask_llm_json(
        get_adapter_for(Task.POLISH),
        prompt,
        label="样文六维风格蒸馏",
    )
    if err or not isinstance(data, dict):
        raise ValueError(f"风格蒸馏解析失败:{err or '空结果'}")
    out: dict[str, Any] = {"name": str(data.get("name") or "定制文风").strip()[:20]}
    for key, _label in _DIMS:
        out[key] = str(data.get(key) or "").strip()[:120]
    out["avoid"] = [str(x).strip()[:40] for x in (data.get("avoid") or []) if str(x).strip()][:6]
    return out
