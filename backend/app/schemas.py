"""Structured agent inputs/outputs and the LangGraph state."""
from operator import add
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


class Conflict(RuntimeError):
    """The request does not fit the current state of a run."""


class Finding(BaseModel):
    """A conclusion. It cannot exist without at least one stored evidence record."""
    statement: str
    evidence_ids: list[str] = Field(min_length=1)
    severity: Literal["info", "low", "medium", "high", "critical"] = "info"


class AgentReport(BaseModel):
    agent: str
    summary: str
    narrative_mode: Literal["llm", "rules"]
    narrative_note: str = ""
    findings: list[Finding] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    uncertainty: str
    limitations: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


class WorkflowState(BaseModel):
    run_id: str
    issue: bool | None = None
    target_team_ids: list[int] = Field(default_factory=list)
    monitoring: AgentReport | None = None
    skills: AgentReport | None = None
    productivity: AgentReport | None = None
    forecast: AgentReport | None = None
    optimisation: AgentReport | None = None
    risk: AgentReport | None = None
    learning: AgentReport | None = None
    plan_ids: dict[str, str] = Field(default_factory=dict)      # kind -> newest plan id
    valid: dict[str, bool] = Field(default_factory=dict)
    enforce: dict[str, list[str]] = Field(default_factory=dict)  # feedback from risk to optimiser
    limits: dict[str, Any] = Field(default_factory=dict)         # feedback from the manager
    plan_round: int = 0
    approval_round: int = 0
    request_id: str | None = None
    decision_id: str | None = None
    decision: Literal["approve", "reject", "modify"] | None = None
    approved_plan_id: str | None = None
    execution_attempt: int = 0
    execution: dict[str, Any] | None = None
    verified: bool | None = None
    evidence_ids: Annotated[list[str], add] = Field(default_factory=list)
