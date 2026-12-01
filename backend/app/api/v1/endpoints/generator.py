import difflib
import hashlib
import hmac
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import deps
from app.core.config import settings
from app.models.knowledge import GenerationFeedback, KnowledgeFact
from app.models.project import Project
from app.models.snippet import Snippet
from app.models.user import User
from app.schemas.generator import (
    GenerateRequest,
    GenerateResponse,
    GenerationFeedbackCreate,
    GenerationFeedbackResponse,
)
from app.services.ai_service import AIService, GenerationError

router = APIRouter()
ai_service = AIService()


def generation_proof(generation_id: UUID, owner_id: int, project_id: int | None, content_hash: str) -> str:
    message = f"generation-feedback:{generation_id}:{owner_id}:{project_id}:{content_hash}"
    signature = hmac.new(settings.SECRET_KEY.encode(), message.encode(), hashlib.sha256).hexdigest()
    return f"{content_hash}.{signature}"


@router.post("/generate", response_model=GenerateResponse)
async def generate_script(
    request: GenerateRequest,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Generate a PowerShell script based on a prompt and optional context snippets.
    """
    context_snippets = []
    if request.project_id is not None:
        project = db.query(Project).filter(Project.id == request.project_id, Project.user_id == current_user.id).first()
        if not project:
            raise HTTPException(status_code=404, detail="Owned project not found")
    if request.snippet_ids:
        context_snippets = db.query(Snippet).filter(Snippet.id.in_(request.snippet_ids)).all()
        if request.project_id is not None and any(s.project_id != request.project_id for s in context_snippets):
            raise HTTPException(status_code=400, detail="Selected snippets must belong to the requested project")
        # Verify all requested snippets were found (optional strictly, but good for debugging)
        # if len(context_snippets) != len(request.snippet_ids):
        #     logger.warning("Some requested snippets were not found.")

    try:
        result = await ai_service.generate_script_with_db(
            request.prompt, context_snippets, db, current_user.id, request.project_id,
            request.product, request.product_version, request.module_name,
        )
    except GenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # Result is now a dict { "content": ..., "usage": ... }
    # Or string if error (though service should ideally return consistent type, let's handle both)
    generation_id = uuid4()
    content = result if isinstance(result, str) else result["content"]
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return GenerateResponse(
        content=content,
        explanation=result.get("explanation") if isinstance(result, dict) else None,
        usage=result["usage"] if isinstance(result, dict) else {},
        rag_info=result.get("rag_info", {}) if isinstance(result, dict) else {},
        generation_id=generation_id,
        generation_proof=generation_proof(generation_id, int(current_user.id), request.project_id, content_hash),
    )


@router.post("/feedback", response_model=GenerationFeedbackResponse, status_code=201)
def create_generation_feedback(
    feedback_in: GenerationFeedbackCreate,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    content_hash = feedback_in.generation_proof[:64]
    expected = generation_proof(feedback_in.generation_id, int(current_user.id), feedback_in.project_id, content_hash)
    if not hmac.compare_digest(feedback_in.generation_proof, expected):
        raise HTTPException(status_code=400, detail="Invalid generation reference")
    if feedback_in.project_id is not None and not db.query(Project).filter(
        Project.id == feedback_in.project_id, Project.user_id == current_user.id
    ).first():
        raise HTTPException(status_code=404, detail="Owned project not found")
    diff = None
    if feedback_in.generated_code is not None and feedback_in.corrected_code is not None:
        if hashlib.sha256(feedback_in.generated_code.encode("utf-8")).hexdigest() != content_hash:
            raise HTTPException(status_code=400, detail="Generated code does not match generation reference")
        diff_lines = difflib.unified_diff(
            feedback_in.generated_code.splitlines(keepends=True),
            feedback_in.corrected_code.splitlines(keepends=True),
            fromfile="generated",
            tofile="corrected",
        )
        diff = "".join(
            line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n" for line in diff_lines
        )
        if len(diff) > 50000:
            raise HTTPException(status_code=422, detail="Diff exceeds 50000 characters; submit without code evidence")
        diff = diff or None

    feedback = GenerationFeedback(
        generation_id=str(feedback_in.generation_id), owner_id=current_user.id,
        project_id=feedback_in.project_id, outcome=feedback_in.outcome,
        category=feedback_in.category, reason=feedback_in.reason.strip() if feedback_in.reason else None, diff=diff,
    )
    db.add(feedback)
    try:
        db.flush()
        if feedback_in.outcome == "corrected":
            candidate = KnowledgeFact(
                entity_id=None, owner_id=current_user.id, project_id=feedback_in.project_id,
                meaning=feedback.reason or "User reported that the generated result required correction.",
                value_type="unknown", cardinality="unknown", kind="fact", review_status="candidate",
                evidence=[{
                    "source": "user feedback (unverified)", "reference": f"/api/v1/generator/feedback/{feedback.id}"
                }],
            )
            db.add(candidate)
            db.flush()
            feedback.candidate_id = candidate.id
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if db.query(GenerationFeedback).filter(
            GenerationFeedback.generation_id == str(feedback_in.generation_id)
        ).first():
            raise HTTPException(status_code=409, detail="Feedback already submitted for this generation") from exc
        raise
    db.refresh(feedback)
    return feedback


@router.get("/feedback", response_model=list[GenerationFeedbackResponse])
def list_generation_feedback(
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    owned_projects = db.query(Project.id).filter(Project.user_id == current_user.id)
    return db.query(GenerationFeedback).filter(
        GenerationFeedback.owner_id == current_user.id,
        (GenerationFeedback.project_id.is_(None)) | (GenerationFeedback.project_id.in_(owned_projects)),
    ).order_by(GenerationFeedback.id).all()


@router.get("/feedback/{feedback_id}", response_model=GenerationFeedbackResponse)
def get_generation_feedback(
    feedback_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    feedback = db.query(GenerationFeedback).filter(
        GenerationFeedback.id == feedback_id, GenerationFeedback.owner_id == current_user.id,
    ).first()
    if not feedback or (
        feedback.project_id is not None and not db.query(Project).filter(
            Project.id == feedback.project_id, Project.user_id == current_user.id
        ).first()
    ):
        raise HTTPException(status_code=404, detail="Feedback not found")
    return feedback


@router.delete("/feedback/{feedback_id}", status_code=204)
def delete_generation_feedback(
    feedback_id: int,
    db: Session = Depends(deps.get_db),
    current_user: User = Depends(deps.get_current_user),
) -> None:
    feedback = db.query(GenerationFeedback).filter(
        GenerationFeedback.id == feedback_id, GenerationFeedback.owner_id == current_user.id,
    ).first()
    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found")
    candidate = db.get(KnowledgeFact, feedback.candidate_id) if feedback.candidate_id else None
    db.delete(feedback)
    if candidate is not None:
        db.delete(candidate)
    db.commit()
