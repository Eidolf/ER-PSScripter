from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.knowledge import KnowledgeEntity
from app.services.knowledge_validator import PowerShellKnowledgeValidator


@pytest.fixture
def db() -> MagicMock:
    session = MagicMock()
    entity = KnowledgeEntity(
        canonical_name="Get-Example",
        category="cmdlet",
        structured_details={
            "parameters": [
                {"name": "Members", "type": "string[]"},
                {"name": "Enabled", "type": "bool"},
            ],
            "mappings": [{"parameter": "Members", "value_type": "boolean"}],
        },
    )
    session.query.return_value.filter.return_value.all.return_value = [entity]
    return session


def test_boolean_for_collection_and_bad_mapping_are_reported(db: MagicMock) -> None:
    report = PowerShellKnowledgeValidator().validate_semantics("Get-Example -Members $true", db)

    assert report["status"] == "findings"
    assert {finding["code"] for finding in report["findings"]} == {"type_mismatch", "mapping_mismatch"}
    assert report["metrics"] == {
        "checked": 2,
        "unresolved": 0,
        "type_mismatches": 1,
        "mapping_mismatches": 1,
    }


def test_script_report_exposes_semantic_findings(db: MagicMock) -> None:
    db.query.return_value.filter.return_value.first.return_value = (
        db.query.return_value.filter.return_value.all.return_value[0]
    )

    report = PowerShellKnowledgeValidator().validate_script("Get-Example -Members $true", db)

    assert report["semantics"]["status"] == "findings"
    assert report["semantics"]["metrics"]["type_mismatches"] == 1


def test_script_report_uses_persisted_metadata() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            KnowledgeEntity(
                canonical_name="Get-Example",
                category="cmdlet",
                structured_details={"parameters": [{"name": "Members", "type": "string[]"}]},
            )
        )
        session.commit()

        report = PowerShellKnowledgeValidator().validate_script("Get-Example -Members $true", session)

        assert report["semantics"]["status"] == "findings"
        assert report["semantics"]["findings"][0]["code"] == "type_mismatch"
    engine.dispose()


def test_dynamic_value_is_unknown_not_verified(db: MagicMock) -> None:
    entity = db.query.return_value.filter.return_value.all.return_value[0]
    entity.structured_details["mappings"] = []

    report = PowerShellKnowledgeValidator().validate_semantics("Get-Example -Members $members", db)

    assert report["status"] == "partial"
    assert report["metrics"]["checked"] == 0
    assert report["metrics"]["unresolved"] == 1


def test_matching_literal_and_mapping_are_checked(db: MagicMock) -> None:
    entity = db.query.return_value.filter.return_value.all.return_value[0]
    entity.structured_details["mappings"] = [{"parameter": "Members", "value_type": "list"}]

    report = PowerShellKnowledgeValidator().validate_semantics(
        "Get-Example -Members @('alice', 'bob') -Enabled $true", db
    )

    assert report["status"] == "checked"
    assert report["findings"] == []
    assert report["metrics"]["checked"] == 3


def test_boolean_array_parameter_accepts_scalar_without_false_mismatch(db: MagicMock) -> None:
    entity = db.query.return_value.filter.return_value.all.return_value[0]
    entity.structured_details = {"parameters": [{"name": "Flags", "type": "bool[]"}]}

    report = PowerShellKnowledgeValidator().validate_semantics("Get-Example -Flags $true", db)

    assert report["status"] == "partial"
    assert report["findings"] == []


def test_ambiguous_cmdlet_metadata_is_not_used(db: MagicMock) -> None:
    matches = db.query.return_value.filter.return_value.all.return_value
    matches.append(KnowledgeEntity(canonical_name="Get-Example", category="cmdlet", structured_details={}))

    report = PowerShellKnowledgeValidator().validate_semantics("Get-Example -Members $true", db)

    assert report["status"] == "partial"
    assert report["findings"] == []
    assert report["metrics"]["unresolved"] == 1


def test_comments_and_strings_are_not_parsed_as_arguments(db: MagicMock) -> None:
    entity = db.query.return_value.filter.return_value.all.return_value[0]
    entity.structured_details["mappings"] = []

    report = PowerShellKnowledgeValidator().validate_semantics(
        "Get-Example -Members '$true' # -Members $true", db
    )

    assert report["status"] == "partial"
    assert report["findings"] == []
    assert report["metrics"]["unresolved"] == 1


def test_unavailable_parser_is_explicit(db: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_script: str) -> dict[str, object]:
        raise FileNotFoundError("pwsh")

    monkeypatch.setattr(PowerShellKnowledgeValidator, "_parse_commands", staticmethod(fail))
    report = PowerShellKnowledgeValidator().validate_semantics("Get-Example", db)

    assert report["status"] == "unavailable"
    assert report["findings"][0]["code"] == "parser_unavailable"


def test_invalid_powershell_is_not_reported_as_checked(db: MagicMock) -> None:
    report = PowerShellKnowledgeValidator().validate_semantics("Get-Example -Members @(", db)

    assert report["status"] == "unavailable"
    assert report["findings"][0]["code"] == "syntax_error"
