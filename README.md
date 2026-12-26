# Patents MCP server

This [OpenPharma fork](https://github.com/openpharma-org/patents-mcp) exposes eight read-only tools over MCP stdio. Patent Public Search works without a key. The USPTO Open Data Portal and Google BigQuery need separate configuration.

## Setup

Install Python 3.15 and uv. From this directory run the following commands.

```sh
uv sync --locked
uv run --locked pytest
uv run --locked patent-mcp-server
```

An MCP client can launch `uv` with arguments `["--directory", "/absolute/path/to/patents-mcp", "run", "--locked", "patent-mcp-server"]`. The installed entry point and `python -m patent_mcp_server` both start the server. Only MCP traffic goes to stdout.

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

For example, `{"method":"ppubs_get_patent_by_number","patent_number":"6103599"}` returns the full grant. Public Search and PDF access depend on the availability of USPTO web services. Downloads are limited to 32 MiB before base64 encoding. The default request timeout is 30 seconds and the PDF deadline is 45 seconds.

## Google Patents

Use `google_search_patents` with `query`, `google_search_by_inventor` with `inventor_name`, `google_search_by_assignee` with `assignee_name` or `google_search_by_cpc` with `cpc_code`. These tools accept optional `country` (default US), `offset`, `limit`, `start_date` and `end_date`. Dates are inclusive publication dates as YYYYMMDD integers.

Use `google_get_patent` for bibliographic details and abstracts, `google_get_patent_claims` or `google_get_patent_description` with a `publication_number` such as `US-6103599-A`. A localised claims record can contain many claims. The result reports `language_count` and leaves `claims_count` null. Descriptions retain the language versions separately.

## Development

Run `uv run ruff check`, `uv run ruff format --check`, `uv run ty check` and `uv build`. Tests use offline fixtures. After a dependency upgrade, refresh BioClaw’s `container/patents-requirements.txt` using `uv export --locked --no-dev --no-emit-project --no-header --no-annotate` and rebuild both images.
