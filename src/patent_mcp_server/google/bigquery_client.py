"""Parameterised searches of the Google Patents publications table."""

import asyncio
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime

from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud import bigquery

from ..config import config
from ..util.errors import PatentError

SEARCHES = {
    "google_search_patents": (
        "query",
        """(
      EXISTS (SELECT 1 FROM UNNEST(title_localized) AS t WHERE STRPOS(LOWER(t.text), @term)>0)
      OR EXISTS (SELECT 1 FROM UNNEST(abstract_localized) AS a WHERE STRPOS(LOWER(a.text), @term)>0))""",
    ),
    "google_search_by_inventor": (
        "inventor_name",
        "EXISTS (SELECT 1 FROM UNNEST(inventor_harmonized) AS i WHERE STRPOS(LOWER(i.name), @term)>0)",
    ),
    "google_search_by_assignee": (
        "assignee_name",
        "EXISTS (SELECT 1 FROM UNNEST(assignee_harmonized) AS a WHERE STRPOS(LOWER(a.name), @term)>0)",
    ),
    "google_search_by_cpc": (
        "cpc_code",
        "EXISTS (SELECT 1 FROM UNNEST(cpc) AS c WHERE STARTS_WITH(c.code, @term))",
    ),
}
FIELDS = """publication_number, title_localized, publication_date, filing_date, grant_date,
 inventor_harmonized, assignee_harmonized, cpc, ipc, family_id, country_code, application_number"""
DETAILS = {
    "google_get_patent": FIELDS + ", abstract_localized, priority_date, citation, kind_code",
    "google_get_patent_claims": "claims_localized",
    "google_get_patent_description": "description_localized",
}


def build_query(tool: str, args: dict):
    if not re.fullmatch(r"[\w-]+\.\w+", config.BIGQUERY_DATASET):
        raise PatentError("Invalid BIGQUERY_DATASET.")
    table = f"`{config.BIGQUERY_DATASET}.publications`"
    param = bigquery.ScalarQueryParameter
    if tool in DETAILS:
        number = args["publication_number"].strip().upper()
        if not re.fullmatch(r"[A-Z]{2}-[A-Z0-9]+-[A-Z]\d?", number):
            raise PatentError(
                "Use a publication number with country and kind code, such as US-6103599-A."
            )
        return (
            f"SELECT {DETAILS[tool]} FROM {table} WHERE publication_number=@number LIMIT 1",
            [param("number", "STRING", number)],
        )
    key, condition = SEARCHES[tool]
    term = args[key].strip()
    term = "".join(term.upper().split()) if key == "cpc_code" else term.lower()
    country = args.get("country", "US").upper()
    limit = args.get("limit", 100)
    if limit > config.BIGQUERY_MAX_RESULTS:
        raise PatentError("Limit exceeds BIGQUERY_MAX_RESULTS.")
    parameters = [
        param("term", "STRING", term),
        param("country", "STRING", country),
        param("limit", "INT64", limit),
        param("offset", "INT64", args.get("offset", 0)),
    ]
    conditions = ["country_code=@country", condition]
    for key, op in (("start_date", ">="), ("end_date", "<=")):
        if key not in args:
            continue
        try:
            datetime.strptime(str(args[key]), "%Y%m%d")
        except ValueError as exc:
            raise PatentError("Use a valid publication date in YYYYMMDD format.") from exc
        parameters.append(param(key, "INT64", args[key]))
        conditions.append(f"publication_date {op} @{key}")
    if args.get("start_date", 0) > args.get("end_date", 99991231):
        raise PatentError("start_date must not follow end_date.")
    columns = FIELDS + (", abstract_localized" if tool == "google_search_patents" else "")
    sql = f"""SELECT {columns} FROM {table} WHERE {" AND ".join(conditions)}
        ORDER BY publication_date DESC, publication_number ASC LIMIT @limit OFFSET @offset"""
    return sql, parameters


def format_results(tool, args, rows):
    if tool in SEARCHES:
        key = SEARCHES[tool][0]
        result = {
            "success": True,
            "count": len(rows),
            "start_date": args.get("start_date"),
            "end_date": args.get("end_date"),
            "results": rows,
        }
        if key != "query":
            result[key.removesuffix("_name")] = args[key]
        return result
    if not rows:
        raise PatentError("Patent publication not found.", 404)
    if tool == "google_get_patent":
        return {"success": True, "patent": rows[0]}
    # Each localised record contains an entire text in one language.
    texts = [item for item in rows[0].get(DETAILS[tool]) or [] if item.get("text")]
    if not texts:
        raise PatentError("No text is available for this publication.", 404)
    result = {"success": True, "publication_number": args["publication_number"].strip().upper()}
    if tool == "google_get_patent_claims":
        return {
            **result,
            "claims": [
                {"language": item.get("language"), "claim_text": item["text"]} for item in texts
            ],
            "claims_count": None,
            "language_count": len(texts),
        }
    primary = next((item for item in texts if item.get("language") == "en"), texts[0])
    return {
        **result,
        "description": primary["text"],
        "description_length": len(primary["text"]),
        "language": primary.get("language"),
        "description_localized": texts,
    }


# Query workers can all be blocked in result() when a cancellation arrives.
_cancellations = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bigquery-cancel")


class _QueryState:
    """Hand cancellation from the MCP event loop to one blocking query."""

    def __init__(self):
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.job = None

    def register(self, job):
        with self.lock:
            self.job = job
        if self.cancelled.is_set():
            self.cancel_job()
            raise asyncio.CancelledError

    def cancel_job(self):
        with self.lock:
            job, self.job = self.job, None
        if job is not None:
            # The caller must still observe cancellation or the original timeout.
            with suppress(Exception):
                job.cancel()


class GoogleBigQueryClient:
    def _execute(self, sql, params, *, dry_run=False, state=None):
        state = state or _QueryState()
        if not config.GOOGLE_CLOUD_PROJECT:
            raise PatentError(
                "Configure GOOGLE_CLOUD_PROJECT and Google application credentials to use BigQuery.",
                400,
            )
        timeout = config.BIGQUERY_QUERY_TIMEOUT
        if config.BIGQUERY_MAX_BYTES_BILLED <= 0 or timeout <= 0:
            raise PatentError("BigQuery byte and time limits must be positive.")
        settings = bigquery.QueryJobConfig(
            query_parameters=params,
            maximum_bytes_billed=config.BIGQUERY_MAX_BYTES_BILLED,
            job_timeout_ms=timeout * 1000,
        )
        try:
            with bigquery.Client(
                project=config.GOOGLE_CLOUD_PROJECT, location=config.BIGQUERY_LOCATION
            ) as client:
                estimate = client.query(
                    sql,
                    job_config=bigquery.QueryJobConfig(
                        query_parameters=params, dry_run=True, use_query_cache=False
                    ),
                    timeout=timeout,
                ).total_bytes_processed
                if estimate is None:
                    raise PatentError("BigQuery could not estimate this scan.", 502)
                if dry_run:
                    return {
                        "success": True,
                        "dry_run": True,
                        "estimated_bytes": estimate,
                        "maximum_bytes_billed": config.BIGQUERY_MAX_BYTES_BILLED,
                    }
                if estimate > config.BIGQUERY_MAX_BYTES_BILLED:
                    raise PatentError(
                        f"Estimated scan of {estimate} bytes exceeds the {config.BIGQUERY_MAX_BYTES_BILLED} byte cap. No query was run.",
                        413,
                    )
                if state.cancelled.is_set():
                    raise asyncio.CancelledError
                job = client.query(sql, job_config=settings, timeout=timeout)
                state.register(job)
                try:
                    return [dict(row) for row in job.result(timeout=timeout)]
                except TimeoutError:
                    state.cancel_job()
                    raise
        except TimeoutError as exc:
            raise PatentError("BigQuery timed out.", 504) from exc
        except (GoogleAPIError, GoogleAuthError, ValueError, OSError) as exc:
            raise PatentError(
                "BigQuery failed. Check credentials, location and billing limits.", 502
            ) from exc

    async def execute(self, tool: str, args: dict) -> dict:
        sql, params = build_query(tool, args)
        state = _QueryState()
        try:
            rows = await asyncio.to_thread(
                self._execute, sql, params, dry_run=args.get("dry_run", False), state=state
            )
        except asyncio.CancelledError:
            state.cancelled.set()
            _cancellations.submit(state.cancel_job)
            raise
        if isinstance(rows, dict):
            return rows
        return format_results(tool, args, rows)
