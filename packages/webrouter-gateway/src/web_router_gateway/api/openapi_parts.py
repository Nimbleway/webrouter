"""What each route adds to the OpenAPI document: its response model and summary, and the catalogue's two reads."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from web_router.types import ExtractResponse, SearchResponse
from web_router.types_answer import AnswerResponse
from web_router.types_live_data import LiveDataResponse, LiveDataSource, LiveDataSourcePage
from web_router_gateway.api.live_data import SOURCE_PATH, SOURCES_PATH, SourceQuery, SourcesQuery

RESPONSE_OF: dict[str, type[BaseModel]] = {
    "search": SearchResponse,
    "extract": ExtractResponse,
    "answer": AnswerResponse,
    "live_data": LiveDataResponse,
}
SUMMARIES = {
    "search": "Search the web",
    "extract": "Read pages as text",
    "answer": "A written answer with its sources",
    "live_data": "Run a backend's ready-made scraper for one site",
}
CATALOGUE_MODELS: tuple[type[BaseModel], ...] = (LiveDataSourcePage, LiveDataSource)
"""The catalogue reads' response models, beside the calls' own."""
NAME_PARAMETER = {
    "name": "name",
    "in": "path",
    "required": True,
    "description": "The source's name as the backend lists it; it may hold a slash, as in owner/actor.",
    "schema": {"type": "string", "minLength": 1},
}


def catalogue_paths(ref: str, errors: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """The catalogue's ``GET`` operations, their responses named by ``ref`` and their refusals by ``errors``."""
    reads: tuple[tuple[str, str, str, type[BaseModel]], ...] = (
        (SOURCES_PATH, "live_data_sources", "List or search a backend's live data sources", SourcesQuery),
        (SOURCE_PATH, "live_data_source", "Describe one live data source", SourceQuery),
    )
    paths: dict[str, Any] = {}
    for (path, operation, summary, query), model in zip(reads, CATALOGUE_MODELS, strict=True):
        ok = {
            "description": "Not billed; 'raw' is present only when include_raw was true.",
            "content": {"application/json": {"schema": {"$ref": ref.format(model=model.__name__)}}},
        }
        named = [NAME_PARAMETER] if "{name}" in path else []
        parameters = named + _query_parameters(query)
        responses = {"200": ok, **errors()}
        paths[path] = {
            "get": {"operationId": operation, "summary": summary, "parameters": parameters, "responses": responses}
        }
    return paths


def _query_parameters(model: type[BaseModel]) -> list[dict[str, Any]]:
    schema = model.model_json_schema()
    required = set(schema.get("required", ()))
    parameters = []
    for name, field in schema["properties"].items():
        description = field.pop("description", None)
        field.pop("title", None)
        parameter = {"name": name, "in": "query", "required": name in required, "schema": field}
        parameters.append({**parameter, "description": description} if description else parameter)
    return parameters
