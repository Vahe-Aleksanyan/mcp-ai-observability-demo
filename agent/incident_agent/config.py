"""Configuration constants and environment variables."""
import os

# MCP Tool URLs
MCP_STREAM_URL = os.getenv(
    "MCP_STREAM_URL",
    "http://mcp_tool:8080/stream/errors?q={level=\"ERROR\"}"
)
MCP_QUERY_URL = os.getenv(
    "MCP_QUERY_URL",
    "http://mcp_tool:8080/query"
)

# LLM config (OpenAI via raw HTTP; optional)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

# Incident thresholds (very simple heuristic)
WINDOW_1M_SEC = 60
WINDOW_5M_SEC = 300

THRESH_LOW = 1       # at least once in last 5m
THRESH_MEDIUM = 5    # >= 5 in last 5m
THRESH_HIGH = 15     # >= 15 in last 5m
THRESH_CRITICAL = 40 # >= 40 in last 5m

# Evaluation storage
EVAL_FILE_PATH = os.getenv("RCA_EVAL_FILE", "/data/rca_evals.jsonl")

