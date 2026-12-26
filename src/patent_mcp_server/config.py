"""Read operator settings without inspecting the calling project's directory."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


class Config:
    USPTO_API_KEY = os.getenv("USPTO_API_KEY", "").strip()
    PPUBS_BASE_URL = os.getenv("PPUBS_BASE_URL", "https://ppubs.uspto.gov").rstrip("/")
    IMAGE_BASE_URL = os.getenv("IMAGE_BASE_URL", "https://image-ppubs.uspto.gov").rstrip("/")
    API_BASE_URL = os.getenv("API_BASE_URL", "https://api.uspto.gov").rstrip("/")
    USER_AGENT = os.getenv("USER_AGENT", "patent-mcp-server/0.3.0")
    REQUEST_TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "30"))
    PUBLIC_SEARCH_READ_TIMEOUT = REQUEST_TIMEOUT if "REQUEST_TIMEOUT" in os.environ else None
    PRINT_TIMEOUT = float(os.getenv("PRINT_TIMEOUT", "45"))
    GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT")
    BIGQUERY_DATASET = os.getenv("BIGQUERY_DATASET", "patents-public-data.patents")
    BIGQUERY_LOCATION = os.getenv("BIGQUERY_LOCATION", "US")
    BIGQUERY_QUERY_TIMEOUT = int(os.getenv("BIGQUERY_QUERY_TIMEOUT", "60"))
    BIGQUERY_MAX_RESULTS = int(os.getenv("BIGQUERY_MAX_RESULTS", "500"))
    BIGQUERY_MAX_BYTES_BILLED = int(os.getenv("BIGQUERY_MAX_BYTES_BILLED", "10000000000"))


config = Config()
