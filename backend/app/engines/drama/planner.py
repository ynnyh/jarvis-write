# app/engines/drama/planner.py
# -*- coding: utf-8 -*-
"""集数规划:把章节素材切成漫剧的「集」(钩子/梗概/卡点)。

改编输入优先用结构化事件(蓝图 summary + beats + 悬念),不喂全文——
Toonflow 的事件图谱思路,咱们的故事圣经/蓝图就是现成图谱,防长文本信息丢失。
**无蓝图兜底**:approved 章节但没铺蓝图时,用每章正文开头拼素材——
外导入书、懒得铺蓝图的书也能走漫剧线。
两种来源都会追加章末契约的未决线索(open_threads):它是「下一章该接什么」
的权威记录,是钩子/卡点最准的原料。

重规划语义:只替换任一源章号落在本次范围内的旧集(其它集保留),
之后全表按源章号重排序号。想全部重来,选覆盖全部章节的范围即可。

一集可以由数章合并而来(过渡章),源章号存 source_chapters 列表,
source_chapter 存其最小值(排序与范围替换的锚)。
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.models import Chapter, ChapterState, DramaEpisode, DramaShot, Project
from app.engines.common import parse_llm_json_checked
from app.engines.drama.common import (
    MODE_DESC,
    approved_chapter_numbers,
    book_block,
    chapter_final_text,
    coerce_int,
    clip,
    concept_block,
    episode_dict,
    episode_source_chapters,
    outline_rows,
)
from app.llm.router import Task, get_adapter_for
from app.prompts.drama import EPISODE_PLAN_PROMPT
from app.engines.skills.packs import render_project_skill_block

logger = logging.getLogger("jarvis-write.drama.planner")

# 单次规划上限:防一次切出几百集
_MAX_EPISODES = 40
# 目标集数放开时的单次硬顶:输出预算 16384 token ÷ ~150 token/集 ≈ 120 集,
# 再大就该分批切范围了
_EPISODE_CAP_MAX = 130


def _episode_cap(target_episodes: int) -> int:
    """解析阶段的有效集数帽。

    默认 40(防模型不设目标时跑飞);给了目标集数则按「目标 +10」放开——
    硬约束允许 ±10% 浮动,帽必须盖得住上限(2026-12 修正:注释里的数学只对
    T≤100 成立,目标 120 集时 T+10=130 < 1.1×120=132,上限会被静默砍掉;
    改为 max(目标+10, ⌈目标×1.1⌉) 再封顶)。
    """
    if target_episodes <= 0:
        return _MAX_EPISODES
    return min(max(target_episodes + 10, -(-target_episodes * 11 // 10)), _EPISODE_CAP_MAX)
# 无蓝图兜底时,每章正文喂开头多少字(情节开局足够,控窗)
_FALLBACK_HEAD_CHARS = 300
# 每章最多带几条章末未决线索(钩子/卡点原料,多了变流水账)
_THREADS_PER_CHAPTER = 2


class DramaPlanError(ValueError):
    """规划的业务性错误(信息直接上屏)。"""


def _banned_block(db: Session, project_id: int) -> str:
    """作者雷区块(桥段台账的 banned 行)——切集的钩子/卡点是再创作自由度最大的
    环节,最容易把作者写烦的桥段换个说法又写回来。

    实现收在 app/engines/adapt.py(与剧本改编同一口径):只约束**新设计**的部分,
    源正文里已有的内容不在此列(那是剧本忠实改编的对象,正文修完自然干净)。
    """
    from app.engines.adapt import banned_block

    return banned_block(db, project_id)


def _facts_block(db: Session, project_id: int, from_ch: int, to_ch: int) -> str:
    """既有事实块(§5.1):改编/切集时补「正文里读不出来的此刻状态」。

    实现收在 app/engines/adapt.py,与剧本改编共用——两条改编线的事实口径
    只此一份,不再各自漂移(与 _banned_block / _chapter_threads 同一范式)。
    """
    from app.engines.adapt import facts_block

    return facts_block(db, project_id, list(range(from_ch, to_ch + 1)))


def _chapter_threads(db: Session, project_id: int, n: int) -> list[str]:
    """第 n 章章末契约的未决线索(open_threads);无契约 → 空表。

    实现收在 app/engines/adapt.py,与剧本改编共用。
    """
    from app.engines.adapt import open_threads

    return open_threads(db, project_id, [n], per_chapter=_THREADS_PER_CHAPTER)


def _chapter_material(
    db: Session, project_id: int, from_ch: int, to_ch: int
) -> tuple[str, int]:
    """章节素材块:有蓝图用蓝图,没蓝图用正文开头兜底;都追加未决线索。

    两类素材可以混存(铺了前几卷蓝图的书,后面未铺的章走正文兜底)。
    返回 (素材块, 有素材的章数)。
    """
    outlined = {o.chapter_number: o for o in outline_rows(db, project_id, from_ch, to_ch)}
    approved = [
        n for n in approved_chapter_numbers(db, project_id) if from_ch <= n <= to_ch
    ]
    nums = sorted(set(outlined) | set(approved))

    lines: list[str] = []
    for n in nums:
        o = outlined.get(n)
        parts: list[str] = []
        if o is not None:
            parts.append(f"第{n}章《{o.title or ''}》:{(o.summary or '').strip()[:200]}")
            if o.beats:
                beats = " / ".join(str(b) for b in o.beats if str(b or "").strip())
                if beats:
                    parts.append(f"  节拍:{beats[:300]}")
            extra = []
            if o.suspense_level:
                extra.append(f"悬念:{o.suspense_level}")
            if o.foreshadowing:
                extra.append(f"伏笔:{clip(o.foreshadowing, 100)}")
            if extra:
                parts.append("  " + ";".join(extra))
        else:
            body = chapter_final_text(db, project_id, n)
            if not body:
                continue  # 无蓝图也无正文:跳过
            parts.append(f"第{n}章(无蓝图,取正文开头):{body[:_FALLBACK_HEAD_CHARS]}")
        threads = _chapter_threads(db, project_id, n)
        if threads:
            parts.append("  未决线索:" + " / ".join(threads))
        lines.append("\n".join(parts))
    if not lines:
        return "", 0
    return "【章节素材(按章号顺序)】\n" + "\n".join(lines), len(lines)


async def plan_episodes(
    db: Session,
    project: Project,
    from_ch: int,
    to_ch: int,
    mode: str,
    duration_s: int,
    progress=lambda s: None,
    target_episodes: int = 0,
) -> list[dict]:
    chapters_block, material_count = _chapter_material(db, project.id, from_ch, to_ch)
    if not material_count:
        raise DramaPlanError(
            f"第 {from_ch}-{to_ch} 章既没有蓝图也没有定稿正文,无法规划。"
            "先在写作区铺蓝图/生成正文,或改选其它章节范围。"
        )

    progress(f"AI 正在把 {material_count} 章切成漫剧集(钩子/卡点)…")
    ep_cap = _episode_cap(target_episodes)
    adapter = get_adapter_for(Task.DRAMA_PLAN, timeout=300)
    mode_desc = MODE_DESC.get(mode, MODE_DESC["dialogue"])
    # 漫剧源书(docs/23 §3.4):章本来就是按「一集一个爽点循环+章末钩子」写的,
    # 切集从「从文学章里挖冲突」变成「对齐现成的钩子」——巧妇有米。
    if getattr(project, "mode", "") == "drama":
        mode_desc += (
            "。本书是漫剧源书:每章≈一集,切集以一章一集为默认;"
            "每章自带的章末钩子与爽点兑现优先升格为本集 cliffhanger,不从平淡处另造"
        )
    prompt = EPISODE_PLAN_PROMPT.format(
        # 创作 Skill 包注入(docs/25 §2.4):按工序节点取生效包,无包时是空串。
        skill_block=render_project_skill_block(db, project, "outline", scope="drama"),

        duration_target_s=duration_s,
        mode_desc=mode_desc,
        title=project.title,
        genre=project.genre.strip() or "不限",
        # 书级资产(本书基因/创作偏好)、作者雷区、既有事实并入 concept_block 收口:
        # 零模板改动。事实块(§5.1)补的是正文/蓝图里读不出来的「此刻状态」——
        # 切集与写钩子时,主角断没断臂、关键物在谁手上会直接决定钩子成不成立。
        concept_block=(
            concept_block(project)
            + book_block(project)
            + _banned_block(db, project.id)
            + _facts_block(db, project.id, from_ch, to_ch)
        ),
        chapters_block=chapters_block,
        # 目标集数:0=AI 按素材密度自定(与旧行为一致);给了就约束在 ±10%
        target_block=(
            f"【目标集数(硬约束)】全范围切出约 {target_episodes} 集(允许 ±10%),"
            "以每集钩子/卡点完整为先,不为凑数硬切。\n"
            if target_episodes > 0
            else ""
        ),
    )
    data: dict = {}
    eps: list[dict] = []
    dropped = 0
    last_err = ""
    for attempt in range(1, 3):
        if attempt > 1 and last_err:
            # 盲重试治不了同一种错:把上一枪带数字的失败原因喂回去
            prompt = f"{prompt}\n上一版的问题:{last_err}。请修正后重新输出完整JSON。"
        try:
            raw = await adapter.ask(prompt)
        except Exception as exc:  # noqa: BLE001 — 重试一次,再失败才上屏
            last_err = f"调用失败({str(exc)[:150]})"
            progress(f"第 {attempt}/2 次调用失败,重试中…")
            continue
        data, err = parse_llm_json_checked(raw)
        if err:
            last_err = f"输出解析失败({err})"
            continue
        # ---- normalize:clip + source_chapters 收敛回范围内 + 限条数 ----
        eps = []
        dropped = 0
        for item in (data.get("episodes") or []):
            if not isinstance(item, dict):
                continue
            srcs = _parse_source_chapters(item, from_ch, to_ch)
            title = clip(item.get("title"), 200)
            if not title:
                continue
            if len(eps) >= ep_cap:
                dropped += 1  # 超帽:记下来如实告诉用户,不静默丢
                continue
            eps.append(
                {
                    "title": title,
                    "source_chapter": srcs[0],
                    "source_chapters": srcs,
                    "hook": clip(item.get("hook"), 200),
                    "recap": clip(item.get("recap"), 200),
                    "cliffhanger": clip(item.get("cliffhanger"), 200),
                }
            )
        if eps:
            # prompt 承诺了「约 N 集(±10%)」就得对账:差太多模型/用户都得看见
            if target_episodes > 0 and len(eps) < target_episodes * 9 // 10:
                last_err = (
                    f"只切出 {len(eps)} 集,目标 {target_episodes} 集(±10%)没够——"
                    "请把整个章节范围都切成集,每集钩子/卡点完整为先"
                )
                progress(f"第 {attempt}/2 次{last_err},重试中…")
                continue
            last_err = ""
            break
        last_err = (
            f"规划格不可用(episodes 解析到 {len(data.get('episodes') or [])} 条,全部缺标题)"
        )
    if not eps:
        raise DramaPlanError(f"规划没出好:{last_err or '请重试或换一个章节范围'}")

    # ---- 落库:删本次范围内的旧集(连分镜),保留范围外的,再全表重排序号 ----
    # 「范围内」= 任一源章号落在本次范围(并集的集只要沾到就重切,免得同一章被两集重复覆盖)
    stale_ids = [
        e.id
        for e in db.query(DramaEpisode).filter(DramaEpisode.project_id == project.id).all()
        if any(from_ch <= n <= to_ch for n in episode_source_chapters(e))
    ]
    if stale_ids:
        db.query(DramaShot).filter(DramaShot.episode_id.in_(stale_ids)).delete(
            synchronize_session=False
        )
        db.query(DramaEpisode).filter(DramaEpisode.id.in_(stale_ids)).delete(
            synchronize_session=False
        )

    # 临时负数序号先满足 (project_id, ep_index) 唯一约束,flush 后统一重排
    for i, spec in enumerate(eps):
        db.add(
            DramaEpisode(
                project_id=project.id,
                ep_index=-(i + 1),
                title=spec["title"],
                source_chapter=spec["source_chapter"],
                source_chapters=spec["source_chapters"],
                hook=spec["hook"],
                recap=spec["recap"],
                cliffhanger=spec["cliffhanger"],
                mode=mode,
                duration_target_s=duration_s,
                script={},
                status="planned",
            )
        )
    db.flush()  # 拿到新行 id

    _reindex_episodes(db, project.id)
    db.commit()
    if dropped:
        # 超帽静默砍集是排查坑(帽是按「盖得住 ±10% 上限」算的,真超了说明模型跑飞),
        # 至少要在日志与进度里如实留痕
        progress(f"模型多给了 {dropped} 集,已按上限 {ep_cap} 集截断")
        logger.warning(
            "切集超出上限:目标 %s 集,模型给了更多,已按帽 %s 截断 %s 集",
            target_episodes, ep_cap, dropped,
        )
    return [episode_dict(e) for e in _ordered_episodes(db, project.id)]


def _parse_source_chapters(item: dict, from_ch: int, to_ch: int) -> list[int]:
    """取这一集的源章号列表:兼容 source_chapters(新)与 source_chapter(旧/漏写),
    越界的章号丢弃,全丢光则回落到 from_ch(集照样能建,只是取文可能不准)。"""
    raw = item.get("source_chapters")
    if not isinstance(raw, list) or not raw:
        raw = [item.get("source_chapter")]
    nums: list[int] = []
    for v in raw:
        n = coerce_int(v, 0, lo=0)
        if from_ch <= n <= to_ch and n not in nums:
            nums.append(n)
    return sorted(nums) or [from_ch]


def _ordered_episodes(db: Session, project_id: int) -> list[DramaEpisode]:
    """按 (source_chapter, id) 稳定排序的全项目集列表。"""
    rows = (
        db.query(DramaEpisode)
        .filter(DramaEpisode.project_id == project_id)
        .order_by(DramaEpisode.source_chapter, DramaEpisode.id)
        .all()
    )
    return rows


def _reindex_episodes(db: Session, project_id: int) -> None:
    for i, row in enumerate(_ordered_episodes(db, project_id), start=1):
        row.ep_index = i
