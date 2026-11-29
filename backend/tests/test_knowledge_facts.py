import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.v1.endpoints.knowledge import (
    create_knowledge_fact,
    delete_knowledge_fact,
    list_knowledge_facts,
    review_knowledge_fact,
)
from app.db.base import Base
from app.models.knowledge import KnowledgeEntity
from app.models.project import Project
from app.models.snippet import Snippet
from app.models.snippet_version import SnippetVersion
from app.models.user import User
from app.schemas.knowledge import KnowledgeFactCreate, KnowledgeFactResponse, KnowledgeFactReview


@pytest.fixture
def session() -> Session:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def test_typed_fact_preserves_entity_and_is_private(session: Session) -> None:
    owner = User(email="owner@example.test", is_active=True)
    other = User(email="other@example.test", is_active=True)
    entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet", structured_details={"legacy": True})
    session.add_all([owner, other, entity])
    session.flush()
    project = Project(name="Example", user_id=owner.id)
    session.add(project)
    session.commit()
    data = KnowledgeFactCreate(
        entity_id=entity.id,
        project_id=project.id,
        meaning="An identity collection",
        value_type="identity",
        cardinality="many",
        product="Example",
        product_version="1",
        evidence=[{"source": "vendor", "reference": "reference#field"}],
    )

    fact = create_knowledge_fact(data, session, owner)

    assert KnowledgeFactResponse.model_validate(fact).review_status == "candidate"
    assert entity.structured_details == {"legacy": True}
    assert len(list_knowledge_facts(entity.id, session, owner)) == 1
    assert list_knowledge_facts(entity.id, session, other) == []
    with pytest.raises(HTTPException) as exc:
        create_knowledge_fact(data, session, other)
    assert exc.value.status_code == 404


def test_ownerless_project_does_not_authorize_new_private_fact(session: Session) -> None:
    owner = User(email="owner@example.test", is_active=True)
    entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet")
    project = Project(name="Legacy")
    session.add_all([owner, entity, project])
    session.commit()
    data = KnowledgeFactCreate(
        entity_id=entity.id, project_id=project.id, meaning="example", value_type="unknown", cardinality="unknown"
    )

    with pytest.raises(HTTPException) as exc:
        create_knowledge_fact(data, session, owner)
    assert exc.value.status_code == 404


def test_version_requires_product() -> None:
    with pytest.raises(ValidationError):
        KnowledgeFactCreate(
            entity_id=1, meaning="example", value_type="string", cardinality="one", product_version="1"
        )


def test_correction_requires_evidence_and_test_reference_for_review(session: Session) -> None:
    user = User(email="owner@example.test", is_active=True)
    other = User(email="other@example.test", is_active=True)
    entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet")
    session.add_all([user, other, entity])
    session.commit()
    data = KnowledgeFactCreate(
        entity_id=entity.id,
        meaning="An identity collection",
        prior_decision="boolean",
        kind="correction",
        value_type="identity",
        cardinality="many",
        evidence=[{"source": "vendor", "reference": "reference#field"}],
    )
    incomplete = create_knowledge_fact(data, session, user)
    review = KnowledgeFactReview(status="reviewed", note="Checked against source")
    with pytest.raises(HTTPException) as exc:
        review_knowledge_fact(incomplete.id, review, session, user)
    assert exc.value.status_code == 422
    data.test_reference = "tests/test_mapping.py::test_collection"
    fact = create_knowledge_fact(data, session, user)
    with pytest.raises(HTTPException) as exc:
        review_knowledge_fact(fact.id, review, session, other)
    assert exc.value.status_code == 404
    reviewed = review_knowledge_fact(fact.id, review, session, user)
    assert reviewed.review_status == "reviewed"
    assert reviewed.review_note == "Checked against source"
    with pytest.raises(HTTPException) as exc:
        review_knowledge_fact(fact.id, review, session, user)
    assert exc.value.status_code == 409
    delete_knowledge_fact(fact.id, session, user)
    assert len(list_knowledge_facts(entity.id, session, user)) == 1


def test_experience_requires_version_from_owned_project(session: Session) -> None:
    user = User(email="owner@example.test", is_active=True)
    entity = KnowledgeEntity(canonical_name="Get-Example", category="cmdlet")
    session.add_all([user, entity])
    session.flush()
    project = Project(name="Example", user_id=user.id)
    session.add(project)
    session.flush()
    snippet = Snippet(name="example", content="Get-Example", project_id=project.id)
    session.add(snippet)
    session.flush()
    version = SnippetVersion(snippet_id=snippet.id, version=1, name="example", content=snippet.content)
    session.add(version)
    session.commit()
    data = KnowledgeFactCreate(
        entity_id=entity.id,
        project_id=project.id,
        snippet_version_id=version.id,
        kind="experience",
        meaning="Example workflow",
        value_type="unknown",
        cardinality="unknown",
        evidence=[{"source": "project", "reference": "review/1"}],
        test_reference="tests/test_example.py::test_workflow",
    )
    fact = create_knowledge_fact(data, session, user)
    assert review_knowledge_fact(fact.id, KnowledgeFactReview(status="reviewed", note="Reviewed"), session, user)
    project.user_id = None
    session.commit()
    assert list_knowledge_facts(entity.id, session, user) == []
