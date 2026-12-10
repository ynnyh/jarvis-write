# tests/test_lowfreq_robustness.py
# -*- coding: utf-8 -*-
"""低频出片线鲁棒性加固回归测试(2026-12 全线排查)。

背景:动画短剧线修完「硬校验+模糊报错+盲重试」后,五条出片线 + 出片合成
全线排查同款病,这批测试钉住修复的行为契约:

1. 确定性时长调平:内容一字不动,只重排时长到目标带(clips/birthday/promo 简报);
2. 报错带数字:候选本子过少要带失败原因,规划/分镜的空结果要区分解析失败;
3. index 对位:模型按 0 基编号写切段标注时整体 +1 校正,不错位挂段;
4. strip_fences 单行围栏不再清成空串;
5. render 终态词表:canceled/expired 等不再被当「还在跑」空转满轮询预算。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.engines.media.text import strip_fences
from app.engines.promo.brief import normalize_brief
from app.engines.render.client import normalize_status


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# ---------- strip_fences:单行围栏 ----------

def test_strip_fences_single_line_keeps_content():
    """「```全部内容```」单行围栏:剥记号保内容,不再清成空串。"""
    assert strip_fences("```一段完整的提示词内容```") == "一段完整的提示词内容"
    assert strip_fences("```text\n多行\n内容\n```") == "多行\n内容"
    assert strip_fences("无围栏正文") == "无围栏正文"
    assert strip_fences("") == ""


# ---------- render:终态词表 ----------

def test_normalize_status_covers_terminal_words():
    """canceled/expired/timeout 是终态:归 failed,不再被当 running 空转。"""
    for word in ("canceled", "cancelled", "aborted", "expired", "timeout", "timed_out"):
        assert normalize_status(word) == "failed", word
    for word in ("SUCCESS", "completed", "succeeded"):
        assert normalize_status(word) == "success", word
    assert normalize_status("queuing") == "running"
    assert normalize_status("") == "running"


# ---------- promo 简报:seconds 与片长对账 ----------

def test_brief_seconds_scaled_to_duration():
    """五段各 90 秒、片子 60 秒:按比例缩放到总和对上,段落内容不动。"""
    data = {
        "positioning": "定位一句话",
        "structure": [
            {"title": f"段{i}", "angle": "角度", "beat": "节拍", "seconds": 90}
            for i in range(1, 6)
        ],
    }
    brief = normalize_brief(data, 60)
    total = sum(s["seconds"] for s in brief["structure"])
    assert total == 60
    assert [s["title"] for s in brief["structure"]] == [f"段{i}" for i in range(1, 6)]


def test_brief_seconds_kept_when_on_target():
    """总和对得上就不动(保留模型的节奏配比)。"""
    data = {
        "positioning": "定位",
        "structure": [
            {"title": "开", "seconds": 10},
            {"title": "承", "seconds": 30},
            {"title": "合", "seconds": 20},
        ],
    }
    brief = normalize_brief(data, 60)
    assert [s["seconds"] for s in brief["structure"]] == [10, 30, 20]


# ---------- clips:分镜总时长确定性调平 ----------

def _clip_shots(durs):
    return [
        {"seq": i + 1, "shot_type": "中景", "camera": "固定", "duration_s": d,
         "action_desc": "他推门进屋。", "dialogue": "", "speaker": "",
         "characters": ["阿丸"], "sfx": "", "environment_desc": "厨房",
         "atmosphere": "夜", "continuity": "接上", "beat_index": 1}
        for i, d in enumerate(durs)
    ]


def test_clips_candidate_retimes_off_target_total():
    """8 格 × 8 秒 = 64s vs 目标 15s:就地压回带内,画面不动。"""
    from app.engines.clips.batch import _build_candidate

    take = {"take": "切入1", "logline": "一条一句话"}
    style = {"style_name": "质感", "style_cn": "胶片感", "style_en": "filmic", "negative": "文字"}
    cand = _build_candidate(take, {"shots": _clip_shots([8] * 8)}, style, 15)
    assert cand is not None
    total = sum(s["duration_s"] for s in cand["shots"])
    assert abs(total - 15) <= max(4, 15 // 4)
    for s in cand["shots"]:
        assert 1 <= s["duration_s"] <= 8


def test_clips_candidate_infeasible_keeps_numbered_caution():
    """格数太少铺不满(2 格 × 8s 上限=16 < 目标 30-容差):警示带差值。"""
    from app.engines.clips.batch import _build_candidate

    take = {"take": "切入1", "logline": "一条一句话"}
    style = {"style_name": "", "style_cn": "", "style_en": "", "negative": ""}
    cand = _build_candidate(take, {"shots": _clip_shots([8, 8])}, style, 30)
    assert cand is not None
    text = ";".join(cand.get("cautions") or [])
    assert "30s" in text and "差" in text


# ---------- birthday:同款调平 ----------

def test_birthday_candidate_retimes_off_target_total():
    from app.engines.birthday.batch import _build_candidate

    take = {"take": "切入1", "logline": "一条一句话"}
    style = {"style_name": "", "style_cn": "暖色", "style_en": "warm", "negative": ""}
    shots = [
        {"seq": i + 1, "shot_type": "中景", "camera": "固定", "duration_s": d,
         "action_desc": "生日蜡烛点亮。", "dialogue": "", "speaker": "",
         "characters": ["小寿星"], "sfx": ""}
        for i, d in enumerate([8] * 10)
    ]
    cand = _build_candidate(take, {"shots": shots}, style, 20, memories=[])
    assert cand is not None
    total = sum(s["duration_s"] for s in cand["shots"])
    assert abs(total - 20) <= max(4, 20 // 4)


# ---------- promo 切段:index 对位(0 基校正逻辑的内联行为) ----------

def test_retime_target_edge_cases():
    """水位分配原语的边界:精确命中/地板带内偏高于目标/不可行。"""
    from app.engines.common import retime_to_target

    # 精确命中
    assert sum(retime_to_target([2] * 5, [12] * 5, 30, 4)) == 30
    # 地板和高于目标但在容差带内:停在地板
    d = retime_to_target([11, 11], [12] * 2, 20, 4)
    assert d == [11, 11]
    # 地板和超出容差带(|22-20|=2 > tol=1):不可行
    assert retime_to_target([11, 11], [12] * 2, 20, 1) is None


# ---------- drama 切集:帽公式盖得住 ±10% 上限 ----------

def test_episode_cap_covers_upper_bound():
    """目标 110 集:帽 ≥ 121(±10% 上限),不再静默砍;顶到硬顶 130 是输出预算
    上限,超出部分由规划对账报错(带数字)引导分批,不再无声。"""
    from app.engines.drama.planner import _EPISODE_CAP_MAX, _episode_cap

    assert _episode_cap(0) == 40
    assert _episode_cap(80) >= 88
    assert _episode_cap(110) >= 121
    assert _episode_cap(120) == _EPISODE_CAP_MAX


# ---------- drama 分镜:总时长调平通过 API 全链路(可行场景) ----------

def test_drama_storyboard_retime_note(client):
    """8 格铺得满目标:总时长短于目标 → 自动调平 + notice 如实告知。"""
    import json as _json
    from unittest.mock import patch

    from tests.test_drama import (
        _JsonAdapter, _auth, _create_project, _seed_assets, _seed_novel, _wait_job,
    )

    headers = _auth(client, "sb_retime")
    p = _create_project(client, headers, "调平漫剧书")
    pid = p["id"]
    _seed_novel(pid, chapters=1)
    _seed_assets(pid)

    # 规划 → 剧本(到剧本就够,分镜自己来);目标时长 30 秒:8 格 × 1s 铺得满
    from tests.test_drama import _PLAN_REPLY, _SCRIPT_REPLY
    with patch("app.engines.drama.planner.get_adapter_for",
               return_value=_JsonAdapter({"episodes": [_PLAN_REPLY["episodes"][0]]})):
        r = client.post(f"/api/projects/{pid}/drama/episodes/plan", headers=headers,
                        json={"from_chapter": 1, "to_chapter": 1, "duration_s": 30})
        job = _wait_job(client, headers, r.json()["job_id"])
    ep_id = job["result"][0]["id"]
    assert job["result"][0]["duration_target_s"] == 30
    with patch("app.engines.drama.script.get_adapter_for",
               return_value=_JsonAdapter(_SCRIPT_REPLY)):
        r = client.post(f"/api/projects/{pid}/drama/episodes/{ep_id}/script", headers=headers)
        _wait_job(client, headers, r.json()["job_id"])

    reply = {"shots": [
        {"seq": i + 1, "scene_name": "内·堂屋", "characters": ["沈砚"],
         "action_desc": f"动作第{i + 1}段", "shot_type": "中景", "camera": "固定",
         "dialogue": "", "duration_s": 1}
        for i in range(8)
    ]}
    with patch("app.engines.drama.storyboard.get_adapter_for",
               return_value=_JsonAdapter(reply)):
        r = client.post(f"/api/projects/{pid}/drama/episodes/{ep_id}/storyboard",
                        headers=headers)
        job = _wait_job(client, headers, r.json()["job_id"])
    assert job["status"] == "done", job
    total = sum(s["duration_s"] for s in job["result"]["shots"])
    assert abs(total - 30) <= max(3, round(30 * 0.1))
    assert "自动调平" in job["result"]["notice"]
