from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class EventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    revision: StrictInt = Field(gt=0)
    operation: Literal["upsert", "withdraw"]
    supplier: str | None = None
    visibility: Literal["operations", "finance"] | None = None
    excerpt: str | None = None

    @model_validator(mode="after")
    def validate_operation_fields(self) -> "EventRequest":
        if not self.event_id.strip() or not self.document_id.strip():
            raise ValueError("event_id and document_id must be non-blank")
        if self.operation == "upsert":
            if not self.supplier or not self.supplier.strip() or self.visibility is None or self.excerpt is None:
                raise ValueError("upsert requires supplier, visibility, and excerpt")
        elif any(v is not None for v in (self.supplier, self.visibility, self.excerpt)):
            raise ValueError("withdraw must omit supplier, visibility, and excerpt")
        return self


class EventResponse(BaseModel):
    status: Literal["applied", "stale", "retry", "duplicate_revision"]


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier: str = Field(min_length=1)
    question: str

    @model_validator(mode="after")
    def validate_fields(self) -> "AnswerRequest":
        if not self.supplier.strip():
            raise ValueError("supplier must be non-blank")
        if self.question.strip().lower() != "what are the payment terms?":
            raise ValueError("unsupported question")
        return self


class Citation(BaseModel):
    document_id: str
    revision: int
    line: str


class AnswerResponse(BaseModel):
    status: Literal["answered", "insufficient_evidence", "conflicting_evidence"]
    net_days: int | None = None
    citations: list[Citation]
