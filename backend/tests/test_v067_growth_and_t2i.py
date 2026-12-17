# -*- coding: utf-8 -*-
"""v0.67.0 回归测试:
- 免 Key 示范书 seed_demo_project 幂等性与完整数据落库(3章+圣经+关系+伏笔+漫剧1集3镜)
- POST /api/render/image 站内 T2I 生图直连 MediaProvider
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Chapter, DramaEpisode, DramaShot, Entity, Fact, Foreshadowing, Relationship
from app.engines.demo_book import DEMO_TITLE, seed_demo_project
from app.engines.render.providers import MediaTaskReceipt
from app.main import app


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def test_seed_demo_project_idempotent_and_complete(db_session):
    p1, created1 = seed_demo_project(db_session, user_id=42)
    assert created1 is True
    assert p1.title == DEMO_TITLE

    assert db_session.query(Chapter).filter(Chapter.project_id == p1.id).count() == 3
    assert db_session.query(Entity).filter(Entity.project_id == p1.id).count() == 3
    assert db_session.query(Fact).filter(Fact.project_id == p1.id).count() == 2
    assert db_session.query(Relationship).filter(Relationship.project_id == p1.id).count() == 2
    assert db_session.query(Foreshadowing).filter(Foreshadowing.project_id == p1.id).count() == 2
    ep = db_session.query(DramaEpisode).filter(DramaEpisode.project_id == p1.id).first()
    assert ep is not None
    assert db_session.query(DramaShot).filter(DramaShot.episode_id == ep.id).count() == 3

    # 幂等:再次调用复用同一本示范书
    p2, created2 = seed_demo_project(db_session, user_id=42)
    assert created2 is False
    assert p2.id == p1.id


def test_t2i_image_endpoint():
    from app.auth import get_current_user

    class _DummyUser:
        id = 1
        username = "tester"
        is_admin = True

    class _FakeProvider:
        async def generate_image(self, **kwargs):
            return MediaTaskReceipt(
                provider="volcengine",
                status="succeeded",
                output_url="https://example.com/demo-shot.png",
            )

    app.dependency_overrides[get_current_user] = lambda: _DummyUser()
    try:
        client = TestClient(app)
        with patch("app.engines.render.providers.create_media_provider", return_value=_FakeProvider()):
            r = client.post(
                "/api/render/image",
                json={
                    "provider": "volcengine",
                    "prompt": "暴雨青石板长街，古风悬疑电影感",
                    "api_key": "sk-test-key",
                },
            )
        assert r.status_code == 200
        body = r.json()
        assert body["provider"] == "volcengine"
        assert body["output_url"] == "https://example.com/demo-shot.png"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
