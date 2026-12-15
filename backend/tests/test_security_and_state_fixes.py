# tests/test_security_and_state_fixes.py
# -*- coding: utf-8 -*-
"""Phase 0 安全隔离与状态机回归测试:
1. clips / birthday 参考图路径注入阻断(无法越权读/删他人目录文件)
2. 6 处项目/章节子路由跨用户 IDOR 隔离(orders/reconciliation/dossier/feedback/outline.lock/marks.create)
3. 软删项目后公开分享链接返回 404
4. jobs.list_running 边界前缀匹配(sample-chain-1 不误命中 sample-chain-10)
5. word_guard 拆章不丢原伏笔、顺移新表(ChapterOrder/ChapterMark/PremiseLedger/macro_plan)
6. skeleton 锁定段拼装不产生空洞、重叠与错序
7. 隔离章(quarantined)手改与版本回滚不可偷渡绕过门禁
"""
from __future__ import annotations

import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app.db.models import (
    Chapter,
    ChapterMark,
    ChapterOrder,
    ChapterVersion,
    Outline,
    PremiseLedger,
    Project,
)
from app.db.session import SessionLocal
from app.engines.pipeline.word_guard import _shift_tables_after
from app.jobs import _JOBS, create_job, list_running
from app.main import app

INVITE = "test-invite"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _reg(client: TestClient, tag: str) -> dict:
    name = f"{tag}_{uuid.uuid4().hex[:8]}"
    r = client.post(
        "/api/auth/register",
        json={"username": name, "password": "pass123", "invite_code": INVITE},
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _create_project_with_chapter(client: TestClient, headers: dict) -> int:
    r = client.post(
        "/api/projects",
        headers=headers,
        json={"title": f"书_{int(time.time() * 1000) % 100000}", "topic": "测试故事"},
    )
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    with SessionLocal() as db:
        ol = Outline(
            project_id=pid,
            chapter_number=1,
            title="第一章",
            summary="开篇测试",
            foreshadowing="铁盒子的秘密",
            content_hash="h1",
            current_version=1,
        )
        db.add(ol)
        db.flush()
        ch = Chapter(
            project_id=pid,
            outline_id=ol.id,
            chapter_number=1,
            draft_content="草稿正文一段",
            final_content="定稿正文一段落",
            word_count=7,
            status="pending_review",
        )
        db.add(ch)
        db.commit()
    return pid


def test_idor_blocked_across_six_subroutes(client):
    """6 处子路由跨用户访问一律 404,阻断水平越权。"""
    owner = _reg(client, "owner")
    intruder = _reg(client, "intruder")
    pid = _create_project_with_chapter(client, owner)

    # 1. orders (5 个端点)
    assert client.get(f"/api/projects/{pid}/chapters/1/order", headers=intruder).status_code == 404
    assert client.put(f"/api/projects/{pid}/chapters/1/order", headers=intruder, json={"free_directive": "hack"}).status_code == 404
    assert client.post(f"/api/projects/{pid}/chapters/1/order/confirm", headers=intruder, json={}).status_code == 404
    assert client.post(f"/api/projects/{pid}/chapters/1/order/unconfirm", headers=intruder).status_code == 404
    assert client.delete(f"/api/projects/{pid}/chapters/1/order", headers=intruder).status_code == 404

    # 2. reconciliation (2 个端点)
    assert client.get(f"/api/projects/{pid}/chapters/1/reconciliation", headers=intruder).status_code == 404
    assert client.post(
        f"/api/projects/{pid}/chapters/1/reconciliation/confirm",
        headers=intruder,
        json={"confirmed_relation_ids": [], "rejected_relation_ids": []},
    ).status_code == 404

    # 3. dossier
    assert client.get(f"/api/projects/{pid}/chapters/1/dossier", headers=intruder).status_code == 404

    # 4. feedback (2 个端点)
    assert client.post(
        f"/api/projects/{pid}/chapters/1/feedback",
        headers=intruder,
        json={"rating": "good"},
    ).status_code == 404
    assert client.get(f"/api/projects/{pid}/chapters/1/feedback", headers=intruder).status_code == 404

    # 5. outline lock
    assert client.post(f"/api/projects/{pid}/outlines/1/lock?locked=true", headers=intruder).status_code == 404

    # 6. marks create
    assert client.post(
        f"/api/projects/{pid}/marks",
        headers=intruder,
        json={"chapter_number": 1, "para_idx": 0, "snapshot": "定稿正文一段落", "note": "x"},
    ).status_code == 404


def test_public_share_hidden_after_soft_delete(client):
    """项目软删后,旧公开分享链接必须 404 不再泄露正文。"""
    owner = _reg(client, "share_owner")
    pid = _create_project_with_chapter(client, owner)
    r = client.post(f"/api/projects/{pid}/shares", headers=owner, json={"scope": "book"})
    assert r.status_code == 200, r.text
    share_token = r.json()["token"]
    assert client.get(f"/api/public/shares/{share_token}").status_code == 200

    # 软删项目
    d = client.delete(f"/api/projects/{pid}", headers=owner)
    assert d.status_code == 200
    assert client.get(f"/api/public/shares/{share_token}").status_code == 404
    assert client.get(f"/api/projects/{pid}/shares", headers=owner).status_code == 404


def test_clips_and_birthday_shoot_ref_path_injection_blocked(client):
    """PUT .../shoot 注入他人目录的 upload 路径会被过滤丢弃,无法越权读/删。"""
    from app.api.clips import _clean_refs as clean_clip_refs
    from app.api.birthday import _clean_refs as clean_wish_refs

    injected = [
        {"kind": "upload", "src": "clips/999/0-0.png", "note": "偷别人"},
        {"kind": "upload", "src": "birthday/1/0-0.jpg", "note": "跨工坊"},
        {"kind": "upload", "src": "drama/2/voice1.mp3", "note": "偷音频"},
        {"kind": "upload", "src": "clips/12/0-0.png", "note": "合法归属"},
        {"kind": "url", "src": "javascript:alert(1)", "note": "非法协议"},
        {"kind": "url", "src": "https://example.com/a.png", "note": "合法外链"},
    ]
    c_out = clean_clip_refs(injected, clip_id=12)
    assert [x["src"] for x in c_out] == ["clips/12/0-0.png", "https://example.com/a.png"]

    w_out = clean_wish_refs(injected, wish_id=1)
    assert [x["src"] for x in w_out] == ["birthday/1/0-0.jpg", "https://example.com/a.png"]


def test_list_running_boundary_matching():
    """sample-chain-1 不得误命中 sample-chain-10,但 chapter-1- 仍正常命中 chapter-1-3。"""
    j10 = create_job("sample-chain-10")
    j_ch = create_job("chapter-1-3")
    try:
        assert all(jid != j10 for jid, _ in list_running("sample-chain-1"))
        assert any(jid == j10 for jid, _ in list_running("sample-chain-10"))
        assert any(jid == j_ch for jid, _ in list_running("chapter-1-"))
        assert any(jid == j_ch for jid, _ in list_running("chapter-1"))
    finally:
        _JOBS.pop(j10, None)
        _JOBS.pop(j_ch, None)


def test_quarantined_chapter_cannot_bypass_via_edit_or_restore(client):
    """隔离章(quarantined)手改正文或回滚版本后,仍必须维持 quarantined 不可绕过门禁。"""
    owner = _reg(client, "q_owner")
    pid = _create_project_with_chapter(client, owner)
    with SessionLocal() as db:
        ch = db.query(Chapter).filter(Chapter.project_id == pid, Chapter.chapter_number == 1).first()
        ch.status = "quarantined"
        v = ChapterVersion(
            chapter_id=ch.id, version=1, draft_content="旧草稿",
            final_content="旧定稿正文", word_count=5, source="generated",
        )
        db.add(v)
        db.commit()
        vid = v.id

    r1 = client.put(
        f"/api/projects/{pid}/chapters/1/content",
        headers=owner,
        json={"final_content": "手改了一句但没过门禁"},
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "quarantined"

    r2 = client.post(
        f"/api/projects/{pid}/chapters/1/versions/{vid}/restore",
        headers=owner,
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "quarantined"


def test_shift_tables_after_covers_orders_marks_ledger_and_macro_plan(client):
    """拆章顺移覆盖 ChapterOrder / PremiseLedger / ChapterMark / project.macro_plan。"""
    owner = _reg(client, "shift_owner")
    pid = _create_project_with_chapter(client, owner)
    with SessionLocal() as db:
        proj = db.get(Project, pid)
        proj.macro_plan = [
            {"start": 1, "end": 2, "title": "第一卷", "goal": "开篇"},
            {"start": 3, "end": 5, "title": "第二卷", "goal": "进阶"},
        ]
        db.add(ChapterOrder(project_id=pid, chapter_number=2, payload={"beats": ["a"]}, status="draft", version=1))
        db.add(PremiseLedger(project_id=pid, chapter_number=2, fulfilled=True, beat="打脸"))
        db.add(ChapterMark(project_id=pid, chapter_number=2, para_idx=0, snapshot="s", note="n", status="open"))
        db.commit()

        _shift_tables_after(db, pid, after_number=1)
        db.commit()

        assert db.query(ChapterOrder).filter(ChapterOrder.project_id == pid).first().chapter_number == 3
        assert db.query(PremiseLedger).filter(PremiseLedger.project_id == pid).first().chapter_number == 3
        assert db.query(ChapterMark).filter(ChapterMark.project_id == pid).first().chapter_number == 3
        proj = db.get(Project, pid)
        assert proj.macro_plan[0]["start"] == 1 and proj.macro_plan[0]["end"] == 3
        assert proj.macro_plan[1]["start"] == 4 and proj.macro_plan[1]["end"] == 6


def test_skeleton_locked_segments_gap_filling(monkeypatch):
    """锁定中段与尾段时,骨架重出只填可用空隙、不跳过中段也不重叠,并按 start 排序。"""
    import asyncio
    from app.api.projects import skeleton as sk_mod

    class _FakeAdapter:
        async def ask(self, _prompt: str) -> str:
            return (
                '{"segments":['
                '{"title":"前段","goal":"目标1"},'
                '{"title":"中段","goal":"目标2"}'
                ']}'
            )

    monkeypatch.setattr(sk_mod, "get_adapter_for", lambda _t: _FakeAdapter())
    from app.db.models import Architecture

    with SessionLocal() as db:
        p = Project(
            title="骨架测试",
            topic="测试",
            target_chapters=60,
            macro_plan=[
                {"start": 11, "end": 20, "title": "锁1", "goal": "锁定1", "locked": True, "confirmed": True},
                {"start": 41, "end": 60, "title": "锁2", "goal": "锁定2", "locked": True, "confirmed": True},
            ],
        )
        db.add(p)
        db.flush()
        db.add(Architecture(
            project_id=p.id, core_seed="核心种子", character_dynamics="人物",
            world_building="世界", plot_architecture="情节",
        ))
        db.commit()
        db.refresh(p)
        segs = asyncio.run(sk_mod.build_skeleton_segments(db, p, tendency=None))
        # 应严格覆盖 1..60 且无重叠无空洞、按 start 升序
        assert [(s["start"], s["end"]) for s in segs] == [(1, 10), (11, 20), (21, 40), (41, 60)]
        assert segs[1]["locked"] is True and segs[3]["locked"] is True
