"""MCP inputs for the unified USPTO tool."""

from .uspto.api_uspto_gov import DETAILS
from .uspto.ppubs_uspto_gov import SEARCHES

PUBLIC_SEARCH = "query start limit sort default_operator expand_plurals british_equivalents"
APP_SEARCH = "q offset limit sort filters range_filters fields"
APP_POST = "q offset limit sort_list filters_list range_filters_list fields_list"
METHODS = {
    **dict.fromkeys(SEARCHES, PUBLIC_SEARCH),
    "ppubs_get_full_document": "guid source_type",
    "ppubs_get_patent_by_number": "patent_number",
    "ppubs_download_patent_pdf": "patent_number",
    **dict.fromkeys(DETAILS, "app_num"),
    "search_applications": APP_SEARCH + " facets",
    "search_applications_post": APP_POST + " facets_list",
    "download_applications": APP_SEARCH + " format",
    "download_applications_post": APP_POST + " format",
    "get_status_codes": "q offset limit",
    "get_status_codes_post": "q offset limit",
    "search_datasets": "q offset limit product_title product_description product_short_name facets include_files latest labels categories datasets file_types",
    "get_dataset_product": "product_id file_data_from_date file_data_to_date offset limit include_files latest",
}
REQUIRED = {
    **dict.fromkeys(SEARCHES, "query"),
    "ppubs_get_full_document": "guid source_type",
    "ppubs_get_patent_by_number": "patent_number",
    "ppubs_download_patent_pdf": "patent_number",
    **dict.fromkeys(DETAILS, "app_num"),
    "get_dataset_product": "product_id",
}

TEXT = {"type": "string", "pattern": r"\S", "maxLength": 8192}
POSITION = {"type": "integer", "minimum": 0}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 500}
DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
FLAGS = {"type": "boolean"}
PROPERTIES = {
    **dict.fromkeys(sorted({field for keys in METHODS.values() for field in keys.split()}), TEXT),
    "method": {"type": "string", "enum": list(METHODS)},
    "query": {
        **TEXT,
        "description": "Patent Public Search expression. Use q for Open Data Portal searches.",
    },
    "patent_number": {"anyOf": [TEXT, {"type": "integer", "minimum": 1}]},
    "source_type": {"enum": ["USPAT", "US-PGPUB", "USOCR"]},
    "default_operator": {"enum": ["AND", "OR"]},
    "format": {"enum": ["csv", "json", "CSV", "JSON"]},
    "start": POSITION,
    "offset": POSITION,
    "limit": LIMIT,
    "expand_plurals": FLAGS,
    "british_equivalents": FLAGS,
    "include_files": FLAGS,
    "latest": FLAGS,
    "file_data_from_date": DATE,
    "file_data_to_date": DATE,
    **{
        key: {"type": "array", "items": {"type": "object"}}
        for key in ("sort_list", "filters_list", "range_filters_list")
    },
    **{key: {"type": "array", "items": TEXT} for key in ("fields_list", "facets_list")},
}
