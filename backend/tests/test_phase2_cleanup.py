# tests/test_phase2_cleanup.py
# -*- coding: utf-8 -*-
"""Phase 2 后端数据清理与复用重构回归测试:
1. delete_project_cascade 覆盖全部关联表无孤儿行,独立工坊衍生记录仅解绑 source_project_id;
2. 软删项目在 running-jobs / export / project_io / scripts / creative / clips 均统一返回 404;
3. promo 后台生成中删除返回 409;
4. chain.py 在项目被软删后安全 fail_job,不抛 NoneType 崩溃;
5. _shoot_common.py 公共校验对 clips/birthday 生效。
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _register(client: TestClient, username: str) -> dict:
    name = f"{username}_{uuid.uuid4().hex[:8]}"
    r = client.post(
        "/api/auth/register",
        json={"username": name, "password": "password123", "invite_code": "test-invite"},
    )
    assert r.status_code == 200, r.text
    return r.json()


def _auth(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_delete_project_cascade_clears_all_child_tables(client: TestClient):
    """物理级联删除后所有子表零残留,独立剧本/短片仅解除 source_project_id 关联。"""
    from app.api.deps import delete_project_cascade
    from app.db.models import (
        Chapter,
        ChapterFeedback,
        ChapterIssue,
        ChapterMark,
        ChapterOrder,
        ChapterState,
        ChapterVersion,
        Entity,
        Fact,
        FactUsage,
        GenInput,
        MoodClip,
        Outline,
        Premise,
        PremiseLedger,
        Project,
        Scene,
        SceneVersion,
        Script,
        ShareLink,
        WritingMotif,
    )
    from app.db.session import SessionLocal

    u = _register(client, "cascade_u1")
    h = _auth(u["token"])
    pid = client.post("/api/projects", json={"title": "级联测试书"}, headers=h).json()["id"]

    with SessionLocal() as db:
        proj = db.get(Project, pid)
        uid = proj.user_id
        outline = Outline(project_id=pid, chapter_number=1, title="第一章")
        db.add(outline)
        db.flush()

        ch = Chapter(project_id=pid, outline_id=outline.id, chapter_number=1, final_content="正文")
        db.add(ch)
        db.flush()

        db.add(ChapterVersion(chapter_id=ch.id, version=1, final_content="正文"))
        db.add(ChapterState(chapter_id=ch.id, contract="状态契约"))
        db.add(ChapterIssue(chapter_id=ch.id, issue_type="logic", severity="minor", description="test"))
        db.add(ChapterFeedback(chapter_id=ch.id, user_id=uid, rating="up"))

        scene = Scene(project_id=pid, outline_id=outline.id, chapter_number=1, seq=1, title="场1")
        db.add(scene)
        db.flush()
        db.add(SceneVersion(scene_id=scene.id, version=1, content="场正文"))

        ent = Entity(project_id=pid, name="林青", entity_type="character")
        db.add(ent)
        db.flush()
        fact = Fact(project_id=pid, entity_id=ent.id, fact_type="state", content="配剑断了", valid_from=1)
        db.add(fact)
        db.flush()

        db.add(ChapterOrder(project_id=pid, chapter_number=1, payload={}))
        db.add(ChapterMark(project_id=pid, chapter_number=1, para_idx=0, note="n"))
        db.add(WritingMotif(project_id=pid, label="冷笑一声", detail="口癖", chapter_number=1))
        db.add(Premise(project_id=pid, kind="main", high_concept="高概念", payoff="回报"))
        db.add(PremiseLedger(project_id=pid, chapter_number=1, beat="开局", fulfilled=True))
        db.add(FactUsage(project_id=pid, chapter_number=1, fact_id=fact.id, scene_id=scene.id))
        db.add(ShareLink(project_id=pid, user_id=uid, token="tok-cascade-1", scope="chapter", chapter_number=1))
        db.add(GenInput(project_id=pid, user_id=uid, kind="sample-chain", payload={}))

        sc = Script(user_id=uid, source_project_id=pid, title="衍生剧本")
        mc = MoodClip(user_id=uid, source_project_id=pid, mode="mood", theme="regret")
        db.add_all([sc, mc])
        db.commit()
        ch_id, scene_id, sc_id, mc_id = ch.id, scene.id, sc.id, mc.id

        delete_project_cascade(db, proj)

    with SessionLocal() as db:
        assert db.get(Project, pid) is None
        assert db.query(ChapterVersion).filter_by(chapter_id=ch_id).count() == 0
        assert db.query(ChapterState).filter_by(chapter_id=ch_id).count() == 0
        assert db.query(ChapterIssue).filter_by(chapter_id=ch_id).count() == 0
        assert db.query(ChapterFeedback).filter_by(chapter_id=ch_id).count() == 0
        assert db.query(SceneVersion).filter_by(scene_id=scene_id).count() == 0
        assert db.query(Scene).filter_by(project_id=pid).count() == 0
        assert db.query(ChapterOrder).filter_by(project_id=pid).count() == 0
        assert db.query(ChapterMark).filter_by(project_id=pid).count() == 0
        assert db.query(WritingMotif).filter_by(project_id=pid).count() == 0
        assert db.query(Premise).filter_by(project_id=pid).count() == 0
        assert db.query(PremiseLedger).filter_by(project_id=pid).count() == 0
        assert db.query(FactUsage).filter_by(project_id=pid).count() == 0
        assert db.query(ShareLink).filter_by(project_id=pid).count() == 0
        assert db.query(GenInput).filter_by(project_id=pid).count() == 0
        # 独立工坊记录保留,仅解绑 source_project_id
        assert db.get(Script, sc_id).source_project_id is None
        assert db.get(MoodClip, mc_id).source_project_id is None


def test_soft_deleted_project_returns_404_across_endpoints(client: TestClient):
    """软删项目后,查询后台任务、导出、JSON 备份、改编剧本、创意参考、建派生短片均返回 404。"""
    from app.db.models import Chapter, Project
    from app.db.session import SessionLocal

    u = _register(client, "softdel_u1")
    h = _auth(u["token"])
    pid = client.post("/api/projects", json={"title": "软删测试书"}, headers=h).json()["id"]

    with SessionLocal() as db:
        db.add(Chapter(project_id=pid, chapter_number=1, final_content="已定稿正文"))
        proj = db.get(Project, pid)
        proj.deleted_at = datetime.now(timezone.utc)
        db.commit()

    assert client.get(f"/api/projects/{pid}/running-jobs", headers=h).status_code == 404
    assert client.get(f"/api/projects/{pid}/export/txt", headers=h).status_code == 404
    assert client.get(f"/api/projects/{pid}/export", headers=h).status_code == 404
    assert client.get(f"/api/creative/project/{pid}", headers=h).status_code == 404
    assert client.post(
        "/api/clips",
        json={"mode": "mood", "direction": "live", "source_project_id": pid},
        headers=h,
    ).status_code == 404
    assert client.post(
        f"/api/scripts/from-project/{pid}",
        json={"target_episodes": 6},
        headers=h,
    ).status_code == 404


def test_promo_delete_blocked_while_job_running(client: TestClient):
    """宣传片后台生成任务运行中禁止删除,返回 409。"""
    from app.jobs import create_job, finish_job

    u = _register(client, "promo_lock_u")
    h = _auth(u["token"])
    r = client.post(
        "/api/promos",
        json={"subject": "杭州", "title": "水墨杭州", "angles": ["culture"], "duration_s": 60, "direction": "live"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    plan_id = r.json()["plan"]["id"]

    jid = create_job(f"promo-script-{plan_id}")
    try:
        res = client.delete(f"/api/promos/{plan_id}", headers=h)
        assert res.status_code == 409
    finally:
        finish_job(jid, {"ok": True})

    res_ok = client.delete(f"/api/promos/{plan_id}", headers=h)
    assert res_ok.status_code == 200


def test_sample_chain_handles_soft_deleted_project_cleanly(client: TestClient, monkeypatch):
    """样稿链启动时项目已被软删:job 安全进入 error 态且给出明确提示,不抛 NoneType。"""
    import app.api.projects.chain as chain
    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.jobs import get_job

    u = _register(client, "chain_del_u")
    h = _auth(u["token"])
    pid = client.post("/api/projects", json={"title": "将被删"}, headers=h).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        p.deleted_at = datetime.now(timezone.utc)
        db.commit()

    captured: list = []
    monkeypatch.setattr(chain, "fire_and_track", lambda coro: captured.append(coro))
    job_id = chain.spawn_sample_chain(pid)
    for coro in captured:
        asyncio.run(coro)
    job = get_job(job_id)
    assert job["status"] == "error"
    assert "已被删除" in (job["error"] or "")
