import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class GenerateRequest(BaseModel):
    prompt: str
    snippet_ids: list[int] = []
    project_id: int | None = Field(default=None, gt=0)
    product: str | None = Field(default=None, min_length=1, max_length=255)
    product_version: str | None = Field(default=None, min_length=1, max_length=255)
    module_name: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def validate_version_scope(self) -> "GenerateRequest":
        if self.product_version and not self.product:
            raise ValueError("A product is required when a product version is specified")
        return self


class GenerateResponse(BaseModel):
    content: str
    explanation: str | None = None
    usage: dict[str, int] = {}
    rag_info: dict[str, Any] = {}
    generation_id: UUID
    generation_proof: str


class GenerationFeedbackCreate(BaseModel):
    generation_id: UUID
    generation_proof: str = Field(min_length=129, max_length=129)
    outcome: Literal["usable", "corrected"]
    project_id: int | None = Field(default=None, gt=0)
    category: Literal[
        "hallucination", "wrong_property", "wrong_type", "wrong_api", "wrong_ui", "wrong_logic", "other"
    ] | None = None
    reason: str | None = Field(default=None, max_length=1000)
    generated_code: str | None = Field(default=None, max_length=50000)
    corrected_code: str | None = Field(default=None, max_length=50000)

    @model_validator(mode="after")
    def validate_feedback(self) -> "GenerationFeedbackCreate":
        if (self.generated_code is None) != (self.corrected_code is None):
            raise ValueError("Both code snapshots are required for a diff")
        if self.outcome == "usable" and any(
            value is not None for value in (self.category, self.reason, self.generated_code, self.corrected_code)
        ):
            raise ValueError("Correction details are only valid for corrected feedback")
        return self


class GenerationFeedbackResponse(BaseModel):
    id: int
    generation_id: UUID
    owner_id: int
    project_id: int | None
    candidate_id: int | None
    outcome: Literal["usable", "corrected"]
    category: str | None
    reason: str | None
    diff: str | None
    created_at: datetime.datetime

    model_config = {"from_attributes": True}
