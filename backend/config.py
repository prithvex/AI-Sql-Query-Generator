"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _parse_bool(value: str | None, default: bool = False) -> bool:
  if value is None:
    return default
  return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
  """Centralized runtime settings for backend, Gemini agent, and database."""

  # Gemini LLM
  gemini_api_key: str
  gemini_model: str

  # Database
  db_dialect: str
  sqlite_db_path: str
  db_host: str
  db_port: str
  db_user: str
  db_password: str
  db_name: str
  database_url_override: str

  # Agent & Safety
  allow_write_queries: bool
  max_agent_retries: int
  max_schema_tables: int
  max_columns_per_table: int
  max_result_rows: int

  # App
  app_env: str
  debug: bool
  backend_host: str
  backend_port: int
  cors_origins: tuple[str, ...]

  @property
  def effective_dialect(self) -> str:
    if self.database_url_override:
      lowered = self.database_url_override.lower()
      if lowered.startswith("sqlite"):
        return "sqlite"
      if lowered.startswith("mysql"):
        return "mysql"
      if lowered.startswith("postgres"):
        return "postgresql"
    return self.db_dialect.lower()

  @property
  def sqlalchemy_url(self) -> str:
    if self.database_url_override:
      return self.database_url_override

    if self.effective_dialect == "sqlite":
      db_path = Path(self.sqlite_db_path)
      if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
      return f"sqlite:///{db_path.as_posix()}"

    encoded_user = quote_plus(self.db_user)
    encoded_password = quote_plus(self.db_password)
    db_suffix = f"/{self.db_name}" if self.db_name else ""
    return (
        f"mysql+mysqlconnector://{encoded_user}:{encoded_password}"
        f"@{self.db_host}:{self.db_port}{db_suffix}"
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
  """Loads and caches settings from environment variables."""
  # Reload .env in case environment changed in tests/dev
  load_dotenv(BASE_DIR / ".env", override=False)

  db_host = os.getenv("DB_HOST") or os.getenv("MYSQL_HOST") or "localhost"
  db_port = os.getenv("DB_PORT") or os.getenv("MYSQL_PORT") or "3306"
  db_user = os.getenv("DB_USER") or os.getenv("MYSQL_USER") or "root"
  db_password = os.getenv("DB_PASSWORD") or os.getenv("MYSQL_PASSWORD") or ""
  db_name = os.getenv("DB_NAME") or os.getenv("MYSQL_DATABASE") or ""
  cors_raw = os.getenv(
      "CORS_ORIGINS", "http://localhost:8501,http://127.0.0.1:8501"
  )
  cors_origins = tuple(
      origin.strip() for origin in cors_raw.split(",") if origin.strip()
  )

  return Settings(
      gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
      gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
      db_dialect=os.getenv("DB_DIALECT", "sqlite").strip().lower(),
      sqlite_db_path=os.getenv(
          "SQLITE_DB_PATH", "data/sample_ecommerce.db"
      ).strip(),
      db_host=db_host.strip(),
      db_port=str(db_port).strip(),
      db_user=db_user.strip(),
      db_password=db_password,
      db_name=db_name.strip(),
      database_url_override=os.getenv("DATABASE_URL", "").strip(),
      allow_write_queries=_parse_bool(
          os.getenv("ALLOW_WRITE_QUERIES"), default=False
      ),
      max_agent_retries=int(os.getenv("MAX_AGENT_RETRIES", "2")),
      max_schema_tables=int(os.getenv("MAX_SCHEMA_TABLES", "10")),
      max_columns_per_table=int(os.getenv("MAX_COLUMNS_PER_TABLE", "15")),
      max_result_rows=int(os.getenv("MAX_RESULT_ROWS", "500")),
      app_env=os.getenv("APP_ENV", "development").strip(),
      debug=_parse_bool(os.getenv("DEBUG"), default=True),
      backend_host=os.getenv("BACKEND_HOST", "0.0.0.0").strip(),
      backend_port=int(os.getenv("BACKEND_PORT", "8000")),
      cors_origins=cors_origins,
  )
