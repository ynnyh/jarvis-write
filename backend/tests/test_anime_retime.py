# tests/test_anime_retime.py
# -*- coding: utf-8 -*-
"""剧本/分镜时长确定性重排测试(纯函数,零 LLM)。

背景(2026-12 用户反馈):模型对「台词字数↔秒数」没数感,出分镜链路反复死于
「对白与停顿装不进节拍时长」「剧本19个节拍、92秒,与目标时长不匹配」——旧逻辑
硬校验+模糊报错+盲重试,用户连点七八次每次白烧约 8k token。修复口径:

1. 确定性重排(retime_to_target):内容一字不动,从每拍地板(台词说得完的物理
   下限)水位分配时长到目标带内——零 LLM 调用,把两种失败形态就地救活;
2. 真救不了(台词密度超标/节拍数不对)才报错,报错带全部数字(目标/实际/差值/
   位置),下一发重试能修对。

钉住的契约:
- 超发(92秒 vs 60±8)能本地压回带内,台词/停顿/顺序逐字保留;
- 欠发(30秒 vs 60±8)能本地拉伸到带内;
- 作者给的第 i 拍时长只要合法(≥地板)就尽量保留(节奏意图);
- 台词密度超标(地板和 > 目标+容差)报错带数字与可执行指引;
- 单拍物理超限(台词>80字/停顿+台词>20秒)报错带场/拍序号;
- 分镜侧同样重排,对白地板(5字/秒)不被动破。
"""
from __future__ import annotations

import math
from types import SimpleNamespace

from app.engines.anime.common import retime_to_target
from app.engines.anime.episodes import _norm_shots
from app.engines.anime.screenplay import normalize_script


def _floor(text: str, pause: float) -> int:
    return max(1, math.ceil(pause + len(text) / 4))


# ---------- 水位分配原语 ----------

def test_retime_hits_target_exactly():
    d = retime_to_target([3, 3, 3, 3], [20] * 4, 60, 8)
    assert d is not None and sum(d) == 60


def test_retime_respects_caps_and_reports_infeasible():
    # 地板和已超容差带:物理装不下(72 > 60+8)
    assert retime_to_target([18, 18, 18, 18], [20] * 4, 60, 8) is None
    # 全顶格仍差到容差外(节拍太少):4 拍 × 12 秒上限 = 48 < 60-8
    assert retime_to_target([2, 2, 2, 2], [12] * 4, 60, 8) is None
    # 顶格恰好落带内:4 拍 × 15 = 60 正中目标
    d = retime_to_target([2, 2, 2, 2], [15] * 4, 60, 8)
    assert d == [15, 15, 15, 15]


def test_retime_keeps_pauses_feasible():
    """重排后每拍仍满足「地板 ≤ 时长 ≤ 上限」。"""
    floors = [2, 5, 3, 8, 2, 4]
    d = retime_to_target(floors, [12] * 6, 60, 8)
    assert d is not None
    assert all(f <= x <= 12 for f, x in zip(floors, d))
    assert sum(d) == 60


# ---------- 剧本侧 normalize_script ----------

_SERIES = SimpleNamespace(episode_s=60, cast=[{"name": "阿丸", "role": "主角"}],
                          creative_goal=None)
_EPISODE = SimpleNamespace(title="夜宴", synopsis="简介", guests=[],
                           creative_goal=None)


def _line(text, dur, pause=0, speaker="阿丸"):
    return {"speaker": speaker, "text": text, "action": "他抬起头。",
            "duration_s": dur, "pause_s": pause}


def _script_data(beats):
    """beats: [(text, dur, pause)] → 两场剧本(都在 1—8 场限制内)。"""
    half = math.ceil(len(beats) / 2)
    return {"title": "夜宴", "scenes": [
        {"slug": "内·厨房·夜", "purpose": "起", "lines": [_line(*b) for b in beats[:half]]},
        {"slug": "内·堂屋·夜", "purpose": "承", "lines": [_line(*b) for b in beats[half:]]},
    ]}


def test_normalize_rescues_overshoot_without_llm():
    """用户报的形态:19 拍共 92 秒(超发)→ 本地压回 60±8,台词一字不动。"""
    beats = [("我来看看这锅汤。", 6, 1), ("汤凉了你还磨蹭。", 6, 2),
             ("凉了再热就是了。", 6, 1)] * 6 + [("那就动手吧。", 8, 2)]
    data = _script_data(beats)
    result = normalize_script(data, _SERIES, _EPISODE)
    total = result["total_s"]
    assert abs(total - 60) <= 8
    # 台词/停顿/顺序逐字保留
    flat = [ln for sc in result["scenes"] for ln in sc["lines"]]
    assert [ln["text"] for ln in flat] == [b[0] for b in beats]
    assert [ln["pause_s"] for ln in flat] == [b[2] for b in beats]
    # 每拍仍说得完:台词字数 ≤ (时长-停顿)×4
    for ln in flat:
        assert len(ln["text"]) <= (ln["duration_s"] - ln["pause_s"]) * 4 + 1e-9


def test_normalize_rescues_undershoot():
    """欠发:总时长远低于目标 → 拉伸到带内。"""
    beats = [("开饭了。", 3), ("这就开饭?", 3), ("不然呢。", 3), ("行吧。", 3)]
    result = normalize_script(_script_data(beats), _SERIES, _EPISODE)
    assert abs(result["total_s"] - 60) <= 8


def test_normalize_keeps_authored_durations_when_in_tolerance():
    """作者时长落在容差带内:不触发整体重排,逐拍保留原时长。"""
    beats = [
        ("第一句台词。", 8, 1), ("第二句台词。", 9, 1),
        ("第三句台词。", 10, 1), ("第四句台词。", 12, 2),
        ("第五句台词。", 8, 1), ("第六句台词。", 11, 1),
    ]
    result = normalize_script(_script_data(beats), _SERIES, _EPISODE)
    assert abs(result["total_s"] - 60) <= 8
    flat = [ln for sc in result["scenes"] for ln in sc["lines"]]
    # 未触发重排:每拍时长就是作者给的原值
    assert [ln["duration_s"] for ln in flat] == [b[1] for b in beats]


def test_normalize_dense_dialogue_errors_with_numbers():
    """台词密度超标(地板和 > 目标+容差):报错带字数/秒数/指引。"""
    # 19 拍 × 36 字台词,每拍地板 9 秒共 171 秒,60 秒装不下
    beats = [("满满当当的台词一行接一行根本停不下来" * 2, 20, 0) for _ in range(19)]
    try:
        normalize_script(_script_data(beats), _SERIES, _EPISODE)
        raise AssertionError("应当报错")
    except Exception as exc:
        msg = str(exc)
        assert "装不下" in msg and "60" in msg


def test_normalize_beat_overflow_error_names_position():
    """单拍台词超 80 字:报错带场/拍序号。"""
    beats = [("超" * 90, 20, 0), ("正常台词。", 5), ("正常台词。", 5), ("正常台词。", 5)]
    try:
        normalize_script(_script_data(beats), _SERIES, _EPISODE)
        raise AssertionError("应当报错")
    except Exception as exc:
        assert "第1场第1拍" in str(exc)


def test_normalize_beats_below_floor_get_lifted():
    """单拍时长低于台词地板:抬到地板即合法,不再报「装不进」。"""
    beats = [("这一句台词有二十个字左右吧大概。", 2, 0),  # 16字 地板 4 秒,给 2 秒
             ("正常。", 5), ("正常台词。", 5), ("再来一句。", 5),
             ("最后一句。", 5), ("补一拍。", 5)]
    result = normalize_script(_script_data(beats), _SERIES, _EPISODE)
    flat = [ln for sc in result["scenes"] for ln in sc["lines"]]
    assert flat[0]["duration_s"] >= _floor(flat[0]["text"], 0)


# ---------- 分镜侧 _norm_shots ----------

def _shot(seq, dur, dialogue=""):
    return {"seq": seq, "shot_type": "中景", "camera": "固定", "duration_s": dur,
            "action_desc": "他走进厨房。", "start_state": "门口", "end_state": "灶台",
            "dialogue": dialogue, "speaker": "阿丸" if dialogue else "",
            "characters": ["阿丸"], "sfx": ""}


def test_norm_shots_retimes_off_target_sum():
    """钳位后总和偏出容差(20 镜 × 8 秒 = 160 vs 目标 60)→ 重排落带。"""
    shots = [_shot(i, 8, "一句台词。") for i in range(1, 9)] + [_shot(i, 8) for i in range(9, 21)]
    out = _norm_shots(shots, 60, max_duration=12)
    total = sum(s["duration_s"] for s in out)
    assert abs(total - 60) <= 8
    # 台词保留,每镜仍说得完(5字/秒)
    for s in out:
        assert len(s["dialogue"]) <= s["duration_s"] * 5


def test_norm_shots_infeasible_reports_numbers():
    """对白地板和超出容差(对白太密):报错带地板和/顶格和。"""
    shots = [_shot(i, 12, "这句台词非常非常长" * 5) for i in range(1, 8)]  # 每句45字 地板9
    shots += [_shot(i, 3) for i in range(8, 11)]
    try:
        _norm_shots(shots, 30, max_duration=12)
        raise AssertionError("应当报错")
    except Exception as exc:
        msg = str(exc)
        assert "离目标 30 秒太远" in msg and "最少需要" in msg
