"""先写完整可演短剧，再拆镜；按版本保存台词与节奏，避免分镜阶段另编故事。"""
from __future__ import annotations

import json
import re
import math

from app.engines.anime.common import (
    AnimeError, cast_block, episode_dict, episode_token_budget, retime_to_target,
)
from app.engines.creative import render_goal
from app.engines.consistency.extractor import parse_llm_json
from app.llm.router import Task, get_adapter_for


def episode_cast(series, episode) -> list[dict]:
    return list(series.cast or []) + list(episode.guests or [])


def invalidate_script(episode):
    if episode.script:
        episode.script = {**episode.script, "stale": True}
    episode.shots = []
    episode.film_prompt = ""


def normalize_script(data: dict, series, episode) -> dict:
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not scenes or len(scenes) > 8:
        raise AnimeError("剧本需要1—8个完整场次")
    names = {c["name"] for c in episode_cast(series, episode)} | {"旁白", ""}
    clean = []
    count = 0
    chars_total = 0
    total_floors = 0
    for si, scene in enumerate(scenes, 1):
        if not isinstance(scene, dict) or not isinstance(scene.get("lines"), list) or not scene["lines"]:
            raise AnimeError("场次缺可演的动作与对白")
        lines = []
        for li, line in enumerate(scene["lines"], 1):
            if not isinstance(line, dict):
                raise AnimeError("台词格式不完整")
            speaker = str(line.get("speaker") or "").strip()
            text = str(line.get("text") or "").strip()
            action = str(line.get("action") or "").strip()
            if speaker not in names:
                raise AnimeError(f"{speaker}尚未定妆，请先添加单集客串角色")
            if len(text) > 180 or len(action) > 400 or not (text or action):
                raise AnimeError(f"第{si}场第{li}拍动作/对白为空或过长，请按可演节拍写")
            if text and not speaker:
                raise AnimeError("有对白的节拍必须写说话人")
            try:
                duration = int(line.get("duration_s", 0))
                pause = float(line.get("pause_s", 0))
            except (ValueError, TypeError, OverflowError):
                raise AnimeError("节拍时长格式不对") from None
            # 语速预算 4 可发声字/秒(含换气):按音频原生模型实测口径收紧
            # (MiniMax H3 中文小样本约 4.1 字/秒,对标 drama-skills 的产线经验)。
            # 单拍只判「物理上有没有救」:时长本身交给下面的确定性重排统一调平
            # (模型对字数↔秒数没数感,2026-12 用户反馈同一点连摇七次每次白烧 8k token)。
            if not math.isfinite(pause) or not 0 <= pause <= 20:
                raise AnimeError(f"第{si}场第{li}拍停顿时长不对(0—20秒)")
            if len(text) > 20 * 4:
                raise AnimeError(
                    f"第{si}场第{li}拍台词约{len(text)}字,一个节拍最长20秒≈80字,"
                    "装不下:请拆成两拍或精简台词"
                )
            floor = max(1, math.ceil(pause + len(text) / 4))
            if floor > 20:
                raise AnimeError(
                    f"第{si}场第{li}拍停顿{pause:g}秒+台词{len(text)}字需至少{floor}秒,"
                    "超过单拍上限20秒:请减停顿、精简台词或拆成两拍"
                )
            chars_total += len(text)
            total_floors += floor
            count += 1
            # 作者给的时长只要 ≥ 地板就保留(节奏意图),低于地板抬到地板(物理合法)
            lines.append({"speaker": speaker, "text": text, "action": action,
                          "duration_s": min(20, max(duration, floor)), "pause_s": pause})
        clean.append({"slug": str(scene.get("slug") or "")[:100], "purpose": str(scene.get("purpose") or "")[:150], "lines": lines})
    target_s = int(series.episode_s or 60)
    # 长集口径:节拍上限与总时长容差随时长放大,180 秒按 3 秒/拍也要装得下
    beat_cap = max(60, target_s // 2)
    tol = max(8, target_s // 15)
    if not 4 <= count <= beat_cap:
        raise AnimeError(f"剧本{count}个节拍,目标{target_s}秒需要约4—{beat_cap}个节拍,请增减")
    total = sum(ln["duration_s"] for sc in clean for ln in sc["lines"])
    if abs(total - target_s) > tol:
        # 先确定性重排:从每拍地板(台词说得完的物理下限)水位分配到目标正中,
        # 内容一字不动。装不下(台词密度超标)才报错,报错带全部数字让下一发能修对。
        floors = [
            max(1, math.ceil(ln["pause_s"] + len(ln["text"]) / 4))
            for sc in clean for ln in sc["lines"]
        ]
        retimed = retime_to_target(floors, [20] * len(floors), target_s, tol)
        if retimed is None:
            raise AnimeError(
                f"剧本台词总量约{chars_total}个可发声字,按每秒4字物理需要至少{total_floors}秒,"
                f"目标{target_s}秒(±{tol})装不下:请把台词压到约{(target_s + tol) * 4}字内,"
                "或合并/删掉次要节拍"
            )
        k = 0
        for sc in clean:
            for ln in sc["lines"]:
                ln["duration_s"] = retimed[k]
                k += 1
        total = sum(retimed)
    return {"title": str(data.get("title") or episode.title or "")[:60], "scenes": clean,
            "goal_version": (series.creative_goal or {}).get("version", 0), "total_s": total,
            "synopsis": episode.synopsis, "feedback": str(data.get("feedback") or "")[:1000]}


def save_script(episode, series, data: dict) -> dict:
    script = normalize_script(data, series, episode)
    if episode.script:
        previous = {k: v for k, v in episode.script.items() if k != "history"}
        script["history"] = [*(episode.script.get("history") or []), previous][-8:]
    episode.script = script
    episode.title = script["title"] or episode.title
    episode.shots = []
    episode.film_prompt = ""
    episode.creative_stale = False
    episode.status = "script_ready"
    return episode_dict(episode)


async def gen_script(db, series, episode, progress=lambda s: None, feedback: str = "") -> dict:
    if not episode.synopsis_ok or not (episode.synopsis or "").strip():
        raise AnimeError("先定好本集简介，再试写完整短剧本")
    if episode.creative_stale:
        raise AnimeError("方向已经变更，请先按新方向重新打磨并确认简介")
    target_s = int(series.episode_s or 60)
    tol = max(8, target_s // 15)
    prompt = f"""你是短剧编剧。按已选方向把简介写成完整可演剧本，不能只列梗概。
每个场次明确人物想得到什么、如何说话/行动以及对方怎样接招；笑点或情绪落点必须在实际台词动作里发生。
独立喜剧以人物一本正经的目的、信息差和误导为主，不用身份揭晓打脸替代包袱，不用旁白解释哪里好笑。
连续剧情保留追剧线索；生活剧允许克制；多段子合集分场独立起落，演员可以饰演不同职业但用已登记名字标说话人。
不要套万能四拍，也不要所有台词带肢体反应；给反应和停顿留时间，落点后及时结束。
只借鉴参考的机制，不复刻情节、角色和标志台词。禁止新增未定妆的角色。
输出 JSON：{{"title":"","scenes":[{{"slug":"内·地点·日","purpose":"本场作用","lines":[{{"speaker":"已定妆名字；无台词为空","text":"实际对白","action":"可演动作","duration_s":5,"pause_s":0}}]}}]}}。
每节拍1—20秒，pause_s计入duration_s，台词按每秒约4个可发声字（含换气）的语速排进节拍时长，一句装不进就给足时长；总时长接近目标±{tol}秒。
动笔前先算两笔账再写：全场台词总量 ≤ 目标秒数×4个可发声字；每个节拍的（停顿秒数+台词字数÷4）向上取整就是该拍最少时长，逐拍照此填 duration_s，全部加起来≈目标秒数。
""" + render_goal(series.creative_goal, "完整剧本") + f"\n目标：{series.episode_s}秒\n设定：{series.premise}\n简介：{episode.synopsis}\n卡司：{cast_block(episode_cast(series, episode))}\n作者反馈：{feedback[:1000]}"
    if episode.script and not episode.script.get("stale") and feedback.strip():
        prompt += "\n旧剧本（未要求的有效铺垫与事实保留）：" + json.dumps(episode.script, ensure_ascii=False)
    progress("正在试写可演的完整短剧本…")
    for attempt in range(2):
        try:
            data = parse_llm_json(await get_adapter_for(
                Task.ANIME_TAKES, max_tokens=episode_token_budget(target_s), timeout=300,
            ).ask(prompt))
            result = save_script(episode, series, {**data, "feedback": feedback})
            db.commit()
            return result
        except ValueError as exc:
            if attempt:
                raise AnimeError(str(exc)) from exc
            prompt += f"\n上一版未通过可演检查：{exc}。请修正后重新返回完整JSON。"
    raise AnimeError("剧本未生成")


def validate_script_shots(shots, script, cast):
    """分镜可切镜，但不能吞掉/调换包袱台词，也不能凭空加对白。"""
    def compact(t):
        return re.sub(r"[\s，。！？、；：‘’“”\"',.!?;:…—]+", "", t)
    expected = [(line["speaker"], compact(line["text"])) for scene in script["scenes"] for line in scene["lines"] if compact(line["text"])]
    if not isinstance(shots, list) or any(not isinstance(s, dict) for s in shots):
        raise AnimeError("分镜应为完整镜头数组")
    actual = [(str(s.get("speaker") or ""), compact(str(s.get("dialogue") or ""))) for s in shots if compact(str(s.get("dialogue") or ""))]
    # 同一台词允许拆为相邻多个镜头；合并后逐说话人、逐文本核对。
    def merged(lines):
        out = []
        for name, text in lines:
            if out and out[-1][0] == name:
                out[-1] = (name, out[-1][1] + text)
            else:
                out.append((name, text))
        return out
    if merged(actual) != merged(expected):
        raise AnimeError("分镜丢失、改写或调换了剧本台词，请按完整剧本重新拆镜")
    names = {c["name"] for c in cast}
    if any(c not in names for s in shots for c in (s.get("characters") or [])):
        raise AnimeError("分镜出现未定妆角色")
    for shot in shots:
        if len(str(shot.get("dialogue") or "")) > float(shot.get("duration_s") or 0) * 5:
            raise AnimeError("镜头台词无法在标注时长内正常说完，请延长或拆镜")
