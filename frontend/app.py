"""Streamlit frontend for the Agentic AI SQL Query Generator."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
import pandas as pd
import requests
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

def _resolve_backend_url() -> str:
  env_url = os.getenv("BACKEND_URL")
  if env_url:
    return env_url.rstrip("/")
  try:
    secret_url = st.secrets.get("BACKEND_URL")
    if secret_url:
      return str(secret_url).rstrip("/")
  except Exception:
    pass
  return "http://127.0.0.1:8000"


API_URL = _resolve_backend_url()

st.set_page_config(
    page_title="Agentic AI SQL Query Generator",
    page_icon="🧠",
    layout="wide",
)

EXAMPLE_PROMPTS = [
    "Show total revenue and order count by customer country, ordered by highest revenue.",
    "List the top 3 best-selling products by total quantity sold.",
    "Find customers who have placed more than one order.",
    "Show all completed orders with customer name and order total.",
]


def _api_get(path: str, timeout: int = 10) -> tuple[bool, dict | str]:
  try:
    resp = requests.get(f"{API_URL}{path}", timeout=timeout)
    if resp.status_code == 200:
      return True, resp.json()
    detail = resp.json().get("detail", resp.text) if resp.text else resp.reason
    return False, str(detail)
  except Exception as exc:
    return False, str(exc)


def _api_post(
    path: str, payload: dict, timeout: int = 45
) -> tuple[bool, dict | str]:
  try:
    resp = requests.post(f"{API_URL}{path}", json=payload, timeout=timeout)
    if resp.status_code == 200:
      return True, resp.json()
    try:
      detail = resp.json().get("detail", resp.text)
    except ValueError:
      detail = resp.text
    return False, str(detail)
  except Exception as exc:
    return False, str(exc)


def _render_execution_results(exec_data: dict) -> None:
  st.subheader("Query Results")
  col1, col2, col3 = st.columns(3)
  col1.metric("Rows Returned", exec_data.get("row_count", 0))
  col2.metric("Execution Time", f"{exec_data.get('execution_time_ms', 0)} ms")
  col3.metric("Columns", len(exec_data.get("columns", [])))

  if exec_data.get("message"):
    st.info(exec_data["message"])

  rows = exec_data.get("results", [])
  if rows:
    df = pd.DataFrame(rows)
    st.dataframe(df, use_container_width=True)
    csv_bytes = df.to_csv(index=False).encode("utf-8")
    st.download_button(
        label="Download Results as CSV",
        data=csv_bytes,
        file_name="query_results.csv",
        mime="text/csv",
    )
  else:
    st.write("No rows returned.")

  tips = exec_data.get("optimization_tips")
  if tips:
    st.subheader("SQL Optimization Tips")
    if "optimal" in tips.lower():
      st.success(tips)
    else:
      st.warning(tips)

  explain_plan = exec_data.get("explain_plan", [])
  if explain_plan:
    with st.expander("EXPLAIN Query Plan"):
      st.dataframe(pd.DataFrame(explain_plan), use_container_width=True)


def _render_agent_steps(steps: list[dict]) -> None:
  if not steps:
    return
  with st.expander("Agent Reasoning & Verification Trace", expanded=True):
    for item in steps:
      status = item.get("status", "info")
      icon = {"success": "✅", "retry": "🔄", "failed": "❌"}.get(status, "•")
      st.markdown(
          f"{icon} **Step {item.get('step')}: {item.get('action')}** — "
          f"{item.get('detail')}"
      )


def main() -> None:
  st.title("Agentic AI SQL Query Generator")
  st.caption(
      "Natural Language to SQL with Google Gemini, live EXPLAIN verification,"
      " self-correction, and index optimization tips."
  )

  if "generated_sql" not in st.session_state:
    st.session_state["generated_sql"] = ""
  if "nl_prompt" not in st.session_state:
    st.session_state["nl_prompt"] = ""
  if "history" not in st.session_state:
    st.session_state["history"] = []
  if "last_agent_response" not in st.session_state:
    st.session_state["last_agent_response"] = None
  if "last_exec_response" not in st.session_state:
    st.session_state["last_exec_response"] = None

  # Sidebar: System Health & Interactive Schema Explorer
  with st.sidebar:
    st.header("System Status")
    ok_health, health_data = _api_get("/health", timeout=5)
    if ok_health and isinstance(health_data, dict):
      db_info = health_data.get("database", {})
      st.success(
          f"Backend Connected ({db_info.get('dialect', 'unknown').upper()})"
      )
      st.write(f"**Model:** `{health_data.get('gemini_model')}`")
      st.write(
          "**Gemini API Key:**"
          f" {'Configured' if health_data.get('gemini_configured') else 'Not Configured'}"
      )
      st.write(
          f"**Safety Mode:** {'Read-Only' if health_data.get('read_only') else 'Read/Write'}"
      )
      if not health_data.get("gemini_configured"):
        st.warning("Set GEMINI_API_KEY in .env to generate SQL.")
    else:
      st.error(f"Backend unreachable at {API_URL}")
      st.caption(str(health_data))

    st.divider()
    st.header("Database Explorer")
    if st.button("Refresh Schema"):
      st.rerun()

    selected_db = None
    ok_dbs, db_data = _api_get("/databases")
    if ok_dbs and isinstance(db_data, dict):
      databases = db_data.get("databases", [])
      if databases:
        selected_db = st.selectbox("Database", databases)
        ok_tables, tables_data = _api_get(f"/tables/{selected_db}")
        if ok_tables and isinstance(tables_data, dict):
          tables = tables_data.get("tables", [])
          if tables:
            selected_table = st.selectbox("Table", tables)
            ok_cols, cols_data = _api_get(
                f"/columns/{selected_db}/{selected_table}"
            )
            if ok_cols and isinstance(cols_data, dict):
              cols = cols_data.get("columns", [])
              if cols:
                st.dataframe(
                    pd.DataFrame(cols)[["Field", "Type", "Key"]],
                    use_container_width=True,
                    hide_index=True,
                )
          else:
            st.info("No tables found in this database.")
      else:
        st.info("No databases returned.")
    else:
      st.caption("Connect backend to browse schema.")

  # Example Prompts
  st.markdown("**Quick Examples:**")
  ex_cols = st.columns(len(EXAMPLE_PROMPTS))
  for idx, prompt_text in enumerate(EXAMPLE_PROMPTS):
    if ex_cols[idx].button(f"Example {idx + 1}", help=prompt_text):
      st.session_state["nl_prompt"] = prompt_text

  nl_query = st.text_area(
      "Ask a question about your data in plain English",
      key="nl_prompt",
      placeholder=(
          "e.g., Show total revenue by product category for completed orders"
      ),
      height=100,
  )

  btn_col1, btn_col2 = st.columns([1, 1])
  run_full_agent = btn_col1.button(
      "Generate & Execute (Agentic)", type="primary", use_container_width=True
  )
  generate_only = btn_col2.button(
      "Generate SQL Only", use_container_width=True
  )

  if run_full_agent or generate_only:
    if not nl_query.strip():
      st.warning("Please enter a natural language query first.")
    else:
      endpoint = "/agent-query" if run_full_agent else "/generate-sql"
      payload = {"query": nl_query.strip(), "database": selected_db}
      if run_full_agent:
        payload["execute"] = True
      with st.spinner("Gemini SQL Agent is working..."):
        ok, resp = _api_post(endpoint, payload)
      if ok and isinstance(resp, dict):
        st.session_state["generated_sql"] = resp.get("sql_query", "")
        st.session_state["last_agent_response"] = resp
        if run_full_agent and resp.get("execution"):
          st.session_state["last_exec_response"] = resp["execution"]
        st.session_state["history"].insert(
            0,
            {"prompt": nl_query.strip(), "sql": st.session_state["generated_sql"]},
        )
        st.session_state["history"] = st.session_state["history"][:10]
      else:
        st.error(f"Agent request failed: {resp}")

  agent_resp = st.session_state.get("last_agent_response")
  if agent_resp:
    if agent_resp.get("explanation"):
      st.info(f"**Explanation:** {agent_resp['explanation']}")
    for warning in agent_resp.get("warnings", []):
      st.warning(warning)
    _render_agent_steps(agent_resp.get("agent_steps", []))

  st.subheader("SQL Editor")
  sql_to_execute = st.text_area(
      "Review or edit SQL before executing",
      key="generated_sql",
      height=140,
  )

  if st.button("Execute SQL Query"):
    if not sql_to_execute.strip():
      st.warning("Please provide a SQL query to execute.")
    else:
      with st.spinner("Executing SQL..."):
        ok, exec_resp = _api_post("/execute-sql", {"query": sql_to_execute})
      if ok and isinstance(exec_resp, dict):
        st.session_state["last_exec_response"] = exec_resp
      else:
        st.error(f"Execution failed: {exec_resp}")

  if st.session_state.get("last_exec_response"):
    _render_execution_results(st.session_state["last_exec_response"])

  if st.session_state["history"]:
    with st.expander("Recent Query History"):
      for item in st.session_state["history"]:
        st.markdown(f"**Prompt:** {item['prompt']}")
        st.code(item["sql"], language="sql")


if __name__ == "__main__":
  main()
