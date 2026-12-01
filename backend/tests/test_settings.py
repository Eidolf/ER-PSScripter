import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.v1.endpoints.settings import _ensure_defaults
from app.models.setting import SystemSetting


@pytest.mark.parametrize(
    ("provider", "legacy_model", "expected_model"),
    [
        ("local_builtin", "llama3.2", "llama3.2"),
        ("openai", "gpt-4o", "llama3"),
    ],
)
def test_builtin_model_default_migrates_only_for_existing_local_provider(
    provider: str, legacy_model: str, expected_model: str,
) -> None:
    engine = create_engine("sqlite://")
    SystemSetting.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([
            SystemSetting(key="LLM_PROVIDER", value=provider),
            SystemSetting(key="OPENAI_MODEL", value=legacy_model),
        ])
        db.commit()

        _ensure_defaults(db)

        assert db.get(SystemSetting, "LOCAL_BUILTIN_MODEL").value == expected_model
    engine.dispose()


def test_fresh_configuration_uses_builtin_model_default() -> None:
    engine = create_engine("sqlite://")
    SystemSetting.metadata.create_all(engine)
    with Session(engine) as db:
        _ensure_defaults(db)

        assert db.get(SystemSetting, "LOCAL_BUILTIN_MODEL").value == "llama3"
    engine.dispose()
