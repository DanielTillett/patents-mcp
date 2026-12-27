# Patents MCP server

Search published patents and applications through USPTO services and optional Google BigQuery tools.

Public Search works without a key. The Open Data Portal requires `USPTO_API_KEY`. Google queries can incur charges. Estimate the scan with `dry_run: true` before executing a query. Do not submit confidential material.

## Connect a client

Use Python 3.15 and uv. Run these commands in the repository directory.

```sh
uv sync --locked
uv run --locked pytest
```

Replace `/absolute/path/to` with the directory that contains your checkout. Add this entry to your client’s Model Context Protocol (MCP) configuration. The client starts the server over standard input and output.

```json
{
  "mcpServers": {
    "patents": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/to/patents-mcp",
        "run",
        "--locked",
        "patent-mcp-server"
      ]
    }
  }
}
```

## Try a request

Select `uspto_patents` in your MCP client. Pass this JSON as the tool arguments.

```json
{
  "method": "ppubs_search_patents",
  "query": "(\"6103599\").pn.",
  "limit": 1
}
```

## Use with BioClaw

Set `PATENTS_MCP_SERVER_PATH` in BioClaw’s `.env` to the absolute path of this checkout. Run `npm run test:patents` from BioClaw to check the [whole suite](https://github.com/DanielTillett/bioclaw/blob/main/docs/servers.md). Prepare the other servers in the suite first.

## Operation reference

The server exposes 8 tools and 30 operations.

### `uspto_patents`

Pass one of these values in `method`. Use `tools/list` to check the input schema. Each row shows the other fields in one example request. A dash means the example used only `method`.

| Method | Example fields |
| --- | --- |
| `ppubs_search_patents` | `query`, `limit` |
| `ppubs_search_applications` | `query`, `limit` |
| `ppubs_get_full_document` | `guid`, `source_type` |
| `ppubs_get_patent_by_number` | `patent_number` |
| `ppubs_download_patent_pdf` | `patent_number` |
| `get_app` | `app_num` |
| `get_app_metadata` | `app_num` |
| `get_app_adjustment` | `app_num` |
| `get_app_assignment` | `app_num` |
| `get_app_attorney` | `app_num` |
| `get_app_continuity` | `app_num` |
| `get_app_foreign_priority` | `app_num` |
| `get_app_transactions` | `app_num` |
| `get_app_documents` | `app_num` |
| `get_app_associated_documents` | `app_num` |
| `search_applications` | `q`, `limit` |
| `search_applications_post` | `q`, `limit` |
| `download_applications` | `q`, `limit` |
| `download_applications_post` | `q`, `limit` |
| `get_status_codes` | `q`, `limit` |
| `get_status_codes_post` | `q`, `limit` |
| `search_datasets` | `q`, `limit` |
| `get_dataset_product` | `product_id`, `limit` |

### Other tools

These tools take arguments directly. Use `tools/list` for the full schema. A dash means that the schema has no required fields.

| Tool | Required fields |
| --- | --- |
| `google_search_patents` | `query` |
| `google_search_by_inventor` | `inventor_name` |
| `google_search_by_assignee` | `assignee_name` |
| `google_search_by_cpc` | `cpc_code` |
| `google_get_patent` | `publication_number` |
| `google_get_patent_claims` | `publication_number` |
| `google_get_patent_description` | `publication_number` |

## Provider settings

Pass settings through the environment or an untracked `.env` in the checkout. Keep credentials out of source control. Search terms go to the selected provider. Do not submit unpublished or confidential information without permission.

- Set `USPTO_API_KEY` for the [Open Data Portal](https://data.uspto.gov/apis/getting-started).
- To opt into Google Patents, set `GOOGLE_CLOUD_PROJECT` and configure [Application Default Credentials](https://cloud.google.com/docs/authentication/application-default-credentials). BigQuery queries can incur charges. The default `BIGQUERY_MAX_BYTES_BILLED` is 10,000,000,000 bytes per query. All seven tools exceeded the 10 GB cap in dry runs on 26 Dec 2026. Even a single result required estimated scans ranging from 63 GB to 1.16 TB. A result limit does not limit the data scanned. Pass `dry_run: true` to any Google tool to estimate bytes without executing the query. The server also checks the estimated scan before a normal query and retains the provider’s billing limit. To run larger queries you need an explicitly higher cap. Review [BigQuery cost controls](https://docs.cloud.google.com/bigquery/docs/running-queries#dry-run) first. `BIGQUERY_LOCATION` defaults to US and `BIGQUERY_DATASET` to `patents-public-data.patents`.
- BioClaw uses `PATENTS_MCP_SERVER_PATH` for the host checkout, `USPTO_API_KEY` for ODP, and `PATENTS_GOOGLE_CLOUD_PROJECT`, `PATENTS_GOOGLE_APPLICATION_CREDENTIALS` and `PATENTS_BIGQUERY_MAX_BYTES_BILLED` for optional Google settings. A credential file must already be accessible inside the container. Neither build mode copies host credentials into the image.

## USPTO tools

Call `uspto_patents` with a `method` and its fields. Successful calls return JSON in both text and structured content. Downloads and large responses use JSON text only to avoid duplicating the payload. Errors set `isError` and include a message and status code. Searches accept a `limit` of 1–500, default 100. Check provider-specific limits before requesting a large page.

| Method | Arguments |
| --- | --- |
| `ppubs_search_patents`, `ppubs_search_applications` | `query` in [Patent Public Search](https://www.uspto.gov/patents/search/patent-public-search) syntax. Optional `start`, `limit`, `sort`, `default_operator`, `expand_plurals`, `british_equivalents` |
| `ppubs_get_full_document` | `guid` and `source_type` from a result’s `guid` and `type` |
| `ppubs_get_patent_by_number`, `ppubs_download_patent_pdf` | `patent_number` for a US grant. The PDF response includes base64 `content` |
| `get_app`, `get_app_metadata`, `get_app_adjustment`, `get_app_assignment`, `get_app_attorney` | `app_num`, an eight-digit US application number or a PCT identifier such as `PCTUS2004027676` where supported |
| `get_app_continuity`, `get_app_foreign_priority`, `get_app_transactions`, `get_app_documents`, `get_app_associated_documents` | `app_num` |
| `search_applications`, `download_applications` | `q`, `offset`, `limit` and optional `fields`, `sort`, `filters`, `range_filters`. Search supports `facets`. Download supports `format` (json or csv) |
| `search_applications_post`, `download_applications_post` | As above, with arrays `fields_list`, `sort_list`, `filters_list`, `range_filters_list` and, for search, `facets_list` |
| `get_status_codes`, `get_status_codes_post` | `q`, `offset` and `limit` |
| `search_datasets` | `q`, `product_title`, `product_description`, `product_short_name`, `labels`, `categories`, `datasets`, `file_types`, `facets` and pagination |
| `get_dataset_product` | `product_id` and optional `file_data_from_date` and `file_data_to_date` in YYYY-MM-DD format |

Public Search groups documents by family. Compare `totalResults` and `numberOfFamilies`. In a live test, `numFound` counted families while `patents` contained individual grants. Check continuations separately for a comprehensive search.

For example, `{"method":"ppubs_get_patent_by_number","patent_number":"6103599"}` returns the full grant. Public Search and PDF access depend on the availability of USPTO web services. Downloads are limited to 32 MiB before base64 encoding. A complete grant identifier such as `US-6103599-A` lets the server request the document directly.

Public Search reads the counts from the search response. Session setup, retrieval and up to two retries share a 270-second deadline. While retries remain, opening the search page allows 45 seconds, session creation allows 180 seconds and each result request allows 90 seconds. A stalled step retries without repeating completed steps. The last attempt can use the remaining time. Set the MCP caller timeout to at least 300 seconds. Other request timeouts default to 30 seconds. Setting `REQUEST_TIMEOUT` overrides that default and adds a read timeout to Public Search. The overall deadline still applies. Only timeouts and HTTP 504 responses trigger retries. PDF downloads have a separate 45-second deadline.

## Google Patents

Use `google_search_patents` with `query`, `google_search_by_inventor` with `inventor_name`, `google_search_by_assignee` with `assignee_name` or `google_search_by_cpc` with `cpc_code`. These tools accept optional `country` (default US), `offset`, `limit`, `start_date` and `end_date`. Dates are inclusive publication dates as YYYYMMDD integers.

Use `google_get_patent` for bibliographic details and abstracts, `google_get_patent_claims` or `google_get_patent_description` with a `publication_number` such as `US-6103599-A`. A localised claims record can contain many claims. The result reports `language_count` and leaves `claims_count` null. Descriptions retain the language versions separately.

## Development

Run `uv run ruff check`, `uv run ruff format --check`, `uv run ty check` and `uv build`. Tests use offline fixtures. After a dependency upgrade, refresh BioClaw’s `container/patents-requirements.txt` using `uv export --locked --no-dev --no-emit-project --no-header --no-annotate` and rebuild both images.
