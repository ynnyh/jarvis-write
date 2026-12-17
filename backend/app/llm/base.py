"""LLM 适配器抽象基类。

所有厂商适配器实现同一套接口:
- `complete()`      一次性返回完整回复
- `stream()`        异步逐块产出(供 SSE 流式生成用)

上层引擎只依赖本抽象,不关心底层是 DeepSeek 还是 OpenAI。
"""
from __future__ import annotations

import abc
import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Literal

import httpx

from app import live
from app.llm import throttle

logger = logging.getLogger("jarvis-write.llm")

# 瞬时错误状态码:限流/服务端抖动/网关与 CDN 异常,值得退避重试。
# 520-529 是 Cloudflare 系错误(524=CDN 等源站超时掐断,中转站高发)。
RETRYABLE_STATUSES = frozenset(
    {408, 409, 425, 429, 500, 502, 503, 504, 529} | set(range(520, 530))
)

# 网络层瞬时异常:超时/连接失败,同样值得重试
TRANSIENT_NET_ERRORS = (httpx.TimeoutException, httpx.ConnectError)

# 输出被 max_tokens 截断的收尾原因(各家叫法不同,归一到一处判定):
# OpenAI=length / Anthropic=max_tokens / Gemini=MAX_TOKENS
FINISH_TRUNCATED = frozenset(
    {"length", "max_tokens", "model_length", "max_output_tokens"}
)
# 被安全策略拦下:同一段提示词重试多少次都是空,不该浪费重试
FINISH_FILTERED = frozenset(
    {
        "content_filter",
        "safety",
        "recitation",
        "blocklist",
        "prohibited_content",
        "image_safety",
        "spii",
    }
)

_THINK_BLOCK = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.DOTALL | re.I)


def strip_think(text: str) -> str:
    """剥掉正文里的 `<think>…</think>` 思考块。

    一部分推理模型/中转站不走 reasoning_content 字段,而是把思考直接混在
    content 里。闭合的思考块整块删;删完还残留未闭合的 `<think`(思考被
    max_tokens 截断在半途)就从该处截断——半截思考不是正文,留着只会污染
    下游的 JSON 解析与正文入库。
    """
    if not text or "<think" not in text.lower():
        return text
    cleaned = _THINK_BLOCK.sub("", text)
    unclosed = cleaned.lower().rfind("<think")
    if unclosed != -1:
        cleaned = cleaned[:unclosed]
    return cleaned.strip()


def as_text(value) -> str:
    """把渠道五花八门的 content/reasoning 形态归一成字符串。

    见过的形态:纯字符串、content blocks 数组(`[{"type":"text","text":…}]`)、
    以及 `{"content": …}` 包一层。取不出文本就返回空串,绝不抛异常。
    """
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return as_text(value.get("text") or value.get("content") or "")
    if isinstance(value, list):
        return "".join(as_text(v) for v in value)
    return ""


class UpstreamError(RuntimeError):
    """上游调用失败(继承 RuntimeError,老代码的 except 不受影响)。

    附带 status / retryable,供重试层判断要不要再来一次;
    retryable=False 的错(401/403/404/参数错误)重试无意义,直接抛给用户。
    """

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        # 上游显式要求的等待秒数(429/503 的 Retry-After 头)。有就听它的,
        # 比自己指数猜准——限流窗口多长只有上游知道。
        self.retry_after = retry_after


class EmptyContentError(UpstreamError):
    """上游 HTTP 200 但正文为空(推理模型思考吃满预算/被安全过滤/渠道空转)。

    retryable=False 是刻意的:同参数再打一次只会再等一次几分钟的长生成,
    毫无意义,所以不进 `with_retries` 的重试圈;由 `ask()` 决定是放大
    max_tokens 重来(budget_bound=True)还是直接把原因抛给用户。
    """

    def __init__(
        self,
        message: str,
        *,
        budget_bound: bool = False,
        status: int | None = None,
        diagnosis: str = "",
    ) -> None:
        super().__init__(message, status=status, retryable=False)
        # True = 放大输出预算有希望救回来(思考截断/渠道空转)
        self.budget_bound = budget_bound
        # 机器可读的现场:finish_reason / 思考字数 / token 数,汇进最终报错
        self.diagnosis = diagnosis


def _parse_retry_after(resp: httpx.Response) -> float | None:
    """读上游的 Retry-After 头(秒);只认数字形态,认不出就交回退避策略自己猜。

    上限 60 秒是刻意的:等太久用户以为卡死,不如失败让用户自己决定要不要重来。
    """
    try:
        raw = resp.headers.get("retry-after") or ""
    except Exception:  # noqa: BLE001 — 假响应对象可能没有 headers
        return None
    raw = raw.strip()
    if not raw:
        return None
    try:
        return max(0.0, min(float(raw), 60.0))
    except ValueError:
        # HTTP-date 形态(RFC 7231 允许):不值得为它引入日期解析,忽略即可
        return None


def _upstream_detail(resp: httpx.Response) -> str:
    """抠上游错误响应里能读的细节:JSON 的 error.message/message;非 JSON 给前 80 字符。"""
    try:
        err = resp.json()
        detail = (err.get("error") or {}).get("message") or err.get("message")
        if detail:
            return f": {detail}"
    except Exception:  # noqa: BLE001 — HTML 错误页/Base URL 填错等非 JSON 响应
        snippet = resp.text[:80].strip()
        if snippet:
            return f"(响应非 JSON,开头: {snippet})"
    return ""


def check_upstream(resp: httpx.Response, *, hint: str = "") -> dict:
    """校验上游响应并返回 JSON;异常时抛出用户可读的错误。

    - HTTP 错误(>=400):带上状态码和上游错误消息(若有);
    - 52x(Cloudflare 网关/CDN 错误):单独说明"生成耗时过长被掐断/渠道拥挤",
      不误导用户去查 Base URL;
    - HTTP 200 但 body 夹 error 字段(中转站软错误,如"无可用渠道"):也抛出,
      不再被当成正常响应放行、退化成下游"空回复";
    - 非 JSON(Base URL 填错/协议不匹配,上游回了 HTML 错误页):说明原因并附 hint。
    """
    if resp.status_code >= 400:
        # 402 单列(is_insufficient_balance() 靠状态码程序化识别,挂任务/续跑都靠
        # 它)。但「402=账户欠费」不成立:中转站令牌(Token)额度用尽、中转自身
        # 上游故障也回 402,账户余额可能好好的——2026-10-23 用户反馈:提示咬定
        # 欠费,控制台里却有钱。这里只留状态码+上游原文,话术交给任务层,别让
        # 猜出来的话术把证据盖掉。
        if resp.status_code == 402:
            raise UpstreamError(
                "上游返回 HTTP 402(余额/额度类拒绝)"
                + _upstream_detail(resp)
                + "。请核对该渠道的账户余额与令牌(Token)额度。",
                status=402,
                retryable=False,
            )
        msg = f"上游返回 HTTP {resp.status_code}" + _upstream_detail(resp)
        if 520 <= resp.status_code <= 529:
            msg += (
                "。这是中转站网关/CDN 错误,通常是生成耗时过长被 CDN 掐断"
                "或渠道拥挤,稍后重试一般可恢复(系统会自动重试并改走流式)"
            )
        elif hint:
            msg += f"。{hint}"
        raise UpstreamError(
            msg,
            status=resp.status_code,
            retryable=resp.status_code in RETRYABLE_STATUSES,
            retry_after=_parse_retry_after(resp),
        )
    try:
        data = resp.json()
    except json.JSONDecodeError:
        snippet = resp.text[:80].strip()
        msg = (
            f"上游返回了非 JSON 内容(HTTP {resp.status_code}),通常是 Base URL 填错"
            f"或该渠道不支持此协议(响应开头: {snippet})"
        )
        if hint:
            msg += f"。{hint}"
        raise UpstreamError(msg, status=resp.status_code) from None
    if isinstance(data, dict) and data.get("error"):
        err = data["error"]
        detail = err.get("message") if isinstance(err, dict) else str(err)
        raise UpstreamError(
            f"上游返回错误(HTTP {resp.status_code}): {detail or err}",
            status=resp.status_code,
        )
    return data


def _describe_exc(exc: Exception) -> str:
    """给重试耗尽后的"最后错误"一个可读描述。

    httpx 网络异常在 Windows/anyio 下常是空消息(DNS 失败/连接被重置实测 str 为 ''),
    直接拼进"最后错误: "会一片空白,用户无从判断;按异常类型翻译成中文。
    """
    msg = str(exc).strip()
    if msg:
        return msg
    if isinstance(exc, httpx.ConnectTimeout):
        return "网络连接超时"
    if isinstance(exc, httpx.ConnectError):
        return (
            "网络连接失败/被重置(本机断网、DNS 故障,或该渠道套 CDN 在当前网络下"
            "间歇性不通——若反复出现请更换渠道)"
        )
    if isinstance(exc, httpx.TimeoutException):
        return "网络超时"
    return type(exc).__name__


def _backoff_delay(exc: Exception, attempt: int, base_delay: float) -> float:
    """按错误类型决定重试前等多久 —— 不同错误的最佳对策差着一个量级。

    - 限流/过载(429/529):上游在喊「慢点」。等 2 秒再去只会再吃一次拒绝,
      这里按下探 4s→8s→12s 递增,并优先服从上游给的 Retry-After。
    - 网络超时/连接被重置:多半是换一条连接就能好的瞬时抖动,久等没有意义,
      快速重试(1 秒内);这也是「被网关掐断」最常见的表现形态。
    - 其它 5xx/瞬时态:标准指数退避。

    末尾统一加抖动(0~25%):批量任务并发重试时,若大家同时醒来会一起把刚
    恢复的渠道再打垮,错开一点能显著提高整体成功率。
    """
    retry_after = getattr(exc, "retry_after", None)
    if isinstance(retry_after, (int, float)) and retry_after > 0:
        delay = min(float(retry_after), 60.0)
    elif isinstance(exc, TRANSIENT_NET_ERRORS):
        delay = min(base_delay, 1.0)
    elif getattr(exc, "status", None) in (429, 529):
        delay = max(base_delay * (2**attempt), 4.0 * (attempt + 1))
    else:
        delay = base_delay * (2**attempt)
    return min(delay + random.uniform(0, delay * 0.25), 60.0)


def _retry_reason(exc: Exception) -> str:
    """给用户看的重试原因短句(说人话,不甩状态码)。"""
    status = getattr(exc, "status", None)
    if status == 429:
        return "上游限流"
    if status == 529:
        return "上游过载"
    if status == 401:
        return "Key 无效"
    if status == 402:
        return "余额/额度不足"
    if status == 403:
        return "无权访问"
    if isinstance(status, int) and 520 <= status <= 527:
        return "网关掐断了连接"
    if isinstance(exc, TRANSIENT_NET_ERRORS):
        return "连接被掐断"
    if isinstance(status, int) and 500 <= status < 600:
        return "服务端抖动"
    return "瞬时故障"


# job → 重试前的原步骤文案(重试成功后按原文案还原)
_RETRY_STEPS: dict[str, str] = {}


def _persist_retry(exc: Exception, no: int, total: int, label: str) -> None:
    """重试台账落库(docs/37):一行 = 一次重试现场,给「渠道稳定率/哪个环节最爱抽」
    留持久账——此前只有 live 内存里的 SSE 提示,重启即失。失败静默,绝不拖垮生成。"""
    try:
        from app.auth import current_user_id
        from app.db.models import LlmRetry
        from app.db.session import session_scope
        from app.live import current_job_id

        with session_scope() as db:
            db.add(LlmRetry(
                user_id=current_user_id.get(),
                job_id=current_job_id.get(),
                label=label[:80],
                attempt=no,
                total=total,
                error=_describe_exc(exc)[:300],
            ))
    except Exception:  # noqa: BLE001 — 台账决不能影响生成
        logger.debug("重试台账落库失败(不影响生成)", exc_info=True)


def _notice_retry(exc: Exception, no: int, total: int, label: str = "") -> None:
    """把重试现场推到前端:「一致性检查 · 重试中 2/3(上游限流)」。

    为什么非得显式出来:AI 编程工具会明说「重试中 1/10」,我们此前是静默重试,
    用户只看到最后的结果——失败时显得毫无征兆,重试中又以为卡死。
    """
    # 先落持久台账再玩 SSE:台账对「无 job 的请求路径重试」也要记(label 供分环节归因)
    _persist_retry(exc, no, total, label)
    try:
        jid = live.current_job_id.get()
        if not jid:
            return  # 前台请求/脚本:没人看,别占内存
        current = live.peek_step(jid)
        base_step = _RETRY_STEPS.get(jid) or current
        if base_step and "重试中" not in base_step:
            _RETRY_STEPS[jid] = base_step
        tip = f"重试中 {no}/{total}({_retry_reason(exc)})"
        live.label_step(jid, f"{_RETRY_STEPS.get(jid, base_step)} · {tip}" if base_step else tip)
        # 累计到任务的渠道异常账上(成功不消零):前端据这条持续显示
        # 「渠道不稳」警示——label 是瞬时的,累计数才治得住「卡住但不知道为啥」
        live.note_retry(jid, _describe_exc(exc))
    except Exception:  # noqa: BLE — 提示决不能拖垮主流程
        logger.debug("重试提示下发失败", exc_info=True)


def _clear_retry_notice() -> None:
    """重试成功了 → 把「重试中 x/y」的临时文案撤掉,还原真正的步骤名。"""
    try:
        jid = live.current_job_id.get()
        if not jid:
            return
        original = _RETRY_STEPS.pop(jid, None)
        if original is not None:
            live.label_step(jid, original)
    except Exception:  # noqa: BLE001
        logger.debug("重试提示还原失败", exc_info=True)


# ---- 跨渠道 failover:主渠道重试耗尽后,自动切到其余已配置的渠道 ----
#
# 为什么非做不可(2026-10-22 服务器数据复盘):用户「白子」10-05 注册当天高强度
# 生成 192 次后,卡在蓝图环节——默认渠道连吃 429,自己明明配了 3 个渠道,系统
# 却只会死磕默认那个,横跨 4 天重试 10 次全撞同一堵墙,用户就此流失。
# 渠道轮换是「多套配置」体系欠用户的最后一块拼图。

# 渠道自身的故障(而非瞬时抖动)也值得换渠道:key 无效/欠费/无权访问——
# 这些错在 A 渠道是绝路,在 B 渠道是坦途。参数错(400)与模型不存在(404)
# 不在列:换渠道大概率一样,如实报错更诚实。
_FAILOVER_AUTH_STATUSES = frozenset({401, 402, 403})


def _failover_eligible(exc: BaseException) -> bool:
    """该错误是否值得换渠道:瞬时错误重试已耗尽(429/5xx/网络),或渠道自身故障。"""
    if not isinstance(exc, UpstreamError) or isinstance(exc, EmptyContentError):
        return False
    return bool(exc.retryable) or exc.status in _FAILOVER_AUTH_STATUSES


def _channel_label(adapter) -> str:
    """渠道的可读名:设置页起的名字(「魔芋」)优先,退而求其次用模型名。"""
    name = str(getattr(adapter, "config_name", "") or "")
    return name or (str(getattr(adapter, "model_name", "") or "") or "当前渠道")


def _notice_failover(to_label: str, reason_exc: Exception, attempt: int, total: int) -> None:
    """把「已切换渠道」现场留痕 + 下发:「蓝图 · 切换到「魔芋」重试(上游限流)」。

    与重试提示同一套机制(台账 llm_retries + SSE 步骤文案 + 渠道不稳累计),
    用户在任务进度与任务中心看到的都是熟悉的位置,不新增一层需要理解的 UI。
    """
    _persist_retry(reason_exc, attempt, total, label=f"failover→{to_label}")
    try:
        jid = live.current_job_id.get()
        if not jid:
            return  # 前台请求/脚本:没人看,别占内存
        base_step = _RETRY_STEPS.get(jid) or live.peek_step(jid)
        if base_step and "重试中" not in base_step and "切换" not in base_step:
            _RETRY_STEPS[jid] = base_step
        tip = f"切换到「{to_label}」重试({_retry_reason(reason_exc)})"
        live.label_step(jid, f"{_RETRY_STEPS.get(jid, base_step)} · {tip}" if base_step else tip)
        live.note_retry(jid, _describe_exc(reason_exc))
    except Exception:  # noqa: BLE001 — 提示决不能拖垮主流程
        logger.debug("切换渠道提示下发失败", exc_info=True)


async def ask_with_failover(adapter, messages: list[LLMMessage]) -> str:
    """ask 的统一入口:主渠道跑完整轮次(退避重试+预算放大)仍失败,且还有
    候选渠道时,逐个切换再试;全灭才把每个渠道的死因合并成一份诚实清单。

    - 只接可换渠道的错(见 _failover_eligible):429/5xx/网络抖动的重试耗尽,
      以及 key 无效/欠费/无权;安全过滤、复读退化这类换渠道也治不了的照旧直抛;
    - 切换本身对用户不静默:每次切换都在任务进度上留一行「切换到「X」重试」,
      全成功后还原步骤名——救回生成的同时,让用户知道默认渠道不稳该换心了;
    - 台账:每次切换进 llm_retries(label=failover→渠道名),渠道稳定率可归因。
    """
    try:
        return await complete_text_with_budget(adapter, messages)
    except UpstreamError as exc:
        if not _failover_eligible(exc):
            raise
        fallbacks = getattr(adapter, "failover_adapters", None) or []
        if not fallbacks:
            raise
        total = len(fallbacks) + 1
        failures: list[tuple[str, str]] = [(_channel_label(adapter), _describe_exc(exc))]
        last: Exception = exc
        for i, fb in enumerate(fallbacks):
            label = _channel_label(fb)
            _notice_failover(label, exc, attempt=i + 1, total=total)
            try:
                result = await complete_text_with_budget(fb, messages)
                _clear_retry_notice()  # 切换成功了,把「切换到…」的临时文案还原
                logger.info(
                    "渠道轮换成功:%s → %s(原渠道:%s)",
                    failures[0][0], label, _describe_exc(exc),
                )
                return result
            except UpstreamError as fb_exc:
                last = fb_exc
                failures.append((label, _describe_exc(fb_exc)))
        detail = "\n".join(f"· {name}:{err}" for name, err in failures)
        raise UpstreamError(
            f"{len(failures)} 个渠道都失败了(已自动轮换),最后错误:\n{detail}",
            retryable=True,
        ) from last


async def with_retries(call, *, attempts: int = 3, base_delay: float = 2.0, on_retry=None, label: str = ""):
    """瞬时错误退避重试:retryable 的 UpstreamError / 网络超时连接错误。

    - call(attempt): 第几次尝试(0 起),返回 awaitable;
    - on_retry(exc): 每次重试前回调,调用方可借此调整下一次尝试的方式
      (如被 CDN 掐断后改走流式聚合);
    - label: 环节/模型标识,进重试台账(llm_retries)供分环节归因,可为空;
    - 非 retryable 的错误(鉴权/参数/Base URL 错)立即抛出,不浪费重试;
    - 等待时长按错误类型分流(见 `_backoff_delay`),不再一律 2s→4s。
    """
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            result = await call(attempt)
            if attempt > 0:
                _clear_retry_notice()
            return result
        except UpstreamError as exc:
            if not exc.retryable:
                raise
            last = exc
        except TRANSIENT_NET_ERRORS as exc:
            last = exc
        if attempt < attempts - 1:
            if on_retry is not None:
                on_retry(last)
            _notice_retry(last, attempt + 1, attempts, label=label)
            await asyncio.sleep(_backoff_delay(last, attempt, base_delay))
    raise UpstreamError(
        f"上游连续 {attempts} 次调用失败,最后错误: {_describe_exc(last)}",
        retryable=True,
    ) from last
# 连接级独立超时:渠道端口不可达(SYN 被防火墙静默丢弃等)时,总超时(默认 600s)
# 会让任务黑等 10 分钟且不进重试循环——重试警示挂在重试回调上,循环没进就全失效。
# 连接 10s 建不起来就直接转入重试(退避+界面警示),总超时只管"连上了但吐字慢"。
_CONNECT_TIMEOUT_S = 10.0


def _http_timeout(total: float | int | None) -> "httpx.Timeout":
    import httpx

    total_s = float(total) if total and float(total) > 0 else 600.0
    return httpx.Timeout(total_s, connect=min(_CONNECT_TIMEOUT_S, total_s))


# 渠道明确拒收思考控制参数的现场记录:(base_url, model) → 不再下发该参数。
# 适配器是按次创建的,不落模块级记不住,同一渠道每次调用都要白挨一个 400。
_THINKING_REJECTED: set[tuple[str, str]] = set()

# 400 响应里出现这些字样、且我们发了思考参数 → 判为参数不被渠道接受
# (OpenAI 官方对未知参数回 "Unknown parameter",各家网关措辞不一,取宽交集)
_PARAM_REJECT_MARKERS = (
    "thinking", "reasoning", "unknown", "unexpected", "unsupported",
    "not support", "parameter", "extra", "多余", "不支持", "无效参数",
)


def thinking_param_rejected(base_url: str, model: str) -> bool:
    """该 (渠道, 模型) 是否已被判定拒收思考参数(payload 据此跳过注入)。"""
    return (base_url or "", model) in _THINKING_REJECTED


def remember_thinking_rejected(base_url: str, model: str) -> None:
    _THINKING_REJECTED.add((base_url or "", model))


# 渠道「思考关不掉」的现场记录:(base_url, model) → 输出预算自动加思考余量。
# 与 _THINKING_REJECTED 的分工:那里只记「参数不被接受/不再下发」,渠道本身可能
# 根本不思考(纯参数错);这里专门记「发了 disabled 仍观察到思考」的渠道——
# 裸探针实测(2026-10-30,用户渠道 deepseek-v4-1-flash-1017):thinking:disabled /
# enable_thinking / chat_template_kwargs / reasoning_effort 四种关思考形态全被无视,
# 思考 42~1334 token 随任务复杂度上涨,与正文一起挤 max_tokens → finish_reason=length
# → 预算翻倍整章重发,首调整轮作废(实测单次白烧 8192 token / 74 秒)。
# max_tokens 只是封顶不提前计费,提前加余量零成本,把「必截断→重跑」变成「一次跑完」。
# 进程内记忆:每渠道每进程首调仍要先挨一次才进登记(与 _THINKING_REJECTED 同口径)。
_REASONING_UNSTOPPABLE: set[tuple[str, str]] = set()

# 思考余量:覆盖实测思考量级(玩具任务数百、章节级数千)+ 安全边际;
# 封顶与 complete_text_with_budget 的翻倍上限同口径,防一发超出模型硬上限。
_REASONING_HEADROOM_TOKENS = 8192
_MAX_TOKENS_CEILING = 32768


def reasoning_unstoppable(base_url: str, model: str) -> bool:
    """该 (渠道, 模型) 是否已判定「思考关不掉」(complete() 据此加预算余量)。"""
    return (base_url or "", model) in _REASONING_UNSTOPPABLE


def _is_param_rejection(exc: "UpstreamError", sent_thinking: bool) -> bool:
    if not sent_thinking or exc.status != 400:
        return False
    text = str(exc).lower()
    return any(m in text for m in _PARAM_REJECT_MARKERS)


def is_insufficient_balance(exc: BaseException) -> bool:
    """是否为「服务商余额不足」类错误(402 或上游同义话术)。

    用于任务层把欠费从普通失败里分出来:不重试、给出充值指引、保留断点。
    某些中转渠道欠费时不回 402 而是回 200+error 文案,所以状态码之外再看话术。
    """
    text = str(exc)
    if isinstance(exc, UpstreamError) and exc.status == 402:
        return True
    if "402" in text and "balance" in text.lower():
        return True
    return "insufficient balance" in text.lower() or "余额不足" in text


Role = Literal["system", "user", "assistant"]


@dataclass
class LLMMessage:
    """一条对话消息。"""

    role: Role
    content: str


@dataclass
class LLMResponse:
    """一次完整调用的返回。"""

    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 收尾原因:stop/length/content_filter…(Anthropic 的 stop_reason、
    # Gemini 的 finishReason 都归一到这里)。空正文归因全靠它。
    finish_reason: str = ""
    # 流式中途断流:既没等到 [DONE] 也没拿到 finish_reason,正文可能停在半途。
    # 与 finish_reason=length 是两回事——后者是预算用尽(加预算即可),
    # 前者是网关/CDN 静默掐断(加预算没用,要续写或换渠道),必须分开记。
    truncated: bool = False
    # 推理模型的思考内容(reasoning_content / thinking block),只用于诊断
    # 与兜底,正常路径绝不当正文
    reasoning: str = ""
    # 思考消耗的 token 数(usage.completion_tokens_details.reasoning_tokens)。
    # 部分中转只报数不给思考文本,空正文归因/思考参数陷阱识别都靠它。
    reasoning_tokens: int = 0
    # Prompt Caching 命中/写入统计(Anthropic cache_read_input_tokens /
    # OpenAI & DeepSeek prompt_tokens_details.cached_tokens)。0 = 未命中/未上报。
    cached_tokens: int = 0
    cache_creation_tokens: int = 0
    # 原始返回,调试用;不参与业务逻辑
    raw: dict = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMAdapter(abc.ABC):
    """厂商适配器抽象基类。

    子类通过构造函数拿到 api_key / base_url / model_name 等,
    实现 `_complete_once`(非流式)与 `_iter_stream`(流式)即可接入;
    `complete()` 的流式优先/重试/空正文归因在本类统一实现。
    """

    interface_format: str = "base"

    # 长生成默认走流式(与 cc-switch / Claude Code 的行为一致)。
    # 非流式的长生成可能几分钟不吐一个字节,套 Cloudflare 的中转站会在
    # ~100 秒处掐断(HTTP 524),表现就是"测试连通没问题、正式生成老失败"。
    prefer_stream: bool = True

    def __init__(
        self,
        api_key: str,
        model_name: str,
        base_url: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        timeout: int = 600,
        thinking_mode: str = "",
        thinking_forced: bool = False,
        max_concurrency: int = 0,
        rpm: int = 0,
    ) -> None:
        self.api_key = api_key
        self.model_name = model_name
        self.base_url = base_url
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        # 思考模式控制:""(跟随默认,即 config.default_thinking_mode)/disabled/low/high/max。
        # 只对识别得出的推理系模型下发参数(见 openai_compatible._looks_reasoning),
        # Anthropic/Gemini 原生协议适配器暂不消费该字段。
        # thinking_forced:用户在配置里显式指定(非跟随默认)——此时不受模型名启发式限制。
        self.thinking_mode = thinking_mode
        self.thinking_forced = thinking_forced
        # 主动限速(0 = 不限):按「渠道 + 模型」维度限并发/速率,见 llm/throttle.py。
        # 同一中转站同一模型的上游配额是共享的,按渠道限才能真防 429/防封号。
        self.max_concurrency = max_concurrency
        self.rpm = rpm
        # 瞬时错误重试:次数与退避基数(秒)。置 1 即关闭重试。
        #
        # 次数分级(2026-09-09):这里保持 3 次,因为整章生成**不幂等且贵**
        # ——重来一次是 6~7 万 token 的重生成,内容还会变,重试多了纯属浪费。
        # AI 编程工具敢重试 10 次是因为它们的单次请求便宜且结果幂等。
        # JSON 校验类(幂等、输出短)的额外机会放在 engines.common.ask_llm_json
        # 的「续写」里补,不在这里加注。
        self.retry_attempts = 3
        self.retry_base_delay = 2.0
        # 本次请求是否下发了「思考关闭」参数(由子类 _payload 如实回填)。
        # 供思考参数陷阱识别用,见 _note_thinking_trap。
        self._sent_thinking_disabled = False

    def throttle_key(self) -> str:
        """限速闸门的维度键:渠道 + 模型(上游配额真正共享的单位)。"""
        return f"{(self.base_url or 'default').strip()}::{self.model_name}"

    # ---- 便捷构造:把一个纯文本 prompt 包成 messages ----
    @staticmethod
    def to_messages(
        prompt: str, system: str | None = None
    ) -> list[LLMMessage]:
        msgs: list[LLMMessage] = []
        if system:
            msgs.append(LLMMessage(role="system", content=system))
        msgs.append(LLMMessage(role="user", content=prompt))
        return msgs

    # ---- 统一的 complete:流式优先 + 退避重试 + 空正文归因 ----
    async def complete(self, messages: list[LLMMessage]) -> LLMResponse:
        """一次性拿完整回复。

        为什么默认走流式:流式一出响应头就持续吐 chunk,CDN 不会掐,慢渠道也
        不会整段闷住;这正是 cc-switch/Claude Code 稳而我们这边容易失败的差别。
        - 渠道明确拒绝 SSE(非瞬时错,如 400/404 参数不支持)→ 自动回落非流式;
        - 429/5xx/网络超时 → 指数退避重试,并把后续尝试切到流式;
        - 空正文(EmptyContentError)不在这层重试,交给 `ask()` 放大预算。
        """
        # 思考关不掉的渠道:提前给输出预算加余量。思考与正文挤同一个 max_tokens,
        # 等截断后再翻倍重跑,赔上的是一整轮生成(时间+token 双输);余量只在
        # 真用到时才计费,提前给不花钱。complete_text_with_budget 的 finally 会把
        # max_tokens 还原到调用前的值,这里每次入口重算,多轮放大照常叠加。
        if reasoning_unstoppable(self.base_url or "", self.model_name):
            self.max_tokens = min(
                self.max_tokens + _REASONING_HEADROOM_TOKENS, _MAX_TOKENS_CEILING
            )
        use_stream = self.prefer_stream
        stream_rejected = False

        async def call(_attempt: int) -> LLMResponse:
            nonlocal use_stream, stream_rejected
            if not use_stream:
                return await self._once_live(messages)
            try:
                return await self._complete_via_stream(messages)
            except EmptyContentError:
                raise
            except UpstreamError as exc:
                # 渠道不认思考控制参数(400 参数错):撤掉参数记下渠道,重发一次。
                # 必须排在"回落非流式"之前——参数问题换流式/非流式都会一样 400。
                if _is_param_rejection(exc, sent_thinking=bool(self.thinking_mode)):
                    logger.info(
                        "渠道拒收思考参数(%s),撤掉参数重发: %s",
                        self.model_name, exc,
                    )
                    remember_thinking_rejected(self.base_url or "", self.model_name)
                    self.thinking_mode = ""
                    exc.retryable = True
                    raise
                # 瞬时错/鉴权错换成非流式也一样,交给外层重试或直接抛
                if exc.retryable or exc.status in (401, 403):
                    raise
                logger.warning(
                    "该渠道疑似不支持流式(HTTP %s),回落非流式: %s", exc.status, exc
                )
                stream_rejected = True
                use_stream = False
                return await self._once_live(messages)

        def on_retry(_exc: Exception) -> None:
            nonlocal use_stream
            use_stream = not stream_rejected

        return await with_retries(
            call,
            attempts=self.retry_attempts,
            base_delay=self.retry_base_delay,
            on_retry=on_retry,
            label=getattr(self, "task_label", "") or (self.model_name or ""),
        )

    @abc.abstractmethod
    async def _complete_once(self, messages: list[LLMMessage]) -> LLMResponse:
        """非流式调用一次:POST 后等完整响应体。"""
        raise NotImplementedError

    @abc.abstractmethod
    def _iter_stream(
        self, messages: list[LLMMessage], sink: dict
    ) -> AsyncIterator[str]:
        """流式产出文本增量,并把诊断信息塞进 sink。

        sink 约定(都可缺省):finish_reason / reasoning / prompt_tokens /
        completion_tokens。实现应为 async generator。
        """
        raise NotImplementedError

    def stream(self, messages: list[LLMMessage]) -> AsyncIterator[str]:
        """异步逐块产出文本增量(用于 SSE 打字机效果),丢弃诊断信息。"""
        return self._iter_live(messages, {})

    # ---- 实时正文:全站唯一的直播出水口 ----
    def _iter_live(
        self, messages: list[LLMMessage], sink: dict
    ) -> AsyncIterator[str]:
        """在流式增量上装一个分流器:一边照常产出给调用方,一边推给实时正文总线。

        全站 60+ 处 LLM 调用最终都汇到这两条路(`ask()/complete()` 走
        `_complete_via_stream`,少数自己接 SSE 的走 `stream()`),所以"让前端看见
        模型正在写什么"只需这一个钩子,不必逐接口改、也不会漏。
        无 job 上下文时(前台请求/脚本/测试)`live.publish` 自己丢弃。

        注:这里推的是原始增量。少数把思考混在正文里的模型会带 `<think>` 标签,
        直播照原样显示(正式落库的正文由 strip_think 清洗,两者互不影响)。

        begin_call/end_call 圈出"这一次调用正在吐字":有些环节会在同一次流式调用
        进行中反复更新进度文案(蓝图边写边报「已生成 N/M 章」),总线据此只换标签、
        不清屏,免得用户眼前的字每隔几百字消失一次。
        """
        async def gen() -> AsyncIterator[str]:
            # 全站唯一直播出水口,也是全站唯一的上游入水口:并发/速率闸门挂在这里,
            # complete()(含流式聚合)与直连 stream() 两条路都逃不过,一处接线全覆盖
            async with throttle.slot(self.throttle_key(), self.max_concurrency, self.rpm):
                live.begin_call()
                try:
                    async for delta in self._iter_stream(messages, sink):
                        if delta:
                            live.publish(delta)
                        yield delta
                finally:
                    live.end_call()

        return gen()

    async def _once_live(self, messages: list[LLMMessage]) -> LLMResponse:
        """非流式兜底路径:整段回来后补播一次(总比一个字都看不到强)。"""
        async with throttle.slot(self.throttle_key(), self.max_concurrency, self.rpm):
            resp = await self._complete_once(messages)
        if resp.reasoning:
            # 思考也补播(截尾交给总线):非流式虽拿不到逐字思考,但"想多久"
            # 用户该看得见,不然强制思考渠道在非流式兜底路上又成了黑盒
            live.publish_reasoning(resp.reasoning)
        if resp.content:
            live.publish(resp.content)
        return resp

    async def _complete_via_stream(self, messages: list[LLMMessage]) -> LLMResponse:
        """流式聚合成一次完整回复:边收边拼,并做空正文归因。"""
        sink: dict = {}
        chunks: list[str] = []
        async for delta in self._iter_live(messages, sink):
            chunks.append(delta)
        text = strip_think("".join(chunks))
        resp = LLMResponse(
            content=text,
            model=self.model_name,
            prompt_tokens=sink.get("prompt_tokens", 0),
            completion_tokens=sink.get("completion_tokens", 0),
            finish_reason=sink.get("finish_reason", "") or "",
            truncated=bool(sink.get("truncated")),
            reasoning=sink.get("reasoning", "") or "",
            reasoning_tokens=sink.get("reasoning_tokens", 0),
        )
        if text.strip():
            # 正文拿到了也要记账:渠道白烧思考是浪费钱,记忆撤参让后续调用受益
            self._note_thinking_trap(resp)
            self._warn_thinking(resp)
            return resp
        trapped = self._note_thinking_trap(resp)
        if not trapped:
            salvaged = self._salvage_reasoning(resp)
            if salvaged:
                resp.content = salvaged
                return resp
        note = "" if (chunks or resp.reasoning) else "流式连上了但一个字节都没吐"
        # 走到这里说明这次 attempt **白花了 token**(16k~32k 那种)却一个字没拿到。
        # 记账原先只挂在调用方的成功分支上,于是最贵的失败恰恰不计费——用户看
        # /api/usage 得到的成本系统性偏低,渠道健康度(truncated 率)也建在残缺数据上。
        # 在抛错前补记:抛了就不会返回,和成功分支不构成重复记账。
        self._record_usage(resp)
        if trapped:
            raise self._trap_retry_error(resp)
        raise self._empty_content_error(resp, note=note)

    # ---- 空正文:归因与兜底 ----
    def _salvage_reasoning(self, resp: LLMResponse) -> str:
        """正文为空但思考完整时,拿思考内容兜底。

        少数中转渠道会把答案整段塞进 reasoning_content / thinking,content 留空。
        只在"正常收尾"(finish_reason 非截断非过滤)时兜底——思考被 max_tokens
        截断时那就是半截思考,绝不能当正文写进书里。
        """
        fr = (resp.finish_reason or "").lower()
        if fr in FINISH_TRUNCATED or fr in FINISH_FILTERED:
            return ""
        text = strip_think(resp.reasoning or "").strip()
        if not text:
            return ""
        logger.warning(
            "上游把正文放进了思考字段(model=%s, finish_reason=%s),取思考内容兜底 %d 字",
            self.model_name,
            resp.finish_reason or "无",
            len(text),
        )
        return text

    # ---- 思考参数陷阱:渠道不认/反转「关闭思考」参数 ----
    def _note_thinking_trap(self, resp: "LLMResponse") -> bool:
        """发了思考关闭参数但上游仍产生思考 → 该渠道对此参数不认账。

        实测(2026-09-08, ooioo.work / glm-5.3-flash):部分中转对
        thinking={"type":"disabled"} 反向执行——思考全开、吃满输出预算,
        正文为空。识别特征与「参数被无视」共用:发了 disabled 却仍有
        思考文本或 reasoning_tokens>0。

        命中即复用 thinking_param_rejected 的「不再下发」登记((渠道,模型)
        维度,新建的适配器实例同样生效),并清空本实例的 thinking_mode——
        同进程内的下一次调用立刻撤参,无需等重试。返回是否命中。
        """
        if not getattr(self, "_sent_thinking_disabled", False):
            return False
        self._sent_thinking_disabled = False  # 每次请求只判一次
        if not ((resp.reasoning or "").strip() or resp.reasoning_tokens > 0):
            return False
        first = not thinking_param_rejected(self.base_url or "", self.model_name)
        remember_thinking_rejected(self.base_url or "", self.model_name)
        # 同时登记「思考关不掉」:后续调用给输出预算加余量,别让思考把预算
        # 挤爆后走「翻倍重跑」那趟冤枉路(见 _REASONING_UNSTOPPABLE 注释)
        _REASONING_UNSTOPPABLE.add((self.base_url or "", self.model_name))
        self.thinking_mode = ""
        if first:
            logger.warning(
                "渠道 %s 对思考关闭参数不认账(发了 disabled 仍产生思考:"
                "思考文本 %d 字 / reasoning_tokens=%d),已记忆该渠道并撤参,"
                "后续调用不再下发思考参数",
                self.model_name, len(resp.reasoning or ""), resp.reasoning_tokens,
            )
        return True

    def _warn_thinking(self, resp: "LLMResponse") -> None:
        """强制思考预警:登记在案的渠道每次烧思考都记进任务横幅。

        思考 token 是用户没要求的额外开销(配置里说的是「关闭」,渠道置之不理),
        必须摆到台面上让用户看见,而不是默默烧钱——「不能平白消耗用户的 token」。
        横幅在 live 总线上一任务一条、跨调用持续可见,消耗跨调用累加;无 job
        上下文(前台请求/脚本)没人看,直接跳过。
        """
        if not reasoning_unstoppable(self.base_url or "", self.model_name):
            return
        try:
            jid = live.current_job_id.get()
            if not jid:
                return
            live.note_thinking_unstoppable(jid, int(resp.reasoning_tokens or 0))
        except Exception:  # noqa: BLE001 — 预警决不能拖垮生成
            logger.debug("强制思考预警下发失败", exc_info=True)

    def _trap_retry_error(
        self, resp: "LLMResponse", *, status: int | None = None
    ) -> UpstreamError:
        """思考参数陷阱命中且正文为空:抛可重试错误,重发时自动不带参数。"""
        return UpstreamError(
            "渠道不认思考关闭参数(发了 disabled 仍产生思考),已撤掉参数自动重试"
            f"(model={self.model_name}, finish_reason={resp.finish_reason or '未知'})",
            status=status,
            retryable=True,
        )

    def _empty_content_error(
        self, resp: LLMResponse, *, status: int | None = None, note: str = ""
    ) -> EmptyContentError:
        """把"200 但正文为空"翻译成有原因、可行动的错误。"""
        fr_raw = resp.finish_reason or ""
        fr = fr_raw.lower()
        diag = (
            f"finish_reason={fr_raw or '未知'}, 思考 {len(resp.reasoning or '')} 字, "
            f"输出 {resp.completion_tokens} tokens, max_tokens={self.max_tokens}"
        )
        prefix = f"{note}。" if note else ""
        if fr in FINISH_FILTERED:
            return EmptyContentError(
                f"{prefix}上游拒绝输出:内容被安全策略拦下({diag})。"
                "改写敏感段落或到「模型设置」换渠道再试",
                budget_bound=False,
                status=status,
                diagnosis=diag,
            )
        if fr in FINISH_TRUNCATED or (resp.reasoning or "").strip():
            # 预算烧光却一个字没落:思考(可见或隐形)吃满预算的实锤。有些中转
            # 不回传 reasoning 字段(实测 2026-10-30,用户渠道两次烧光预算的调用
            # 都没带 reasoning_tokens,_note_thinking_trap 抓不到),这里补第二道
            # 登记——空正文 + 截断收尾本身就是「思考关不掉」的充分证据,让预算
            # 余量从下一次调用就生效,不必等哪次恰好带出思考字段。
            _REASONING_UNSTOPPABLE.add((self.base_url or "", self.model_name))
            self._warn_thinking(resp)
            return EmptyContentError(
                f"{prefix}模型把输出预算全花在思考上了,正文为空({diag})。"
                "推理模型的思考也占 max_tokens,系统会放大预算重试",
                budget_bound=True,
                status=status,
                diagnosis=diag,
            )
        return EmptyContentError(
            f"{prefix}上游返回 200 但正文为空({diag})。"
            "多为中转渠道空转/额度耗尽/被静默过滤",
            budget_bound=True,
            status=status,
            diagnosis=diag,
        )

    def _record_usage(self, resp: "LLMResponse", duration_ms: int = 0) -> None:
        """用量记账(静默失败,绝不影响生成)。"""
        try:
            from app.auth import current_user_id
            from app.db.models import LlmUsage
            from app.db.session import session_scope
            from app.live import current_job_id

            with session_scope() as db:
                db.add(
                    LlmUsage(
                        user_id=current_user_id.get(),
                        job_id=current_job_id.get(),
                        # 生成环节(docs/37):get_adapter_for 按 Task 打标,分环节
                        # 成本/稳定率归因全靠它;鸭子类型的假适配器没有就空串
                        task=str(getattr(self, "task_label", "") or ""),
                        model=resp.model,
                        prompt_tokens=resp.prompt_tokens,
                        completion_tokens=resp.completion_tokens,
                        finish_reason=resp.finish_reason,
                        truncated=resp.truncated,
                        duration_ms=duration_ms,
                    )
                )
        except Exception as exc:  # noqa: BLE001
            # 记账失败不能影响生成(主流程优先级更高),但**不能静默**:账目不完整
            # 会让人以为成本没问题。要能查,就得留痕。
            logger.warning("用量记账失败(不影响本次生成):%s", exc, exc_info=True)

    def record_stream_estimate(
        self, prompt_text: str, output_text: str, duration_ms: int = 0
    ) -> None:
        """流式路径的估算记账:流式拿不到上游 usage,但「零记账」会让最贵的调用隐形。

        取舍(2026-10-17:铺 150 章蓝图实测 7.4 分钟零账):宁可给一个**诚实标注**的
        估算值,也不让成本表在这条路上永久留白。按字符数估算(中文约 1.5 字/token,
        保守取 2 字/token),finish_reason 记 "stream-est" —— 汇总时一眼能看出
        哪些行是估算而非上游真实报数。
        """
        self._record_usage(
            LLMResponse(
                content=output_text[:200],
                model=self.model_name or "(stream-est)",
                prompt_tokens=max(1, len(prompt_text) // 2),
                completion_tokens=max(1, len(output_text) // 2),
                finish_reason="stream-est",
                truncated=False,
            ),
            duration_ms=duration_ms,
        )

    # ---- 便捷入口:直接传字符串 ----
    async def ask(self, prompt: str, system: str | None = None) -> str:
        """带重试的问答:空正文自动放大 max_tokens 重试,并给出原因。

        推理类模型(DeepSeek-R 系/中转站转的思考模型)思考内容会吃掉 token
        上限,导致正文为空——空正文绝不能当结果返回污染下游,这里兜底。
        """
        return await self.ask_messages(self.to_messages(prompt, system))

    async def ask_messages(self, messages: list[LLMMessage]) -> str:
        """多轮对话版的 ask(见模块级 `complete_text_with_budget`)。

        走 ask_with_failover:主渠道重试耗尽/渠道自身故障时,自动切换到
        其余已配置渠道再试(见 ask_with_failover 的注释)。鸭子类型的假
        适配器(测试里只实现 ask/complete)不经过这里,行为不变。"""
        return await ask_with_failover(self, messages)


def _looks_degenerate(text: str) -> bool:
    """复读退化检测:长正文里同一批句子反复出现(模型陷入生成循环)。

    按中英文句读+换行切句,句长 >=6 字才计入,句子总数 >=24 才判(短文天然
    重复率高,不冤枉);唯一句占比不足一半即判退化。实测退化形态(同一句连抄
    几十遍)比率趋近 1,正常章节在 0.1 以下,阈值 0.5 两边都有足够余量。
    """
    sents = [s.strip() for s in re.split(r"[。!?!.!?\n]", text) if len(s.strip()) >= 6]
    if len(sents) < 24:
        return False
    return len(set(sents)) / len(sents) < 0.5


async def complete_text_with_budget(adapter, messages: list[LLMMessage]) -> str:
    """调一次模型拿纯文本:空正文/被截断都放大预算重试(最多 3 轮)+ 用量记账。

    自己拼 messages 的入口(改稿讨论、架构讨论、润色讨论、灵感对话)都必须走这里,
    不要裸调 `complete()`:complete() 遇空正文是**抛** EmptyContentError,裸调用会
    在第一次空正文就把错误摔给用户,拿不到放大预算的第二、三次机会。
    安全过滤类的空正文(budget_bound=False)放大预算也没用,立即抛出。

    **截断也要重试**:推理模型思考吃掉大半预算时,正文往往不是空的而是**吐了个开头
    就被 max_tokens 砍断**(实测:定妆照 JSON 停在 `char 73`,报「Unterminated string」)。
    只治空正文治不到这种,半截内容会一路流到下游解析失败,还错怪成别的原因。
    三轮都截断就把**最长的那次**返回(总比无内容好),由调用方决定能不能用。

    写成模块级函数而不是只挂在 LLMAdapter 上:调用方大量使用鸭子类型的假适配器
    (测试里只实现 complete/ask),这里只依赖 `complete()` 与 `max_tokens`。
    """
    original_max = adapter.max_tokens
    model = getattr(adapter, "model_name", "?")
    diag = ""
    longest = ""  # 被截断但非空的最好一次(兜底返回,别让一次调用彻底白跑)
    try:
        for attempt in range(3):
            try:
                _t0 = time.perf_counter()
                resp = await adapter.complete(messages)
                # 单次调用耗时(毫秒,含网络+生成);量不到不影响主流程
                _duration_ms = int((time.perf_counter() - _t0) * 1000)
            except EmptyContentError as exc:
                diag = exc.diagnosis or str(exc)
                logger.warning(
                    "空正文(model=%s, 第 %d/3 次, max_tokens=%d): %s",
                    model, attempt + 1, adapter.max_tokens, exc,
                )
                if not exc.budget_bound:
                    raise
                adapter.max_tokens = min(adapter.max_tokens * 2, 32768)
                continue
            # _record_usage 已改实例方法(要读 self.task_label);鸭子类型的假适配器
            # (测试/自定义)可能没有,本函数的契约是只依赖 complete() 与 max_tokens
            _record = getattr(adapter, "_record_usage", None)
            if callable(_record):
                _record(resp, duration_ms=_duration_ms)
            content = (resp.content or "").strip()
            # getattr:鸭子类型的假适配器(测试/自定义)可能没有这两个字段,
            # 而本函数的契约是只依赖 complete() 与 max_tokens,不许因此炸掉
            finish = str(getattr(resp, "finish_reason", "") or "")
            if content:
                if finish.lower() not in FINISH_TRUNCATED:
                    return content
                if len(content) > len(longest):
                    longest = content
                diag = (
                    f"finish_reason={finish}, 正文 {len(content)} 字, "
                    f"思考 {len(getattr(resp, 'reasoning', '') or '')} 字, "
                    f"max_tokens={adapter.max_tokens}"
                )
                logger.warning(
                    "正文被截断(model=%s, 第 %d/3 次): %s", model, attempt + 1, diag
                )
                if _looks_degenerate(content):
                    # 复读退化:同一批句子反复填充直到烧光输出预算。这不是预算不足,
                    # 翻倍重试只会再陪跑几分钟、烧更多 token、产出更多复读——快败,
                    # 把「直接重试还是换模型」的决定交回用户。
                    raise UpstreamError(
                        f"模型输出陷入复读退化(正文 {len(content)} 字几乎全是重复句子,"
                        f"已耗尽输出预算),已终止本次调用不再重试,以免继续烧 token。"
                        "请直接重试;反复出现请到「设置」更换模型",
                        retryable=False,
                    )
                if adapter.max_tokens >= 32768:
                    break  # 预算已到顶,再翻倍也没有意义
                adapter.max_tokens = min(adapter.max_tokens * 2, 32768)
                continue
            # 适配器没归因出来的空正文(自定义/鸭子类型适配器可能走到)
            diag = (
                f"finish_reason={finish or '未知'}, "
                f"输出 {getattr(resp, 'completion_tokens', 0)} tokens"
            )
            logger.warning("空正文(model=%s, 第 %d/3 次): %s", model, attempt + 1, diag)
            adapter.max_tokens = min(adapter.max_tokens * 2, 32768)
        if longest:
            logger.warning(
                "三轮均被截断,返回最长的一次(model=%s, %d 字): %s",
                model, len(longest), diag,
            )
            return longest
        raise UpstreamError(
            f"模型连续 3 次返回空正文(model={model},输出预算已放大到 "
            f"{adapter.max_tokens})。诊断: {diag or '无'}。"
            "最常见原因是推理模型的思考吃满了输出预算:换一个非推理模型/"
            "思考更省的模型,或到「模型设置」把该配置的 max_tokens 调大",
            retryable=False,
        )
    finally:
        adapter.max_tokens = original_max
