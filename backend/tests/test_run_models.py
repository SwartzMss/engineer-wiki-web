import pytest
from pydantic import ValidationError

from engineer_wiki_web.run_models import DeepQueryRunCreateRequest, RunCreateRequest


def _request(input_data: dict, **overrides) -> dict:
    payload = {
        "contract_version": "1",
        "idempotency_key": "request-001",
        "knowledge_base_id": "demo",
        "operation": "query",
        "input": {"snapshot_id": "a" * 64, "chat_id": "chat_" + "a" * 32, **input_data},
    }
    payload.update(overrides)
    return payload


def test_query_requires_a_non_empty_question():
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(_request({}))
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(_request({"question": "   "}))


def test_query_accepts_chat_question():
    parsed = RunCreateRequest.model_validate(_request({"question": "启动流程是什么？"}))
    assert parsed.operation == "query"
    assert parsed.input.question == "启动流程是什么？"


@pytest.mark.parametrize("operation", ["init", "ingest", "update", "lint"])
def test_web_rejects_knowledge_production_operations(operation: str):
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(_request({"question": "test"}, operation=operation))


def test_query_rejects_source_scopes_and_arbitrary_commands():
    for extra in (
        {"source_binding_ids": ["demo-source"]},
        {"goal": "修改 Wiki"},
        {"command": "rm -rf /"},
    ):
        with pytest.raises(ValidationError):
            RunCreateRequest.model_validate(_request({"question": "test", **extra}))


def test_idempotency_key_is_bounded_and_validated():
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(_request({"question": "test"}, idempotency_key="../escape"))
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(_request({"question": "test"}, idempotency_key="x" * 129))


def test_query_requires_chat_and_snapshot():
    for field in ("chat_id", "snapshot_id"):
        payload = _request({"question": "test"})
        del payload["input"][field]
        with pytest.raises(ValidationError):
            RunCreateRequest.model_validate(payload)


def test_deepquery_is_a_standalone_operation_without_chat_or_wiki_snapshot():
    parsed = DeepQueryRunCreateRequest.model_validate({
        "contract_version": "1",
        "idempotency_key": "deepquery-001",
        "knowledge_base_id": "demo",
        "operation": "deepquery",
        "input": {"question": "分析启动流程中的竞态", "snapshot_id": "a" * 64},
    })

    assert parsed.operation == "deepquery"
    assert parsed.input.question == "分析启动流程中的竞态"


def test_deepquery_rejects_arbitrary_commands_and_client_selected_sources():
    base = {
        "contract_version": "1",
        "idempotency_key": "deepquery-002",
        "knowledge_base_id": "demo",
        "operation": "deepquery",
        "input": {"question": "分析启动流程", "snapshot_id": "a" * 64},
    }
    for extra in ({"command": "rm -rf /"}, {"source_paths": ["../../secret"]}):
        with pytest.raises(ValidationError):
            DeepQueryRunCreateRequest.model_validate({**base, "input": {**base["input"], **extra}})
