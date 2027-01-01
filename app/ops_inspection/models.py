from typing import Any, Literal

from pydantic import BaseModel, Field


class Finding(BaseModel):
    id: str
    type: str
    severity: Literal["INFO", "WARNING", "CRITICAL"]
    title: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommendation: str


class SourceReport(BaseModel):
    source: str
    status: Literal["SUCCESS", "FAILED"]
    error: str | None = None
    findings: list[Finding] = Field(default_factory=list)


class InspectionReport(BaseModel):
    status: Literal["SUCCESS", "PARTIAL", "FAILED"]
    riskLevel: Literal["NONE", "INFO", "WARNING", "CRITICAL"]
    generatedAt: str
    requestedBy: int
    summary: str | None = None
    sources: list[SourceReport]
