"""Database connectivity, schema introspection, and sample SQLite seeding."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from backend.config import BASE_DIR, Settings, get_settings

logger = logging.getLogger(__name__)

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SYSTEM_DATABASES = {"information_schema", "mysql", "performance_schema", "sys"}

_engine_cache: dict[str, Engine] = {}


def validate_identifier(name: str, kind: str = "identifier") -> str:
  """Validates SQL identifiers to prevent injection in metadata queries."""
  if not name or not _IDENTIFIER_RE.match(name):
    raise ValueError(f"Invalid {kind}: {name!r}")
  return name


def _ensure_sqlite_dir(settings: Settings) -> Path:
  db_path = Path(settings.sqlite_db_path)
  if not db_path.is_absolute():
    db_path = BASE_DIR / db_path
  db_path.parent.mkdir(parents=True, exist_ok=True)
  return db_path


def seed_sample_sqlite_db(engine: Engine) -> None:
  """Seeds a sample e-commerce schema into SQLite if no tables exist."""
  inspector = inspect(engine)
  if inspector.get_table_names():
    return

  ddl_statements = [
      """
      CREATE TABLE customers (
          customer_id INTEGER PRIMARY KEY AUTOINCREMENT,
          full_name TEXT NOT NULL,
          email TEXT NOT NULL UNIQUE,
          country TEXT NOT NULL,
          city TEXT NOT NULL,
          signup_date TEXT NOT NULL
      )
      """,
      """
      CREATE TABLE products (
          product_id INTEGER PRIMARY KEY AUTOINCREMENT,
          product_name TEXT NOT NULL,
          category TEXT NOT NULL,
          unit_price REAL NOT NULL,
          stock_quantity INTEGER NOT NULL
      )
      """,
      """
      CREATE TABLE orders (
          order_id INTEGER PRIMARY KEY AUTOINCREMENT,
          customer_id INTEGER NOT NULL,
          order_date TEXT NOT NULL,
          status TEXT NOT NULL,
          total_amount REAL NOT NULL,
          FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
      )
      """,
      """
      CREATE TABLE order_items (
          order_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
          order_id INTEGER NOT NULL,
          product_id INTEGER NOT NULL,
          quantity INTEGER NOT NULL,
          line_total REAL NOT NULL,
          FOREIGN KEY (order_id) REFERENCES orders(order_id),
          FOREIGN KEY (product_id) REFERENCES products(product_id)
      )
      """,
      "CREATE INDEX idx_orders_customer_id ON orders(customer_id)",
      "CREATE INDEX idx_orders_status ON orders(status)",
      "CREATE INDEX idx_order_items_order_id ON order_items(order_id)",
      "CREATE INDEX idx_order_items_product_id ON order_items(product_id)",
  ]

  seed_statements = [
      """
      INSERT INTO customers (full_name, email, country, city, signup_date) VALUES
      ('Aarav Sharma', 'aarav@example.com', 'India', 'Bengaluru', '2025-01-12'),
      ('Maya Patel', 'maya@example.com', 'India', 'Mumbai', '2025-02-18'),
      ('Liam Carter', 'liam@example.com', 'USA', 'Austin', '2025-03-04'),
      ('Sophia Chen', 'sophia@example.com', 'Canada', 'Toronto', '2025-04-22'),
      ('Noah Williams', 'noah@example.com', 'UK', 'London', '2025-05-09')
      """,
      """
      INSERT INTO products (product_name, category, unit_price, stock_quantity) VALUES
      ('Mechanical Keyboard', 'Electronics', 129.99, 45),
      ('Wireless Mouse', 'Electronics', 59.50, 110),
      ('USB-C Hub', 'Accessories', 44.00, 85),
      ('Standing Desk Mat', 'Office', 39.99, 60),
      ('Noise Cancelling Headphones', 'Electronics', 249.00, 25)
      """,
      """
      INSERT INTO orders (customer_id, order_date, status, total_amount) VALUES
      (1, '2026-01-10', 'completed', 189.49),
      (2, '2026-01-15', 'completed', 249.00),
      (1, '2026-02-02', 'shipped', 83.99),
      (3, '2026-02-14', 'completed', 378.99),
      (4, '2026-03-01', 'pending', 59.50),
      (5, '2026-03-05', 'completed', 129.99)
      """,
      """
      INSERT INTO order_items (order_id, product_id, quantity, line_total) VALUES
      (1, 1, 1, 129.99),
      (1, 2, 1, 59.50),
      (2, 5, 1, 249.00),
      (3, 3, 1, 44.00),
      (3, 4, 1, 39.99),
      (4, 1, 1, 129.99),
      (4, 5, 1, 249.00),
      (5, 2, 1, 59.50),
      (6, 1, 1, 129.99)
      """,
  ]

  with engine.begin() as conn:
    for stmt in ddl_statements:
      conn.execute(text(stmt))
    for stmt in seed_statements:
      conn.execute(text(stmt))
  logger.info("Seeded sample SQLite e-commerce database.")


def get_engine(settings: Settings | None = None) -> Engine:
  """Returns a cached SQLAlchemy engine for the configured database."""
  cfg = settings or get_settings()
  url = cfg.sqlalchemy_url

  if url not in _engine_cache:
    if cfg.effective_dialect == "sqlite" and ":memory:" not in url:
      _ensure_sqlite_dir(cfg)
    engine = create_engine(url, echo=False, pool_pre_ping=True)
    if cfg.effective_dialect == "sqlite":
      seed_sample_sqlite_db(engine)
    _engine_cache[url] = engine
  return _engine_cache[url]


def clear_engine_cache() -> None:
  """Disposes and clears cached SQLAlchemy engines (useful for testing)."""
  for engine in _engine_cache.values():
    engine.dispose()
  _engine_cache.clear()


def check_connection(settings: Settings | None = None) -> dict[str, Any]:
  """Checks database connectivity and returns status metadata."""
  cfg = settings or get_settings()
  try:
    engine = get_engine(cfg)
    with engine.connect() as conn:
      conn.execute(text("SELECT 1"))
    return {
        "connected": True,
        "dialect": cfg.effective_dialect,
        "database": (
            Path(cfg.sqlite_db_path).stem
            if cfg.effective_dialect == "sqlite"
            else (cfg.db_name or "default")
        ),
        "error": None,
    }
  except Exception as exc:
    logger.warning("Database connection check failed: %s", exc)
    return {
        "connected": False,
        "dialect": cfg.effective_dialect,
        "database": cfg.db_name or None,
        "error": str(exc),
    }


def list_databases(settings: Settings | None = None) -> list[str]:
  """Lists available non-system databases."""
  cfg = settings or get_settings()
  engine = get_engine(cfg)

  if cfg.effective_dialect == "sqlite":
    return [Path(cfg.sqlite_db_path).stem]

  try:
    with engine.connect() as conn:
      rows = conn.execute(text("SHOW DATABASES")).fetchall()
    return [row[0] for row in rows if row[0] not in _SYSTEM_DATABASES]
  except SQLAlchemyError as exc:
    logger.error("Error listing databases: %s", exc)
    raise


def list_tables(
    database_name: str, settings: Settings | None = None
) -> list[str]:
  """Lists tables within the specified database."""
  cfg = settings or get_settings()
  engine = get_engine(cfg)

  if cfg.effective_dialect == "sqlite":
    return sorted(inspect(engine).get_table_names())

  safe_db = validate_identifier(database_name, "database name")
  try:
    with engine.connect() as conn:
      rows = conn.execute(text(f"SHOW TABLES FROM `{safe_db}`")).fetchall()
    return [row[0] for row in rows]
  except SQLAlchemyError as exc:
    logger.error("Error listing tables for %s: %s", safe_db, exc)
    raise


def list_columns(
    database_name: str, table_name: str, settings: Settings | None = None
) -> list[dict[str, Any]]:
  """Lists column metadata for a given database and table."""
  cfg = settings or get_settings()
  engine = get_engine(cfg)
  safe_table = validate_identifier(table_name, "table name")

  if cfg.effective_dialect == "sqlite":
    inspector = inspect(engine)
    if safe_table not in inspector.get_table_names():
      raise ValueError(f"Table '{safe_table}' does not exist.")
    pk_cols = set(
        inspector.get_pk_constraint(safe_table).get("constrained_columns", [])
    )
    columns = []
    for col in inspector.get_columns(safe_table):
      columns.append({
          "Field": col["name"],
          "Type": str(col["type"]),
          "Null": "YES" if col.get("nullable", True) else "NO",
          "Key": "PRI" if col["name"] in pk_cols else "",
          "Default": col.get("default"),
      })
    return columns

  safe_db = validate_identifier(database_name, "database name")
  try:
    with engine.connect() as conn:
      rows = conn.execute(
          text(f"SHOW COLUMNS FROM `{safe_db}`.`{safe_table}`")
      ).fetchall()
    return [dict(row._mapping) for row in rows]
  except SQLAlchemyError as exc:
    logger.error("Error listing columns for %s.%s: %s", safe_db, safe_table, exc)
    raise


def get_schema_context(
    target_database: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
  """Builds a compact schema snapshot (tables, columns, foreign keys) for the agent."""
  cfg = settings or get_settings()
  engine = get_engine(cfg)
  inspector = inspect(engine)

  if target_database:
    databases = [validate_identifier(target_database, "database name")]
  else:
    databases = list_databases(cfg)
    if cfg.db_name and cfg.db_name in databases:
      databases = [cfg.db_name]

  schema: dict[str, Any] = {}
  for db_name in databases:
    tables = list_tables(db_name, cfg)[: cfg.max_schema_tables]
    db_tables: dict[str, Any] = {}
    for table in tables:
      cols = list_columns(db_name, table, cfg)[: cfg.max_columns_per_table]
      fks: list[str] = []
      if cfg.effective_dialect == "sqlite":
        for fk in inspector.get_foreign_keys(table):
          referred_table = fk.get("referred_table")
          constrained = ", ".join(fk.get("constrained_columns", []))
          referred_cols = ", ".join(fk.get("referred_columns", []))
          fks.append(f"({constrained}) -> {referred_table}({referred_cols})")
      db_tables[table] = {
          "columns": [
              {
                  "name": c.get("Field"),
                  "type": c.get("Type"),
                  "key": c.get("Key", ""),
                  "nullable": c.get("Null", "YES"),
              }
              for c in cols
          ],
          "foreign_keys": fks,
      }
    schema[db_name] = db_tables
  return schema
