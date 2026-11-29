from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .config import load_config
from .settings import Settings
from .validation import validate_knowledge_base
from .reader import ReaderError, read_published_page, read_published_snapshot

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


@app.get("/api/v1/knowledge-bases/{knowledge_base_id}/pages/{page_id}")
def get_published_page(knowledge_base_id: str, page_id: str) -> dict:
    settings, knowledge_base = _load_reader_knowledge_base(knowledge_base_id)
    try:
        return read_published_page(knowledge_base, settings.workspace_root, page_id)
    except ReaderError as error:
        raise _reader_error(error) from error
