from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api import deps
from app.models.project import Project
from app.models.snippet import Snippet
from app.models.user import User
from app.schemas.generator import GenerateRequest, GenerateResponse
from app.services.ai_service import AIService

router = APIRouter()
ai_service = AIService()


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

    result = await ai_service.generate_script_with_db(
        request.prompt, context_snippets, db, current_user.id, request.project_id,
        request.product, request.product_version, request.module_name,
    )

    # Result is now a dict { "content": ..., "usage": ... }
    # Or string if error (though service should ideally return consistent type, let's handle both)
    if isinstance(result, str):
        return GenerateResponse(content=result)

    return GenerateResponse(
        content=result["content"],
        explanation=result.get("explanation"),
        usage=result["usage"],
        rag_info=result.get("rag_info", {}),
    )
