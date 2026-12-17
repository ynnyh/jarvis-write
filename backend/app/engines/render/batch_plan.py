# app/engines/render/batch_plan.py
# -*- coding: utf-8 -*-
"""整集批量渲染前“确认单”与缺图/缺片预检(V2,借鉴 drama-skills & LocalMiniDrama)。

在花钱批量调用图/视频接口之前,先用纯确定性代码清点:
- 哪些镜已有视频(自动跳过,不重复烧钱)
- 哪些镜缺首帧图(需先 T2I 生图或走上一镜末帧接力)
- 哪些镜可立即 I2V/R2V 渲染
- 预计任务数与总秒数,供前端弹出确认单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ShotRenderPlanItem:
    seq: int
    action: str        # skip_done | need_still | ready_i2v | ready_talk
    duration_s: int
    reason: str = ""


@dataclass
class EpisodeBatchPlan:
    total_shots: int = 0
    skip_done: int = 0
    need_still: int = 0
    ready_video: int = 0
    estimated_video_s: int = 0
    items: list[ShotRenderPlanItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_shots": self.total_shots,
            "skip_done": self.skip_done,
            "need_still": self.need_still,
            "ready_video": self.ready_video,
            "estimated_video_s": self.estimated_video_s,
            "items": [
                {"seq": i.seq, "action": i.action, "duration_s": i.duration_s, "reason": i.reason}
                for i in self.items
            ],
        }


def plan_episode_batch(shots: list[Any], *, chain_last_frame: bool = True) -> EpisodeBatchPlan:
    """扫描一集分镜,生成批量补齐确认单(智能跳过已有素材)。"""
    plan = EpisodeBatchPlan(total_shots=len(shots))
    prev_has_visual = False
    for s in shots:
        seq = int(getattr(s, "seq", 0) or 0)
        dur = max(1, int(getattr(s, "duration_s", 4) or 4))
        clip_ref = str(getattr(s, "clip_ref", "") or "").strip()
        still_ref = str(getattr(s, "still_ref", "") or "").strip()

        if clip_ref:
            plan.skip_done += 1
            plan.items.append(ShotRenderPlanItem(seq=seq, action="skip_done", duration_s=dur, reason="已有视频片段"))
            prev_has_visual = True
            continue

        if still_ref:
            plan.ready_video += 1
            plan.estimated_video_s += dur
            plan.items.append(ShotRenderPlanItem(seq=seq, action="ready_i2v", duration_s=dur, reason="首帧就绪"))
            prev_has_visual = True
            continue

        if chain_last_frame and prev_has_visual:
            plan.ready_video += 1
            plan.estimated_video_s += dur
            plan.items.append(
                ShotRenderPlanItem(seq=seq, action="ready_i2v", duration_s=dur, reason="可由上一镜末帧接力")
            )
            prev_has_visual = True
            continue

        plan.need_still += 1
        plan.items.append(ShotRenderPlanItem(seq=seq, action="need_still", duration_s=dur, reason="缺少首帧图"))
        prev_has_visual = False

    return plan
