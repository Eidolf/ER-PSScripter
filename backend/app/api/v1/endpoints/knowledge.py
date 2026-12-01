import datetime
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api import deps
from app.models.knowledge import KnowledgeEntity, KnowledgeFact, KnowledgeSource
from app.models.project import Project
from app.models.snippet import Snippet
from app.models.snippet_version import SnippetVersion
from app.models.user import User
from app.schemas.knowledge import (
    KnowledgeEntityCreate,
    KnowledgeEntityResponse,
    KnowledgeFactCreate,
    KnowledgeFactResponse,
    KnowledgeFactReview,
    KnowledgeRelationCreate,
    KnowledgeRelationResponse,
    KnowledgeSearchResult,
    KnowledgeSourceCreate,
    KnowledgeSourceResponse,
    KnowledgeSourceUpdate,
    RepositoryHealthMetrics,
)
from app.services.knowledge_retrieval import knowledge_retrieval_service
from app.services.knowledge_seeder import seed_powershell_knowledge_base
from app.services.knowledge_service import knowledge_service

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/facts", response_model=KnowledgeFactResponse)
def create_knowledge_fact(
    fact_in: KnowledgeFactCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """Create a private, unreviewed fact without modifying legacy entities."""
    if not db.query(KnowledgeEntity).filter(KnowledgeEntity.id == fact_in.entity_id).first():
        raise HTTPException(status_code=404, detail="Knowledge entity not found")
    if fact_in.project_id is not None:
        project = (
            db.query(Project)
            .filter(Project.id == fact_in.project_id, Project.user_id == current_user.id)
            .first()
        )
        if not project:
            raise HTTPException(status_code=404, detail="Owned project not found")
    if fact_in.snippet_version_id is not None:
        version = (
            db.query(SnippetVersion)
            .join(Snippet, SnippetVersion.snippet_id == Snippet.id)
            .filter(
                SnippetVersion.id == fact_in.snippet_version_id,
                Snippet.project_id == fact_in.project_id,
            )
            .first()
        )
        if not version or fact_in.project_id is None:
            raise HTTPException(status_code=404, detail="Snippet version not found in owned project")
    values = fact_in.model_dump()
    fact = KnowledgeFact(**values, owner_id=current_user.id, review_status="candidate")
    db.add(fact)
    db.commit()
    db.refresh(fact)
    return fact


@router.get("/facts", response_model=list[KnowledgeFactResponse])
def list_knowledge_facts(
    entity_id: int | None = Query(None, gt=0),
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """List only the caller's facts."""
    if current_user.id is None:
        raise HTTPException(status_code=401, detail="Authenticated user has no identifier")
    query = knowledge_service.visible_facts_query(db, int(current_user.id))
    if entity_id is not None:
        query = query.filter(KnowledgeFact.entity_id == entity_id)
    return query.order_by(KnowledgeFact.id).all()


@router.post("/facts/{fact_id}/review", response_model=KnowledgeFactResponse)
def review_knowledge_fact(
    fact_id: int,
    review: KnowledgeFactReview,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """Record an explicit, owner-only review; this does not execute referenced tests."""
    if current_user.id is None:
        raise HTTPException(status_code=401, detail="Authenticated user has no identifier")
    fact = knowledge_service.visible_facts_query(db, int(current_user.id)).filter(KnowledgeFact.id == fact_id).first()
    if not fact:
        raise HTTPException(status_code=404, detail="Knowledge fact not found")
    if fact.review_status != "candidate":
        raise HTTPException(status_code=409, detail="Fact has already been reviewed")
    if review.feedback_correction is not None:
        correction = review.feedback_correction
        if review.status != "reviewed" or fact.entity_id is not None:
            raise HTTPException(status_code=422, detail="Only feedback candidates can be converted during review")
        if correction.kind != "correction" or correction.project_id != fact.project_id:
            raise HTTPException(status_code=422, detail="A correction must retain the feedback project scope")
        if not correction.evidence or not correction.test_reference:
            raise HTTPException(status_code=422, detail="Source evidence and a regression test reference are required")
        if not db.get(KnowledgeEntity, correction.entity_id):
            raise HTTPException(status_code=404, detail="Knowledge entity not found")
        if correction.snippet_version_id is not None:
            raise HTTPException(status_code=422, detail="Feedback corrections cannot reference a snippet version")
        provenance = list(fact.evidence or [])
        if len(correction.evidence) + len(provenance) > 20:
            raise HTTPException(status_code=422, detail="Evidence including feedback provenance exceeds the limit")
        for key, value in correction.model_dump().items():
            setattr(fact, key, value)
        fact.evidence = correction.model_dump()["evidence"] + provenance
    if review.status == "reviewed":
        if fact.entity_id is None:
            raise HTTPException(
                status_code=422,
                detail="Feedback must be converted into a separate typed fact before review",
            )
        if not fact.evidence:
            raise HTTPException(status_code=422, detail="Evidence is required for review")
        if fact.kind in {"correction", "experience"} and not fact.test_reference:
            raise HTTPException(status_code=422, detail="A regression test reference is required for review")
        if fact.kind == "experience" and not fact.snippet_version_id:
            raise HTTPException(status_code=422, detail="The referenced snippet version is no longer available")
    fact.review_status = review.status
    fact.review_note = review.note
    fact.reviewed_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
    db.commit()
    db.refresh(fact)
    return fact


@router.delete("/facts/{fact_id}", status_code=204)
def delete_knowledge_fact(
    fact_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> None:
    fact = (
        db.query(KnowledgeFact).filter(KnowledgeFact.id == fact_id, KnowledgeFact.owner_id == current_user.id).first()
    )
    if not fact:
        raise HTTPException(status_code=404, detail="Knowledge fact not found")
    db.delete(fact)
    db.commit()


@router.get("/metrics", response_model=RepositoryHealthMetrics)
def get_repository_metrics(db: Session = Depends(deps.get_db)) -> Any:
    """Return comprehensive PowerShell knowledge health and coverage metrics."""
    # Ensure seed knowledge is populated if table is empty
    count = db.query(KnowledgeEntity).count()
    if count == 0:
        seed_powershell_knowledge_base(db)
    return knowledge_service.compute_health_metrics(db)


@router.get("/entities", response_model=list[KnowledgeEntityResponse])
def list_knowledge_entities(
    category: str | None = Query(None),
    module_name: str | None = Query(None),
    source_type: str | None = Query(None),
    query: str | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(deps.get_db),
) -> Any:
    """List or search indexed PowerShell knowledge entities."""
    # Lazy seed if empty
    if db.query(KnowledgeEntity).count() == 0:
        seed_powershell_knowledge_base(db)
    return knowledge_service.list_entities(
        db, category=category, module_name=module_name, source_type=source_type, query=query, skip=skip, limit=limit
    )


@router.get("/entities/{entity_id}", response_model=KnowledgeEntityResponse)
def get_knowledge_entity(
    entity_id: int,
    db: Session = Depends(deps.get_db),
) -> Any:
    """Retrieve deep dive view for a specific knowledge entity."""
    entity = knowledge_service.get_entity_by_id(db, entity_id)
    if not entity:
        raise HTTPException(status_code=404, detail="Knowledge entity not found")
    return entity


@router.post("/entities", response_model=KnowledgeEntityResponse)
def create_knowledge_entity(
    entity_in: KnowledgeEntityCreate,
    db: Session = Depends(deps.get_db),
) -> Any:
    """Create or merge a PowerShell knowledge entity."""
    entity, _ = knowledge_service.upsert_entity(db, entity_in)
    return entity


@router.get("/graph", response_model=dict[str, Any])
def get_knowledge_graph(
    center_id: int | None = Query(None),
    db: Session = Depends(deps.get_db),
) -> Any:
    """Retrieve interactive nodes and edges for knowledge graph visualization."""
    if db.query(KnowledgeEntity).count() == 0:
        seed_powershell_knowledge_base(db)
    return knowledge_service.get_relationship_graph(db, center_entity_id=center_id)


@router.post("/relations", response_model=KnowledgeRelationResponse)
def create_knowledge_relation(
    relation_in: KnowledgeRelationCreate,
    db: Session = Depends(deps.get_db),
) -> Any:
    """Create a relationship edge between two knowledge entities."""
    return knowledge_service.add_relation(db, relation_in)


@router.get("/sources", response_model=list[KnowledgeSourceResponse])
def list_knowledge_sources(db: Session = Depends(deps.get_db)) -> Any:
    """List all registered knowledge sources (Microsoft Learn, GitHub, PSGallery, etc.)."""
    if db.query(KnowledgeSource).count() == 0:
        seed_powershell_knowledge_base(db)
    sources = db.query(KnowledgeSource).order_by(KnowledgeSource.trust_level.desc()).all()
    res = []
    for s in sources:
        cnt = db.query(KnowledgeEntity).filter(KnowledgeEntity.source_id == s.id).count()
        item = KnowledgeSourceResponse(
            id=s.id,
            name=s.name,
            source_type=s.source_type,
            url=s.url,
            trust_level=s.trust_level,
            is_active=s.is_active,
            auto_refresh=s.auto_refresh,
            refresh_frequency_hours=s.refresh_frequency_hours,
            last_crawled_at=s.last_crawled_at,
            created_at=s.created_at,
            updated_at=s.updated_at,
            entity_count=cnt,
        )
        res.append(item)
    return res


@router.post("/sources", response_model=KnowledgeSourceResponse)
def create_knowledge_source(
    source_in: KnowledgeSourceCreate,
    db: Session = Depends(deps.get_db),
) -> Any:
    """Register a new knowledge source for crawling and indexing."""
    s = knowledge_service.get_or_create_source(db, source_in)
    return KnowledgeSourceResponse(
        id=s.id,
        name=s.name,
        source_type=s.source_type,
        url=s.url,
        trust_level=s.trust_level,
        is_active=s.is_active,
        auto_refresh=s.auto_refresh,
        refresh_frequency_hours=s.refresh_frequency_hours,
        last_crawled_at=s.last_crawled_at,
        created_at=s.created_at,
        updated_at=s.updated_at,
        entity_count=0,
    )


@router.put("/sources/{source_id}", response_model=KnowledgeSourceResponse)
def update_knowledge_source(
    source_id: int,
    source_in: KnowledgeSourceUpdate,
    db: Session = Depends(deps.get_db),
) -> Any:
    source = db.query(KnowledgeSource).filter(KnowledgeSource.id == source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Knowledge source not found")
    values = source_in.model_dump(exclude_unset=True)
    if values.get("is_active") is False:
        from app.services.knowledge_crawler import crawler_manager

        if crawler_manager.is_running:
            raise HTTPException(status_code=409, detail="Stop the crawler before deactivating a source")
        values["auto_refresh"] = False
    if "name" in values:
        conflict = db.query(KnowledgeSource).filter(
            KnowledgeSource.name == values["name"], KnowledgeSource.id != source_id
        ).first()
        if conflict:
            raise HTTPException(status_code=409, detail="Knowledge source name already exists")
    for field, value in values.items():
        setattr(source, field, value)
    db.commit()
    db.refresh(source)
    count = db.query(KnowledgeEntity).filter(KnowledgeEntity.source_id == source.id).count()
    return KnowledgeSourceResponse.model_validate(source).model_copy(update={"entity_count": count})


@router.delete("/sources/{source_id}", response_model=KnowledgeSourceResponse)
def archive_knowledge_source(source_id: int, db: Session = Depends(deps.get_db)) -> Any:
    """Deactivate a source while retaining its provenance and all derived knowledge."""
    from app.services.knowledge_crawler import crawler_manager

    source = db.query(KnowledgeSource).filter(KnowledgeSource.id == source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Knowledge source not found")
    if crawler_manager.is_running:
        raise HTTPException(status_code=409, detail="Stop the crawler before deactivating a source")
    source.is_active = False
    source.auto_refresh = False
    db.commit()
    db.refresh(source)
    count = db.query(KnowledgeEntity).filter(KnowledgeEntity.source_id == source.id).count()
    return KnowledgeSourceResponse.model_validate(source).model_copy(update={"entity_count": count})


@router.get("/search", response_model=list[KnowledgeSearchResult])
async def search_knowledge(
    q: str = Query(..., min_length=2),
    limit: int = Query(10, ge=1, le=50),
    min_trust: float = Query(0.0, ge=0.0, le=1.0),
    db: Session = Depends(deps.get_db),
) -> Any:
    """Perform hybrid search (exact, keyword, and vector) against authoritative knowledge entities."""
    if db.query(KnowledgeEntity).count() == 0:
        seed_powershell_knowledge_base(db)
    return await knowledge_retrieval_service.retrieve_knowledge_for_prompt(
        db, prompt=q, limit=limit, min_trust=min_trust
    )


@router.post("/seed", response_model=dict[str, str])
def trigger_seed(db: Session = Depends(deps.get_db)) -> Any:
    """Manually trigger or update seed knowledge."""
    seed_powershell_knowledge_base(db)
    return {"status": "success", "message": "Authoritative PowerShell knowledge base seeded."}


@router.get("/crawler/status", response_model=dict[str, Any])
async def get_crawler_status() -> Any:
    """Return live status of the documentation crawler."""
    from app.services.knowledge_crawler import crawler_manager

    return crawler_manager.get_status()


@router.post("/sources/{source_id}/crawl", response_model=dict[str, Any])
async def trigger_source_crawl(
    source_id: int,
    db: Session = Depends(deps.get_db),
) -> Any:
    """Trigger an on-demand crawl on a specific knowledge source in the background."""
    from app.services.knowledge_crawler import crawler_manager

    source = db.query(KnowledgeSource).filter(KnowledgeSource.id == source_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Knowledge source not found")
    if not source.is_active:
        raise HTTPException(status_code=409, detail="Knowledge source is inactive")
    return crawler_manager.start_single_crawl(source_id)

@router.post("/crawler/start-continuous", response_model=dict[str, Any])
async def start_continuous_crawl() -> Any:
    """Start continuous 24/7 background ingestion of all active knowledge sources."""
    from app.services.knowledge_crawler import crawler_manager

    return crawler_manager.start_continuous()


@router.post("/crawler/stop", response_model=dict[str, Any])
async def stop_active_crawl() -> Any:
    """Stop/cancel any currently running documentation crawl."""
    from app.services.knowledge_crawler import crawler_manager

    return crawler_manager.stop_crawl()

