"""Read-only patent tools over MCP stdio."""

import asyncio
import json
import logging

from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .constants import LIMIT, METHODS, POSITION, PROPERTIES, REQUIRED, TEXT
from .google.bigquery_client import DETAILS, SEARCHES, GoogleBigQueryClient
from .uspto import api_uspto_gov, ppubs_uspto_gov
from .util.errors import PatentError
from .util.logging import configure_logging


def tool(name, description, properties, required):
    return types.Tool(
        name=name,
        description=description,
        input_schema={
            "type": "object",
            "properties": properties,
            "required": [required],
            "additionalProperties": False,
        },
    )


def tools():
    yield tool(
        "uspto_patents",
        "USPTO Patent Public Search and Open Data Portal. Required fields by method: "
        + "; ".join(f"{name}({', '.join(REQUIRED.get(name, '').split())})" for name in METHODS)
        + ". Use query for ppubs searches, q for ODP. Use *_list arrays for POST. ODP needs USPTO_API_KEY.",
        PROPERTIES,
        "method",
    )
    date = {
        "type": "integer",
        "minimum": 10000101,
        "maximum": 99991231,
        "description": "Publication date in YYYYMMDD format.",
    }
    estimate = {
        "type": "boolean",
        "description": "Set true to estimate scan bytes without running a billable query.",
    }
    for name, (field, _) in SEARCHES.items():
        yield tool(
            name,
            "Search Google Patents in BigQuery by "
            + field
            + ". Defaults to US. Queries may incur charges.",
            {
                field: TEXT,
                "dry_run": estimate,
                "country": {"type": "string", "pattern": "^[A-Za-z]{2}$"},
                "offset": POSITION,
                "limit": LIMIT,
                "start_date": date,
                "end_date": date,
            },
            field,
        )
    for name, column in DETAILS.items():
        content = "bibliographic details and abstracts" if name == "google_get_patent" else column
        yield tool(
            name,
            f"Get {content} from Google Patents by publication number (US-6103599-A). BigQuery charges may apply.",
            {"publication_number": TEXT, "dry_run": estimate},
            "publication_number",
        )


TOOLS = {item.name: item for item in tools()}
VALIDATORS = {name: Draft202012Validator(item.input_schema) for name, item in TOOLS.items()}


async def uspto_patents(method: str, **args) -> dict:
    if method not in METHODS:
        raise PatentError("Unknown USPTO method.")
    for field in REQUIRED.get(method, "").split():
        if field not in args:
            raise PatentError(f"{field} is required for {method}.")
    if args.keys() - set(METHODS[method].split()):
        raise PatentError(f"Unexpected parameter. Accepted fields for {method}: {METHODS[method]}.")
    if method.startswith("ppubs_"):
        return await ppubs_uspto_gov.execute(method, args)
    return await api_uspto_gov.execute(method, args)


async def list_tools(_ctx, _params):
    return types.ListToolsResult(tools=list(TOOLS.values()))


async def call_tool(_ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    try:
        name = params.name
        args = params.arguments or {}
        if name not in VALIDATORS:
            raise PatentError("Unknown patent tool.")
        error = next(iter(VALIDATORS[name].iter_errors(args)), None)
        if error:
            path = ".".join(map(str, error.path)) or "arguments"
            raise PatentError(f"Invalid {path}. Check the required fields and allowed types.")
        if name == "uspto_patents":
            data = await uspto_patents(**args)
        else:
            data = await GoogleBigQueryClient().execute(name, args)
        text = json.dumps(data, allow_nan=False, default=str, ensure_ascii=False)
        result = types.CallToolResult(content=[types.TextContent(type="text", text=text)])
        if "content_type" not in data and len(text) < 256 * 1024:
            result.structured_content = json.loads(text)
        return result
    except PatentError as exc:
        data = {"error": True, "message": str(exc), "status_code": exc.status}
    except Exception:
        # Provider exceptions may contain private query text and credentials.
        logging.getLogger(__name__).error("Unexpected error handling a patent request")
        data = {
            "error": True,
            "message": "Patent provider returned an unexpected response.",
            "status_code": 502,
        }
    return types.CallToolResult(
        is_error=True, content=[types.TextContent(type="text", text=json.dumps(data))]
    )


async def serve():
    server = Server(
        "uspto_patent_tools", version="0.3.0", on_list_tools=list_tools, on_call_tool=call_tool
    )
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main():
    configure_logging()
    asyncio.run(serve())


if __name__ == "__main__":
    main()
