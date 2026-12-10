"""Unit tests for SQL agent validation, self-correction, and plan analysis."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from backend.agent import (
    analyze_query_plan,
    check_read_only_policy,
    clean_sql_output,
    execute_sql_query,
    generate_sql_with_agent,
    validate_sql_syntax,
)
from backend.config import Settings
from backend.database import clear_engine_cache


class StubGeminiClient:
  """Deterministic mock LLM client for testing multi-step agent self-correction."""

  def __init__(self, responses: list[dict[str, str]]) -> None:
    self._responses = list(responses)
    self.calls: list[tuple[str, str]] = []

  def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, str]:
    self.calls.append((system_prompt, user_prompt))
    return self._responses.pop(0)


def _sqlite_settings(tmp_path: Path, allow_write: bool = False) -> Settings:
  return Settings(
      gemini_api_key="test-key",
      gemini_model="gemini-2.5-flash",
      db_dialect="sqlite",
      sqlite_db_path=str(tmp_path / "test.db"),
      db_host="localhost",
      db_port="3306",
      db_user="root",
      db_password="",
      db_name="",
      database_url_override="",
      allow_write_queries=allow_write,
      max_agent_retries=2,
      max_schema_tables=10,
      max_columns_per_table=15,
      max_result_rows=100,
      app_env="test",
      debug=False,
      backend_host="127.0.0.1",
      backend_port=8000,
      cors_origins=("http://localhost:8501",),
  )


class TestSqlAgent(unittest.TestCase):
  def tearDown(self) -> None:
    clear_engine_cache()

  def test_clean_sql_output_strips_markdown_and_semicolon(self) -> None:
    raw = "```sql\nSELECT full_name FROM customers;\n```"
    self.assertEqual(clean_sql_output(raw), "SELECT full_name FROM customers")

  def test_validate_sql_syntax_rejects_multiple_statements(self) -> None:
    ok, err = validate_sql_syntax("SELECT 1; DROP TABLE customers;")
    self.assertFalse(ok)
    self.assertIn("single SQL statement", err or "")

  def test_read_only_policy_blocks_mutations(self) -> None:
    ok, err = check_read_only_policy(
        "DELETE FROM customers WHERE customer_id = 1", allow_write_queries=False
    )
    self.assertFalse(ok)
    self.assertIn("read-only", err or "")

  def test_agent_self_corrects_bad_column_via_explain(self) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
      try:
        cfg = _sqlite_settings(Path(tmp_dir))
        stub = StubGeminiClient([
            {
                "sql_query": "SELECT nonexistent_col FROM customers",
                "explanation": "Initial draft using wrong column.",
            },
            {
                "sql_query": (
                    "SELECT full_name, country FROM customers ORDER BY"
                    " full_name"
                ),
                "explanation": "Corrected column names using schema.",
            },
        ])

        result = generate_sql_with_agent(
            nl_query="List customer names and countries",
            validate_with_db=True,
            llm_client=stub,
            settings=cfg,
        )

        self.assertEqual(
            result.sql_query,
            "SELECT full_name, country FROM customers ORDER BY full_name",
        )
        self.assertEqual(len(stub.calls), 2)
        self.assertTrue(
            any(step.status == "retry" for step in result.agent_steps)
        )
        self.assertEqual(result.agent_steps[-1].status, "success")
      finally:
        clear_engine_cache()

  def test_execute_sql_query_returns_rows_and_tips(self) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
      try:
        cfg = _sqlite_settings(Path(tmp_dir))
        exec_resp = execute_sql_query(
            "SELECT country, COUNT(*) AS customer_count FROM customers GROUP BY"
            " country",
            settings=cfg,
        )
        self.assertGreaterEqual(exec_resp.row_count, 1)
        self.assertIn("country", exec_resp.columns)
        self.assertGreaterEqual(exec_resp.execution_time_ms, 0)
        self.assertTrue(exec_resp.optimization_tips)
      finally:
        clear_engine_cache()

  def test_execute_sql_query_blocks_drop_in_read_only_mode(self) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
      try:
        cfg = _sqlite_settings(Path(tmp_dir), allow_write=False)
        with self.assertRaisesRegex(ValueError, "read-only"):
          execute_sql_query("DROP TABLE customers", settings=cfg)
      finally:
        clear_engine_cache()

  def test_analyze_query_plan_detects_sqlite_scan(self) -> None:
    tips = analyze_query_plan(
        [{"id": 2, "detail": "SCAN customers"}], dialect="sqlite"
    )
    self.assertIn("Full table scan", tips)


if __name__ == "__main__":
  unittest.main()
