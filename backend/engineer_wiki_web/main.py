from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .config import load_config
from .settings import Settings
from .validation import validate_knowledge_base
from .reader import (
    ReaderError,
    load_published_snapshot_data,
    read_published_page,
    read_published_snapshot,
)
from .search import SearchError, search_published_snapshot
from .graph import GraphError, build_published_graph

app = FastAPI(
    title="Engineer Wiki Web API",
    version="0.1.0",
    description="本地工程知识库管理 API",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["Content-Type"],
)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "engineer-wiki-web"}


def _load_catalog():
    settings = Settings.from_env()
    result = load_config(settings)
    if result.config is None:
        return settings, result, []

    entries = []
    for knowledge_base in result.config.knowledge_bases:
        validation = validate_knowledge_base(knowledge_base, settings.workspace_root)
        entries.append(
            {
                "knowledge_base": knowledge_base.model_dump(mode="json"),
                "validation": validation.model_dump(mode="json"),
            }
        )
    return settings, result, entries


@app.get("/api/v1/knowledge-bases")
def list_knowledge_bases() -> dict:
    settings, result, entries = _load_catalog()
    return {
        "config_status": result.status,
        "config_file": settings.config_display_path,
        "errors": result.errors,
        "knowledge_bases": [
            {
                **entry["knowledge_base"],
                "validation": entry["validation"],
            }
            for entry in entries
        ],
    }


@app.get("/api/v1/knowledge-bases/{knowledge_base_id}")
def get_knowledge_base(knowledge_base_id: str) -> dict:
    settings, result, entries = _load_catalog()
    if result.config is None:
        raise HTTPException(
            status_code=503,
            detail={"config_status": result.status, "errors": result.errors},
        )

    for entry in entries:
        if entry["knowledge_base"]["knowledge_base_id"] == knowledge_base_id:
            return {
                "config_file": settings.config_display_path,
                **entry,
            }
    raise HTTPException(status_code=404, detail="Knowledge Base 不存在")


def _load_reader_knowledge_base(knowledge_base_id: str):
    settings = Settings.from_env()
    result = load_config(settings)
    if result.config is None:
        raise HTTPException(
            status_code=503,
            detail={"config_status": result.status, "errors": result.errors},
        )
    for knowledge_base in result.config.knowledge_bases:
        if knowledge_base.knowledge_base_id == knowledge_base_id:
            return settings, knowledge_base
    raise HTTPException(status_code=404, detail="Knowledge Base 不存在")


def _reader_error(error: ReaderError) -> HTTPException:
    status_code = 404 if error.code in {"page_not_found", "invalid_page_id"} else 409
    return HTTPException(
        status_code=status_code,
        detail={"code": error.code, "message": str(error)},
    )


@app.get("/api/v1/knowledge-bases/{knowledge_base_id}/snapshot")
def get_published_snapshot(knowledge_base_id: str) -> dict:
    settings, knowledge_base = _load_reader_knowledge_base(knowledge_base_id)
    try:
        return read_published_snapshot(knowledge_base, settings.workspace_root)
    except ReaderError as error:
        raise _reader_error(error) from error


def _search_error(error: SearchError) -> HTTPException:
    status_code = {
        "invalid_query": 422,
        "snapshot_changed": 409,
    }.get(error.code, 503)
    return HTTPException(
        status_code=status_code,
        detail={"code": error.code, "message": str(error)},
    )


@app.get("/api/v1/knowledge-bases/{knowledge_base_id}/search")
def search_pages(
    knowledge_base_id: str,
    q: str = Query(...),
    limit: int = 20,
    offset: int = 0,
    page_type: str | None = None,
    content_status: str | None = None,
    source_id: str | None = None,
    snapshot_id: str | None = None,
) -> dict:
    settings, knowledge_base = _load_reader_knowledge_base(knowledge_base_id)
    try:
        if snapshot_id is not None and (
            not snapshot_id.strip()
            or len(snapshot_id) > 128
            or any(ord(char) < 32 for char in snapshot_id)
        ):
            raise SearchError("snapshot_id 参数无效", "invalid_query")
        snapshot = load_published_snapshot_data(knowledge_base, settings.workspace_root)
        if snapshot_id is not None and snapshot_id != snapshot["snapshot_id"]:
            raise SearchError(
                "Published Snapshot 已变化，请刷新快照后重新搜索",
                "snapshot_changed",
            )
        return search_published_snapshot(
            knowledge_base,
            settings.workspace_root,
            snapshot,
            query=q,
            limit=limit,
            offset=offset,
            page_type=page_type,
            content_status=content_status,
            source_id=source_id,
        )
    except ReaderError as error:
        raise _reader_error(error) from error
    except SearchError as error:
        raise _search_error(error) from error




def _graph_error(error: GraphError) -> HTTPException:
    status_code = {
        "invalid_query": 422,
        "page_not_found": 404,
        "snapshot_changed": 409,
    }.get(error.code, 503)
    return HTTPException(
        status_code=status_code,
        detail={"code": error.code, "message": str(error)},
    )


@app.get("/api/v1/knowledge-bases/{knowledge_base_id}/graph")
def graph_pages(
    knowledge_base_id: str,
    page_id: str | None = Query(None, max_length=128),
    direction: str = "both",
    depth: int = Query(1, ge=1, le=2),
    limit: int = Query(100, ge=1, le=200),
    snapshot_id: str | None = Query(None, max_length=128),
) -> dict:
    settings, knowledge_base = _load_reader_knowledge_base(knowledge_base_id)
    try:
        if snapshot_id is not None and (
            not snapshot_id.strip()
            or len(snapshot_id) > 128
            or any(ord(char) < 32 for char in snapshot_id)
        ):
            raise GraphError("snapshot_id 参数无效", "invalid_query")
        snapshot = load_published_snapshot_data(knowledge_base, settings.workspace_root)
        if snapshot_id is not None and snapshot_id != snapshot["snapshot_id"]:
            raise GraphError(
                "Published Snapshot 已变化，请刷新快照后重新获取图谱",
                "snapshot_changed",
            )
        return build_published_graph(
            knowledge_base,
            snapshot,
            page_id=page_id,
            direction=direction,
            depth=depth,
            limit=limit,
        )
    except ReaderError as error:
        raise _reader_error(error) from error
    except GraphError as error:
        raise _graph_error(error) from error


@app.get("/api/v1/knowledge-bases/{knowledge_base_id}/pages/{page_id}")
def get_published_page(knowledge_base_id: str, page_id: str) -> dict:
    settings, knowledge_base = _load_reader_knowledge_base(knowledge_base_id)
    try:
        return read_published_page(knowledge_base, settings.workspace_root, page_id)
    except ReaderError as error:
        raise _reader_error(error) from error
