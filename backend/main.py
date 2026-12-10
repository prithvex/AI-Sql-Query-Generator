"""FastAPI backend entrypoint for the AI Powered SQL Query Generator."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from backend.agent import (
    execute_sql_query,
    generate_sql_with_agent,
    run_agent_pipeline,
)
from backend.config import get_settings
from backend.database import (
    check_connection,
    list_columns,
    list_databases,
    list_tables,
)
from backend.schemas import (
    AgentQueryRequest,
    AgentQueryResponse,
    ExecuteSQLRequest,
    ExecuteSQLResponse,
    GenerateSQLRequest,
    GenerateSQLResponse,
)

settings = get_settings()

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
  """Initializes database connectivity check on startup without crashing on unreachable DB."""
  status = check_connection(settings)
  logger.info("Startup DB status: %s", status)
  yield


app = FastAPI(
    title="AI Powered SQL Query Generator API",
    description=(
        "Agentic Natural Language to SQL generator, self-correcting validator,"
        " and query optimizer powered by Google Gemini."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins) or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check():
  """Returns API, Gemini configuration, and database health status."""
  cfg = get_settings()
  db_status = check_connection(cfg)
  gemini_configured = bool(
      cfg.gemini_api_key and not cfg.gemini_api_key.startswith("your_")
  )
  return {
      "status": "ok" if db_status["connected"] else "degraded",
      "gemini_configured": gemini_configured,
      "gemini_model": cfg.gemini_model,
      "read_only": not cfg.allow_write_queries,
      "database": db_status,
  }


@app.get("/databases")
def get_databases():
  """Lists all available non-system databases."""
  try:
    databases = list_databases(get_settings())
    return {"databases": databases}
  except Exception as exc:
    logger.error("Error fetching databases: %s", exc)
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/tables/{database_name}")
def get_tables(database_name: str):
  """Lists all tables within the specified database."""
  try:
    tables = list_tables(database_name, get_settings())
    return {"database": database_name, "tables": tables}
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except Exception as exc:
    logger.error("Error fetching tables for %s: %s", database_name, exc)
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/columns/{database_name}/{table_name}")
def get_columns(database_name: str, table_name: str):
  """Lists all columns for a given database and table."""
  try:
    columns = list_columns(database_name, table_name, get_settings())
    return {
        "database": database_name,
        "table": table_name,
        "columns": columns,
    }
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except Exception as exc:
    logger.error(
        "Error fetching columns for %s.%s: %s", database_name, table_name, exc
    )
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/generate-sql", response_model=GenerateSQLResponse)
def generate_sql_endpoint(request: GenerateSQLRequest):
  """Generates and verifies an optimized SQL query from natural language."""
  try:
    return generate_sql_with_agent(
        nl_query=request.query,
        database=request.database,
        validate_with_db=request.validate_with_db,
        settings=get_settings(),
    )
  except RuntimeError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except Exception as exc:
    logger.error("Error generating SQL query: %s", exc)
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/execute-sql", response_model=ExecuteSQLResponse)
def execute_sql_endpoint(request: ExecuteSQLRequest):
  """Validates, executes a SQL query, and returns results + optimization tips."""
  try:
    return execute_sql_query(request.query, settings=get_settings())
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except RuntimeError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except Exception as exc:
    logger.error("Error executing SQL query: %s", exc)
    raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/agent-query", response_model=AgentQueryResponse)
def agent_query_endpoint(request: AgentQueryRequest):
  """Runs the full agentic workflow: discovery, Gemini synthesis, validation, and execution."""
  try:
    return run_agent_pipeline(
        nl_query=request.query,
        database=request.database,
        execute=request.execute,
        settings=get_settings(),
    )
  except RuntimeError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except Exception as exc:
    logger.error("Error running agent query: %s", exc)
    raise HTTPException(status_code=500, detail=str(exc)) from exc
