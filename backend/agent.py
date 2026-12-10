"""Agentic SQL query generator, validator, self-corrector, and optimizer powered by Gemini."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import json
import logging
import re
import time
from typing import Any, Protocol

import httpx
import sqlparse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.config import Settings, get_settings
from backend.database import get_engine, get_schema_context
from backend.schemas import (
    AgentQueryResponse,
    AgentStep,
    ExecuteSQLResponse,
    GenerateSQLResponse,
)

logger = logging.getLogger(__name__)

_READ_ONLY_KEYWORDS = {"SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"}
_MUTATING_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE|ATTACH|DETACH|MERGE|CALL)\b",
    re.IGNORECASE,
)


class LLMClient(Protocol):
  """Minimal protocol for Gemini LLM clients (enables clean unit-test mocking)."""

  def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
    """Generates a JSON dictionary from system + user prompts."""


class GeminiClient:
  """Google Gemini client using the official `google-genai` SDK with REST fallback."""

  def __init__(self, api_key: str, model: str) -> None:
    if not api_key or api_key.startswith("your_"):
      raise RuntimeError(
          "GEMINI_API_KEY is not configured. Set a valid key in .env "
          "(get one from https://aistudio.google.com/apikey)."
      )
    self.api_key = api_key
    self.model = model

  def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
    try:
      from google import genai
      from google.genai import types

      client = genai.Client(api_key=self.api_key)
      response = client.models.generate_content(
          model=self.model,
          contents=user_prompt,
          config=types.GenerateContentConfig(
              system_instruction=system_prompt,
              temperature=0.0,
              response_mime_type="application/json",
          ),
      )
      raw_text = response.text or ""
      return _parse_llm_json(raw_text)
    except (ImportError, OSError) as exc:
      # Fallback when Windows Application Control blocks cryptography._rust DLLs
      logger.warning(
          "google-genai SDK import blocked (%s); falling back to Gemini REST API.",
          exc,
      )
      return self._generate_via_rest(system_prompt, user_prompt)

  def _generate_via_rest(
      self, system_prompt: str, user_prompt: str
  ) -> dict[str, Any]:
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{self.model}:generateContent"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }
    with httpx.Client(timeout=45.0) as client:
      resp = client.post(url, params={"key": self.api_key}, json=payload)
      if resp.status_code >= 400:
        raise RuntimeError(
            f"Gemini API error ({resp.status_code}): {resp.text}"
        )
      data = resp.json()

    candidates = data.get("candidates", [])
    if not candidates:
      raise RuntimeError(f"Gemini returned no candidates: {data}")
    parts = candidates[0].get("content", {}).get("parts", [])
    raw_text = "".join(part.get("text", "") for part in parts)
    return _parse_llm_json(raw_text)


def _parse_llm_json(raw_text: str) -> dict[str, Any]:
  """Parses JSON from Gemini output, falling back gracefully to raw SQL extraction."""
  cleaned = re.sub(
      r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE
  ).strip()
  try:
    parsed = json.loads(cleaned)
    if isinstance(parsed, dict):
      return parsed
  except json.JSONDecodeError:
    pass
  return {"sql_query": clean_sql_output(raw_text), "explanation": ""}


def clean_sql_output(response_text: str) -> str:
  """Removes markdown fences and extracts a clean SQL statement."""
  cleaned = re.sub(
      r"```sql\s*|```", "", response_text, flags=re.IGNORECASE
  ).strip()
  match = re.search(
      r"(SELECT|WITH|SHOW|DESCRIBE|DESC|EXPLAIN|INSERT|UPDATE|DELETE)\b.*",
      cleaned,
      re.IGNORECASE | re.DOTALL,
  )
  sql = match.group(0).strip() if match else cleaned
  return sql.rstrip(";").strip()


def validate_sql_syntax(sql_query: str) -> tuple[bool, str | None]:
  """Validates that the SQL is a single non-empty syntactically valid statement."""
  if not sql_query or not sql_query.strip():
    return False, "SQL query is empty."

  statements = [s for s in sqlparse.parse(sql_query) if s.tokens and str(s).strip()]
  if len(statements) != 1:
    return False, "Only a single SQL statement is allowed per request."

  stmt = statements[0]
  stmt_type = stmt.get_type()
  if stmt_type == "UNKNOWN":
    first_token = next(
        (t.value.upper() for t in stmt.flatten() if not t.is_whitespace), ""
    )
    if first_token not in _READ_ONLY_KEYWORDS:
      return False, "Invalid or unrecognized SQL statement."
  return True, None


def check_read_only_policy(
    sql_query: str, allow_write_queries: bool
) -> tuple[bool, str | None]:
  """Enforces read-only SQL execution unless ALLOW_WRITE_QUERIES is enabled."""
  if allow_write_queries:
    return True, None

  parsed = sqlparse.parse(sql_query)
  if not parsed:
    return False, "Unable to parse SQL statement."

  first_token = next(
      (t.value.upper() for t in parsed[0].flatten() if not t.is_whitespace), ""
  )
  if first_token not in _READ_ONLY_KEYWORDS:
    return (
        False,
        f"Blocked '{first_token}' query: read-only mode is active"
        " (ALLOW_WRITE_QUERIES=false).",
    )
  if _MUTATING_KEYWORDS.search(sql_query):
    return (
        False,
        "Blocked potentially mutating SQL keyword while read-only mode is"
        " active.",
    )
  return True, None


def _serialize_cell(value: Any) -> Any:
  if isinstance(value, Decimal):
    return float(value)
  if isinstance(value, (datetime, date)):
    return value.isoformat()
  if isinstance(value, bytes):
    return value.decode("utf-8", errors="replace")
  return value


def _explain_sql(sql_query: str, cfg: Settings) -> tuple[list[dict[str, Any]], str | None]:
  """Runs EXPLAIN / EXPLAIN QUERY PLAN to verify query validity and gather plan rows."""
  engine = get_engine(cfg)
  explain_prefix = (
      "EXPLAIN QUERY PLAN" if cfg.effective_dialect == "sqlite" else "EXPLAIN"
  )
  try:
    with engine.connect() as conn:
      rows = conn.execute(text(f"{explain_prefix} {sql_query}")).fetchall()
    plan = [
        {k: _serialize_cell(v) for k, v in dict(row._mapping).items()}
        for row in rows
    ]
    return plan, None
  except SQLAlchemyError as exc:
    return [], str(exc)


def analyze_query_plan(
    explain_plan: list[dict[str, Any]], dialect: str
) -> str:
  """Inspects EXPLAIN output and returns actionable index/optimization advice."""
  if not explain_plan:
    return "Execution plan unavailable for this statement."

  tips: list[str] = []
  if dialect == "sqlite":
    for row in explain_plan:
      detail = str(row.get("detail", ""))
      if detail.startswith("SCAN ") and "INDEX" not in detail.upper():
        tips.append(
            f"Full table scan detected ({detail}). Consider adding an index on"
            " filtered or joined columns."
        )
      elif "USE TEMP B-TREE" in detail.upper():
        tips.append(
            f"Temporary B-Tree sort/grouping ({detail}). An index matching the"
            " ORDER BY / GROUP BY columns may improve speed."
        )
  else:
    for row in explain_plan:
      scan_type = str(row.get("type", ""))
      table = row.get("table", "unknown")
      extra = str(row.get("Extra", ""))
      if scan_type == "ALL" and row.get("possible_keys") is None:
        tips.append(
            f"Full table scan on '{table}'. Consider indexing columns used in"
            " WHERE/JOIN conditions."
        )
      if "Using filesort" in extra or "Using temporary" in extra:
        tips.append(
            f"Table '{table}' triggers '{extra}'. Consider a composite index"
            " covering filter and sort columns."
        )

  return (
      "\n".join(dict.fromkeys(tips))
      if tips
      else "Query execution plan looks optimal."
  )


def _build_system_prompt(dialect: str, allow_write_queries: bool) -> str:
  access_rule = (
      "You may generate read or write SQL queries when requested."
      if allow_write_queries
      else "Only generate read-only queries (SELECT / WITH / SHOW / EXPLAIN)."
  )
  dialect_rules = (
      "Target dialect is SQLite. Do NOT prefix table names with a database"
      " name (use `customers`, not `sample_ecommerce.customers`)."
      if dialect == "sqlite"
      else "Target dialect is MySQL. Use proper JOINs, backticks only if needed,"
      " and qualify tables with database_name.table_name when multiple"
      " databases are present."
  )
  return (
      "You are an expert SQL engineer agent. "
      f"{dialect_rules} {access_rule} "
      "Respond strictly in JSON with two string fields: "
      '{"sql_query": "<valid SQL>", "explanation": "<1-2 sentence summary>"}.'
  )


def generate_sql_with_agent(
    nl_query: str,
    database: str | None = None,
    validate_with_db: bool = True,
    llm_client: LLMClient | None = None,
    settings: Settings | None = None,
) -> GenerateSQLResponse:
  """Runs the multi-step agentic NL-to-SQL workflow with self-correction."""
  cfg = settings or get_settings()
  dialect = cfg.effective_dialect
  steps: list[AgentStep] = []
  warnings: list[str] = []

  # Step 1: Schema Discovery
  schema = get_schema_context(target_database=database, settings=cfg)
  total_tables = sum(len(tables) for tables in schema.values())
  steps.append(
      AgentStep(
          step=1,
          action="Schema Discovery",
          status="success",
          detail=(
              f"Loaded {total_tables} table(s) across {len(schema)} {dialect}"
              " database(s)."
          ),
      )
  )

  client = llm_client or GeminiClient(
      api_key=cfg.gemini_api_key, model=cfg.gemini_model
  )
  system_prompt = _build_system_prompt(dialect, cfg.allow_write_queries)

  user_prompt = (
      f"Database Schema:\n{json.dumps(schema, indent=2)}\n\n"
      f"Natural Language Request:\n{nl_query}\n\n"
      "Generate an optimized SQL query answering this request."
  )

  # Step 2 + Self-Correction Loop
  sql_query = ""
  explanation = ""
  max_attempts = 1 + (cfg.max_agent_retries if validate_with_db else 0)

  for attempt in range(1, max_attempts + 1):
    llm_output = client.generate_json(system_prompt, user_prompt)
    sql_query = clean_sql_output(str(llm_output.get("sql_query", "")))
    explanation = str(llm_output.get("explanation", "")).strip()

    steps.append(
        AgentStep(
            step=len(steps) + 1,
            action=f"Gemini SQL Synthesis (Attempt {attempt})",
            status="success" if sql_query else "failed",
            detail=explanation or "Generated candidate SQL query.",
        )
    )

    # Syntax & Read-Only Guardrail Check
    is_valid, syntax_err = validate_sql_syntax(sql_query)
    if not is_valid:
      steps.append(
          AgentStep(
              step=len(steps) + 1,
              action="Syntax Validation",
              status="retry" if attempt < max_attempts else "failed",
              detail=syntax_err or "Invalid SQL syntax.",
          )
      )
      if attempt < max_attempts:
        user_prompt = (
            f"Previous SQL failed syntax validation:\nSQL: {sql_query}\n"
            f"Error: {syntax_err}\nSchema:\n{json.dumps(schema, indent=2)}\n"
            f"Original Request: {nl_query}\nFix the SQL query."
        )
        continue
      raise ValueError(syntax_err or "Generated SQL failed syntax validation.")

    is_allowed, policy_err = check_read_only_policy(
        sql_query, cfg.allow_write_queries
    )
    if not is_allowed:
      steps.append(
          AgentStep(
              step=len(steps) + 1,
              action="Safety Policy Check",
              status="failed",
              detail=policy_err or "Blocked by safety policy.",
          )
      )
      raise ValueError(policy_err or "Blocked by read-only safety policy.")

    if not validate_with_db:
      break

    # Dry-run EXPLAIN against live DB to catch unknown columns/tables early
    _, explain_err = _explain_sql(sql_query, cfg)
    if explain_err is None:
      steps.append(
          AgentStep(
              step=len(steps) + 1,
              action="Database EXPLAIN Verification",
              status="success",
              detail="Verified query against database schema and planner.",
          )
      )
      break

    steps.append(
        AgentStep(
            step=len(steps) + 1,
            action="Database EXPLAIN Verification",
            status="retry" if attempt < max_attempts else "failed",
            detail=explain_err,
        )
    )
    if attempt < max_attempts:
      user_prompt = (
          f"Your previous SQL query failed database validation:\n"
          f"SQL: {sql_query}\nDatabase Error: {explain_err}\n\n"
          f"Schema:\n{json.dumps(schema, indent=2)}\n"
          f"Original Request: {nl_query}\n"
          "Correct the table/column names or syntax and return valid JSON."
      )
    else:
      warnings.append(
          f"Query could not be verified via EXPLAIN: {explain_err}"
      )

  return GenerateSQLResponse(
      sql_query=sql_query,
      explanation=explanation
      or "Generated SQL query from the available database schema.",
      dialect=dialect,
      model=cfg.gemini_model,
      warnings=warnings,
      agent_steps=steps,
  )


def execute_sql_query(
    sql_query: str, settings: Settings | None = None
) -> ExecuteSQLResponse:
  """Validates, executes a SQL query, and returns rows + EXPLAIN optimization tips."""
  cfg = settings or get_settings()
  cleaned_sql = clean_sql_output(sql_query)

  is_valid, syntax_err = validate_sql_syntax(cleaned_sql)
  if not is_valid:
    raise ValueError(syntax_err or "Invalid SQL query syntax.")

  is_allowed, policy_err = check_read_only_policy(
      cleaned_sql, cfg.allow_write_queries
  )
  if not is_allowed:
    raise ValueError(policy_err or "Query blocked by safety policy.")

  engine = get_engine(cfg)
  start_time = time.perf_counter()

  try:
    with engine.begin() as conn:
      result = conn.execute(text(cleaned_sql))
      if result.returns_rows:
        columns = list(result.keys())
        fetched = result.fetchmany(cfg.max_result_rows + 1)
        truncated = len(fetched) > cfg.max_result_rows
        rows_slice = fetched[: cfg.max_result_rows]
        rows = [
            {
                col: _serialize_cell(val)
                for col, val in zip(columns, row)
            }
            for row in rows_slice
        ]
        message = (
            f"Results truncated to {cfg.max_result_rows} rows."
            if truncated
            else None
        )
      else:
        columns = []
        rows = []
        message = f"Statement executed successfully ({result.rowcount} row(s) affected)."
  except SQLAlchemyError as exc:
    raise RuntimeError(f"SQL execution failed: {exc}") from exc

  elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)

  first_keyword = next(
      (
          t.value.upper()
          for t in sqlparse.parse(cleaned_sql)[0].flatten()
          if not t.is_whitespace
      ),
      "",
  )
  if first_keyword in {"SELECT", "WITH"}:
    explain_plan, explain_err = _explain_sql(cleaned_sql, cfg)
    tips = (
        analyze_query_plan(explain_plan, cfg.effective_dialect)
        if explain_err is None
        else f"Could not generate optimization tips: {explain_err}"
    )
  else:
    explain_plan = []
    tips = "EXPLAIN analysis applies to SELECT/WITH queries."

  return ExecuteSQLResponse(
      sql_query=cleaned_sql,
      results=rows,
      columns=columns,
      row_count=len(rows),
      execution_time_ms=elapsed_ms,
      explain_plan=explain_plan,
      optimization_tips=tips,
      message=message,
  )


def run_agent_pipeline(
    nl_query: str,
    database: str | None = None,
    execute: bool = True,
    llm_client: LLMClient | None = None,
    settings: Settings | None = None,
) -> AgentQueryResponse:
  """Full agentic pipeline: schema discovery -> Gemini synthesis -> EXPLAIN check -> execution."""
  cfg = settings or get_settings()
  gen_resp = generate_sql_with_agent(
      nl_query=nl_query,
      database=database,
      validate_with_db=True,
      llm_client=llm_client,
      settings=cfg,
  )

  execution_result: ExecuteSQLResponse | None = None
  steps = list(gen_resp.agent_steps)
  if execute:
    execution_result = execute_sql_query(gen_resp.sql_query, settings=cfg)
    steps.append(
        AgentStep(
            step=len(steps) + 1,
            action="SQL Execution & Plan Analysis",
            status="success",
            detail=(
                f"Returned {execution_result.row_count} row(s) in"
                f" {execution_result.execution_time_ms} ms."
            ),
        )
    )

  return AgentQueryResponse(
      sql_query=gen_resp.sql_query,
      explanation=gen_resp.explanation,
      dialect=gen_resp.dialect,
      model=gen_resp.model,
      warnings=gen_resp.warnings,
      agent_steps=steps,
      execution=execution_result,
  )
