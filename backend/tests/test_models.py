import pytest
from pydantic import ValidationError

from engineer_wiki_web.models import KnowledgeBaseConfig


def _config(repository: str = "knowledge/wiki") -> dict:
    return {
        "schema_version": 1,
        "knowledge_bases": [
            {
                "knowledge_base_id": "demo",
                "display_name": "Demo 知识库",
                "path": repository,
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
    assert parsed.knowledge_bases[0].path == "knowledge/wiki"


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


def test_config_accepts_explicit_git_and_filesystem_raw_sources():
    payload = _config()
    payload["knowledge_bases"][0]["raw_sources"] = [
        {"id": "product-code", "adapter": "git", "location": "repos/product", "ref": "main"},
        {"id": "design-docs", "adapter": "filesystem", "location": "docs"},
    ]

    parsed = KnowledgeBaseConfig.model_validate(payload)
    sources = parsed.knowledge_bases[0].raw_sources

    assert [(item.id, item.adapter, item.location) for item in sources] == [
        ("product-code", "git", "repos/product"),
        ("design-docs", "filesystem", "docs"),
    ]


@pytest.mark.parametrize("source", [
    {"id": "Bad ID", "adapter": "filesystem", "location": "docs"},
    {"id": "docs", "adapter": "http", "location": "docs"},
    {"id": "docs", "adapter": "filesystem", "location": "../outside"},
    {"id": "docs", "adapter": "filesystem", "location": "/etc"},
    {"id": "docs", "adapter": "filesystem", "location": "docs", "ref": "main"},
])
def test_invalid_raw_source_configuration_is_rejected(source):
    payload = _config()
    payload["knowledge_bases"][0]["raw_sources"] = [source]

    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(payload)


def test_duplicate_raw_source_ids_are_rejected():
    payload = _config()
    source = {"id": "docs", "adapter": "filesystem", "location": "docs"}
    payload["knowledge_bases"][0]["raw_sources"] = [source, source]

    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(payload)


@pytest.mark.parametrize("ref", ["-main", "main..test", "main//test", "main.lock", "main/", "main\\nnext"])
def test_unsafe_git_refs_are_rejected(ref):
    payload = _config()
    payload["knowledge_bases"][0]["raw_sources"] = [
        {"id": "code", "adapter": "git", "location": "repos/code", "ref": ref}
    ]

    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(payload)



def test_raw_source_accepts_absolute_paths_outside_workspace():
    payload = _config()
    payload["knowledge_bases"][0]["raw_sources"] = [
        {"id": "rain", "adapter": "git", "location": "E:/Rain", "ref": "main"},
        {"id": "other", "adapter": "filesystem", "location": "/opt/projects/other"},
    ]

    parsed = KnowledgeBaseConfig.model_validate(payload)

    assert [item.location for item in parsed.knowledge_bases[0].raw_sources] == [
        "E:/Rain", "/opt/projects/other"
    ]


@pytest.mark.parametrize("locator", ["E:/../outside", "/tmp/../outside", "C:relative"])
def test_raw_source_rejects_traversal_and_drive_relative_paths(locator: str):
    payload = _config()
    payload["knowledge_bases"][0]["raw_sources"] = [
        {"id": "external", "adapter": "filesystem", "location": locator}
    ]

    with pytest.raises(ValidationError):
        KnowledgeBaseConfig.model_validate(payload)
