# tests/test_continuation_line.py
# -*- coding: utf-8 -*-
"""续写修复线(docs/38):批次规划 / 切分质量 / 三道拍板门 / 梳理任务回填 /
坑回收覆盖硬门 / 硬预算暂停。

测试策略:
- 纯函数直测(compute_plan / split_quality / parse_payoff_ids)——不碰 DB;
- API 门禁链走 TestClient(导入一本小书 → 沿 409 硬门走一遍);
- 梳理任务体直接 asyncio.run(不经过 spawn_job),get_adapter_for 打桩;
- 预算暂停用预插 LlmUsage 行 + deepseek-v4-flash(唯一有牌价的前缀)触发。
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app

INVITE = "test-invite"

# ---- 可复用的假正文(6 章小书) ----
_BOOK = "\n\n".join(
    f"第{i}章 试炼之始\n林晚踏进山门,掌门看了她一眼:「你来了。」她握紧剑,「我来了。」"
    f"山风穿过大殿,吹动第{i}次试炼的名册。{'这半句话是为了让正文超过一百字的填充' * 3}"
    for i in range(1, 7)
)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db_session(client):
    from app.db.session import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _auth(client: TestClient, username: str) -> dict:
    r = client.post(
        "/api/auth/register",
        json={"username": username, "password": "pass123", "invite_code": INVITE},
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _import_book(client: TestClient, headers: dict, username: str) -> int:
    import io

    r = client.post(
        "/api/projects/import-book",
        headers=headers,
        files={"file": ("烂尾之书.txt", io.BytesIO(_BOOK.encode("utf-8")), "text/plain")},
        data={"title": "烂尾之书"},
    )
    assert r.status_code == 200, r.text
    return r.json()["project_id"]


class _FakeAdapter:
    """按 prompt 关键词路由假回复:滚动摘要/脉络给短文,其余给安全兜底串。"""

    async def ask(self, prompt: str, **kw) -> str:  # noqa: ANN003
        if "概括这一章的剧情脉络" in prompt:
            return "林晚入山门,通过第N次试炼,掌门态度有异。"
        if "压缩以下长篇连续片段" in prompt or "归并成一份" in prompt:
            return "【远期】林晚历试炼,掌门藏秘。"
        return "ok"


def _patch_adapters(monkeypatch) -> None:
    """get_adapter_for 打桩:引擎内延迟导入看源头,模块级绑定看落点,两处都盖住。"""
    monkeypatch.setattr("app.llm.router.get_adapter_for", lambda task, **kw: _FakeAdapter())
    monkeypatch.setattr(
        "app.engines.pipeline.chapter_maintenance.get_adapter_for",
        lambda task, **kw: _FakeAdapter(),
    )
    try:
        monkeypatch.setattr(
            "app.engines.consistency.extractor.get_adapter_for",
            lambda task, **kw: _FakeAdapter(),
        )
    except AttributeError:  # 模块未顶层导入该名字时不打
        pass


# ---------- 纯函数:批次规划与规模 ----------

def _fake_chapters(n: int, chars: int = 5000) -> list:
    return [
        SimpleNamespace(chapter_number=i, final_content="字" * chars, title=f"第{i}章")
        for i in range(1, n + 1)
    ]


def test_compute_plan_small_book_near_covers_all():
    from app.engines.continuation.common import compute_plan

    plan = compute_plan(_fake_chapters(20), include_far=True)
    assert plan["far"] == []  # 20 章 ≤ 近段 30:远期/全扫范围为空
    assert plan["pit"] == []
    assert [u["idx"] for u in plan["near"]] == list(range(1, 21))


def test_compute_plan_large_book_decoupled_from_chapter_count():
    from app.engines.continuation.common import (
        FAR_WINDOW_CHARS,
        PIT_BATCH_CHARS,
        compute_plan,
    )

    plan = compute_plan(_fake_chapters(200, chars=3000), include_far=True)
    far_end = 200 - 30
    assert len(plan["near"]) == 30
    assert plan["near"][0]["idx"] == 171
    # 批次数按**字数**窗口切(成本与章数解耦),窗口吃整章、可超目标但不截章
    assert len(plan["far"]) == -(-510000 // FAR_WINDOW_CHARS)
    # pit 批次贪心:逐章累计,≥目标即成批(章不可切半——候选要带章标记)
    expected, size = 0, 0
    for _ in range(far_end):
        size += 3000
        if size >= PIT_BATCH_CHARS:
            expected += 1
            size = 0
    if size:
        expected += 1
    assert len(plan["pit"]) == expected
    assert sum(b["chars"] for b in plan["pit"]) == 510000
    assert plan["far"][0]["chapter_start"] == 1
    assert plan["pit"][-1]["chapter_end"] == far_end


def test_split_quality_flags_fallback():
    from app.engines.continuation.common import split_quality

    chapters = [
        SimpleNamespace(chapter_number=i, final_content="字" * 300, title="")
        for i in range(1, 61)
    ]
    q = split_quality(chapters)
    assert q["suspicious"] is True  # 全兜底 + 全超短:提示重导,不阻断


def test_parse_payoff_ids():
    from app.engines.continuation.common import parse_payoff_ids

    ids = parse_payoff_ids("回收:#12 灰塔之秘\n铺垫:#3 剑穗")
    assert ids == {12, 3}


# ---------- API:门禁链(无 LLM,纯 409 硬门) ----------

def test_gate_chain_api(client):
    headers = _auth(client, "cont_gate_user")
    pid = _import_book(client, headers, "cont_gate_user")
    base = f"/api/projects/{pid}/continuation"

    r = client.get(f"{base}/state", headers=headers)
    assert r.status_code == 200
    state = r.json()
    assert state["last_chapter"] == 6
    assert state["direction_confirmed"] is False

    # 预估确认单(零 LLM):6 章小书近段全覆盖
    r = client.post(f"{base}/scan/estimate", headers=headers, json={"include_far": True})
    assert r.status_code == 200, r.text
    est = r.json()
    assert est["near_chapters"] == 6 and est["pit_batches"] == 0

    # 大纲生成:方向未拍板 → 409;样张:大纲未拍板 → 409;连写:三拍板不齐 → 409
    assert client.post(f"{base}/outline/plan-async", headers=headers).status_code == 409
    assert client.post(f"{base}/sample-async", headers=headers).status_code == 409
    r = client.post(f"{base}/write-queue-async", headers=headers, json={"count": 3})
    assert r.status_code == 409

    # 保存方向 → 内容一变自动重新上锁(重存同一内容不额外复位)
    r = client.put(
        f"{base}/direction",
        headers=headers,
        json={"card": {"title": "主线大团圆", "desc": "回收灰塔之秘"}, "target_chapters": 5},
    )
    assert r.status_code == 200 and r.json()["resets"] is True
    r = client.put(
        f"{base}/direction",
        headers=headers,
        json={"card": {"title": "主线大团圆", "desc": "回收灰塔之秘"}, "target_chapters": 5},
    )
    assert r.json()["resets"] is False

    # 未来大纲:方向未拍板 → 409;拍板后 → 梳理未完成 409(不给续写喂上下文是硬门)
    assert client.post(f"{base}/outline/plan-async", headers=headers).status_code == 409
    r = client.post(f"{base}/direction/confirm", headers=headers)
    assert r.status_code == 200
    r = client.post(f"{base}/outline/plan-async", headers=headers)
    assert r.status_code == 409
    assert "梳理" in r.json()["detail"]


# ---------- 梳理任务:回填四表 ----------

def test_scan_job_feeds_tables(client, db_session, monkeypatch):
    headers = _auth(client, "cont_scan_user")
    pid = _import_book(client, headers, "cont_scan_user")
    _patch_adapters(monkeypatch)

    from app.db.models import ChapterSummary, ContinuationState, Outline
    from app.engines.continuation.scan import run_scan_job

    result = asyncio.run(
        run_scan_job("scanjob-1", pid, budget_cap=None, include_far=True, progress=lambda s: None)
    )
    assert result["paused"] is False
    assert result["stats"]["near"]["ran"] == 6
    assert result["stats"]["near"]["failed"] == 0

    rows = (
        db_session.query(ChapterSummary)
        .filter(ChapterSummary.project_id == pid, ChapterSummary.chapter_number > 0)
        .all()
    )
    assert sorted(r.chapter_number for r in rows) == [1, 2, 3, 4, 5, 6]  # 滚动摘要链已喂
    summaries = {
        o.chapter_number: (o.summary or "")
        for o in db_session.query(Outline)
        .filter(Outline.project_id == pid, Outline.chapter_number <= 6)
        .all()
    }
    assert all("试炼" in v for v in summaries.values())  # 章脉络已回填
    state = (
        db_session.query(ContinuationState)
        .filter(ContinuationState.project_id == pid)
        .first()
    )
    assert state is not None and state.scan["status"] == "done"

    # 幂等续跑:再跑一遍,done 批次不重复(无 pending/failed 可跑)
    result2 = asyncio.run(
        run_scan_job("scanjob-2", pid, budget_cap=None, include_far=True, progress=lambda s: None)
    )
    assert result2["stats"]["near"]["ran"] == 0


# ---------- 硬预算暂停 ----------

def test_scan_budget_pause(client, db_session, monkeypatch):
    headers = _auth(client, "cont_budget_user")
    pid = _import_book(client, headers, "cont_budget_user")
    _patch_adapters(monkeypatch)

    from app.db.models import ContinuationState, LlmUsage

    db_session.add(
        LlmUsage(
            job_id="budgetjob-1", task="summary", model="deepseek-v4-flash",
            prompt_tokens=1_000_000, completion_tokens=0, finish_reason="stop",
        )
    )
    db_session.commit()

    from app.engines.continuation.scan import run_scan_job

    result = asyncio.run(
        run_scan_job("budgetjob-1", pid, budget_cap=0.01, include_far=True, progress=lambda s: None)
    )
    assert result["paused"] is True
    assert "预算上限" in result["reason"]
    state = (
        db_session.query(ContinuationState)
        .filter(ContinuationState.project_id == pid)
        .first()
    )
    assert state.scan["status"] == "paused"

    # 无牌价模型:金额不可知 → 不硬拦(如实放行),任务正常跑完
    db_session.query(LlmUsage).filter(LlmUsage.job_id == "budgetjob-1").update(
        {"model": "mystery-model"}
    )
    db_session.commit()
    result2 = asyncio.run(
        run_scan_job("budgetjob-1", pid, budget_cap=0.01, include_far=True, progress=lambda s: None)
    )
    assert result2["paused"] is False


# ---------- 坑回收覆盖硬门 ----------

def test_payoff_coverage_blocks_outline_confirm(client, db_session):
    headers = _auth(client, "cont_cov_user")
    pid = _import_book(client, headers, "cont_cov_user")
    base = f"/api/projects/{pid}/continuation"

    from app.db.models import ContinuationState, Foreshadowing, Outline

    db_session.add(
        ContinuationState(
            project_id=pid,
            direction={"card": {"title": "团圆", "desc": "收坑"}, "target_chapters": 5},
            direction_confirmed=True,
            scan={"status": "done"},
        )
    )
    pit = Foreshadowing(
        project_id=pid, description="灰塔之秘", chapter_planted=2, status="planted",
    )
    db_session.add(pit)
    db_session.add(
        Outline(project_id=pid, chapter_number=7, title="未回收坑的章", summary="", current_version=1)
    )
    db_session.commit()

    r = client.get(f"{base}/outline/coverage", headers=headers)
    assert r.status_code == 200
    cov = r.json()
    assert cov["open_pits"] == 1 and cov["missing"] != []

    # 覆盖不过 → 拍板② 409
    r = client.post(f"{base}/outline/confirm", headers=headers)
    assert r.status_code == 409
    assert "回收位" in r.json()["detail"]

    # 大纲补上回收标记(#id)→ 拍板②通过,目标章数顺延到 7
    row = (
        db_session.query(Outline)
        .filter(Outline.project_id == pid, Outline.chapter_number == 7)
        .first()
    )
    row.foreshadowing = f"#{pit.id} 灰塔之秘在决战中揭晓"
    db_session.commit()
    r = client.post(f"{base}/outline/confirm", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["target_chapters"] == 7

    # 样张确认:没写过样张不能空确认
    r = client.post(f"{base}/sample/confirm", headers=headers)
    assert r.status_code == 409


# ---------- 伏笔批次扫描:候选清洗 ----------

def test_pit_batch_scan_parses_candidates(monkeypatch):
    from app.engines.continuation.scan import _pit_batch_scan

    class _PitAdapter:
        async def ask(self, prompt: str, **kw) -> str:  # noqa: ANN003
            assert "未回收伏笔" in prompt
            return (
                '{"pits": [{"desc": "灰塔之秘", "chapter": 3, "importance": "critical",'
                ' "status": "planted", "payoff_chapter": null},'
                '{"desc": "剑穗来历", "chapter": "x", "importance": "离谱值",'
                ' "status": "paid_off", "payoff_chapter": 9},'
                '{"desc": "", "chapter": 1}, "垃圾项"]}'
            )

    monkeypatch.setattr("app.llm.router.get_adapter_for", lambda task, **kw: _PitAdapter())
    pits = asyncio.run(_pit_batch_scan("【第1章】…"))["pits"]
    assert len(pits) == 2
    assert pits[0]["importance"] == "critical" and pits[0]["chapter"] == 3
    assert pits[1]["chapter"] is None  # 非数字章号清洗为 None
    assert pits[1]["importance"] == "major"  # 非法重要级归一为 major
