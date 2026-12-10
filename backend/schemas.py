"""Pydantic request and response schemas for the FastAPI backend."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GenerateSQLRequest(BaseModel):
  """Request payload for natural-language-to-SQL generation."""

  query: str = Field(..., min_length=1, description="Natural language query")
  database: str | None = Field(
      default=None,
      description="Optional target database name to scope schema discovery",
  )
  validate_with_db: bool = Field(
      default=True,
      description=(
          "Whether the agent should verify the SQL via EXPLAIN and self-correct"
          " on errors"
      ),
  )


class ExecuteSQLRequest(BaseModel):
  """Request payload for executing a SQL query."""

  query: str = Field(..., min_length=1, description="SQL query to execute")


class AgentQueryRequest(BaseModel):
  """End-to-end agentic request: generate, validate, self-correct, and execute."""

  query: str = Field(..., min_length=1, description="Natural language query")
  database: str | None = Field(
      default=None,
      description="Optional target database name",
  )
  execute: bool = Field(
      default=True,
      description="Whether to execute the generated SQL query after validation",
  )


class AgentStep(BaseModel):
  """Represents a single reasoning/execution step taken by the SQL agent."""

  step: int
  action: str
  status: str
  detail: str


class GenerateSQLResponse(BaseModel):
  """Response payload containing generated SQL and agent reasoning trace."""

  sql_query: str
  explanation: str
  dialect: str
  model: str
  warnings: list[str] = Field(default_factory=list)
  agent_steps: list[AgentStep] = Field(default_factory=list)


class ExecuteSQLResponse(BaseModel):
  """Response payload for SQL execution results and optimization advice."""

  sql_query: str
  results: list[dict[str, Any]] = Field(default_factory=list)
  columns: list[str] = Field(default_factory=list)
  row_count: int = 0
  execution_time_ms: float = 0.0
  explain_plan: list[dict[str, Any]] = Field(default_factory=list)
  optimization_tips: str = ""
  message: str | None = None


class AgentQueryResponse(BaseModel):
  """Combined response for end-to-end agentic SQL generation and execution."""

  sql_query: str
  explanation: str
  dialect: str
  model: str
  warnings: list[str] = Field(default_factory=list)
  agent_steps: list[AgentStep] = Field(default_factory=list)
  execution: ExecuteSQLResponse | None = None
