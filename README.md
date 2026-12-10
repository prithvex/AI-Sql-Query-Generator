# AI Powered SQL Query Generator (Agentic AI + Google Gemini)

An end-to-end **Agentic Natural Language to SQL** application powered by **Google Gemini**, **FastAPI**, **SQLAlchemy**, and **Streamlit**.

Instead of a single blind LLM prompt, the backend runs a multi-step SQL agent that discovers your schema, synthesizes optimized SQL, validates syntax and read-only safety policies, runs `EXPLAIN` against your live database, **self-corrects** if the database planner rejects a column or table, and generates index optimization tips.

---

## Architecture & Agent Workflow

```text
Plain English Prompt
        │
        ▼
[1. Schema Discovery] ──► Inspects tables, columns, keys, and foreign keys
        │
        ▼
[2. Gemini SQL Synthesis] ──► Generates dialect-aware SQL + explanation
        │
        ▼
[3. Syntax & Safety Guard] ──► sqlparse single-statement + read-only check
        │
        ▼
[4. Live EXPLAIN Dry-Run] ──► Fails? Feeds DB error back to Gemini (up to N retries)
        │
        ▼
[5. Execution & Plan Advisor] ──► Runs query, returns rows + EXPLAIN index tips
```

---

## Project Structure

```text
AI-Sql-Query-Generator/
├── backend/
│   ├── __init__.py
│   ├── main.py              # FastAPI app, CORS, health & SQL/agent endpoints
│   ├── config.py            # Environment & runtime settings (Gemini + DB)
│   ├── database.py          # SQLAlchemy engine (SQLite sample DB & MySQL)
│   ├── agent.py             # Gemini SQL agent, safety checks, self-correction, EXPLAIN
│   └── schemas.py           # Pydantic request/response models
├── frontend/
│   ├── __init__.py
│   └── app.py               # Streamlit UI (Schema Explorer, SQL Editor, Agent Trace, CSV export)
├── tests/
│   ├── __init__.py
│   ├── test_agent.py        # Unit tests for agent self-correction & safety guards
│   └── test_api.py          # FastAPI integration tests
├── .env.example             # Environment template
├── .gitignore
├── Dockerfile.backend
├── Dockerfile.frontend
├── docker-compose.yml
└── requirements.txt
```

---

## Quick Start (Local Development)

### 1. Create Virtual Environment & Install Dependencies

```bash
python -m venv .venv
# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure `.env`

Copy `.env.example` to `.env` (already created for you locally) and add your Google Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey):

```env
GEMINI_API_KEY=your_actual_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash

# Zero-setup SQLite demo database (auto-seeded on first run)
DB_DIALECT=sqlite
SQLITE_DB_PATH=data/sample_ecommerce.db
```

> **Using MySQL instead of SQLite?**
> Set `DB_DIALECT=mysql` and fill in `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, and `DB_NAME` (or provide `DATABASE_URL`).

### 3. Run the Backend & Frontend

Open **two terminals** from the project root:

**Terminal 1 — FastAPI Backend:**
```bash
uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```
API docs are available at `http://127.0.0.1:8000/docs`.

**Terminal 2 — Streamlit Frontend:**
```bash
streamlit run frontend/app.py
```
Open `http://localhost:8501` in your browser.

### 4. Run Tests

```bash
python -m unittest discover -s tests -v
```
*(Or `pytest -v` in a clean virtualenv.)*

---

## API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/health` | Backend, Gemini config, and DB connection status |
| `GET` | `/databases` | List available non-system databases |
| `GET` | `/tables/{database_name}` | List tables in a database |
| `GET` | `/columns/{database_name}/{table_name}` | Inspect table columns & keys |
| `POST` | `/generate-sql` | Run schema discovery + Gemini + `EXPLAIN` validation |
| `POST` | `/execute-sql` | Execute validated SQL + return `EXPLAIN` optimization tips |
| `POST` | `/agent-query` | Full end-to-end agentic pipeline (generate, verify, execute) |

---

## Deployment Guide

### Option 1: Docker Compose (Recommended for Self-Hosting / VPS)

This launches **MySQL 8.4 + FastAPI Backend + Streamlit Frontend** together.

1. Update `.env`:
   - Set `GEMINI_API_KEY`
   - Set `DB_DIALECT=mysql`
   - Set `DB_HOST=mysql`, `DB_PORT=3306`, `DB_USER=root`, `DB_PASSWORD`, `DB_NAME=ai_sql_generator`
2. Build and start the stack:
   ```bash
   docker compose up -d --build
   ```
3. Access:
   - Streamlit UI: `http://localhost:8501`
   - FastAPI Docs: `http://localhost:8000/docs`

> To run Docker Compose with the built-in SQLite demo DB instead of MySQL, keep `DB_DIALECT=sqlite` in `.env` and start only `backend` and `frontend`:
> ```bash
> docker compose up -d --build backend frontend
> ```

---

### Option 2: Free/Managed Cloud Split (Render Backend + Streamlit Community Cloud)

#### A. Deploy Backend on Render (or Railway / Fly.io)
1. Push this repository to GitHub (`.env` is excluded by `.gitignore`).
2. Create a new **Web Service** on [Render](https://render.com) connected to your repo:
   - **Runtime**: Python 3 (or Docker using `Dockerfile.backend`)
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
3. Add Environment Variables in Render:
   - `GEMINI_API_KEY`: `<your-gemini-key>`
   - `GEMINI_MODEL`: `gemini-2.5-flash`
   - `DB_DIALECT`: `sqlite` (or `mysql` with a managed MySQL like Aiven / Railway / PlanetScale / RDS)
   - `ALLOW_WRITE_QUERIES`: `false`
   - `CORS_ORIGINS`: `https://<your-streamlit-app>.streamlit.app`
4. Copy your deployed backend URL (e.g. `https://your-sql-backend.onrender.com`).

#### B. Deploy Frontend on Streamlit Community Cloud
1. Go to [share.streamlit.io](https://share.streamlit.io) and select your GitHub repo.
2. Set **Main file path** to `frontend/app.py`.
3. Under **Advanced settings -> Secrets**, add:
   ```toml
   BACKEND_URL = "https://your-sql-backend.onrender.com"
   ```
   *(Or set `BACKEND_URL` as an environment variable if using another host like Hugging Face Spaces or Railway.)*
4. Click **Deploy**.

---

## Security Notes

- **Read-Only by Default**: `ALLOW_WRITE_QUERIES=false` blocks `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, and multi-statement queries at both validation and execution layers.
- **Identifier Validation**: Database and table names are validated against `^[A-Za-z_][A-Za-z0-9_]*$` before metadata inspection.
- **Row Cap**: Results are capped at `MAX_RESULT_ROWS` (default `500`) to protect memory and UI responsiveness.
