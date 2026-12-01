import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class KnowledgeEntityBase(BaseModel):
    canonical_name: str
    category: str
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    source_id: int | None = None
    source_url: str | None = None
    source_type: str = "official_microsoft"
    ps_edition: str = "Desktop,Core"
    min_ps_version: str | None = None
    module_name: str | None = None
    trust_level: float = 1.0
    confidence_score: float = 1.0
    structured_details: dict[str, Any] = Field(default_factory=dict)


class KnowledgeEntityCreate(KnowledgeEntityBase):
    pass


class KnowledgeEntityUpdate(BaseModel):
    description: str | None = None
    tags: list[str] | None = None
    ps_edition: str | None = None
    min_ps_version: str | None = None
    module_name: str | None = None
    trust_level: float | None = None
    confidence_score: float | None = None
    structured_details: dict[str, Any] | None = None


class KnowledgeRelationBase(BaseModel):
    from_entity_id: int
    to_entity_id: int
    relation_type: str
    description: str | None = None
    confidence: float = 1.0


class KnowledgeRelationCreate(KnowledgeRelationBase):
    pass


class KnowledgeRelationResponse(KnowledgeRelationBase):
    id: int
    created_at: datetime.datetime
    target_canonical_name: str | None = None
    target_category: str | None = None

    model_config = ConfigDict(from_attributes=True)


class KnowledgeEntityResponse(KnowledgeEntityBase):
    id: int
    content_hash: str | None = None
    date_indexed: datetime.datetime
    date_updated: datetime.datetime
    outgoing_relations: list[KnowledgeRelationResponse] = Field(default_factory=list)
    incoming_relations: list[KnowledgeRelationResponse] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class KnowledgeSourceBase(BaseModel):
    name: str
    source_type: str
    url: str | None = None
    trust_level: float = 1.0
    is_active: bool = True
    auto_refresh: bool = False
    refresh_frequency_hours: int = 168


class KnowledgeSourceCreate(KnowledgeSourceBase):
    pass


class KnowledgeSourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    source_type: str | None = Field(default=None, min_length=1)
    url: str | None = None
    trust_level: float | None = Field(default=None, ge=0, le=1)
    is_active: bool | None = None
    auto_refresh: bool | None = None
    refresh_frequency_hours: int | None = Field(default=None, gt=0)

    @field_validator("name", "source_type", "trust_level", "is_active", "auto_refresh", "refresh_frequency_hours")
    @classmethod
    def reject_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("Field cannot be explicitly null")
        return value


class KnowledgeSourceResponse(KnowledgeSourceBase):
    id: int
    last_crawled_at: datetime.datetime | None = None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    entity_count: int = 0

    model_config = ConfigDict(from_attributes=True)


class KnowledgeSearchQuery(BaseModel):
    query: str
    category: str | None = None
    module_name: str | None = None
    min_trust_level: float = 0.0
    limit: int = 20


class KnowledgeSearchResult(BaseModel):
    entity: KnowledgeEntityResponse
    relevance_score: float
    matched_by: str  # "vector", "exact", "keyword"


class KnowledgeEvidence(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    source: str = Field(min_length=1, max_length=500)
    reference: str = Field(min_length=1, max_length=1000)


class KnowledgeFactCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    entity_id: int = Field(gt=0)
    project_id: int | None = Field(default=None, gt=0)
    parameter_name: str | None = Field(default=None, min_length=1, max_length=255)
    meaning: str = Field(min_length=1, max_length=4000)
    value_type: Literal["unknown", "boolean", "string", "integer", "number", "identity", "object"]
    cardinality: Literal["unknown", "one", "many"]
    product: str | None = Field(default=None, min_length=1, max_length=255)
    product_version: str | None = Field(default=None, min_length=1, max_length=255)
    module_name: str | None = Field(default=None, min_length=1, max_length=255)
    evidence: list[KnowledgeEvidence] = Field(default_factory=list, max_length=20)
    kind: Literal["fact", "correction", "experience"] = "fact"
    prior_decision: str | None = Field(default=None, min_length=1, max_length=4000)
    test_reference: str | None = Field(default=None, min_length=1, max_length=1000)
    snippet_version_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_version_scope(self) -> "KnowledgeFactCreate":
        if self.product_version and not self.product:
            raise ValueError("A product is required when a product version is specified")
        if self.kind == "correction" and not self.prior_decision:
            raise ValueError("A correction requires the prior decision")
        if self.kind == "experience" and (not self.project_id or not self.snippet_version_id):
            raise ValueError("An experience requires a project and snippet version")
        return self


class KnowledgeFactReview(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    status: Literal["reviewed", "rejected"]
    note: str = Field(min_length=1, max_length=4000)
    feedback_correction: KnowledgeFactCreate | None = None


class KnowledgeFactResponse(BaseModel):
    id: int
    entity_id: int | None
    owner_id: int
    project_id: int | None
    parameter_name: str | None
    meaning: str
    value_type: Literal["unknown", "boolean", "string", "integer", "number", "identity", "object"]
    cardinality: Literal["unknown", "one", "many"]
    product: str | None
    product_version: str | None
    module_name: str | None
    evidence: list[KnowledgeEvidence]
    kind: Literal["fact", "correction", "experience"]
    prior_decision: str | None
    test_reference: str | None
    snippet_version_id: int | None
    review_status: Literal["candidate", "reviewed", "rejected"]
    review_note: str | None = None
    reviewed_at: datetime.datetime | None = None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    model_config = ConfigDict(from_attributes=True)


class RepositoryHealthMetrics(BaseModel):
    total_entities: int
    total_sources: int
    total_relations: int
    total_modules: int
    total_cmdlets: int
    total_snippets: int
    knowledge_coverage_score: float  # Percentage rating
    documentation_coverage_score: float
    repository_freshness_score: float
    source_quality_score: float
    knowledge_utilization_score: float
    categories_breakdown: dict[str, int]
    weak_areas: list[str]
    learning_recommendations: list[str]
