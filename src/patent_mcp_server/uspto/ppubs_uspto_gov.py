"""USPTO Patent Public Search. Each call owns its session and query template."""

import asyncio
import base64
import json
import re
from pathlib import Path

import httpx

from ..config import config
from ..util.errors import PatentError
from ..util.http import client, payload, request

PUBLIC_SEARCH_DEADLINE_SECONDS = 270
# Reserve time for another attempt without interrupting slow session creation.
STEP_TIMEOUTS = {"/pubwebapp/": 45, "/api/users/me/session": 180}
RESULT_TIMEOUT_SECONDS = 90
TEMPLATE = Path(__file__).parent.parent / "json" / "search_query.json"
SEARCHES = {"ppubs_search_patents": "USPAT", "ppubs_search_applications": "US-PGPUB"}


def identifier(value):
    if not isinstance(value, (str, int)) or not re.fullmatch(r"[\w-][\w.-]*", str(value)):
        raise PatentError("Expected a valid USPTO identifier.")
    return str(value)


def grant_number(value):
    number = str(value).strip().upper().replace(",", "").replace(" ", "").replace("-", "")
    match = re.fullmatch(r"(?:US)?(RE|D|PP|H|T|X|AI)?0*(\d{1,8})(?:[A-Z]\d?)?", number)
    if not match or not int(match[2]):
        raise PatentError("Use a US grant number, for example 6103599.")
    return (match[1] or "") + str(int(match[2]))


class PpubsClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.case_id = None
        self.retries_left = 2

    async def _request(self, method, path, **kwargs):
        limit = STEP_TIMEOUTS.get(path, RESULT_TIMEOUT_SECONDS)
        while True:
            try:
                # Let the final attempt use the remaining lookup deadline.
                async with asyncio.timeout(limit if self.retries_left else None):
                    return await request(self.http, method, path, **kwargs)
            except TimeoutError:
                if not self.retries_left:
                    raise
            except PatentError as exc:
                if exc.status != 504 or not self.retries_left:
                    raise
            self.retries_left -= 1
            await asyncio.sleep(0.5 if self.retries_left else 1)

    async def start(self):
        await self._request("GET", "/pubwebapp/")
        response = await self._request(
            "POST", "/api/users/me/session", json=-1, headers={"X-Access-Token": "null"}
        )
        case = payload(response).get("userCase")
        token = response.headers.get("X-Access-Token")
        if not isinstance(case, dict) or not case.get("caseId") or not token:
            raise PatentError("USPTO Public Search did not issue a session.", 502)
        self.case_id = case["caseId"]
        self.http.headers["X-Access-Token"] = token

    async def run_query(
        self,
        query,
        source,
        start=0,
        limit=100,
        sort="date_publ desc",
        default_operator="OR",
        expand_plurals=True,
        british_equivalents=True,
    ):
        data = json.loads(TEMPLATE.read_text())
        data.update(start=start, pageCount=limit, sort=sort)
        data["query"].update(
            caseId=self.case_id,
            op=default_operator,
            q=query,
            queryName=query,
            userEnteredQuery=query,
            databaseFilters=[{"databaseName": source, "countryCodes": []}],
            plurals=expand_plurals,
            britishEquivalents=british_equivalents,
        )
        # The search response already includes the counts for this query.
        result = payload(await self._request("POST", "/api/searches/searchWithBeFamily", json=data))
        records = result.get("patents")
        if records is None:
            records = result.get("docs")
        if records is None and result.get("numFound", result.get("total")) == 0:
            return {**result, "patents": []}
        if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
            raise PatentError("Unexpected patent search response.", 502)
        total = result.get("numFound", result.get("total"))
        if isinstance(total, int) and start < total and not records:
            raise PatentError("Incomplete patent search response.", 502)
        return {**result, "patents": records}

    async def lookup(self, number):
        result = await self.run_query(f'("{number}").pn.', "USPAT", limit=5)
        for row in result.get("patents") or result.get("docs") or []:
            if not isinstance(row, dict):
                continue
            reported = row.get("patentNumber") or row.get("documentId") or row.get("guid")
            try:
                if grant_number(reported) != number:
                    continue
            except PatentError:
                continue
            if not row.get("guid"):
                raise PatentError("Missing patent document identifier.", 502)
            return row
        raise PatentError("No matching grant found.", 404)

    async def get_document(self, guid, source_type):
        return payload(
            await self._request(
                "GET",
                f"/api/patents/highlight/{identifier(guid)}",
                params={"queryId": 1, "source": source_type, "includeSections": True},
            )
        )


async def download_pdf(number: str) -> dict:
    # The public grant PDF endpoint does not require a browser print job.
    try:
        async with asyncio.timeout(config.PRINT_TIMEOUT), client(config.IMAGE_BASE_URL) as http:
            pdf = await request(http, "GET", f"/dirsearch-public/print/downloadPdf/{number}")
    except TimeoutError as exc:
        raise PatentError("The USPTO PDF download timed out.", 504) from exc
    if not pdf.content.startswith(b"%PDF-") or b"%%EOF" not in pdf.content[-2048:]:
        raise PatentError("USPTO did not return a complete PDF.", 502)
    return {
        "success": True,
        "filename": f"US-{number}.pdf",
        "content_type": "application/pdf",
        "content": base64.b64encode(pdf.content).decode(),
    }


async def execute(method: str, args: dict) -> dict:
    number = grant_number(args["patent_number"]) if "patent_number" in args else None
    if number and method == "ppubs_download_patent_pdf":
        return await download_pdf(number)
    if "guid" in args:
        identifier(args["guid"])
    # Leave time for the MCP client to receive a structured timeout error.
    try:
        async with asyncio.timeout(PUBLIC_SEARCH_DEADLINE_SECONDS):
            return await _public_search(method, args, number)
    except TimeoutError as exc:
        raise PatentError("USPTO Public Search deadline exceeded.", 504) from exc


async def _public_search(method, args, number):
    async with client(config.PPUBS_BASE_URL) as http:
        # A configured HTTPX read timeout can expire before the step deadline.
        http.timeout = httpx.Timeout(config.REQUEST_TIMEOUT, read=config.PUBLIC_SEARCH_READ_TIMEOUT)
        http.headers.update(
            {
                "Origin": config.PPUBS_BASE_URL,
                "Referer": config.PPUBS_BASE_URL + "/pubwebapp/",
                "X-Requested-With": "XMLHttpRequest",
            }
        )
        service = PpubsClient(http)
        await service.start()
        if method in SEARCHES:
            return await service.run_query(source=SEARCHES[method], **args)
        if method == "ppubs_get_full_document":
            return await service.get_document(**args)
        # A complete grant identifier can go straight to the document endpoint.
        # Keep number lookup for bare numbers and unrecognised kind codes.
        guid = str(args["patent_number"]).strip().upper()
        if re.fullmatch(r"US-[1-9]\d{0,7}-(?:A|B1|B2)", guid):
            try:
                return await service.get_document(guid, "USPAT")
            except PatentError as exc:
                if exc.status != 404:
                    raise
        row = await service.lookup(number)
        return await service.get_document(row["guid"], row.get("type") or "USPAT")
