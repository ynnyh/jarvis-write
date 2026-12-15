# app/jobs.py
# -*- coding: utf-8 -*-
"""后台任务存储:内存热路径 + SQLite 持久化。

状态转换(create/finish/fail)同步写 DB,高频 stage 更新仅写内存。
服务重启后:running 超 30 分钟的标记为 failed(进程死了任务不可能还活着)。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import httpx

from app import live
from app.logging_config import set_job_id

logger = logging.getLogger("jarvis-write.jobs")

_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_MAX_JOBS = 200  # 内存上限:超出后清最旧的已完成任务


# ---------------------------------------------------------------------------
# DB 辅助(延迟导入避免循环依赖)
# ---------------------------------------------------------------------------

def _db_session():
    from app.db.session import SessionLocal
    return SessionLocal()


def _persist_create(job_id: str, kind: str, owner_id: Any, parent_job_id: str | None = None) -> None:
    """状态转换:创建 → 写 DB。"""
    try:
        from app.db.models import Job
        session = _db_session()
        project_id, chapter_number = parse_job_kind(kind)
        session.add(Job(
            id=job_id, kind=kind, status="running", owner_id=owner_id,
            stage="排队中", project_id=project_id, chapter_number=chapter_number,
            parent_job_id=parent_job_id,
        ))
        session.commit()
        session.close()
    except Exception:  # noqa: BLE001 — 持久化失败不阻塞任务
        logger.debug("job %s 持久化(create)失败", job_id, exc_info=True)


def _persist_finish(job_id: str, result: Any) -> None:
    """状态转换:完成 → 写 DB。"""
    try:
        from app.db.models import Job
        session = _db_session()
        row = session.get(Job, job_id)
        if row:
            row.status = "done"
            row.stage = "完成"
            row.result = result
        session.commit()
        session.close()
    except Exception:  # noqa: BLE001
        logger.debug("job %s 持久化(finish)失败", job_id, exc_info=True)


def _persist_fail(job_id: str, error: str) -> None:
    """状态转换:失败 → 写 DB。"""
    try:
        from app.db.models import Job
        session = _db_session()
        row = session.get(Job, job_id)
        if row:
            row.status = "error"
            row.stage = "失败"
            row.error = error
        session.commit()
        session.close()
    except Exception:  # noqa: BLE001
        logger.debug("job %s 持久化(fail)失败", job_id, exc_info=True)


# ---------------------------------------------------------------------------
# 公开 API(与旧版签名完全兼容)
# ---------------------------------------------------------------------------

# kind 里带章号的任务族:chapter-{pid}-{n} / re-extract / polish / review /
# proofread / impact。其余 kind 只解析尾部项目号(如 architecture-{pid}、
# blueprint-{pid});解析不出就全 NULL——前端回退平铺,行为同旧版。
_KIND_CHAPTER_RE = re.compile(
    r"^(?:chapter|re-extract|polish|review|proofread|impact)-(\d+)-(\d+)$"
)
_KIND_PROJECT_RE = re.compile(r"^.{1,80}-(\d+)$")


def parse_job_kind(kind: str) -> tuple[int | None, int | None]:
    """kind → (project_id, chapter_number),解析不出为 None(不做猜测)。"""
    m = _KIND_CHAPTER_RE.match(kind)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"^chapter-(\d+)-queue$", kind)
    if m:
        return int(m.group(1)), None
    m = _KIND_PROJECT_RE.match(kind)
    if m:
        return int(m.group(1)), None
    return None, None


def create_job(kind: str, parent_job_id: str | None = None) -> str:
    """建任务。owner_id 记当前登录用户,取不到(脚本/迁移上下文)则为 None。"""
    from app.auth import current_user_id

    job_id = uuid.uuid4().hex[:12]
    owner = current_user_id.get()
    with _LOCK:
        if len(_JOBS) > _MAX_JOBS:
            for k in [k for k, v in _JOBS.items() if v["status"] != "running"][: len(_JOBS) - _MAX_JOBS]:
                _JOBS.pop(k, None)
        project_id, chapter_number = parse_job_kind(kind)
        _JOBS[job_id] = {
            "kind": kind, "status": "running", "owner_id": owner,
            "stage": "排队中", "result": None, "error": None,
            "project_id": project_id, "chapter_number": chapter_number,
            "parent_job_id": parent_job_id,
        }
    # 实时正文归属:在这里(而非各 runner 里)设 ContextVar——asyncio.create_task
    # 复制创建时的上下文,所以随后 fire_and_track/spawn_job 起的后台任务及其嵌套
    # 的每一次 LLM 调用都自动认领这个 job_id,不必逐个接口改(共 20+ 处建任务点)。
    live.current_job_id.set(job_id)
    # 日志上下文:任务期间的所有日志行带 job=<id>,排查"哪次生成在刷屏"直接按号过滤
    set_job_id(job_id)
    _persist_create(job_id, kind, owner, parent_job_id)
    return job_id


def update_stage(job_id: str, stage: str) -> None:
    """高频进度更新:仅写内存(不写 DB,避免 SQLite 写锁竞争)。"""
    with _LOCK:
        if job_id in _JOBS:
            _JOBS[job_id]["stage"] = stage
    live.set_step(job_id, stage)  # 直播换一屏:一步一屏,不把几段正文糊在一起


def finish_job(job_id: str, result: Any) -> None:
    with _LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update(status="done", stage="完成", result=result)
    live.close(job_id)
    _persist_finish(job_id, result)


def fail_job(job_id: str, error: str) -> None:
    with _LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update(status="error", stage="失败", error=error)
    live.close(job_id)
    _persist_fail(job_id, error)


def get_job(job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None


def get_job_persisted(job_id: str) -> dict[str, Any] | None:
    """内存 miss 时的 DB 兜底(轮询端点专用):重启后仍能查到已结束任务的结果。

    DB 里还挂着 running 的(重启窗口/清理失败)按「已随旧进程死亡」报错,
    绝不返回 running——不然前端会拿到一个永远不会有结果的假进度。
    """
    try:
        from app.db.models import Job
        session = _db_session()
        row = session.get(Job, job_id)
        if row is None:
            session.close()
            return None
        out = {
            "kind": row.kind, "status": row.status, "owner_id": row.owner_id,
            "stage": row.stage, "result": row.result, "error": row.error,
        }
        session.close()
        if out["status"] == "running":
            out.update(status="error", stage="失败", error="服务重启,任务已中断")
        return out
    except Exception:  # noqa: BLE001 — 兜底失败退回 404 语义
        logger.debug("job %s DB 兜底读取失败", job_id, exc_info=True)
        return None


def _kind_matches(kind: str, prefix: str) -> bool:
    """精确边界前缀匹配:防 'sample-chain-1' 误命中 'sample-chain-10'。

    - prefix 为空:匹配全部
    - prefix 以 '-' / ':' 结尾:标准前缀匹配(如 'chapter-1-' 命中 'chapter-1-3')
    - 其余情况:必须精确相等,或后续紧跟 '-' / ':' 分隔符
    """
    if not prefix:
        return True
    if prefix[-1] in ("-", ":"):
        return kind.startswith(prefix)
    if kind == prefix:
        return True
    return kind.startswith(prefix + "-") or kind.startswith(prefix + ":")


def list_running(
    kind_prefix: str, *, owner_id: Any = None
) -> list[tuple[str, dict[str, Any]]]:
    """按 kind 边界前缀列出运行中的任务(去重复提交/断线重连用)。"""
    with _LOCK:
        return [
            (jid, dict(job))
            for jid, job in _JOBS.items()
            if job["status"] == "running"
            and _kind_matches(job["kind"], kind_prefix)
            and (owner_id is None or job.get("owner_id") == owner_id)
        ]


def list_for_user(owner_id: Any, running_only: bool = True) -> list[tuple[str, dict[str, Any]]]:
    """某用户的任务(全局任务中心用)。running_only=False 时含近期已完成的。"""
    with _LOCK:
        return [
            (jid, dict(job))
            for jid, job in _JOBS.items()
            if job.get("owner_id") == owner_id
            and (not running_only or job["status"] == "running")
        ]


def normalize_job_error(exc: Exception) -> str:
    """把常见 LLM/网络异常归一化成用户可读的中文,存进 job.error 直接上屏。

    原始英文异常不丢:spawn_job 的 logger.warning 带 exc_info 完整进日志。
    归一化只覆盖高频形态(连接失败/超时、401 key 无效或欠费、404 模型不存在、
    429 限流),其余原样返回(后端业务错误本身已是中文)。
    """
    msg = str(exc)
    # 未配置写作渠道:打机器可读标记给前端——pollJob 检测到就弹「配置渠道」
    # 内联引导(配完重跑一次即可),不再让新用户对着一句死文案没地方点。
    from app.llm.factory import ProviderNotConfigured

    if isinstance(exc, ProviderNotConfigured):
        return "[NO_PROVIDER]" + msg
    # 跨渠道轮换的合并清单(「3 个渠道都失败了(已自动轮换)…」):每渠道死因
    # 都在里面,比任何单状态码归一都有信息量——放行,别被下面的 HTTP 429/401
    # 分支改写成人尽皆知的一句话。
    if "已自动轮换" in msg:
        return msg
    # 出片链路的错误文案是面向用户的最终版(含「出片平台…(HTTP 401/402)」形态),
    # 若掉进下面的 HTTP 状态分支会被翻译成「模型 API Key 无效」,指错地方——原样放行。
    from app.engines.render.client import RenderError
    if isinstance(exc, RenderError):
        return msg
    # 输入+输出合计超出模型上下文窗口:各渠道报法不一(多为 HTTP 400 带英文长文),
    # 原样上屏没法操作,统一翻译成可执行的指引。
    lowered = msg.lower()
    if any(
        k in lowered
        for k in (
            "context length", "context_length", "maximum context",
            "too many tokens", "input length exceed", "prompt is too long",
            "request too large",
        )
    ):
        return (
            "内容超出模型上下文窗口(输入+输出合计过长):请精简开篇设定或减少"
            "一次生成的章数,或在「设置」里换上下文更大的模型。"
        )
    if "HTTP 401" in msg:
        return "模型 API Key 无效或已欠费(HTTP 401),请到「设置」检查 key 与账户余额"
    if "HTTP 402" in msg or "余额不足" in msg:
        # 402 ≠ 账户欠费:中转站令牌(Token)额度用尽也回 402,账户可能有钱
        # (2026-10-23 用户反馈:提示咬定欠费,控制台里却有钱)。上游原文(msg)
        # 照实带上,指引同时覆盖账户余额与令牌额度两个口,不再让人白充值。
        return (
            f"{msg}\n"
            "渠道回 402 不一定是账户欠费:可能是账户欠费,也可能是令牌(Token)额度"
            "用尽——账户有余额也会回 402。请到服务商控制台核对账户余额与令牌额度,"
            "确实欠费就充值;已生成的章节与进度都已保存,不会丢失,处理后从断点继续即可"
        )
    if "HTTP 404" in msg:
        return "模型不存在或接口地址错误(HTTP 404),请到「设置」检查模型名与 Base URL"
    if "HTTP 429" in msg:
        return "模型限流(HTTP 429),请稍后重试,或到「设置」更换模型"
    if isinstance(exc, httpx.TimeoutException):
        return "调用模型超时(网络慢或模型负载高),请稍后重试"
    if isinstance(exc, httpx.ConnectError):
        return "无法连接模型服务,请检查网络/代理,或「设置」里的 Base URL"
    if isinstance(exc, httpx.HTTPError):
        return f"模型服务网络错误:{msg}"
    return msg


# 后台任务强引用保持:事件循环对 create_task 的返回值只持弱引用,任务对象被 GC
# 回收会导致运行中的后台任务被静默取消(见官方 asyncio.create_task 警告)。存进
# 模块级 set、完成时用回调移除,确保任务活到跑完。
_bg_tasks: set[asyncio.Task[Any]] = set()

# job_id → 运行中的 asyncio.Task:手动终止(cancel_running_job)的依据。
# fire_and_track 里登记(同一上下文里 create_job 刚 set 过 live.current_job_id,
# 读回来即本次任务),任务结束时清除。
_TASKS: dict[str, asyncio.Task[Any]] = {}


def cancel_running_job(job_id: str) -> bool:
    """手动终止一个运行中的任务:向其 asyncio 任务发取消,在下一个 await 点生效。

    进行中的 LLM HTTP 请求随之一并中止(省 token 的关键:复读/跑偏的长生成
    不用陪跑到轮次结束)。返回 False 表示任务不在注册表或已结束,无法终止。
    """
    task = _TASKS.get(job_id)
    if task is None or task.done():
        return False
    update_stage(job_id, "正在终止…")
    task.cancel()
    return True


def fire_and_track(coro: Coroutine[Any, Any, Any]) -> None:
    """起后台任务并保留强引用(防 create_task 的任务被 GC 中途回收)。

    同时登记 job_id → task 供手动终止用;结束时清除。裸 fire_and_track 模式的
    runner 只兜 Exception,手动终止的 CancelledError 会穿透到这——补记失败
    状态,否则任务永远停在 running(重启清理才捞得回来)。
    """
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    jid = live.current_job_id.get()
    if jid:
        _TASKS[jid] = task

    def _cleanup(t: asyncio.Task[Any]) -> None:
        _bg_tasks.discard(t)
        if jid and _TASKS.get(jid) is t:
            _TASKS.pop(jid, None)
        if jid and t.cancelled() and (get_job(jid) or {}).get("status") == "running":
            fail_job(jid, "已手动终止")

    task.add_done_callback(_cleanup)


def spawn_job(kind: str, work: Callable[[Callable[[str], None]], Awaitable[Any]]) -> str:
    """通用异步任务封装:建 job → 后台跑 work(progress) → 结果/异常落 job。"""
    job_id = create_job(kind)

    async def runner() -> None:
        # 兜底再设一次(create_job 已设):万一 work 被从别的上下文调度,
        # 直播归属也不会串到别的任务上
        live.current_job_id.set(job_id)
        try:
            result = await work(lambda s: update_stage(job_id, s))
            finish_job(job_id, result)
        except asyncio.CancelledError:
            # CancelledError 是 BaseException,下面的 except Exception 兜不住——
            # 不单独接住,任务会永远停在 running(重启清理才捞得回来)
            fail_job(job_id, "已手动终止")
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("任务 %s(%s) 失败: %s", job_id, kind, exc, exc_info=True)
            fail_job(job_id, normalize_job_error(exc)[:500])

    fire_and_track(runner())
    return job_id


# ---------------------------------------------------------------------------
# 启动清理:标记 stuck 任务
# ---------------------------------------------------------------------------

def record_step(
    job_id: str, step_key: str, status: str = "done",
    output: dict | None = None, error: str | None = None,
) -> None:
    """落一步检查点(Phase 4.2):引擎在昂贵子步骤完成后调用。

    静默失败——检查点是观测/续跑的数据底座,绝不能拖垮生成主链路。
    同 (job_id, step_key) 覆盖写:重试后留的是最新一次。
    """
    try:
        from sqlalchemy import select

        from app.db.models import JobStep
        session = _db_session()
        row = (
            session.query(JobStep)
            .filter(JobStep.job_id == job_id, JobStep.step_key == step_key)
            .first()
        )
        if row is None:
            row = JobStep(job_id=job_id, step_key=step_key)
            session.add(row)
        row.status = status
        row.output = output
        row.error = (error or "")[:500] or None
        session.commit()
        session.close()
    except Exception:  # noqa: BLE001 — 记录失败不影响任务本身
        logger.debug("record_step %s/%s 失败", job_id, step_key, exc_info=True)


def get_job_steps(job_id: str) -> list[dict[str, Any]]:
    """读一个任务的全部步骤检查点(时间序)。失败静默返回空。"""
    try:
        from app.db.models import JobStep
        session = _db_session()
        rows = (
            session.query(JobStep)
            .filter(JobStep.job_id == job_id)
            .order_by(JobStep.id)
            .all()
        )
        out = [
            {
                "step_key": r.step_key,
                "status": r.status,
                "output": r.output,
                "error": r.error,
            }
            for r in rows
        ]
        session.close()
        return out
    except Exception:  # noqa: BLE001
        logger.debug("get_job_steps %s 失败", job_id, exc_info=True)
        return []


# 任务历史保留天数:超过就删。设 0 或负数 = 永久保留(个人单机用户可能想看全部历史)。
JOB_RETENTION_DAYS = max(0, int(os.environ.get("JOB_RETENTION_DAYS", "30")))


def purge_old_jobs() -> int:
    """删掉超过保留期的**已完成**任务与其步骤,返回删除条数。

    为什么必须删:章节生成任务把 `final_content`/`draft_content` 两份整章正文
    塞进 `jobs.result`(api/chapters/_job.py),于是一本书写完 100 章 = 任务表里
    多出 200 份全文,且**从不清洗**。前端任务中心只需要近几天的历史,更早的
    正文早就从 `chapters` 表读了,这份副本纯属浪费。

    为什么只删已完成的:running/queued 的任务正在被前端轮询,删了页面会突然
    404。卡住不动的那种由 cleanup_stuck_jobs 在启动时先标成 error,那次清理
    跑在本函数之前,顺序上是安全的。

    正文能不能干脆不进 result?能,但那要前后端一起改契约
    (frontend/src/panels/write/useChapterGeneration.ts:71 直接读 result.final_content),
    属于独立一轮改动;本函数先把「无上限增长」这个止血做了。
    """
    if JOB_RETENTION_DAYS <= 0:
        return 0
    from datetime import datetime, timedelta, timezone

    from app.db.models import Job, JobStep

    session = _db_session()
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=JOB_RETENTION_DAYS)
        stale = (
            session.query(Job)
            .filter(Job.status.in_(["done", "error", "cancelled", "failed"]))
            .filter(Job.updated_at < cutoff)
            .all()
        )
        if not stale:
            session.close()
            return 0
        ids = [j.id for j in stale]
        steps = session.query(JobStep).filter(JobStep.job_id.in_(ids)).delete(
            synchronize_session=False
        )
        session.query(Job).filter(Job.id.in_(ids)).delete(synchronize_session=False)
        session.commit()
        logger.info("任务清理:删除 %d 个超过 %d 天的任务、%d 条步骤",
                    len(ids), JOB_RETENTION_DAYS, steps)
        session.close()
        return len(ids)
    except Exception:  # noqa: BLE001 — 清理失败不阻塞启动
        logger.debug("清理历史任务失败", exc_info=True)
        session.close()
        return 0


def cleanup_stuck_jobs() -> None:
    """服务启动时调用:把 DB 中所有 running 的任务标记为 failed。

    进程重启后,之前 running 的任务不可能还活着(asyncio task 随进程消亡),
    不必等 30 分钟——立刻标失败,前端轮询才能马上拿到明确错误而不是傻等。
    出片任务同理:queued/running 的 RenderTask 一并标 failed,不然任务历史里
    永远显示"进行中",同一格还会被误判为"出片中"。
    """
    try:
        from app.db.models import Job, RenderTask
        session = _db_session()
        stuck = session.query(Job).filter(Job.status == "running").all()
        for job in stuck:
            job.status = "error"
            job.stage = "失败"
            job.error = "服务重启,任务中断"
        # 出片任务不看状态时长:启动那一刻还停在排队/进行中的,必然随上个进程死了
        stuck_renders = (
            session.query(RenderTask)
            .filter(RenderTask.status.in_(["queued", "running"]))
            .all()
        )
        for task in stuck_renders:
            task.status = "failed"
            task.error = "服务重启,出片任务中断"
        if stuck or stuck_renders:
            session.commit()
            logger.info(
                "启动清理:%d 个中断任务、%d 个出片任务标记为失败",
                len(stuck), len(stuck_renders),
            )
        session.close()
    except Exception:  # noqa: BLE001 — 清理失败不阻塞启动
        logger.debug("启动清理 stuck jobs 失败", exc_info=True)
