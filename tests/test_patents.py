import asyncio
import base64
import json
import sys
from unittest.mock import Mock, patch

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from patent_mcp_server.config import config
from patent_mcp_server.constants import METHODS
from patent_mcp_server.google.bigquery_client import GoogleBigQueryClient
from patent_mcp_server.patents import TOOLS, call_tool
from patent_mcp_server.uspto.api_uspto_gov import DETAILS
from patent_mcp_server.util import http


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(config, "USPTO_API_KEY", "fixture-only")
    monkeypatch.setattr(config, "GOOGLE_CLOUD_PROJECT", None)

    def unexpected(_request):
        pytest.fail("Unexpected external call")

    handler = Mock(side_effect=unexpected)
    original = httpx.AsyncClient

    def mock_client(**kwargs):
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(http.httpx, "AsyncClient", mock_client)
    return handler


async def invoke(name="uspto_patents", *, failure=False, **args):
    response = await call_tool(None, types.CallToolRequestParams(name=name, arguments=args))
    block = response.content[0]
    assert isinstance(block, types.TextContent)
    data = json.loads(block.text)
    assert response.is_error == failure, data
    if "content_type" in data:
        assert response.structured_content is None
    elif not failure:
        assert response.structured_content == data
    return data


async def test_stdio():
    server = StdioServerParameters(command=sys.executable, args=["-m", "patent_mcp_server"])
    async with stdio_client(server) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        assert len(tools) == 8
        assert {item.name for item in tools} == set(TOOLS)
        assert len(METHODS) == 23
        error = await session.call_tool("uspto_patents", {"method": "get_app"})
        assert isinstance(error, types.CallToolResult) and error.is_error


@pytest.mark.parametrize(("method", "suffix"), DETAILS.items())
async def test_applications(offline, method, suffix):
    offline.side_effect = lambda r: httpx.Response(200, json={"ok": True})
    await invoke(method=method, app_num="12/345,678")
    request = offline.call_args.args[0]
    assert request.headers["X-API-KEY"] == "fixture-only"
    assert request.url.path == "/api/v1/patent/applications/12345678" + suffix


@pytest.mark.parametrize(
    "method", ["search_applications", "get_status_codes", "search_datasets", "get_dataset_product"]
)
async def test_get_params(offline, method):
    offline.side_effect = lambda r: httpx.Response(200, json={"count": 0})
    args = (
        {"product_id": "AB-CD", "file_data_from_date": "2025-01-01"}
        if method == "get_dataset_product"
        else {"q": "A&B / C"}
    )
    await invoke(method=method, limit=7, offset=0, **args)
    params = offline.call_args.args[0].url.params
    assert params["limit"] == "7" and params["offset"] == "0" and "sort" not in params
    if "q" in args:
        assert params["q"] == args["q"]
    if "dataset" in method:
        assert params["includeFiles"] == "true" and params["latest"] == "false"


@pytest.mark.parametrize(
    "method", ["search_applications_post", "get_status_codes_post", "download_applications_post"]
)
async def test_post_filters(offline, method):
    offline.side_effect = lambda r: httpx.Response(200, json={"count": 0})
    filters = [] if "status" in method else [{"name": "field", "value": ["a"]}]
    opts = {"range_filters_list": filters, "fields_list": ["field"]} if filters else {}
    await invoke(method=method, q="query", **opts)
    request = offline.call_args.args[0]
    data = json.loads(request.content)
    assert request.method == "POST" and data["pagination"] == {"offset": 0, "limit": 100}
    if filters:
        assert data["rangeFilters"] == filters and data["fields"] == ["field"]


async def test_csv_download(offline):
    offline.side_effect = lambda r: httpx.Response(
        200, text="a,b\n1,2\n", headers={"content-type": "text/csv"}
    )
    result = await invoke(method="download_applications", format="csv")
    assert result["content"] == "a,b\n1,2\n"


async def test_auth_no_redirect_or_logging(offline, caplog, monkeypatch):
    offline.side_effect = lambda r: httpx.Response(
        302, headers={"location": "https://example.invalid"}, text="secret"
    )
    result = await invoke(method="search_applications", q="private-text", failure=True)
    assert offline.call_count == 1 and result["status_code"] == 302
    for term in ["secret", "private-text", "fixture-only"]:
        assert term not in str(result) + caplog.text
    monkeypatch.setattr(config, "USPTO_API_KEY", "")
    assert (await invoke(method="get_app", app_num="12345678", failure=True))["status_code"] == 401
    assert offline.call_count == 1


@pytest.mark.parametrize(
    "args",
    [
        {"method": "get_app", "app_num": "1234"},
        {"method": "ppubs_get_patent_by_number", "patent_number": "00"},
        {"method": "ppubs_search_patents", "query": " "},
        {"method": "search_applications", "start": 5},
        {"method": "get_dataset_product", "product_id": "x", "file_data_from_date": "2025-02-29"},
        {
            "method": "get_dataset_product",
            "product_id": "x",
            "file_data_from_date": "2025-03-31",
            "file_data_to_date": "2025-01-01",
        },
        {"method": "search_datasets", "limit": -1},
        {"method": "get_status_codes", "offset": -1},
        {"method": "get_app", "app_num": "12345678", "unknown": True},
    ],
)
async def test_invalid(args):
    assert (await invoke(**args, failure=True))["status_code"] == 400


def search_response(request):
    assert "X-API-KEY" not in request.headers
    if request.url.path == "/pubwebapp/":
        return httpx.Response(200, text="home")
    if request.url.path.endswith("/session"):
        return httpx.Response(
            200, json={"userCase": {"caseId": 3}}, headers={"X-Access-Token": "test"}
        )
    assert request.headers["X-Access-Token"] == "test"
    if request.url.path.endswith("/searchWithBeFamily"):
        data = json.loads(request.content)
        query = data["query"]
        assert query["caseId"] == 3
        return httpx.Response(
            200,
            json={
                "patents": [
                    {"guid": "US-6103599-A", "documentId": "US 6103599 A", "type": "USPAT"}
                ],
                "test": query,
            },
        )
    assert request.url.path.endswith("/US-6103599-A")
    return httpx.Response(200, json={"claimsHtml": "example"})


async def test_independent_searches(offline):
    offline.side_effect = search_response
    a, b = await asyncio.gather(
        invoke(method="ppubs_search_patents", query="one", expand_plurals=False),
        invoke(method="ppubs_search_applications", query="two"),
    )
    assert a["test"]["q"] == "one" and not a["test"]["plurals"]
    assert b["test"]["q"] == "two" and b["test"]["plurals"]
    assert a["test"]["databaseFilters"][0]["databaseName"] == "USPAT"
    assert b["test"]["databaseFilters"][0]["databaseName"] == "US-PGPUB"


async def test_grant_and_full_text(offline):
    offline.side_effect = search_response
    for args in [
        {"method": "ppubs_get_patent_by_number", "patent_number": "US 6,103,599 A"},
        {"method": "ppubs_get_patent_by_number", "patent_number": "US-6103599-A"},
        {"method": "ppubs_get_full_document", "guid": "US-6103599-A", "source_type": "USPAT"},
    ]:
        assert (await invoke(**args))["claimsHtml"] == "example"


async def test_pdf_and_bad_responses(offline):
    pdf = b"%PDF-1.2\nbody\n%%EOF"
    offline.side_effect = [
        httpx.Response(200, content=pdf),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, content=pdf[:10]),
    ]
    args = {"method": "ppubs_download_patent_pdf", "patent_number": 6103599}
    data = await invoke(**args)
    assert base64.b64decode(data["content"]) == pdf
    assert offline.call_args.args[0].url.path.endswith("/downloadPdf/6103599")
    for _ in range(2):
        await invoke(**args, failure=True)


async def test_search_rate_limit_stops_search(offline):
    offline.side_effect = [
        httpx.Response(200),
        httpx.Response(200, json={"userCase": {"caseId": 3}}, headers={"X-Access-Token": "test"}),
        httpx.Response(429),
    ]
    result = await invoke(method="ppubs_search_patents", query="one", failure=True)
    assert result["status_code"] == 429 and offline.call_count == 3


@pytest.mark.parametrize(
    ("name", "arg", "column"),
    [
        ("google_search_patents", "query", "title_localized"),
        ("google_search_by_inventor", "inventor_name", "inventor_harmonized"),
        ("google_search_by_assignee", "assignee_name", "assignee_harmonized"),
        ("google_search_by_cpc", "cpc_code", "cpc"),
    ],
)
async def test_search_sql(name, arg, column):
    with patch.object(
        GoogleBigQueryClient, "_execute", return_value=[{"publication_number": "example"}]
    ) as execute:
        result = await invoke(
            name, **{arg: "A61K"}, start_date=20240101, end_date=20241231, country="au", limit=7
        )
        assert result["count"] == 1
        sql, params = execute.call_args.args
        assert "A61K" not in sql and f"UNNEST({column})" in sql
        assert "publication_number ASC" in sql and "@start_date" in sql
        assert {p.name: p.value for p in params}["country"] == "AU"


async def test_google_bounds(monkeypatch):
    monkeypatch.setattr(config, "BIGQUERY_MAX_RESULTS", 3)
    for options in [
        {"limit": 4},
        {"limit": 0},
        {"offset": -1},
        {"start_date": 20250229},
        {"end_date": 20230101, "start_date": 20240101},
    ]:
        result = await invoke(
            "google_search_patents", query="foo", failure=True, **{"limit": 1, **options}
        )
        assert result["status_code"] == 400


async def test_localisations_are_not_claim_numbers():
    texts = [{"text": "eins", "language": "de"}, {"text": "one", "language": "en"}]
    with patch.object(
        GoogleBigQueryClient,
        "_execute",
        return_value=[{"claims_localized": texts, "description_localized": texts}],
    ):
        args = {"publication_number": "US-6103599-A"}
        claims = await invoke("google_get_patent_claims", **args)
        assert claims["language_count"] == 2 and claims["claims_count"] is None
        assert "claim_num" not in claims["claims"][0]
        assert (await invoke("google_get_patent_description", **args))["description"] == "one"
        assert "patent" in await invoke("google_get_patent", **args)


async def test_billing_limit_and_timeout(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLOUD_PROJECT", "fixture")
    with patch("patent_mcp_server.google.bigquery_client.bigquery.Client") as create:
        client = create.return_value.__enter__.return_value
        job = client.query.return_value
        job.total_bytes_processed = 1000
        job.result.side_effect = TimeoutError
        result = await invoke("google_get_patent", publication_number="US-6103599-A", failure=True)
        assert result["status_code"] == 504
        job.cancel.assert_called_once()
        assert (
            client.query.call_args.kwargs["job_config"].maximum_bytes_billed
            == config.BIGQUERY_MAX_BYTES_BILLED
        )
        create.return_value.__exit__.assert_called_once()


async def test_estimates_do_not_run_queries(monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLOUD_PROJECT", "fixture")
    monkeypatch.setattr(config, "BIGQUERY_MAX_BYTES_BILLED", 1000)
    with patch("patent_mcp_server.google.bigquery_client.bigquery.Client") as create:
        client = create.return_value.__enter__.return_value
        client.query.return_value.total_bytes_processed = 5000
        result = await invoke("google_search_patents", query="example", dry_run=True)
        assert result["estimated_bytes"] == 5000
        error = await invoke("google_search_patents", query="example", failure=True)
        assert error["status_code"] == 413
        assert client.query.call_count == 2
        assert all(call.kwargs["job_config"].dry_run for call in client.query.call_args_list)


async def test_international_numbers_and_empty_search(offline):
    offline.side_effect = [httpx.Response(200, json={"count": 1}), httpx.Response(404)]
    await invoke(method="get_app", app_num="PCT/US2004/027676")
    assert offline.call_args.args[0].url.path.endswith("/PCTUS2004027676")
    result = await invoke(method="search_applications", q="example", failure=True)
    assert "no matching records" in result["message"]


@pytest.mark.parametrize(
    "body,expected",
    [
        ({"numFound": 7, "patents": None}, None),
        ({"numFound": 0, "patents": None}, []),
        ({"numFound": 1, "patents": None, "docs": [{"guid": "one"}]}, [{"guid": "one"}]),
    ],
)
async def test_null_patent_collection(monkeypatch, body, expected):
    from patent_mcp_server.uspto import ppubs_uspto_gov as ppubs

    async def respond(*args, **kwargs):
        return httpx.Response(200, json=body)

    monkeypatch.setattr(ppubs, "request", respond)
    async with httpx.AsyncClient() as client:
        query = ppubs.PpubsClient(client).run_query("test", "USPAT")
        if expected is None:
            with pytest.raises(ppubs.PatentError, match="Unexpected patent search response"):
                await query
        else:
            assert (await query)["patents"] == expected


@pytest.mark.parametrize("step", ["/session", "/searchWithBeFamily", "/US-6103599-A"])
async def test_grant_lookup_retries_only_stalled_step(offline, step):
    paths = []

    def respond(request):
        path = request.url.path
        paths.append(path)
        if path.endswith(step) and paths.count(path) == 1:
            raise httpx.ReadTimeout("stalled")
        return search_response(request)

    offline.side_effect = respond
    with patch("asyncio.sleep", return_value=None):
        grant = await invoke(method="ppubs_get_patent_by_number", patent_number="6103599")
    assert grant["claimsHtml"] == "example"
    assert len(paths) == 5
    assert sum(path.endswith(step) for path in paths) == 2


async def test_public_search_limits_retries_across_requests(offline):
    def respond(request):
        if offline.call_count in (1, 3, 4):
            raise httpx.ConnectTimeout("stalled")
        return search_response(request)

    offline.side_effect = respond
    with patch("asyncio.sleep", return_value=None):
        result = await invoke(
            method="ppubs_get_patent_by_number", patent_number="6103599", failure=True
        )
    assert result["status_code"] == 504
    assert offline.call_count == 4


async def test_public_search_deadline_returns_a_tool_error(monkeypatch):
    from patent_mcp_server.uspto import ppubs_uspto_gov as ppubs

    async def stalled(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(ppubs, "PUBLIC_SEARCH_DEADLINE_SECONDS", 0.02)
    monkeypatch.setattr(ppubs, "request", stalled)
    result = await invoke(
        method="ppubs_get_patent_by_number", patent_number="6103599", failure=True
    )
    assert result["status_code"] == 504
    assert "deadline" in result["message"]


async def test_slow_session_finishes_without_restarting(offline, monkeypatch):
    loop = asyncio.get_running_loop()
    clock = loop.time
    elapsed_seconds = 0
    monkeypatch.setattr(loop, "time", lambda: clock() + elapsed_seconds)

    async def respond(request):
        nonlocal elapsed_seconds
        if request.url.path.endswith("/session"):
            # Advance past the former 15-second cap and let due timers run.
            elapsed_seconds += 16
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        return search_response(request)

    offline.side_effect = respond
    result = await invoke(method="ppubs_get_patent_by_number", patent_number="US-6103599-A")
    assert result["claimsHtml"] == "example"
    assert offline.call_count == 3


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("ppubs_search_patents", {"query": "one", "limit": 1}),
        ("ppubs_search_applications", {"query": "two", "limit": 1}),
        ("ppubs_get_full_document", {"guid": "US-6103599-A", "source_type": "USPAT"}),
        ("ppubs_get_patent_by_number", {"patent_number": "US-6103599-A"}),
    ],
)
async def test_slow_session_and_result_share_one_budget(offline, monkeypatch, method, params):
    loop = asyncio.get_running_loop()
    clock = loop.time
    elapsed = 0
    monkeypatch.setattr(loop, "time", lambda: clock() + elapsed)

    async def respond(request):
        nonlocal elapsed
        if request.url.path.endswith(("/session", "/searchWithBeFamily", "/US-6103599-A")):
            delay = 162 if request.url.path.endswith("/session") else 30
            read = request.extensions["timeout"]["read"]
            if read is not None and read < delay:
                raise httpx.ReadTimeout("response would arrive after read timeout")
            elapsed += delay
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        return search_response(request)

    offline.side_effect = respond
    result = await invoke(method=method, **params)
    if "query" in params:
        assert result["patents"][0]["guid"] == "US-6103599-A"
    else:
        assert result["claimsHtml"] == "example"
    assert offline.call_count == 3


async def test_operator_can_set_a_shorter_public_search_timeout(offline, monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_SEARCH_READ_TIMEOUT", 12)
    offline.side_effect = search_response
    await invoke(method="ppubs_search_patents", query="one", limit=1)
    assert all(call.args[0].extensions["timeout"]["read"] == 12 for call in offline.call_args_list)


async def test_complete_grant_identifier_skips_search(offline):
    offline.side_effect = search_response
    result = await invoke(method="ppubs_get_patent_by_number", patent_number="US-6103599-A")
    assert result["claimsHtml"] == "example"
    assert [call.args[0].url.path for call in offline.call_args_list] == [
        "/pubwebapp/",
        "/api/users/me/session",
        "/api/patents/highlight/US-6103599-A",
    ]


async def test_missing_grant_kind_falls_back_to_number_search(offline):
    def respond(request):
        if request.url.path.endswith("/US-6103599-B1"):
            return httpx.Response(404)
        return search_response(request)

    offline.side_effect = respond
    result = await invoke(method="ppubs_get_patent_by_number", patent_number="US-6103599-B1")
    assert result["claimsHtml"] == "example"
    assert offline.call_count == 5


@pytest.mark.parametrize(
    ("step", "seconds"),
    [("/pubwebapp/", 45), ("/session", 180), ("/US-6103599-A", 90)],
)
async def test_stalled_step_retries_before_public_search_deadline(
    offline, monkeypatch, step, seconds
):
    loop = asyncio.get_running_loop()
    clock = loop.time
    elapsed = 0
    monkeypatch.setattr(loop, "time", lambda: clock() + elapsed)
    paths = []
    sleep = asyncio.sleep

    async def respond(request):
        nonlocal elapsed
        path = request.url.path
        paths.append(path)
        if path.endswith(step) and paths.count(path) == 1:
            elapsed += seconds + 1
            await sleep(0)
            await sleep(0)
            pytest.fail("Stalled step was not cancelled")
        return search_response(request)

    offline.side_effect = respond
    with patch("asyncio.sleep", return_value=None):
        result = await invoke(method="ppubs_get_patent_by_number", patent_number="US-6103599-A")
    assert result["claimsHtml"] == "example"
    assert len(paths) == 4
    assert sum(path.endswith(step) for path in paths) == 2


async def test_cancelled_lookup_does_not_retry(offline):
    async def cancel(request):
        raise asyncio.CancelledError

    offline.side_effect = cancel
    with pytest.raises(asyncio.CancelledError):
        await invoke(method="ppubs_get_patent_by_number", patent_number="US-6103599-A")
    assert offline.call_count == 1
