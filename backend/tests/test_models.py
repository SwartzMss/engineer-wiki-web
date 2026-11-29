import pytest
from pydantic import ValidationError

from engineer_wiki_web.models import KnowledgeBaseConfig


def _config(repository: str = "sources/demo") -> dict:
    return {
        "schema_version": 1,
        "knowledge_bases": [
            {
                "knowledge_base_id": "demo",
                "display_name": "Demo 知识库",
                "wiki": {
                    "repository": "knowledge/demo-wiki",
                    "target_branch": "main",
                    "registry": "knowledge/demo-wiki-records",
                },
                "skill": {
                    "repository": "engineer-llm-wiki",
                    "commit_sha": "a" * 40,
                },
                "sources": [
                    {
                        "source_binding_id": "demo-source",
                        "adapter": "git",
                        "repository": repository,
                        "revision_selector": "refs/heads/main",
                        "source_id": None,
                        "access": "read_only",
                    }
                ],
            }
        ],
    }


def test_valid_config_loads_multiple_knowledge_bases():
    payload = _config()
    second = dict(payload["knowledge_bases"][0])
    second["knowledge_base_id"] = "demo-two"
    second["display_name"] = "第二个知识库"
    payload["knowledge_bases"].append(second)

    parsed = KnowledgeBaseConfig.model_validate(payload)

    assert len(parsed.knowledge_bases) == 2
    assert parsed.knowledge_bases[0].sources[0].access == "read_only"


@pytest.mark.parametrize("locator", ["/etc", "C:\\Windows", "C:relative", "../outside", "sources/../../outside"])
def test_absolute_and_traversal_paths_are_rejected(locator: str):
    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(_config(locator))


def test_unknown_config_fields_are_rejected():
    payload = _config()
    payload["knowledge_bases"][0]["unexpected"] = True

    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(payload)


def test_duplicate_knowledge_base_ids_are_rejected():
    payload = _config()
    payload["knowledge_bases"].append(payload["knowledge_bases"][0])

    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(payload)


def test_boolean_schema_version_is_rejected():
    payload = _config()
    payload["schema_version"] = True

    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(payload)
