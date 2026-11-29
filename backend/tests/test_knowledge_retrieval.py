import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1.endpoints import generator
from app.db.base import Base
from app.models.knowledge import KnowledgeEntity, KnowledgeFact
from app.models.project import Project
from app.models.snippet import Snippet
from app.models.user import User
from app.schemas.generator import GenerateRequest
from app.services import ai_service as ai_module
from app.services.ai_service import AIService, KnowledgeFactRetrievalError
from app.services.knowledge_retrieval import KnowledgeRetrievalService


def test_reviewed_fact_retrieval_respects_scope_and_conflicts() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(email="owner@example.test", is_active=True)
        other = User(email="other@example.test", is_active=True)
        entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet")
        db.add_all([owner, other, entity])
        db.flush()
        project = Project(name="Example", user_id=owner.id)
        db.add(project)
        db.flush()
        common = {
            "entity_id": entity.id,
            "parameter_name": "Members",
            "meaning": "Members",
            "value_type": "identity",
            "cardinality": "many",
            "product": "Example",
            "product_version": "1",
            "project_id": project.id,
            "evidence": [{"source": "vendor", "reference": "reference#members"}],
        }
        selected = KnowledgeFact(**common, owner_id=owner.id, review_status="reviewed")
        candidate = KnowledgeFact(**common, owner_id=owner.id, review_status="candidate")
        foreign = KnowledgeFact(**common, owner_id=other.id, review_status="reviewed")
        db.add_all([selected, candidate, foreign])
        db.commit()
        service = KnowledgeRetrievalService()

        facts, conflicts = service.retrieve_reviewed_facts(
            db, "Get-Example -Members", owner.id, project.id, "Example", "1"
        )
        assert [f.id for f in facts] == [selected.id]
        assert conflicts == 0
        assert service.retrieve_reviewed_facts(db, "Get-Example -Members", owner.id)[0] == []
        assert (
            service.retrieve_reviewed_facts(db, "Get-Example -Members", owner.id, project.id, "Example", "2")[0] == []
        )
        assert service.retrieve_reviewed_facts(db, "unrelated text", owner.id, project.id, "Example", "1")[0] == []

        contradiction = dict(common, value_type="boolean", cardinality="one")
        db.add(KnowledgeFact(**contradiction, owner_id=owner.id, review_status="reviewed"))
        db.commit()
        facts, conflicts = service.retrieve_reviewed_facts(
            db, "Get-Example -Members", owner.id, project.id, "Example", "1"
        )
        assert facts == []
        assert conflicts == 1
    engine.dispose()


def test_reviewed_fact_context_is_bounded() -> None:
    fact = KnowledgeFact(
        meaning="x" * 4000,
        value_type="string",
        cardinality="one",
        evidence=[{"source": "s" * 500, "reference": "r" * 1000}],
        kind="fact",
    )
    fact.entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet")
    assert len(AIService._format_reviewed_facts([fact])) < 1000


def test_generator_receives_reviewed_scoped_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(email="owner@example.test", is_active=True)
        entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet")
        db.add_all([user, entity])
        db.flush()
        fact = KnowledgeFact(
            entity_id=entity.id,
            owner_id=user.id,
            parameter_name="Members",
            meaning="Identity collection",
            value_type="identity",
            cardinality="many",
            product="Example",
            evidence=[{"source": "vendor", "reference": "reference#members"}],
            review_status="reviewed",
        )
        db.add(fact)
        db.commit()
        completion = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Get-Example"))],
            usage=None,
        ))
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=completion)))
        service = AIService()
        monkeypatch.setattr(service, "_get_config", lambda _db: {})
        monkeypatch.setattr(service, "_init_client", lambda _config: (client, "small-model"))
        monkeypatch.setattr(
            ai_module.embedding_service, "generate_embedding", AsyncMock(side_effect=ValueError("not configured"))
        )
        monkeypatch.setattr(
            ai_module.knowledge_retrieval_service, "retrieve_knowledge_for_prompt", AsyncMock(return_value=[])
        )
        monkeypatch.setattr(ai_module.powershell_validator, "validate_script", lambda _script, _db: {})

        result = asyncio.run(service.generate_script_with_db(
            "Get-Example -Members", [], db, owner_id=user.id, product="Example"
        ))

        assert result["rag_info"]["reviewed_fact_ids"] == [fact.id]
        messages = completion.await_args.kwargs["messages"]
        assert "Identity collection" in messages[1]["content"]

        def fail_retrieval(*_args: object) -> tuple[list[KnowledgeFact], int]:
            raise SQLAlchemyError("database unavailable")

        monkeypatch.setattr(ai_module.knowledge_retrieval_service, "retrieve_reviewed_facts", fail_retrieval)
        with pytest.raises(KnowledgeFactRetrievalError):
            asyncio.run(service.generate_script_with_db("Get-Example", [], db, owner_id=user.id))
        assert completion.await_count == 1
    engine.dispose()


def test_generator_checks_project_and_keeps_explicit_snippets(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(email="owner@example.test", is_active=True)
        other = User(email="other@example.test", is_active=True)
        db.add_all([owner, other])
        db.flush()
        project = Project(name="owned", user_id=owner.id)
        foreign_project = Project(name="foreign", user_id=other.id)
        db.add_all([project, foreign_project])
        db.flush()
        selected = Snippet(name="selected", content="example", project_id=project.id)
        foreign = Snippet(name="foreign", content="example", project_id=foreign_project.id)
        db.add_all([selected, foreign])
        db.commit()
        generate = AsyncMock(return_value={"content": "example", "usage": {}})
        monkeypatch.setattr(generator.ai_service, "generate_script_with_db", generate)

        asyncio.run(generator.generate_script(
            GenerateRequest(prompt="example", project_id=project.id, snippet_ids=[selected.id]), db, owner
        ))
        assert [snippet.id for snippet in generate.await_args.args[1]] == [selected.id]
        with pytest.raises(generator.HTTPException) as foreign_project_error:
            asyncio.run(generator.generate_script(
                GenerateRequest(prompt="example", project_id=foreign_project.id), db, owner
            ))
        assert foreign_project_error.value.status_code == 404
        with pytest.raises(generator.HTTPException) as foreign_snippet_error:
            asyncio.run(generator.generate_script(
                GenerateRequest(prompt="example", project_id=project.id, snippet_ids=[foreign.id]), db, owner
            ))
        assert foreign_snippet_error.value.status_code == 400
    engine.dispose()


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="requires isolated PostgreSQL with pgvector")
def test_snippet_project_scope_excludes_other_project_vectors() -> None:
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    with Session(engine) as db:
        project = Project(name="retrieval-scope-test")
        other_project = Project(name="retrieval-other-test")
        db.add_all([project, other_project])
        db.flush()
        close = Snippet(name="close-test", content="close", project_id=project.id, embedding=[1.0] + [0.0] * 1535)
        far = Snippet(name="far-test", content="far", project_id=other_project.id, embedding=[0.0, 1.0] + [0.0] * 1534)
        db.add_all([close, far])
        db.flush()
        results = AIService._search_relevant_snippets(db, [1.0] + [0.0] * 1535, project.id)
        assert close.id in [s.id for s in results]
        assert far.id not in [s.id for s in results]
        db.rollback()
    engine.dispose()
