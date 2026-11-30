import asyncio
import sqlite3
from collections.abc import Iterator
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.api.v1.endpoints.knowledge import (
    archive_knowledge_source,
    trigger_source_crawl,
    update_knowledge_source,
)
from app.db.base import Base
from app.models.knowledge import KnowledgeEntity, KnowledgeFact, KnowledgeRelation, KnowledgeSource
from app.models.user import User
from app.schemas.knowledge import KnowledgeEntityCreate, KnowledgeSourceUpdate
from app.services.ai_service import AIService
from app.services.knowledge_crawler import (
    KnowledgeCrawlerManager,
    crawler_manager,
    parse_github_tree_url,
    resolve_github_tree,
)
from app.services.knowledge_retrieval import KnowledgeRetrievalService
from app.services.knowledge_service import knowledge_service


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection: sqlite3.Connection, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_source_deactivation_preserves_provenance_facts_reviews_and_relations(db: Session) -> None:
    owner = User(email="owner@example.test", is_active=True)
    other = User(email="other@example.test", is_active=True)
    source = KnowledgeSource(name="Docs", source_type="microsoft_learn", url="https://example.test", is_active=True)
    entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet", source_rel=source)
    related = KnowledgeEntity(canonical_name="Example.Module", category="module")
    db.add_all([owner, other, entity, related])
    db.flush()
    facts = [
        KnowledgeFact(
            entity_id=entity.id, owner_id=user.id, meaning="example", value_type="string", cardinality="one",
            review_status=status, kind=kind, evidence=[{"source": "docs", "reference": "section"}],
            review_note="checked" if status == "reviewed" else None,
        )
        for user, status, kind in [(owner, "reviewed", "fact"), (other, "candidate", "correction")]
    ]
    relation = KnowledgeRelation(from_entity_id=entity.id, to_entity_id=related.id, relation_type="requires_module")
    db.add_all([*facts, relation])
    db.commit()
    ids = [fact.id for fact in facts]

    result = archive_knowledge_source(source.id, db)

    db.expire_all()
    assert not result.is_active
    assert db.get(KnowledgeSource, source.id).url == "https://example.test"
    assert db.get(KnowledgeEntity, entity.id).source_id == source.id
    assert [db.get(KnowledgeFact, fact_id).review_status for fact_id in ids] == ["reviewed", "candidate"]
    assert db.get(KnowledgeFact, ids[0]).review_note == "checked"
    assert db.get(KnowledgeRelation, relation.id) is not None
    with pytest.raises(HTTPException) as exc:
        asyncio.run(trigger_source_crawl(source.id, db))
    assert exc.value.status_code == 409
    update_knowledge_source(source.id, KnowledgeSourceUpdate(is_active=True), db)
    assert db.get(KnowledgeSource, source.id).is_active


def test_source_deactivation_is_blocked_during_crawl(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    source = KnowledgeSource(name="Docs", source_type="manual", is_active=True)
    db.add(source)
    db.commit()
    monkeypatch.setattr(crawler_manager, "is_running", True)
    for action in (
        lambda: archive_knowledge_source(source.id, db),
        lambda: update_knowledge_source(source.id, KnowledgeSourceUpdate(is_active=False), db),
    ):
        with pytest.raises(HTTPException) as exc:
            action()
        assert exc.value.status_code == 409
    assert source.is_active
    with pytest.raises(ValidationError):
        KnowledgeSourceUpdate(name=None)


def test_upsert_reports_metadata_changes_at_equal_trust(db: Session) -> None:
    original = KnowledgeEntityCreate(
        canonical_name="Get-Example", category="cmdlet", description="old", structured_details={"key": "value"}
    )
    entity, outcome = knowledge_service.upsert_entity(db, original)
    assert outcome == "created"
    updated = original.model_copy(update={"description": "new"})
    updated_entity, outcome = knowledge_service.upsert_entity(db, updated)
    assert (updated_entity.id, updated_entity.description, outcome) == (entity.id, "new", "updated")
    assert knowledge_service.upsert_entity(db, updated)[1] == "unchanged"


def test_technical_retrieval_and_join_context(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.knowledge_retrieval import embedding_service

    source = KnowledgeSource(name="Docs", source_type="microsoft_learn", is_active=True)
    db.add(source)
    db.commit()
    crawler = KnowledgeCrawlerManager()
    for name in ("DeviceInfo", "DeviceTvmSoftwareVulnerabilities"):
        html = (
            f"<h1>{name}</h1><table><tr><th>Column name</th><th>Type</th></tr>"
            "<tr><td>DeviceId</td><td>string</td></tr></table>"
        )
        crawler._parse_html_content(html, f"https://example.test/api/{name}", source, db)

    monkeypatch.setattr(embedding_service, "generate_embedding", AsyncMock(return_value=None))
    results = asyncio.run(KnowledgeRetrievalService().retrieve_knowledge_for_prompt(
        db, "Bitte erweitere mein bisheriges Skript für DeviceTvmSoftwareVulnerabilities"
    ))
    selected = next(result for result in results if result.entity.canonical_name == "DeviceTvmSoftwareVulnerabilities")
    assert selected.matched_by == "exact"
    assert selected.entity.outgoing_relations[0].confidence == 0.4
    prompt = AIService()._construct_system_prompt([], [selected])
    assert "Possible schema relationship" in prompt
    assert "DeviceId" in prompt
    graph = knowledge_service.get_relationship_graph(db)
    assert graph["edges"][0]["description"]
    assert graph["edges"][0]["confidence"] == 0.4


def test_crawler_handoff_keeps_new_task_busy(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import knowledge_crawler

    source = KnowledgeSource(name="Docs", source_type="manual", is_active=True)
    db.add(source)
    db.commit()
    manager = KnowledgeCrawlerManager()
    monkeypatch.setattr(knowledge_crawler, "SessionLocal", lambda: Session(db.get_bind()))

    async def exercise() -> None:
        started = asyncio.Queue()

        async def crawl(source_id: int, _db: Session, max_depth: int, max_pages: int) -> dict[str, str]:
            await started.put(source_id)
            await asyncio.Event().wait()
            return {"status": "success"}

        monkeypatch.setattr(manager, "_execute_crawl", crawl)
        assert manager.start_continuous()["status"] == "started"
        assert await asyncio.wait_for(started.get(), 2) == source.id
        assert manager.start_single_crawl(source.id)["status"] == "started"
        assert await asyncio.wait_for(started.get(), 2) == source.id
        assert manager.is_running
        assert manager.start_continuous()["status"] == "busy"
        task = manager._background_task
        assert task is not None
        manager.stop_crawl()
        await asyncio.wait_for(task, 2)
        assert not manager.is_running

    asyncio.run(exercise())


@pytest.mark.parametrize("stop_during_handoff", [False, True])
def test_crawler_handoff_waits_for_daemon_cleanup(
    db: Session, monkeypatch: pytest.MonkeyPatch, stop_during_handoff: bool
) -> None:
    from app.services import knowledge_crawler

    monkeypatch.setattr(knowledge_crawler, "SessionLocal", lambda: Session(db.get_bind()))

    async def exercise() -> None:
        manager = KnowledgeCrawlerManager()
        daemon_started = asyncio.Event()
        cleanup_started = asyncio.Event()
        finish_cleanup = asyncio.Event()
        single_started = asyncio.Event()
        finish_single = asyncio.Event()

        async def daemon() -> None:
            daemon_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleanup_started.set()
                await finish_cleanup.wait()
                manager.progress_message = "Old daemon cleanup"
                manager.queue_size = 0

        async def crawl(source_id: int, _db: Session, max_depth: int, max_pages: int) -> dict[str, str]:
            manager.progress_message = "Single crawl running"
            manager.queue_size = 3
            single_started.set()
            await finish_single.wait()
            return {"status": "success"}

        monkeypatch.setattr(manager, "run_continuous_daemon", daemon)
        monkeypatch.setattr(manager, "_execute_crawl", crawl)
        assert manager.start_continuous()["status"] == "started"
        await daemon_started.wait()
        assert manager.start_single_crawl(1)["status"] == "started"
        handoff = manager._background_task
        assert handoff is not None
        if stop_during_handoff:
            assert manager.stop_crawl()["status"] == "stopped"
        await cleanup_started.wait()

        if stop_during_handoff:
            await asyncio.sleep(0)
        else:
            await asyncio.sleep(5.1)
        assert not single_started.is_set()
        assert manager.is_running
        assert manager.start_continuous()["status"] == "busy"

        finish_cleanup.set()
        if stop_during_handoff:
            await asyncio.wait_for(handoff, 2)
            assert not single_started.is_set()
            assert manager.progress_message == "Crawler stopped."
        else:
            await asyncio.wait_for(single_started.wait(), 2)
            assert manager.progress_message == "Single crawl running"
            assert manager.queue_size == 3
            finish_single.set()
            await asyncio.wait_for(handoff, 2)
        assert not manager.is_running

    asyncio.run(exercise())


def test_stopping_crawler_before_task_starts_clears_busy_state() -> None:
    async def exercise() -> None:
        manager = KnowledgeCrawlerManager()
        assert manager.start_continuous()["status"] == "started"
        task = manager._background_task
        assert task is not None
        assert manager.stop_crawl()["status"] == "stopped"
        await asyncio.gather(task, return_exceptions=True)
        assert not manager.is_running
        assert not manager.continuous_mode

    asyncio.run(exercise())


def test_github_default_and_slash_branch_resolution() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        if path == "/repos/owner/repo":
            return httpx.Response(200, json={"default_branch": "stable"})
        if path in {"/repos/owner/repo/branches/stable", "/repos/owner/repo/branches/feature%2Fdocs"}:
            return httpx.Response(200, json={"commit": {"sha": "abc123"}})
        return httpx.Response(404)

    async def exercise() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            root = parse_github_tree_url("https://github.com/owner/repo")
            branch = parse_github_tree_url("https://github.com/owner/repo/tree/feature/docs/folder")
            assert root is not None and branch is not None
            assert await resolve_github_tree(client, *root) == ("abc123", "")
            assert await resolve_github_tree(client, *branch) == ("abc123", "folder")
            with pytest.raises(ValueError, match="branch not found"):
                await resolve_github_tree(client, "owner", "repo", ["missing"])

    asyncio.run(exercise())


def test_partial_crawl_reports_failure_without_marking_source_fresh(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import knowledge_crawler

    source = KnowledgeSource(
        name="Docs", source_type="microsoft_learn", url="https://example.test/api/start", is_active=True
    )
    db.add(source)
    db.commit()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/start":
            return httpx.Response(
                200, text='<h1>Get-Example</h1><a href="/api/missing">next</a>',
                headers={"content-type": "text/html"},
            )
        return httpx.Response(503)

    client_type = httpx.AsyncClient
    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(
        knowledge_crawler.httpx, "AsyncClient", lambda **kwargs: client_type(transport=transport, **kwargs)
    )
    manager = KnowledgeCrawlerManager()
    result = asyncio.run(manager._execute_crawl(source.id, db, max_depth=1, max_pages=5))
    assert result["status"] == "partial"
    assert result["failed_pages"] == 1
    assert db.get(KnowledgeSource, source.id).last_crawled_at is None


def test_truncated_github_tree_reports_error(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import knowledge_crawler

    source = KnowledgeSource(name="Docs", source_type="github", url="https://github.com/owner/repo", is_active=True)
    db.add(source)
    db.commit()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/owner/repo":
            return httpx.Response(200, json={"default_branch": "main"})
        if request.url.path == "/repos/owner/repo/branches/main":
            return httpx.Response(200, json={"commit": {"sha": "abc123"}})
        return httpx.Response(200, json={"truncated": True, "tree": [{"path": "partial.md"}]})

    client_type = httpx.AsyncClient
    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(
        knowledge_crawler.httpx, "AsyncClient", lambda **kwargs: client_type(transport=transport, **kwargs)
    )
    manager = KnowledgeCrawlerManager()
    result = asyncio.run(manager._execute_crawl(source.id, db, max_depth=1, max_pages=5))
    assert result["status"] == "error"
    assert "truncated" in result["message"]
    assert db.get(KnowledgeSource, source.id).last_crawled_at is None
