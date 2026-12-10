# tests/test_render_faults.py
# -*- coding: utf-8 -*-
"""出片链路故障路径测试:让 client.py 的真 httpx 代码跑起来。

既有 test_render.py 全部 patch 在 service/api 层,client 本身零执行——
这里用 httpx.MockTransport 替换传输层,超时/非200/畸形JSON/余额不足逐一打穿。
"""
import asyncio

import httpx
import pytest

from app.engines.render import client
from app.engines.render.client import RenderError, SSRFBlocked

BASE = "https://platform.example"


def _patch_transport(monkeypatch, handler):
    """把 client 内部 new 出来的 AsyncClient 换成 MockTransport。"""
    real = httpx.AsyncClient

    def factory(**kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(**kw)

    monkeypatch.setattr(client.httpx, "AsyncClient", factory)


# ---------------------------------------------------------------------------
# submit 四态
# ---------------------------------------------------------------------------

def test_submit_timeout(monkeypatch):
    def handler(req):
        raise httpx.ConnectTimeout("slow")

    _patch_transport(monkeypatch, handler)
    with pytest.raises(RenderError, match="超时"):
        asyncio.run(client.submit(BASE, "tok", "wf", {}))


def test_submit_non200(monkeypatch):
    _patch_transport(monkeypatch, lambda req: httpx.Response(500, text="boom"))
    with pytest.raises(RenderError, match="HTTP 500"):
        asyncio.run(client.submit(BASE, "tok", "wf", {}))


def test_submit_bad_json(monkeypatch):
    _patch_transport(monkeypatch, lambda req: httpx.Response(200, text="<html>"))
    with pytest.raises(RenderError, match="无法解析"):
        asyncio.run(client.submit(BASE, "tok", "wf", {}))


def test_submit_rejected_by_platform(monkeypatch):
    """200 但业务拒绝(如余额不足):平台 msg 要原样上屏,不能被吞。"""
    _patch_transport(monkeypatch, lambda req: httpx.Response(
        200, json={"code": "balance_not_enough", "msg": "余额不足"}))
    with pytest.raises(RenderError, match="余额不足"):
        asyncio.run(client.submit(BASE, "tok", "wf", {}))


def test_submit_missing_token():
    """没配令牌不发出请求,直接人话提示。"""
    with pytest.raises(RenderError, match="令牌"):
        asyncio.run(client.submit(BASE, "", "wf", {}))


def test_submit_ok_returns_task_id(monkeypatch):
    _patch_transport(monkeypatch, lambda req: httpx.Response(
        200, json={"code": "success", "data": {"task_id": "pt-123"}}))
    assert asyncio.run(client.submit(BASE, "tok", "wf", {})) == "pt-123"


# ---------------------------------------------------------------------------
# poll 单次行为:瞬时故障可重试,钱/令牌问题快失败
# ---------------------------------------------------------------------------

def test_poll_network_error_is_transient(monkeypatch):
    """网络异常不再被吞成 running:抛瞬时错误,交给上层带计数地重试。"""
    from app.engines.render.client import PollTransientError

    _patch_transport(monkeypatch, lambda req: (_ for _ in ()).throw(httpx.ConnectError("flaky")))
    with pytest.raises(PollTransientError):
        asyncio.run(client.poll(BASE, "tok", "t1"))


def test_poll_5xx_is_transient(monkeypatch):
    """平台 5xx 单次不当失败:长轮询里网关抖一下是常态。"""
    from app.engines.render.client import PollTransientError

    _patch_transport(monkeypatch, lambda req: httpx.Response(502, text="gateway"))
    with pytest.raises(PollTransientError):
        asyncio.run(client.poll(BASE, "tok", "t1"))


def test_poll_bad_json_is_transient(monkeypatch):
    from app.engines.render.client import PollTransientError

    _patch_transport(monkeypatch, lambda req: httpx.Response(200, text="<html>"))
    with pytest.raises(PollTransientError):
        asyncio.run(client.poll(BASE, "tok", "t1"))


@pytest.mark.parametrize("code", [401, 402, 403])
def test_poll_auth_balance_fast_fail(monkeypatch, code):
    """401/402/403 是令牌/钱的问题:快失败并说人话,不当抖动重试烧时间。"""
    _patch_transport(monkeypatch, lambda req: httpx.Response(code, text="no"))
    with pytest.raises(RenderError, match="令牌|余额"):
        asyncio.run(client.poll(BASE, "tok", "t1"))


# ---------------------------------------------------------------------------
# poll_with_retry:弹性窗口
# ---------------------------------------------------------------------------

def test_poll_with_retry_transient_then_success(monkeypatch):
    """连续抖动后恢复:弹性窗口内不放弃。"""
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise httpx.ConnectError("flaky")
        return httpx.Response(200, json={
            "data": {"status": "SUCCESS", "results": [{"url": "https://x/v.mp4"}]}})

    _patch_transport(monkeypatch, handler)
    status, urls, _detail = asyncio.run(client.poll_with_retry(BASE, "tok", "t1"))
    assert status == "success" and urls == ["https://x/v.mp4"]


def test_poll_with_retry_gives_up_after_streak(monkeypatch):
    """连续失败超上限:明确放弃,不无限吊着。"""
    _patch_transport(monkeypatch, lambda req: (_ for _ in ()).throw(httpx.ConnectError("down")))
    with pytest.raises(RenderError, match="多次查询"):
        asyncio.run(client.poll_with_retry(BASE, "tok", "t1"))


def test_poll_with_retry_success_resets_streak(monkeypatch):
    """失败-成功交替不累积:只要偶尔通,就一直等下去。"""
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] % 3 == 0:
            return httpx.Response(200, json={"data": {"status": "RUNNING"}})
        raise httpx.ConnectError("flaky")

    _patch_transport(monkeypatch, handler)

    async def drive():
        for _ in range(10):  # 10 轮:每轮两败一成,计数次次被清零
            status, _urls, _detail = await client.poll_with_retry(BASE, "tok", "t1")
            if status != "running":
                return status
        return "running"

    assert asyncio.run(drive()) == "running"
    assert calls["n"] >= 27  # 确实扛过了远超 5 次的累计失败


# ---------------------------------------------------------------------------
# job 体系兜底:取消不永挂、启动清理出片任务
# ---------------------------------------------------------------------------

def test_spawn_job_cancelled_marks_failed():
    """worker 被 asyncio 取消时,job 不能永远停在 running(CancelledError 是
    BaseException,裸 except Exception 兜不住)。"""
    from contextlib import suppress

    from app import jobs

    async def driver():
        started = asyncio.Event()

        async def work(progress):
            started.set()
            await asyncio.sleep(60)

        job_id = jobs.spawn_job("render-cancel-test", work)
        await started.wait()
        victim = next((t for t in jobs._bg_tasks if not t.done()), None)
        assert victim is not None
        victim.cancel()
        with suppress(asyncio.CancelledError):
            await victim
        return job_id

    job_id = asyncio.run(driver())
    job = jobs.get_job(job_id)
    assert job is not None and job["status"] == "error"
    assert "终止" in job["error"]  # 手动终止语义(旧文案为「取消」)


def test_cleanup_stuck_render_tasks():
    """启动清理:queued/running 的 RenderTask 随进程死了,一并标 failed;
    已成功的任务不动。"""
    from app.db import models  # noqa: F401 — 注册全部模型
    from app.db.base import Base
    from app.db.models import RenderTask, User
    from app.db.session import SessionLocal, engine
    from app.jobs import cleanup_stuck_jobs

    Base.metadata.create_all(engine)  # 幂等:不起 app 单跑时自建表

    with SessionLocal() as db:
        user = db.query(User).filter(User.username == "render_cleanup_user").first()
        if user is None:
            user = User(username="render_cleanup_user")
            db.add(user)
            db.commit()
        r1 = RenderTask(user_id=user.id, line="drama", kind="i2v",
                        status="running", provider_task_id="pt-x")
        r2 = RenderTask(user_id=user.id, line="drama", kind="i2v", status="queued")
        r3 = RenderTask(user_id=user.id, line="drama", kind="i2v",
                        status="success", result_path="render/r1.mp4")
        db.add_all([r1, r2, r3])
        db.commit()
        id1, id2, id3 = r1.id, r2.id, r3.id

    cleanup_stuck_jobs()

    with SessionLocal() as db:
        assert db.get(RenderTask, id1).status == "failed"
        assert "重启" in db.get(RenderTask, id1).error
        assert db.get(RenderTask, id2).status == "failed"
        assert db.get(RenderTask, id3).status == "success"


# ---------------------------------------------------------------------------
# TTS 缓存:音色内容哈希并进缓存键
# ---------------------------------------------------------------------------

def _mini_wav(rate: int = 8000, seconds: float = 1.0) -> bytes:
    import struct

    data = b"\x00" * int(rate * seconds)
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate, 1, 8)
    return (b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(data)) + b"WAVE"
            + b"fmt " + struct.pack("<I", len(fmt)) + fmt
            + b"data" + struct.pack("<I", len(data)) + data)


def test_voice_cache_key_changes_with_content(monkeypatch):
    """音色重传覆盖同一路径:内容变了缓存键必须变,不能命中旧配音;
    内容不变再调仍命中缓存(不白付钱)。"""
    from app import storage
    from app.db import models  # noqa: F401 — 注册全部模型
    from app.db.base import Base
    from app.db.session import engine
    from app.engines.render import service

    Base.metadata.create_all(engine)  # 幂等:不起 app 单跑时自建表

    submits = {"n": 0}

    async def fake_submit(base_url, token, workflow_id, params):
        submits["n"] += 1
        return f"pt-{submits['n']}"

    async def fake_wait(progress, base_url, token, provider_task_id, what):
        return ["https://fake/dub.wav"]

    async def fake_fetch(url, timeout_s=120):
        return _mini_wav()

    monkeypatch.setattr(service, "submit", fake_submit)
    monkeypatch.setattr(service, "_wait_result", fake_wait)
    monkeypatch.setattr(service, "fetch_bytes", fake_fetch)

    rel = "drama/9999/voice77.mp3"
    d = storage.upload_root() / "drama" / "9999"
    d.mkdir(parents=True, exist_ok=True)
    voice_path = d / "voice77.mp3"
    talk = {"workflow_tts": "indextts2-v1", "voice_src": rel,
            "emotion": "happy", "text": "缓存键探针", "user_id": 1}

    async def drive():
        voice_path.write_bytes(b"ID3\x04voice-v1" + b"\x01" * 64)
        _, _, cached1 = await service._synthesize_voice(lambda s: None, BASE, "tok", talk)
        voice_path.write_bytes(b"ID3\x04voice-v2" + b"\x02" * 64)  # 重传覆盖
        _, _, cached2 = await service._synthesize_voice(lambda s: None, BASE, "tok", talk)
        _, _, cached3 = await service._synthesize_voice(lambda s: None, BASE, "tok", talk)
        return cached1, cached2, cached3

    cached1, cached2, cached3 = asyncio.run(drive())
    assert cached1 is False  # 首次合成
    assert cached2 is False  # 换音色不能命中旧配音
    assert cached3 is True   # 内容不变,缓存照旧
    assert submits["n"] == 2

    # 会话内共享测试库:清掉本测试的缓存行,避免串扰他处全表断言
    from app.db.models import TtsTrack
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        db.query(TtsTrack).filter(TtsTrack.text == "缓存键探针").delete()
        db.commit()


# ---------------------------------------------------------------------------
# 外链下载过 SSRF 校验:首帧与配音结果不得指向内网
# ---------------------------------------------------------------------------

def test_external_first_frame_ssrf_blocked():
    """外链首帧指向内网:拒绝下载,不当内网跳板。"""
    from app.engines.render import service

    with pytest.raises(RenderError, match="内网"):
        asyncio.run(service._resolve_first_frame("http://10.0.0.5/img.png", "url"))


def test_tts_result_url_ssrf_blocked(monkeypatch):
    """配音平台回跳内网地址:拒绝下载,且绝不能真发出请求。"""
    from app import storage
    from app.db import models  # noqa: F401 — 注册全部模型
    from app.db.base import Base
    from app.db.session import engine
    from app.engines.render import service

    Base.metadata.create_all(engine)  # 幂等:不起 app 单跑时自建表

    async def fake_submit(base_url, token, workflow_id, params):
        return "pt-tts"

    async def fake_wait(progress, base_url, token, provider_task_id, what):
        return ["http://169.254.169.254/dub.wav"]  # 云元数据端点

    async def must_not_fetch(url, timeout_s=120):
        raise AssertionError("should have been blocked by net_guard")

    monkeypatch.setattr(service, "submit", fake_submit)
    monkeypatch.setattr(service, "_wait_result", fake_wait)
    monkeypatch.setattr(service, "fetch_bytes", must_not_fetch)

    rel = "drama/9998/voice78.mp3"
    d = storage.upload_root() / "drama" / "9998"
    d.mkdir(parents=True, exist_ok=True)
    (d / "voice78.mp3").write_bytes(b"ID3\x04" + b"\x03" * 64)
    talk = {"workflow_tts": "indextts2-v1", "voice_src": rel,
            "emotion": "happy", "text": "SSRF 探针", "user_id": 1}

    with pytest.raises(RenderError, match="内网"):
        asyncio.run(service._synthesize_voice(lambda s: None, BASE, "tok", talk))


# ---------------------------------------------------------------------------
# fetch_bytes
# ---------------------------------------------------------------------------

def test_fetch_bytes_non200(monkeypatch):
    _patch_transport(monkeypatch, lambda req: httpx.Response(404))
    with pytest.raises(RenderError, match="HTTP 404"):
        asyncio.run(client.fetch_bytes("https://cdn.example/v.mp4"))


def test_fetch_bytes_ok(monkeypatch):
    _patch_transport(monkeypatch, lambda req: httpx.Response(200, content=b"vid"))
    assert asyncio.run(client.fetch_bytes("https://cdn.example/v.mp4")) == b"vid"


def test_fetch_bytes_blocks_internal_url(monkeypatch):
    """下载器自己也不碰内网:入口地址就是内网时,请求根本不许发出。"""
    def handler(req):
        raise AssertionError(f"内网地址不该发出请求: {req.url}")

    _patch_transport(monkeypatch, handler)
    with pytest.raises(SSRFBlocked, match="内网"):
        asyncio.run(client.fetch_bytes("http://10.0.0.5/v.mp4"))


def test_fetch_bytes_blocks_redirect_to_internal(monkeypatch):
    """入口是公网、302 跳进内网——最经典的绕过,逐跳校验必须兜住。"""
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if len(seen) == 1:
            return httpx.Response(
                302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
            )
        raise AssertionError(f"不该请求第二跳: {req.url}")

    _patch_transport(monkeypatch, handler)
    with pytest.raises(SSRFBlocked, match="内网"):
        asyncio.run(client.fetch_bytes("https://cdn.example/v.mp4"))
    assert len(seen) == 1, "第二跳要在发请求之前就被拦下"


def test_fetch_bytes_follows_public_redirect(monkeypatch):
    """公网内部的重定向照常跟跳,相对 Location 也要能解析对。"""
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if len(seen) == 1:
            return httpx.Response(302, headers={"Location": "/final/v.mp4"})
        return httpx.Response(200, content=b"vid")

    _patch_transport(monkeypatch, handler)
    assert asyncio.run(client.fetch_bytes("https://cdn.example/a/v.mp4")) == b"vid"
    assert seen[-1] == "https://cdn.example/final/v.mp4"


def test_fetch_bytes_redirect_loop_gives_up(monkeypatch):
    """被遛着转圈就放弃,别把下载超时预算烧在无限重定向里。"""
    _patch_transport(
        monkeypatch, lambda req: httpx.Response(302, headers={"Location": "/next"})
    )
    with pytest.raises(RenderError, match="重定向"):
        asyncio.run(client.fetch_bytes("https://cdn.example/v.mp4"))


def test_fetch_bytes_rejects_oversize_declared(monkeypatch):
    """Content-Length 声明超限:一个字节都不读,当场拒。"""
    monkeypatch.setattr(client, "MAX_DOWNLOAD_BYTES", 1024)
    _patch_transport(monkeypatch, lambda req: httpx.Response(
        200, headers={"Content-Length": str(10 * 1024 * 1024)}, content=b""))
    with pytest.raises(RenderError, match="上限"):
        asyncio.run(client.fetch_bytes("https://cdn.example/big.mp4"))


def test_fetch_bytes_rejects_oversize_streamed(monkeypatch):
    """没声明长度(分块传输)、实际字节超限:边收边数,收满即断。"""
    async def body():
        yield b"12345678"
        yield b"9abcdefg"

    monkeypatch.setattr(client, "MAX_DOWNLOAD_BYTES", 8)
    _patch_transport(monkeypatch, lambda req: httpx.Response(200, content=body()))
    with pytest.raises(RenderError, match="上限"):
        asyncio.run(client.fetch_bytes("https://cdn.example/big.mp4"))
