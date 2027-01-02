from typing import Any, Literal

from pydantic import BaseModel, Field


class AfterSaleAnalysis(BaseModel):
    reasonCategory: Literal[
        "NO_LONGER_NEEDED", "QUALITY_ISSUE", "WRONG_OR_MISSING_ITEM",
        "DAMAGED", "LOGISTICS", "PRICE_DISPUTE", "OTHER",
    ]
    consistency: Literal["CONSISTENT", "CONFLICT", "UNKNOWN"]
    clarity: Literal["CLEAR", "UNCLEAR"]
    riskFlags: list[str] = Field(default_factory=list, max_length=20)
    suggestedDecision: Literal["APPROVE", "REJECT", "MANUAL"]
    summary: str = Field(min_length=1, max_length=200)
    evidenceRefs: list[str] = Field(default_factory=list, max_length=20)


class AfterSaleCritic(BaseModel):
    verdict: Literal["PASS", "REVISE", "MANUAL"]
    issues: list[str] = Field(default_factory=list, max_length=20)
    summaryQuality: Literal["GOOD", "POOR"]
    rationale: str = Field(min_length=1, max_length=300)


class AfterSaleReview(BaseModel):
    reviewId: str
    adminId: int
    afterSaleId: int
    afterSaleNo: str
    afterSaleVersion: int
    mode: Literal["REVIEW_ONLY", "AUTO", "DISABLED"]
    status: Literal[
        "ANALYZING", "DECIDED", "WAITING_ADMIN", "EXECUTING", "SUCCEEDED",
        "FAILED", "UNKNOWN", "CANCELLED", "EXPIRED", "NO_ACTION",
    ]
    decision: Literal["APPROVE", "REJECT", "MANUAL", "NONE"]
    summary: str
    facts: dict[str, Any] = Field(default_factory=dict)
    analysis: dict[str, Any] = Field(default_factory=dict)
    critic: dict[str, Any] = Field(default_factory=dict)
    rules: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    reviewRound: int = 0
    createdAt: str
    expiresAt: str
    startedAt: str = ""
    message: str = ""
    attempted: bool = False
