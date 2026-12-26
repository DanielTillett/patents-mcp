import asyncio
import threading
from unittest.mock import Mock, patch

import pytest

from patent_mcp_server.config import config
from patent_mcp_server.google.bigquery_client import GoogleBigQueryClient


@pytest.mark.parametrize("stage", ["estimate", "submit", "result"])
async def test_cancel_query(monkeypatch, stage):
    monkeypatch.setattr(config, "GOOGLE_CLOUD_PROJECT", "fixture")
    monkeypatch.setattr(config, "BIGQUERY_MAX_BYTES_BILLED", 1000)
    started, release, closed = threading.Event(), threading.Event(), threading.Event()
    job = Mock()

    def block(at):
        if stage == at:
            started.set()
            assert release.wait(5)

    def query(*args, job_config, **kwargs):
        if job_config.dry_run:
            block("estimate")
            return Mock(total_bytes_processed=1)
        block("submit")
        return job

    job.result.side_effect = lambda **kw: block("result") or []
    job.cancel.side_effect = release.set
    with patch("patent_mcp_server.google.bigquery_client.bigquery.Client") as factory:
        client = factory.return_value
        client.__exit__.side_effect = lambda *args: closed.set()
        submit = client.__enter__.return_value.query
        submit.side_effect = query
        task = asyncio.create_task(
            GoogleBigQueryClient().execute("google_search_patents", {"query": "example"})
        )
        assert await asyncio.to_thread(started.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        if stage != "result":
            release.set()
        assert await asyncio.to_thread(closed.wait, 5)
        if stage == "estimate":
            assert submit.call_count == 1
        else:
            job.cancel.assert_called_once()
