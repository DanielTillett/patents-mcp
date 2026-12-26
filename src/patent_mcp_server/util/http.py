import httpx

from ..config import config
from .errors import PatentError

MAX_BYTES = 32 * 1024 * 1024


def client(base: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base,
        headers={"User-Agent": config.USER_AGENT},
        http2=True,
        follow_redirects=False,
        timeout=config.REQUEST_TIMEOUT,
    )


async def request(http: httpx.AsyncClient, method: str, path: str, **kwargs) -> httpx.Response:
    try:
        async with http.stream(method, path, **kwargs) as response:
            status = response.status_code
            if not response.is_success:
                advice = {
                    401: "Check access settings.",
                    403: "Access was denied.",
                    404: "Record not found.",
                    429: "Rate limit reached. Retry later.",
                }
                raise PatentError(
                    f"USPTO returned HTTP {status}. {advice.get(status, '')}".strip(), status
                )
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_BYTES:
                    raise PatentError("USPTO response exceeds 32 MiB. Narrow the request.", 413)
                data.extend(chunk)
            # Preserve headers such as the session token without decompressing the body twice.
            return httpx.Response(
                status,
                headers={
                    k: v
                    for k, v in response.headers.items()
                    if k not in ("content-encoding", "content-length")
                },
                content=bytes(data),
            )
    except httpx.TimeoutException as exc:
        raise PatentError("USPTO request timed out.", 504) from exc
    except httpx.HTTPError as exc:
        raise PatentError("Could not complete the USPTO request.", 502) from exc


def payload(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError as exc:
        raise PatentError("Expected JSON from USPTO.", 502) from exc
    if not isinstance(data, dict) or data.get("error"):
        raise PatentError("USPTO returned an invalid response or rejected the request.", 502)
    return data
