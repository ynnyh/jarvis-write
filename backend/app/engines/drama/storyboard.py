# app/engines/drama/storyboard.py
# -*- coding: utf-8 -*-
"""分镜表:剧本 lines → 镜头清单(场景/角色/景别/运镜/台词/时长)。

覆盖式重生成:重拆会删旧镜头。生成前 progress 报预估镜头数(成本透明,
借鉴 Toonflow)。景别/运镜收敛到白名单口径(宽容同义词截短保留)。

镜头数上限按本集目标时长算(每格最短 1 秒,目标片通常已按 1 秒/格拆细),
不写死——写死 24 格时 180 秒的长集会被砍成 ~96 秒的成片,且用户看不到
任何提示。真被截断/总时长明显短于目标时,返回 notice 让前端如实显示。
"""
from __future__ import annotations

from math import ceil

from sqlalchemy.orm import Session

from app.db.models import (
    DramaCharacterCard,
    DramaEpisode,
    DramaSceneCard,
    DramaShot,
    Project,
)
from app.engines.common import parse_llm_json_checked, retime_to_target
from app.engines.drama.common import coerce_int, episode_dict, shots_payload
from app.llm.router import Task, get_adapter_for
from app.prompts.drama import STORYBOARD_PROMPT
from app.engines.skills.packs import render_project_skill_block

# 镜头数上限:按「每格最短 1 秒」算够不够铺满目标时长,再夹在 [8, 120] 内
# (下限保证短集也有基本镜头量,上限防 LLM 抽风吐几百格把一个调用打崩)。
# 为什么拆这么细:视频模型单格渲染质量差,finer 的镜头让每格只承载一个
# 可看清的小动作,成片拼接起来反而更稳;改粗的口径曾让 3 秒一格糊成一片。
_SEC_PER_SHOT_MIN = 1
_CAP_FLOOR = 8
_CAP_CEIL = 120
_CELL_MAX_S = 10    # 单格时长钳位上限(与 coerce_int 同口径)
# 分镜总时长偏离目标超过这个比例,就做确定性调平(内容一字不动,只重排时长;
# 2026-12 排查:旧逻辑只给一句 note 让用户整发重摇,一次重摇烧数千 token)
_OFF_RATIO = 0.1
_ATTEMPTS = 2       # 截断/解析失败是常态,第二发带着上一枪的数字问题修


def shot_cap(duration_target_s: int) -> int:
    """本集允许的最大镜头数(按目标时长动态算)。"""
    need = ceil(max(0, duration_target_s) / _SEC_PER_SHOT_MIN)
    return max(_CAP_FLOOR, min(_CAP_CEIL, need))


class DramaStoryboardError(ValueError):
    """分镜生成的业务性错误(信息直接上屏)。"""


def _norm_shot_type(raw: object) -> str:
    v = str(raw or "").strip()
    return v[:20]


def _norm_camera(raw: object) -> str:
    v = str(raw or "").strip()
    return v[:20]


async def build_storyboard(
    db: Session, project: Project, episode: DramaEpisode, progress=lambda s: None
) -> dict:
    script = episode.script or {}
    lines = script.get("lines") if isinstance(script, dict) else None
    if not lines:
        raise DramaStoryboardError("这一集还没有剧本,先「写剧本」再拆分镜。")

    scene_names = [
        n
        for (n,) in db.query(DramaSceneCard.name)
        .filter(DramaSceneCard.project_id == project.id)
        .all()
    ]
    character_names = [
        n
        for (n,) in db.query(DramaCharacterCard.name)
        .filter(DramaCharacterCard.project_id == project.id)
        .all()
    ]

    lines_block = "\n".join(
        f"  {i}. {l.get('speaker', '')}: {l.get('text', '')}"
        + (f"  (画面:{l.get('action')})" if l.get("action") else "")
        for i, l in enumerate(lines, start=1)
        if isinstance(l, dict)
    )
    cap = shot_cap(episode.duration_target_s)
    estimate = min(cap, max(6, episode.duration_target_s))
    progress(f"AI 正在拆分镜(预计 {estimate} 格左右,上限 {cap} 格,覆盖旧分镜)…")

    adapter = get_adapter_for(Task.DRAMA_STORYBOARD, timeout=300)
    prompt = STORYBOARD_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_project_skill_block(db, project, "shots", scope="drama"),

        ep_index=episode.ep_index,
        ep_title=episode.title,
        duration_target_s=episode.duration_target_s,
        max_shots=cap,
        scene_names="、".join(scene_names) or "(暂无场景卡,按剧本自拟简短场景名)",
        character_names="、".join(character_names) or "(暂无角色卡,按剧本人名)",
        lines_block=lines_block,
    )
    data: dict = {}
    last_err = ""
    for attempt in range(1, _ATTEMPTS + 1):
        if attempt > 1 and last_err:
            # 盲重试治不了同一种错:把上一枪带数字的失败原因喂回去
            prompt = f"{prompt}\n上一版的问题:{last_err}。请修正后重新输出完整JSON。"
        try:
            raw = await adapter.ask(prompt)
        except Exception as exc:  # noqa: BLE001 — 重试一次,再失败才上屏
            last_err = f"调用失败({str(exc)[:150]})"
            progress(f"第 {attempt}/{_ATTEMPTS} 次拆分镜调用失败,重试中…")
            continue
        data, err = parse_llm_json_checked(raw)
        if err:
            last_err = f"输出解析失败({err})"
            progress(f"第 {attempt}/{_ATTEMPTS} 次输出解析失败,带着原因重试…")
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
        progress(f"第 {attempt}/{_ATTEMPTS} 次{last_err},重试中…")
    if last_err:
        raise DramaStoryboardError(f"分镜没拆好:{last_err}")

    shots_out: list[dict] = []
    dropped = 0
    for item in (data.get("shots") or []):
        if not isinstance(item, dict):
            continue
        action = str(item.get("action_desc") or "").strip()
        if not action:
            continue
        if len(shots_out) >= cap:
            dropped += 1  # 超上限:记下来如实告诉用户,不静默丢
            continue
        characters = [
            str(c).strip() for c in (item.get("characters") or []) if str(c or "").strip()
        ][:6]
        shots_out.append(
            {
                "scene_name": str(item.get("scene_name") or "").strip()[:200],
                "characters": characters,
                "action_desc": action[:300],
                "shot_type": _norm_shot_type(item.get("shot_type")),
                "camera": _norm_camera(item.get("camera")),
                "dialogue": str(item.get("dialogue") or "").strip()[:400],
                "duration_s": coerce_int(item.get("duration_s"), 1, lo=1, hi=10),
            }
        )
    if not shots_out:
        raise DramaStoryboardError("分镜结果为空,请重试(或先重写剧本)。")

    # 总时长确定性调平:偏离目标 >10% 就重排各格时长(内容一字不动),零 LLM。
    # 先按比例缩放保住模型的快慢节奏,钳进 [1, 10] 后水位微调到目标正中;
    # 调不平(格数太少铺不满/太多压不短)才如实告知,报错带目标/实际/差值。
    target_s = int(episode.duration_target_s or 0)
    tol = max(3, round(target_s * _OFF_RATIO))
    total_s = sum(s["duration_s"] for s in shots_out)
    retimed_note = ""
    if target_s and abs(total_s - target_s) > tol:
        n = len(shots_out)
        durs = [s["duration_s"] for s in shots_out]
        scale = target_s / total_s
        scaled = [min(_CELL_MAX_S, max(_SEC_PER_SHOT_MIN, round(d * scale))) for d in durs]
        retimed = retime_to_target(scaled, [_CELL_MAX_S] * n, target_s, tol)
        if retimed is None:
            retimed = retime_to_target([_SEC_PER_SHOT_MIN] * n, [_CELL_MAX_S] * n, target_s, tol)
        if retimed is not None:
            for spec, d in zip(shots_out, retimed):
                spec["duration_s"] = d
            total_s = sum(retimed)
            retimed_note = (
                f"(原拆 {sum(durs)} 秒离目标 {target_s} 秒偏远,"
                f"已自动调平到 {total_s} 秒,画面与台词未动)"
            )

    db.query(DramaShot).filter(DramaShot.episode_id == episode.id).delete(
        synchronize_session=False
    )
    for i, spec in enumerate(shots_out, start=1):
        db.add(DramaShot(episode_id=episode.id, seq=i, **spec))
    episode.status = "storyboarded"
    db.commit()

    shots = (
        db.query(DramaShot)
        .filter(DramaShot.episode_id == episode.id)
        .order_by(DramaShot.seq)
        .all()
    )
    total_s = sum(s.duration_s for s in shots)
    notes: list[str] = []
    if dropped:
        notes.append(
            f"AI 多给了 {dropped} 格,已按上限 {cap} 格截断"
            f"(上限按目标 {episode.duration_target_s} 秒算)"
        )
    if retimed_note:
        notes.append(retimed_note)
    elif target_s and abs(total_s - target_s) > tol:
        # 确定性调平也救不平(格数太少铺不满/太多压不短):带全部数字如实告知
        notes.append(
            f"分镜总时长 {total_s} 秒,离目标 {episode.duration_target_s} 秒差 "
            f"{abs(total_s - episode.duration_target_s)} 秒且 {len(shots)} 格调平不动"
            "(每格 1—10 秒)——可「重新拆分镜」,或手动加格/调单格时长"
        )
    return {
        "episode": episode_dict(episode),
        "shots": shots_payload(db, project.id, shots),
        "truncated": dropped > 0,
        "notice": ";".join(notes),
    }
