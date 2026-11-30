import json
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.run import (
    DATASET,
    GENERATION_CASES,
    Dataset,
    compare_captures,
    digest,
    run_replay,
    score_validation,
)


def test_replay_measures_legacy_validation_and_reviewed_learning() -> None:
    dataset = Dataset.model_validate_json(DATASET.read_bytes())
    report = run_replay(dataset)
    assert report["baseline"]["true_positive"] == 0
    assert report["current"]["true_positive"] == 3
    assert report["current"]["false_positive"] == 0
    assert report["current"]["unknown_cases"] == 1
    assert not report["historical_retrieval"]["baseline_entity_found"]
    assert report["historical_retrieval"]["current_entity_found"]
    assert report["historical_retrieval"]["current_reviewed_fact_found"]
    for case in report["cases"]:
        assert case["learning"] == {
            "candidate_retrieved": 0,
            "reviewed_retrieved": 1,
            "reviewed_matches_expected": True,
            "reviewed_in_prompt_context": True,
            "other_owner_retrieved": 0,
            "other_version_retrieved": 0,
        }


def test_unresolved_and_wrong_class_are_not_counted_as_success() -> None:
    cases = [
        {"expected": "clean", "expected_error_class": None,
         "current": {"detected": False, "status": "partial", "findings": []}},
        {"expected": "error", "expected_error_class": "type_mismatch",
         "current": {"detected": True, "status": "findings", "findings": ["mapping_mismatch"]}},
    ]
    result = score_validation(cases, "current")
    assert result["unresolved_labeled_cases"] == 1
    assert result["true_negative"] == 0
    assert result["false_negative"] == 1
    assert result["wrong_error_class"] == 1


def make_captures() -> tuple[Dataset, str, dict[str, object]]:
    raw = DATASET.read_bytes()
    dataset = Dataset.model_validate_json(raw)
    pairs = []
    for case in dataset.cases:
        if case.id not in GENERATION_CASES:
            continue
        common = {
            "provider": "synthetic",
            "model": "fixture",
            "temperature": 0.2,
            "seed": 1,
            "user_prompt_sha256": digest(case.prompt.encode()),
            "context_sha256": "0" * 64,
        }
        good = "$true" if case.value_type == "boolean" else "@('user@example.invalid')"
        bad = "@('user@example.invalid')" if case.value_type == "boolean" else "$true"
        pairs.append({
            "case_id": case.id,
            "repetition": 1,
            "user_prompt": case.prompt,
            "baseline": {
                **common, "architecture_revision": "baseline", "script": f"{case.command} -{case.parameter} {bad}"
            },
            "current": {
                **common, "architecture_revision": "current", "script": f"{case.command} -{case.parameter} {good}"
            },
        })
    return dataset, digest(raw), {"dataset_sha256": digest(raw), "pairs": pairs}


def test_paired_captures_are_scored_without_calling_a_model() -> None:
    dataset, dataset_hash, captures = make_captures()
    result = compare_captures(json.dumps(captures).encode(), dataset_hash, dataset)
    assert result["outcomes"] == {
        "baseline": {"kind_mismatch": 3},
        "current": {"kind_match": 3},
    }
    assert result["transitions"] == {"kind_mismatch -> kind_match": 3}
    assert result["pairs"][0]["baseline"]["prompt_tokens"] is None


def test_incomplete_or_unpaired_captures_are_rejected() -> None:
    dataset, dataset_hash, captures = make_captures()
    pairs = captures["pairs"]
    assert isinstance(pairs, list)
    incomplete = {**captures, "pairs": pairs[:-1]}
    with pytest.raises(ValueError, match="same nonempty"):
        compare_captures(json.dumps(incomplete).encode(), dataset_hash, dataset)
    pairs[0]["current"]["model"] = "different"
    with pytest.raises(ValueError, match="Unpaired model"):
        compare_captures(json.dumps(captures).encode(), dataset_hash, dataset)
    with pytest.raises(ValueError, match="dataset hash"):
        compare_captures(json.dumps(captures).encode(), "not-the-hash", dataset)


def test_unknown_and_invalid_outputs_do_not_count_as_kind_matches() -> None:
    dataset, dataset_hash, captures = make_captures()
    pairs = captures["pairs"]
    assert isinstance(pairs, list)
    pairs[0]["current"]["script"] = "Set-CalendarProcessing -BookInPolicy $organizers"
    pairs[1]["current"]["script"] = "Set-CalendarProcessing -ResourceDelegates @("
    result = compare_captures(json.dumps(captures).encode(), dataset_hash, dataset)
    assert result["outcomes"]["current"] == {"invalid_syntax": 1, "kind_match": 1, "unknown": 1}


def test_capture_cli_writes_paired_report(tmp_path: Path) -> None:
    _, _, captures = make_captures()
    capture_file = tmp_path / "capture.json"
    output_file = tmp_path / "report.json"
    capture_file.write_text(json.dumps(captures), encoding="utf-8")
    subprocess.run(
        [sys.executable, "-m", "benchmarks.run", "--captures", str(capture_file), "--output", str(output_file)],
        check=True,
        capture_output=True,
        text=True,
    )
    report = json.loads(output_file.read_text(encoding="utf-8"))
    assert report["generation"]["transitions"] == {"kind_mismatch -> kind_match": 3}
    assert report["generation"]["tokens"]["complete_pairs"] == 0
    assert report["generation"]["tokens"]["baseline_total"] is None
