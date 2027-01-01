from typing import Any, Literal

from pydantic import BaseModel, Field


class InspectionAction(BaseModel):
    actionId: str
    adminId: int
    type: Literal["REINDEX"]
    status: Literal["NO_ACTION", "PENDING", "EXECUTING", "SUCCEEDED", "FAILED", "UNKNOWN", "CANCELLED", "EXPIRED"]
    message: str
    preview: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    createdAt: str
    expiresAt: str
    startedAt: str = ""
    attempted: bool = False
