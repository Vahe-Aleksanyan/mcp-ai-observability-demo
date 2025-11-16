"""Data models for incidents and RCA."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Any

from pydantic import BaseModel, field_validator


@dataclass
class IncidentStats:
    signature: str
    service: str
    route: str
    level: str

    # sliding window of timestamps (seconds) for this error signature
    events: Deque[float]
    # last known metadata / example
    last_msg: str
    last_trace_id: str
    env: str
    version: str

    # derived fields
    count_1m: int = 0
    count_5m: int = 0
    severity: str = "none"
    score: float = 0.0
    first_seen: float = 0.0
    last_seen: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict, handling Deque serialization."""
        d = {
            "signature": self.signature,
            "service": self.service,
            "route": self.route,
            "level": self.level,
            "last_msg": self.last_msg,
            "last_trace_id": self.last_trace_id,
            "env": self.env,
            "version": self.version,
            "count_1m": self.count_1m,
            "count_5m": self.count_5m,
            "severity": self.severity,
            "score": self.score,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "event_count": len(self.events),
        }
        return d


class RCAResult(BaseModel):
    root_cause: str
    impact: str
    suggested_checks: List[str]
    remediation_steps: List[str]
    confidence: float
    raw_explanation: str


class RCAEvalInput(BaseModel):
    signature: str
    rca_id: Optional[str] = None  # reserved for future use
    helpfulness: int  # 1–5
    correctness: int  # 1–5
    notes: Optional[str] = None
    
    @field_validator('helpfulness', 'correctness')
    @classmethod
    def validate_rating(cls, v: int) -> int:
        """Validate helpfulness and correctness are in range 1-5."""
        if v < 1 or v > 5:
            raise ValueError("Rating must be between 1 and 5")
        return v


class RCAEvalRecord(BaseModel):
    timestamp: float
    signature: str
    severity: str
    service: str
    route: str
    helpfulness: int
    correctness: int
    notes: Optional[str]
    incident_snapshot: Dict[str, Any]
    rca_snapshot: Dict[str, Any]

