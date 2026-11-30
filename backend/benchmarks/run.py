import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import platform
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any, Literal
from unittest.mock import AsyncMock, patch

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import create_engine, or_
from sqlalchemy.orm import Session

from app.api.v1.endpoints.knowledge import create_knowledge_fact, review_knowledge_fact
from app.db.base import Base
from app.models.knowledge import KnowledgeEntity
from app.models.user import User
from app.schemas.knowledge import KnowledgeFactCreate, KnowledgeFactReview
from app.services.ai_service import AIService
from app.services.embedding_service import embedding_service
from app.services.knowledge_retrieval import KnowledgeRetrievalService
from app.services.knowledge_validator import PowerShellKnowledgeValidator

DATASET = Path(__file__).with_name("cases.json")
GENERATION_CASES = {
    "exchange-booking-boolean",
    "exchange-delegates-boolean",
    "exchange-global-boolean-control",
}


class Case(BaseModel):
    id: str
    origin: str
    command: str
    parameter: str
    documented_type: str
    value_type: Literal["identity", "boolean"]
    cardinality: Literal["one", "many"]
    meaning: str
    prompt: str
    script: str = Field(min_length=1)
    mapping: str | None = None
    expected: Literal["error", "clean", "unknown"]
    error_class: Literal["type_mismatch", "mapping_mismatch"] | None = None

    @model_validator(mode="after")
    def check_label(self) -> "Case":
        if (self.expected == "error") != (self.error_class is not None):
            raise ValueError("An error label requires exactly one error class")
        return self


class Dataset(BaseModel):
    schema_version: Literal[1]
    provenance: dict[str, str]
    retrieval_case: dict[str, str]
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_ids(self) -> "Dataset":
        ids = [case.id for case in self.cases]
        if len(set(ids)) != len(ids) or not GENERATION_CASES.issubset(ids):
            raise ValueError("Case IDs must be unique and include all generation cases")
        return self


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    temperature: float = Field(ge=0, le=2, allow_inf_nan=False)
    seed: int | None
    user_prompt_sha256: str
    architecture_revision: str = Field(min_length=1)
    context_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    script: str = Field(min_length=1)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    repetition: int = Field(ge=1)
    user_prompt: str
    baseline: Capture
    current: Capture


class Captures(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_sha256: str
    pairs: list[Pair] = Field(min_length=1)


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def create_case_database(case: Case) -> tuple[Any, Session, User, User, KnowledgeEntity]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = Session(engine)
    owner = User(email="owner@example.invalid", is_active=True)
    other = User(email="other@example.invalid", is_active=True)
    details: dict[str, Any] = {"parameters": [{"name": case.parameter, "type": case.documented_type}]}
    if case.mapping:
        details["mappings"] = [{"parameter": case.parameter, "value_type": case.mapping}]
    entity = KnowledgeEntity(canonical_name=case.command, category="cmdlet", structured_details=details)
    db.add_all([owner, other, entity])
    db.commit()
    return engine, db, owner, other, entity


def score_validation(cases: list[dict[str, Any]], arm: str) -> dict[str, int | float | None]:
    counts: Counter[str] = Counter()
    for case in cases:
        expected = case["expected"]
        detected = case[arm]["detected"]
        if expected == "unknown":
            counts["unknown_cases"] += 1
            counts["alerts_on_unknown"] += int(detected)
        elif arm == "current" and not detected and case[arm]["status"] == "partial":
            counts["unresolved_labeled_cases"] += 1
        elif expected == "error" and detected and case["expected_error_class"] not in case[arm].get("findings", []):
            counts["false_negative"] += 1
            counts["wrong_error_class"] += 1
        elif detected:
            counts["true_positive" if expected == "error" else "false_positive"] += 1
        else:
            counts["false_negative" if expected == "error" else "true_negative"] += 1
    tp, fn, fp, tn = (counts[key] for key in ("true_positive", "false_negative", "false_positive", "true_negative"))
    return {
        "true_positive": tp, "false_negative": fn, "false_positive": fp, "true_negative": tn,
        "unknown_cases": counts["unknown_cases"],
        "alerts_on_unknown": counts["alerts_on_unknown"],
        "unresolved_labeled_cases": counts["unresolved_labeled_cases"],
        "wrong_error_class": counts["wrong_error_class"],
        "recall": tp / (tp + fn) if tp + fn else None,
        "false_positive_rate": fp / (fp + tn) if fp + tn else None,
    }


def retrieve_count(db: Session, retrieval: KnowledgeRetrievalService, case: Case, user: User, version: str) -> int:
    return len(retrieval.retrieve_reviewed_facts(
        db, case.prompt, user.id, product="Exchange", product_version=version
    )[0])


def run_replay(dataset: Dataset) -> dict[str, Any]:
    validator = PowerShellKnowledgeValidator()
    retrieval = KnowledgeRetrievalService()
    results: list[dict[str, Any]] = []
    for case in dataset.cases:
        engine, db, owner, other, entity = create_case_database(case)
        try:
            report = validator.validate_script(case.script, db)
            semantic = report["semantics"]
            if semantic["status"] == "unavailable":
                raise RuntimeError(f"Semantic parser unavailable for {case.id}: {semantic['findings']}")
            fact = create_knowledge_fact(KnowledgeFactCreate(
                entity_id=entity.id,
                parameter_name=case.parameter,
                meaning=case.meaning,
                value_type=case.value_type,
                cardinality=case.cardinality,
                product="Exchange",
                product_version="benchmark",
                evidence=[{"source": "Microsoft Learn", "reference": dataset.provenance["reference_revision"]}],
                kind="correction",
                prior_decision="boolean" if case.cardinality == "many" else "collection",
                test_reference=f"benchmarks/cases.json#{case.id}",
            ), db, owner)

            before = retrieve_count(db, retrieval, case, owner, "benchmark")
            review_knowledge_fact(fact.id, KnowledgeFactReview(status="reviewed", note="Benchmark fixture"), db, owner)
            retrieved = retrieval.retrieve_reviewed_facts(
                db, case.prompt, owner.id, product="Exchange", product_version="benchmark"
            )[0]
            context = json.loads(AIService._format_reviewed_facts(retrieved))
            after = len(retrieved)
            other_owner = retrieve_count(db, retrieval, case, other, "benchmark")
            other_version = retrieve_count(db, retrieval, case, owner, "different")
            findings = [item["code"] for item in semantic["findings"]]
            results.append({
                "id": case.id,
                "origin": case.origin,
                "expected": case.expected,
                "expected_error_class": case.error_class,
                "baseline": {"detected": not report["is_valid"], "cmdlet_valid": report["is_valid"]},
                "current": {
                    "detected": bool(set(findings) & {"type_mismatch", "mapping_mismatch"}),
                    "status": semantic["status"],
                    "findings": findings,
                    "metrics": semantic["metrics"],
                },
                "learning": {
                    "candidate_retrieved": before,
                    "reviewed_retrieved": after,
                    "reviewed_matches_expected": bool(
                        len(retrieved) == 1
                        and retrieved[0].parameter_name == case.parameter
                        and retrieved[0].value_type == case.value_type
                        and retrieved[0].cardinality == case.cardinality
                        and retrieved[0].meaning == case.meaning
                    ),
                    "reviewed_in_prompt_context": any(
                        item["parameter"] == case.parameter
                        and item["type"] == case.value_type
                        and item["cardinality"] == case.cardinality
                        and item["meaning"] == case.meaning
                        and item["kind"] == "correction"
                        and item["evidence"]
                        for item in context
                    ),
                    "other_owner_retrieved": other_owner,
                    "other_version_retrieved": other_version,
                },
            })
        finally:
            db.close()
            engine.dispose()
    return {
        "cases": results,
        "baseline": score_validation(results, "baseline"),
        "current": score_validation(results, "current"),
        "historical_retrieval": run_historical_retrieval(dataset.retrieval_case),
    }


def baseline_entity_names(db: Session, prompt: str, limit: int = 8) -> list[str]:
    """Reconstruct the pre-consolidation hybrid lexical path with embeddings disabled."""
    results: dict[int, tuple[str, float]] = {}
    tokens = set(re.findall(r"\b[A-Za-z]+-[A-Za-z0-9]+\b|\b[A-Za-z0-9_.]+\b", prompt))
    for token in tokens:
        if "-" in token or "." in token:
            matches = db.query(KnowledgeEntity).filter(
                KnowledgeEntity.canonical_name.ilike(token), KnowledgeEntity.trust_level >= 0.5
            ).all()
            for entity in matches:
                results[int(entity.id)] = (str(entity.canonical_name), float(entity.trust_level))
    words = [
        word for word in re.findall(r"\w{3,}", prompt)
        if word.lower() not in {"the", "and", "for", "with", "script", "powershell"}
    ]
    for word in words[:5]:
        matches = db.query(KnowledgeEntity).filter(
            or_(
                KnowledgeEntity.canonical_name.ilike(f"%{word}%"),
                KnowledgeEntity.description.ilike(f"%{word}%"),
            ),
            KnowledgeEntity.trust_level >= 0.5,
        ).limit(limit).all()
        for entity in matches:
            results.setdefault(int(entity.id), (str(entity.canonical_name), 0.7 * float(entity.trust_level)))
    return [name for name, _ in sorted(results.values(), key=lambda item: item[1], reverse=True)[:limit]]


def run_historical_retrieval(case: dict[str, str]) -> dict[str, Any]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(email="owner@example.invalid", is_active=True)
        entity = KnowledgeEntity(canonical_name=case["entity"], category="schema", trust_level=1.0)
        db.add_all([owner, entity])
        db.commit()
        fact = create_knowledge_fact(KnowledgeFactCreate(
            entity_id=entity.id,
            meaning=case["meaning"],
            value_type="unknown",
            cardinality="unknown",
            evidence=[{"source": "Microsoft Learn", "reference": case["reference"]}],
        ), db, owner)
        review_knowledge_fact(fact.id, KnowledgeFactReview(status="reviewed", note="Benchmark fixture"), db, owner)
        service = KnowledgeRetrievalService()
        with patch.object(embedding_service, "generate_embedding", new=AsyncMock(return_value=None)):
            current_entities = asyncio.run(service.retrieve_knowledge_for_prompt(db, case["prompt"]))
        baseline = baseline_entity_names(db, case["prompt"])
        reviewed, conflicts = service.retrieve_reviewed_facts(db, case["prompt"], owner.id)
        result = {
            "id": case["id"],
            "origin": case["origin"],
            "historical_evidence": case["historical_evidence"],
            "embedding_mode": "disabled for both arms",
            "baseline_entity_found": case["entity"] in baseline,
            "current_entity_found": any(item.entity.canonical_name == case["entity"] for item in current_entities),
            "current_reviewed_fact_found": any(item.id == fact.id for item in reviewed),
            "conflicts": conflicts,
        }
    engine.dispose()
    return result


def classify_output(case: Case, script: str, validator: PowerShellKnowledgeValidator) -> str:
    parsed = validator._parse_commands(script)
    if parsed.get("errors"):
        return "invalid_syntax"
    commands = [command for command in parsed["commands"] if command.get("name", "").lower() == case.command.lower()]
    if len(commands) != 1:
        return "unknown"
    args = [arg for arg in commands[0]["parameters"] if arg.get("name", "").lower() == case.parameter.lower()]
    if len(args) != 1:
        return "unknown"
    kind = args[0].get("kind")
    expected = "boolean" if case.value_type == "boolean" else "collection"
    if kind not in {"boolean", "collection"}:
        return "unknown"
    return "kind_match" if kind == expected else "kind_mismatch"


def capture_result(arm: Capture, case: Case, validator: PowerShellKnowledgeValidator) -> dict[str, Any]:
    return {
        "outcome": classify_output(case, arm.script, validator),
        "script_sha256": digest(arm.script.encode("utf-8")),
        "provider": arm.provider,
        "model": arm.model,
        "temperature": arm.temperature,
        "seed": arm.seed,
        "architecture_revision": arm.architecture_revision,
        "context_sha256": arm.context_sha256,
        "prompt_tokens": arm.prompt_tokens,
        "completion_tokens": arm.completion_tokens,
    }


def compare_captures(raw: bytes, dataset_hash: str, dataset: Dataset) -> dict[str, Any]:
    captures = Captures.model_validate_json(raw)
    if captures.dataset_sha256 != dataset_hash:
        raise ValueError("Capture dataset hash does not match the benchmark dataset")
    cases = {case.id: case for case in dataset.cases}
    seen: set[tuple[str, int]] = set()
    repetitions: dict[str, set[int]] = {case_id: set() for case_id in GENERATION_CASES}
    results = []
    validator = PowerShellKnowledgeValidator()
    common_configuration: tuple[str, str, float] | None = None
    for pair in captures.pairs:
        key = (pair.case_id, pair.repetition)
        if pair.case_id not in GENERATION_CASES or key in seen:
            raise ValueError(f"Unexpected or duplicate capture: {key}")
        seen.add(key)
        repetitions[pair.case_id].add(pair.repetition)
        case = cases[pair.case_id]
        if pair.user_prompt != case.prompt:
            raise ValueError(f"Prompt mismatch for {pair.case_id}")
        expected_hash = digest(case.prompt.encode("utf-8"))
        for arm in (pair.baseline, pair.current):
            if arm.user_prompt_sha256 != expected_hash:
                raise ValueError(f"Prompt hash mismatch for {pair.case_id}")
        for attr in ("provider", "model", "temperature", "seed"):
            if getattr(pair.baseline, attr) != getattr(pair.current, attr):
                raise ValueError(f"Unpaired {attr} for {pair.case_id}")
        configuration = (pair.baseline.provider, pair.baseline.model, pair.baseline.temperature)
        if common_configuration is None:
            common_configuration = configuration
        elif configuration != common_configuration:
            raise ValueError("All cases must use the same provider, model and temperature")
        results.append({
            "case_id": pair.case_id,
            "repetition": pair.repetition,
            "baseline": capture_result(pair.baseline, case, validator),
            "current": capture_result(pair.current, case, validator),
        })
    if not all(repetitions.values()) or len({tuple(sorted(v)) for v in repetitions.values()}) != 1:
        raise ValueError("Each generation case must have the same nonempty set of repetitions")
    token_pairs = [
        result for result in results
        if all(result[arm][key] is not None
               for arm in ("baseline", "current") for key in ("prompt_tokens", "completion_tokens"))
    ]
    return {
        "capture_sha256": digest(raw),
        "pairs": results,
        "outcomes": {
            arm: dict(sorted(Counter(result[arm]["outcome"] for result in results).items()))
            for arm in ("baseline", "current")
        },
        "transitions": dict(sorted(Counter(
            result["baseline"]["outcome"] + " -> " + result["current"]["outcome"] for result in results
        ).items())),
        "tokens": {
            "complete_pairs": len(token_pairs),
            "excluded_pairs": len(results) - len(token_pairs),
            "baseline_total": sum(
                result["baseline"]["prompt_tokens"] + result["baseline"]["completion_tokens"] for result in token_pairs
            ) if token_pairs else None,
            "current_total": sum(
                result["current"]["prompt_tokens"] + result["current"]["completion_tokens"] for result in token_pairs
            ) if token_pairs else None,
        },
        "warning": "Capture metadata and provenance are supplied by the operator and are not independently verified.",
    }


def empty_arm(prompt: str) -> dict[str, Any]:
    return {
        "provider": "",
        "model": "",
        "temperature": 0.2,
        "seed": None,
        "user_prompt_sha256": digest(prompt.encode("utf-8")),
        "architecture_revision": "",
        "context_sha256": "",
        "script": "",
        "prompt_tokens": None,
        "completion_tokens": None,
    }


def make_template(dataset: Dataset, dataset_hash: str, repetitions: int) -> dict[str, Any]:
    pairs = []
    for case in dataset.cases:
        if case.id not in GENERATION_CASES:
            continue
        for repetition in range(1, repetitions + 1):
            pairs.append({
                "case_id": case.id,
                "repetition": repetition,
                "user_prompt": case.prompt,
                "baseline": empty_arm(case.prompt),
                "current": empty_arm(case.prompt),
            })
    return {"dataset_sha256": dataset_hash, "pairs": pairs}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the offline knowledge benchmark.")
    parser.add_argument("--captures", type=Path, help="Paired model outputs to assess, without making network calls")
    parser.add_argument("--output", type=Path, help="Write JSON report to this path instead of stdout")
    parser.add_argument("--template", type=Path, help="Write an empty paired-capture template and exit")
    parser.add_argument("--repetitions", type=int, default=1, help="Number of repetitions for the template")
    args = parser.parse_args()
    raw = DATASET.read_bytes()
    dataset = Dataset.model_validate_json(raw)
    if args.template:
        if args.repetitions < 1 or args.captures or args.output:
            parser.error("--template requires positive repetitions and cannot be combined with --captures or --output")
        args.template.write_text(json.dumps(make_template(dataset, digest(raw), args.repetitions), indent=2) + "\n")
        return
    if not shutil.which("pwsh"):
        raise RuntimeError("PowerShell (pwsh) is required; no benchmark results were produced")
    version = subprocess.run(["pwsh", "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"],
                             check=True, capture_output=True, text=True).stdout.strip()
    report: dict[str, Any] = {
        "schema_version": 1,
        "dataset_sha256": digest(raw),
        "powershell_version": version,
        "python_version": platform.python_version(),
        "dependencies": {
            package: importlib.metadata.version(package)
            for package in ("sqlalchemy", "pydantic", "fastapi", "pgvector")
        },
        "source_sha256": {
            str(path): digest(path.read_bytes())
            for path in (
                Path("benchmarks/run.py"),
                Path("app/services/knowledge_validator.py"),
                Path("app/services/knowledge_retrieval.py"),
                Path("app/services/knowledge_service.py"),
                Path("app/services/ai_service.py"),
                Path("app/api/v1/endpoints/knowledge.py"),
                Path("app/api/v1/endpoints/generator.py"),
                Path("app/models/knowledge.py"),
                Path("app/models/user.py"),
                Path("app/models/project.py"),
                Path("app/schemas/knowledge.py"),
                Path("app/schemas/generator.py"),
                Path("app/scripts/analyze_command_arguments.ps1"),
            )
        },
        "replay": run_replay(dataset),
        "generation": None,
    }
    if args.captures:
        report["generation"] = compare_captures(args.captures.read_bytes(), report["dataset_sha256"], dataset)
    output = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
