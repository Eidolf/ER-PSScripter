from typing import Any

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
