"""Integration tests for FastAPI endpoints using a temporary SQLite database."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import clear_engine_cache
from backend.main import app


class TestFastApiEndpoints(unittest.TestCase):
  def setUp(self) -> None:
    self._tmp_dir = tempfile.TemporaryDirectory()
    db_file = Path(self._tmp_dir.name) / "api_test.db"
    clear_engine_cache()
    get_settings.cache_clear()
    self._env_patch = patch.dict(
        os.environ,
        {
            "DB_DIALECT": "sqlite",
            "SQLITE_DB_PATH": str(db_file),
            "GEMINI_API_KEY": "your_gemini_api_key",
            "ALLOW_WRITE_QUERIES": "false",
        },
    )
    self._env_patch.start()
    self._client_cm = TestClient(app)
    self.client = self._client_cm.__enter__()

  def tearDown(self) -> None:
    self._client_cm.__exit__(None, None, None)
    self._env_patch.stop()
    clear_engine_cache()
    get_settings.cache_clear()
    self._tmp_dir.cleanup()

  def test_health_and_schema_endpoints(self) -> None:
    health = self.client.get("/health")
    self.assertEqual(health.status_code, 200)
    data = health.json()
    self.assertEqual(data["status"], "ok")
    self.assertTrue(data["database"]["connected"])
    self.assertEqual(data["database"]["dialect"], "sqlite")

    dbs = self.client.get("/databases")
    self.assertEqual(dbs.status_code, 200)
    db_name = dbs.json()["databases"][0]

    tables = self.client.get(f"/tables/{db_name}")
    self.assertEqual(tables.status_code, 200)
    table_names = set(tables.json()["tables"])
    self.assertTrue(
        {"customers", "orders", "products", "order_items"}.issubset(table_names)
    )

    cols = self.client.get(f"/columns/{db_name}/customers")
    self.assertEqual(cols.status_code, 200)
    col_names = [c["Field"] for c in cols.json()["columns"]]
    self.assertIn("customer_id", col_names)
    self.assertIn("full_name", col_names)

  def test_execute_sql_endpoint_and_safety_guard(self) -> None:
    ok_resp = self.client.post(
        "/execute-sql",
        json={"query": "SELECT full_name, city FROM customers ORDER BY customer_id"},
    )
    self.assertEqual(ok_resp.status_code, 200)
    payload = ok_resp.json()
    self.assertEqual(payload["row_count"], 5)
    self.assertEqual(payload["results"][0]["full_name"], "Aarav Sharma")

    blocked = self.client.post(
        "/execute-sql",
        json={"query": "DELETE FROM customers WHERE customer_id = 1"},
    )
    self.assertEqual(blocked.status_code, 400)

  def test_generate_sql_requires_valid_gemini_key(self) -> None:
    resp = self.client.post(
        "/generate-sql",
        json={"query": "List top 3 customers by order total"},
    )
    self.assertEqual(resp.status_code, 400)
    self.assertIn("GEMINI_API_KEY", resp.json()["detail"])


if __name__ == "__main__":
  unittest.main()
