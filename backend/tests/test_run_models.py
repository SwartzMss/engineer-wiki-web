import pytest
from pydantic import ValidationError

from engineer_wiki_web.run_models import RunCreateRequest


def _request(operation: str, input_data: dict, **overrides) -> dict:
    payload = {
        "contract_version": "1",
        "idempotency_key": "request-001",
        "knowledge_base_id": "demo",
        "operation": operation,
        "input": input_data,
    }
    payload.update(overrides)
    return payload


def test_query_run_requires_a_question():
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(_request("query", {}))


def test_query_run_accepts_only_query_fields():
    parsed = RunCreateRequest.model_validate(
        _request("query", {"question": "启动流程是什么？"})
    )

    assert parsed.operation == "query"
    assert parsed.input.question == "启动流程是什么？"


def test_ingest_run_requires_a_bounded_source_scope():
    parsed = RunCreateRequest.model_validate(
        _request(
            "ingest",
            {
                "goal": "梳理启动主流程",
                "source_scope": [
                    {"source_binding_id": "demo-source", "paths": ["src/runtime/"]}
                ],
            },
        )
    )

    assert parsed.input.source_scope[0].paths == ["src/runtime/"]


def test_run_input_rejects_fields_for_another_operation():
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(
            _request("query", {"question": "问题", "goal": "不允许"})
        )


@pytest.mark.parametrize(
    "path",
    ["/etc/passwd", "C:\\Windows", "../outside", "src/../../outside", "src//runtime", "./src"],
)
def test_source_scope_rejects_absolute_and_traversal_paths(path: str):
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(
            _request(
                "ingest",
                {
                    "goal": "梳理启动主流程",
                    "source_scope": [
                        {"source_binding_id": "demo-source", "paths": [path]}
                    ],
                },
            )
        )


def test_duplicate_source_bindings_in_scope_are_rejected():
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(
            _request(
                "ingest",
                {
                    "goal": "梳理启动主流程",
                    "source_scope": [
                        {"source_binding_id": "demo-source", "paths": ["src/a"]},
                        {"source_binding_id": "demo-source", "paths": ["src/b"]},
                    ],
                },
            )
        )


def test_lint_run_requires_a_change_id():
    parsed = RunCreateRequest.model_validate(
        _request("lint", {"change_id": "change-2026-001"})
    )

    assert parsed.input.change_id == "change-2026-001"


def test_arbitrary_command_fields_are_rejected():
    with pytest.raises(ValidationError):
        RunCreateRequest.model_validate(
            _request("query", {"question": "问题", "command": "rm -rf /"})
        )
