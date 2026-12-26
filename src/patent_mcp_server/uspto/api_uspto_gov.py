"""USPTO Open Data Portal requests."""

import base64
import re
from datetime import date

from ..config import config
from ..util.errors import PatentError
from ..util.http import client, payload, request

APPLICATIONS = "/api/v1/patent/applications"
DATASETS = "/api/v1/datasets/products"
DETAILS = {
    "get_app": "",
    "get_app_metadata": "/meta-data",
    "get_app_adjustment": "/adjustment",
    "get_app_assignment": "/assignment",
    "get_app_attorney": "/attorney",
    "get_app_continuity": "/continuity",
    "get_app_foreign_priority": "/foreign-priority",
    "get_app_transactions": "/transactions",
    "get_app_documents": "/documents",
    "get_app_associated_documents": "/associated-documents",
}


def build_request(method: str, args: dict):
    args = args.copy()
    if method in DETAILS:
        app = args["app_num"].strip().upper()
        if re.fullmatch(r"[0-9]{2}/?[0-9]{3},?[0-9]{3}", app):
            app = app.replace("/", "").replace(",", "")
        elif re.fullmatch(r"PCT/?[A-Z]{2}[0-9]{4}/?[0-9]{6}", app):
            app = app.replace("/", "")
        else:
            raise PatentError("Use an eight-digit US application number or PCT identifier.")
        return f"{APPLICATIONS}/{app}{DETAILS[method]}", {}
    if method.startswith("get_status_codes"):
        path = "/api/v1/patent/status-codes"
    elif method == "search_datasets":
        path = DATASETS + "/search"
    elif method == "get_dataset_product":
        product = args.pop("product_id")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", product):
            raise PatentError("Invalid product ID.")
        path = DATASETS + "/" + product
        start = args.get("file_data_from_date")
        end = args.get("file_data_to_date")
        for value in (start, end):
            if value:
                try:
                    date.fromisoformat(value)
                except ValueError as exc:
                    raise PatentError("Invalid dataset date.") from exc
        if start and end and start > end:
            raise PatentError("Dataset start date must not follow end date.")
    else:
        path = APPLICATIONS + "/search"
        if method.startswith("download_"):
            path += "/download"
            args.setdefault("format", "json")
    if path.startswith(DATASETS):
        args.setdefault("include_files", True)
        args.setdefault("latest", False)
    pagination = {"offset": args.pop("offset", 0), "limit": args.pop("limit", 100)}

    def field(key):
        first, *rest = key.removesuffix("_list").split("_")
        return first + "".join(word.capitalize() for word in rest)

    params = {field(key): value for key, value in args.items()}
    if method.endswith("_post"):
        return path, {"json": {**params, "pagination": pagination}}
    return path, {"params": {**params, **pagination}}


async def execute(method: str, args: dict) -> dict:
    path, options = build_request(method, args)
    if not config.USPTO_API_KEY:
        raise PatentError("Set USPTO_API_KEY for Open Data Portal methods.", 401)
    async with client(config.API_BASE_URL) as http:
        try:
            response = await request(
                http,
                "POST" if "json" in options else "GET",
                path,
                headers={"X-API-KEY": config.USPTO_API_KEY},
                **options,
            )
        except PatentError as exc:
            if exc.status == 404 and method.startswith(
                ("search_", "get_status_codes", "download_")
            ):
                raise PatentError(
                    "USPTO returned HTTP 404. This search may have no matching records.", 404
                ) from exc
            raise
    if method.startswith("download_"):
        media = response.headers.get("content-type", "").split(";")[0].lower().strip()
        if response.content.startswith(b"PK\x03\x04"):
            return {
                "success": True,
                "content_type": "application/zip",
                "content": base64.b64encode(response.content).decode(),
            }
        if (
            media in ("text/csv", "application/csv", "application/octet-stream", "text/plain")
            and args.get("format", "json").lower() == "csv"
        ):
            text = response.text.lstrip("\ufeff")
            if not text.strip() or text.lstrip().startswith(("<", "{", "[")):
                raise PatentError("Expected a CSV export from USPTO.", 502)
            return {"success": True, "content_type": "text/csv", "content": text}
        try:
            rows = response.json()
        except ValueError as exc:
            raise PatentError("Unsupported USPTO export response.", 502) from exc
        if isinstance(rows, list):
            return {"success": True, "results": rows}
    return payload(response)
