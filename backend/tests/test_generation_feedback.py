import asyncio
import hashlib
import sqlite3
from collections.abc import Iterator
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import deps
from app.api.v1.endpoints import generator, knowledge
from app.db.base import Base
from app.models.knowledge import GenerationFeedback, KnowledgeEntity, KnowledgeFact
from app.models.project import Project
from app.models.user import User
from app.schemas.generator import GenerateRequest, GenerationFeedbackCreate, GenerationFeedbackResponse
from app.schemas.knowledge import KnowledgeFactCreate, KnowledgeFactResponse, KnowledgeFactReview
from app.services.ai_service import GenerationError
from app.services.knowledge_retrieval import KnowledgeRetrievalService


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection: sqlite3.Connection, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_generation_correction_is_private_unreviewed_evidence(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    user = User(email="owner@example.test", is_active=True)
    other = User(email="other@example.test", is_active=True)
    db.add_all([user, other])
    db.flush()
    project = Project(name="Example", user_id=user.id)
    db.add(project)
    db.commit()
    generated = "Get-Example -BadProperty\n"
    monkeypatch.setattr(generator.ai_service, "generate_script_with_db", AsyncMock(return_value={
        "content": generated, "usage": {},
    }))
    result = asyncio.run(generator.generate_script(GenerateRequest(prompt="Example", project_id=project.id), db, user))
    data = GenerationFeedbackCreate(
        generation_id=result.generation_id, generation_proof=result.generation_proof,
        project_id=project.id, outcome="corrected", category="wrong_property",
        reason="Use the supported property", generated_code=generated, corrected_code="Get-Example -GoodProperty\n",
    )
    with pytest.raises(HTTPException) as exc:
        generator.create_generation_feedback(data, db, other)
    assert exc.value.status_code == 400
    wrong_code = data.model_copy(update={"generated_code": "not the generated result"})
    with pytest.raises(HTTPException) as exc:
        generator.create_generation_feedback(wrong_code, db, user)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        generator.create_generation_feedback(data.model_copy(update={"project_id": None}), db, user)
    assert exc.value.status_code == 400
    feedback = generator.create_generation_feedback(data, db, user)
    response = GenerationFeedbackResponse.model_validate(feedback)
    assert response.owner_id == user.id
    assert response.generation_id == result.generation_id
    assert "-Get-Example -BadProperty" in response.diff
    assert "+Get-Example -GoodProperty" in response.diff
    candidate = db.get(KnowledgeFact, feedback.candidate_id)
    assert candidate.entity_id is None and candidate.review_status == "candidate"
    assert (
        KnowledgeFactResponse.model_validate(candidate).evidence[0].reference
        == f"/api/v1/generator/feedback/{feedback.id}"
    )
    assert knowledge.list_knowledge_facts(None, db, other) == []
    with pytest.raises(HTTPException) as exc:
        generator.get_generation_feedback(feedback.id, db, other)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        knowledge.review_knowledge_fact(candidate.id, KnowledgeFactReview(status="reviewed", note="checked"), db, user)
    assert exc.value.status_code == 422
    assert KnowledgeRetrievalService().retrieve_reviewed_facts(db, "Get-Example", user.id, project.id)[0] == []
    with pytest.raises(HTTPException) as exc:
        generator.create_generation_feedback(data, db, user)
    assert exc.value.status_code == 409
    generator.delete_generation_feedback(feedback.id, db, user)
    assert db.get(GenerationFeedback, feedback.id) is None
    assert db.get(KnowledgeFact, candidate.id) is None


def test_usable_and_optional_feedback_without_code(db: Session) -> None:
    user = User(email="owner@example.test", is_active=True)
    db.add(user)
    db.commit()
    def feedback(outcome: str) -> GenerationFeedbackCreate:
        reference = uuid4()
        digest = hashlib.sha256(b"example").hexdigest()
        return GenerationFeedbackCreate(
            generation_id=reference, generation_proof=generator.generation_proof(reference, user.id, None, digest),
            outcome=outcome,
        )

    positive = generator.create_generation_feedback(feedback("usable"), db, user)
    negative = generator.create_generation_feedback(feedback("corrected"), db, user)
    assert positive.candidate_id is None and positive.diff is None
    assert negative.candidate_id is not None and negative.diff is None
    assert len(generator.list_generation_feedback(db, user)) == 2
    with pytest.raises(ValidationError):
        GenerationFeedbackCreate(
            generation_id=uuid4(), generation_proof="x" * 129, outcome="corrected", generated_code="only one",
        )
    with pytest.raises(ValidationError):
        GenerationFeedbackCreate(
            generation_id=uuid4(), generation_proof="x" * 129, outcome="usable", reason="wrong",
        )
    candidate = db.get(KnowledgeFact, negative.candidate_id)
    assert knowledge.review_knowledge_fact(
        candidate.id, KnowledgeFactReview(status="rejected", note="Not actionable"), db, user,
    ).review_status == "rejected"


def test_feedback_correction_requires_review_and_drives_later_retrieval(db: Session) -> None:
    user = User(email="owner@example.test", is_active=True)
    other = User(email="other@example.test", is_active=True)
    entity = KnowledgeEntity(canonical_name="Set-CalendarProcessing", category="cmdlet")
    db.add_all([user, other, entity])
    db.commit()
    reference = uuid4()
    proof = generator.generation_proof(reference, user.id, None, hashlib.sha256(b"result").hexdigest())
    feedback = generator.create_generation_feedback(
        GenerationFeedbackCreate(generation_id=reference, generation_proof=proof, outcome="corrected"), db, user
    )
    correction = KnowledgeFactCreate(
        entity_id=entity.id, parameter_name="ResourceDelegates", kind="correction",
        meaning="Use recipient identities", value_type="identity", cardinality="many",
        prior_decision="A boolean was used", test_reference="tests/test_exchange.py::test_delegates",
        evidence=[{"source": "Microsoft Learn", "reference": "https://example.test/delegates"}],
    )
    review = KnowledgeFactReview(status="reviewed", note="Checked", feedback_correction=correction)
    service = KnowledgeRetrievalService()
    assert service.retrieve_reviewed_facts(db, "Set-CalendarProcessing ResourceDelegates", user.id)[0] == []
    with pytest.raises(HTTPException) as exc:
        knowledge.review_knowledge_fact(feedback.candidate_id, review, db, other)
    assert exc.value.status_code == 404
    invalid = review.model_copy(update={"feedback_correction": correction.model_copy(update={"evidence": []})})
    with pytest.raises(HTTPException) as exc:
        knowledge.review_knowledge_fact(feedback.candidate_id, invalid, db, user)
    assert exc.value.status_code == 422
    fact = knowledge.review_knowledge_fact(feedback.candidate_id, review, db, user)
    assert fact.evidence[-1]["reference"] == f"/api/v1/generator/feedback/{feedback.id}"
    assert service.retrieve_reviewed_facts(db, "Set-CalendarProcessing ResourceDelegates", user.id)[0] == [fact]
    assert service.retrieve_reviewed_facts(db, "Set-CalendarProcessing ResourceDelegates", other.id)[0] == []
    generator.delete_generation_feedback(feedback.id, db, user)
    assert service.retrieve_reviewed_facts(db, "Set-CalendarProcessing ResourceDelegates", user.id)[0] == []


def test_project_transfer_hides_feedback_but_owner_can_delete_it(db: Session) -> None:
    user = User(email="owner@example.test", is_active=True)
    other = User(email="other@example.test", is_active=True)
    db.add_all([user, other])
    db.flush()
    project = Project(name="Example", user_id=user.id)
    db.add(project)
    db.commit()
    reference = uuid4()
    proof = generator.generation_proof(reference, user.id, project.id, hashlib.sha256(b"result").hexdigest())
    feedback = generator.create_generation_feedback(
        GenerationFeedbackCreate(generation_id=reference, generation_proof=proof, project_id=project.id,
                                 outcome="corrected"), db, user,
    )
    feedback_id, candidate_id = feedback.id, feedback.candidate_id
    project.user_id = other.id
    db.commit()
    assert generator.list_generation_feedback(db, user) == []
    with pytest.raises(HTTPException):
        generator.get_generation_feedback(feedback_id, db, user)
    generator.delete_generation_feedback(feedback_id, db, user)
    assert db.get(KnowledgeFact, candidate_id) is None


def test_diff_size_and_unchanged_code(db: Session) -> None:
    user = User(email="owner@example.test", is_active=True)
    db.add(user)
    db.commit()
    generated = "a" * 25000
    reference = uuid4()
    proof = generator.generation_proof(reference, user.id, None, hashlib.sha256(generated.encode()).hexdigest())
    data = GenerationFeedbackCreate(
        generation_id=reference, generation_proof=proof, outcome="corrected",
        generated_code=generated, corrected_code="b" * 25000,
    )
    with pytest.raises(HTTPException) as exc:
        generator.create_generation_feedback(data, db, user)
    assert exc.value.status_code == 422
    assert generator.list_generation_feedback(db, user) == []
    unchanged = generator.create_generation_feedback(data.model_copy(update={"corrected_code": generated}), db, user)
    assert unchanged.diff is None
    with pytest.raises(ValidationError):
        GenerationFeedbackCreate(
            generation_id=uuid4(), generation_proof="x" * 129, outcome="corrected",
            generated_code="a" * 50001, corrected_code="",
        )


def test_feedback_http_flow(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    user = User(email="owner@example.test", is_active=True)
    db.add(user)
    db.commit()
    monkeypatch.setattr(generator.ai_service, "generate_script_with_db", AsyncMock(return_value={
        "content": "original", "usage": {},
    }))
    app = FastAPI()
    app.include_router(generator.router, prefix="/generator")
    app.include_router(knowledge.router, prefix="/knowledge")
    app.dependency_overrides[deps.get_db] = lambda: db
    app.dependency_overrides[deps.get_current_user] = lambda: user
    with TestClient(app) as client:
        generated = client.post("/generator/generate", json={"prompt": "test", "snippet_ids": []}).json()
        payload = {
            "generation_id": generated["generation_id"], "generation_proof": generated["generation_proof"],
            "outcome": "corrected", "generated_code": "original", "corrected_code": "modified",
        }
        response = client.post("/generator/feedback", json=payload)
        assert response.status_code == 201
        feedback = response.json()
        assert "-original\n\\ No newline at end of file\n+modified" in feedback["diff"]
        facts = client.get("/knowledge/facts").json()
        assert facts[0]["id"] == feedback["candidate_id"]
        assert facts[0]["review_status"] == "candidate"
        assert client.get(f"/generator/feedback/{feedback['id']}").json()["generation_id"] == generated["generation_id"]
        assert client.post("/generator/feedback", json=payload).status_code == 409
        assert client.delete(f"/generator/feedback/{feedback['id']}").status_code == 204
        assert client.get("/knowledge/facts").json() == []


def test_generation_error_does_not_create_feedback_reference(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    user = User(email="owner@example.test", is_active=True)
    db.add(user)
    db.commit()
    monkeypatch.setattr(
        generator.ai_service, "generate_script_with_db", AsyncMock(side_effect=GenerationError("truncated"))
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(generator.generate_script(GenerateRequest(prompt="test"), db, user))
    assert exc.value.status_code == 502
    assert exc.value.detail == "truncated"
