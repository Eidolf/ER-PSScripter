import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from sqlalchemy.orm import Session

from app.models.knowledge import KnowledgeEntity, KnowledgeFact

logger = logging.getLogger(__name__)


class PowerShellKnowledgeValidator:
    """Report limited checks against available knowledge, not full script correctness."""

    @staticmethod
    def _value_kind(type_name: str) -> str | None:
        normalized = type_name.strip().lower()
        if normalized in {"bool", "boolean", "system.boolean", "switch", "switchparameter"}:
            return "boolean"
        if normalized.endswith("[]") or normalized in {"list", "collection", "array"}:
            return "collection"
        return None

    @staticmethod
    def _parse_commands(script_content: str) -> dict[str, Any]:
        parser = Path(__file__).resolve().parent.parent / "scripts" / "analyze_command_arguments.ps1"
        process = subprocess.run(
            ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(parser)],
            input=script_content,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        result = json.loads(process.stdout)
        if not isinstance(result, dict) or not isinstance(result.get("commands"), list):
            raise ValueError("PowerShell parser returned an invalid response")
        return result

    @staticmethod
    def _delegate_window(xaml: list[str]) -> ElementTree.Element | None:
        if len(xaml) != 1:
            return None
        try:
            return ElementTree.fromstring(xaml[0])
        except ElementTree.ParseError:
            return None  # Not a static XAML tree; no conclusion about its controls.

    def validate_semantics(
        self, script_content: str, db: Session, reviewed_facts: list[KnowledgeFact] | None = None,
    ) -> dict[str, Any]:
        try:
            parsed = self._parse_commands(script_content)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            logger.warning("Semantic validation unavailable: %s", exc)
            return {
                "status": "unavailable",
                "findings": [{"code": "parser_unavailable", "message": str(exc)}],
                "metrics": {"checked": 0, "unresolved": 0, "type_mismatches": 0, "mapping_mismatches": 0},
            }

        errors = parsed.get("errors")
        if errors:
            return {
                "status": "unavailable",
                "findings": [{"code": "syntax_error", "message": str(message)} for message in errors],
                "metrics": {"checked": 0, "unresolved": 0, "type_mismatches": 0, "mapping_mismatches": 0},
            }

        findings: list[dict[str, Any]] = []
        delegate_facts = [
            f.id for f in reviewed_facts or []
            if f.review_status == "reviewed" and f.kind == "correction" and f.entity is not None
            and (f.entity.canonical_name or "").lower() == "set-calendarprocessing"
            and (f.parameter_name or "").lower() == "resourcedelegates"
            and (f.value_type, f.cardinality) == ("identity", "many")
        ]
        checked = 0
        unresolved = 0
        delegate_command = False
        for command in parsed["commands"]:
            name = command.get("name")
            if not isinstance(name, str):
                continue
            matches = (
                db.query(KnowledgeEntity)
                .filter(KnowledgeEntity.canonical_name.ilike(name), KnowledgeEntity.category == "cmdlet")
                .all()
            )
            arguments = command.get("parameters", [])
            check_delegates = bool(delegate_facts and name.lower() == "set-calendarprocessing")
            delegate_command |= check_delegates
            details = matches[0].structured_details if len(matches) == 1 else None
            parameters = details.get("parameters", []) if isinstance(details, dict) else []
            if not isinstance(parameters, list):
                unresolved += len(arguments)
                continue
            parameter_types = {
                p["name"].lower(): p["type"]
                for p in parameters
                if isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("type"), str)
            }
            types = {name: self._value_kind(type_name) for name, type_name in parameter_types.items()}
            for argument in arguments:
                parameter = argument.get("name")
                kind = argument.get("kind")
                if check_delegates and str(parameter).lower() == "resourcedelegates" and (
                    kind == "boolean" or (kind == "split_delegate_property" and parsed.get("delegateJoins"))
                ):
                    finding = {
                        "code": "type_mismatch" if kind == "boolean" else "delegate_string_roundtrip",
                        "command": name, "parameter": parameter, "line": argument.get("line"),
                        "fact_ids": delegate_facts,
                        "message": (
                            "A Boolean is not a recipient identity." if kind == "boolean" else
                            "The script joins the delegate property into text and splits it for the save parameter. "
                            "Keep the identity collection separate from display text."
                        ),
                    }
                    if finding not in findings:  # The WhatIf and write paths can use the same splat.
                        findings.append(finding)
                        checked += 1
                    continue
                expected = types.get(parameter.lower()) if isinstance(parameter, str) else None
                type_name = parameter_types.get(parameter.lower(), "") if isinstance(parameter, str) else ""
                if expected is None or kind not in {"boolean", "collection"}:
                    unresolved += 1
                    continue
                if kind == "boolean" and type_name.strip().lower() in {"bool[]", "boolean[]", "system.boolean[]"}:
                    unresolved += 1
                    continue
                checked += 1
                if expected != kind:
                    findings.append(
                        {
                            "code": "type_mismatch",
                            "command": name,
                            "parameter": parameter,
                            "line": argument.get("line"),
                            "expected": expected,
                            "actual": kind,
                            "message": "Potential mismatch between literal and documented parameter kinds.",
                        }
                    )

            mappings = details.get("mappings", []) if isinstance(details, dict) else []
            if isinstance(mappings, list):
                for mapping in mappings:
                    if not isinstance(mapping, dict):
                        continue
                    parameter = mapping.get("parameter")
                    mapping_type = mapping.get("value_type")
                    expected = types.get(parameter.lower()) if isinstance(parameter, str) else None
                    actual = self._value_kind(mapping_type) if isinstance(mapping_type, str) else None
                    if expected is None or actual is None:
                        unresolved += 1
                        continue
                    checked += 1
                    if expected != actual:
                        findings.append(
                            {
                                "code": "mapping_mismatch",
                                "command": name,
                                "parameter": parameter,
                                "expected": expected,
                                "actual": actual,
                                "message": "Declared mapping kind differs from documented parameter kind.",
                            }
                        )

        if delegate_command and parsed.get("delegateInputs"):
            window = self._delegate_window(parsed.get("xaml", []))
            nodes = list(window.iter()) if window is not None else []
            readonly = any(
                node.tag.rsplit("}", 1)[-1] == "DataGridTextColumn"
                and node.get("IsReadOnly", "").lower() == "true"
                and re.search(r"\{Binding\s+(?:Path=)?ResourceDelegates\s*[,}]", node.get("Binding", ""))
                for node in nodes
            )
            x_name = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"
            for control in parsed["delegateInputs"]:
                if control_name := control.get("control"):
                    if window is None or any(control_name in (n.get(x_name), n.get("Name")) for n in nodes):
                        continue
                    message = f"FindName('{control_name}') supplies the delegate edit but is absent from literal XAML."
                else:
                    message = f"${control['variable']}.Text supplies a delegate edit but has no visible definition."
                checked += 1
                findings.append({
                    "code": "unbound_delegate_input", "parameter": "ResourceDelegates",
                    "line": control["line"], "fact_ids": delegate_facts,
                    "message": (
                        message + (" Its ResourceDelegates grid column is also read-only." if readonly else "")
                    ),
                })

        return {
            "status": "findings" if findings else ("partial" if unresolved or not checked else "checked"),
            "findings": findings,
            "metrics": {
                "checked": checked,
                "unresolved": unresolved,
                "type_mismatches": sum(f["code"] == "type_mismatch" for f in findings),
                "mapping_mismatches": sum(f["code"] == "mapping_mismatch" for f in findings),
            },
        }

    @staticmethod
    def extract_invoked_cmdlets(script_content: str) -> list[str]:
        # Strip comments
        cleaned = re.sub(r"<#[\s\S]*?#>", "", script_content)
        cleaned = re.sub(r"#.*$", "", cleaned, flags=re.MULTILINE)

        # Match Verb-Noun patterns typically used for PowerShell commands
        matches = re.findall(r"\b([A-Z][a-zA-Z0-9]+-[A-Z][a-zA-Z0-9]+)\b", cleaned)
        # Filter standard builtin common verbs/nouns if necessary, keep unique
        return list(set(matches))

    def validate_script(
        self, script_content: str, db: Session, reviewed_facts: list[KnowledgeFact] | None = None,
    ) -> dict[str, Any]:
        invoked_cmdlets = self.extract_invoked_cmdlets(script_content)
        verified_cmdlets: list[dict[str, Any]] = []
        unverified_cmdlets: list[str] = []
        traceable_sources: list[dict[str, str]] = []

        for cmdlet in invoked_cmdlets:
            entity = db.query(KnowledgeEntity).filter(KnowledgeEntity.canonical_name.ilike(cmdlet)).first()

            if entity:
                verified_cmdlets.append(
                    {
                        "name": entity.canonical_name,
                        "module": entity.module_name,
                        "trust_level": entity.trust_level,
                        "source_type": entity.source_type,
                        "source_url": entity.source_url,
                    }
                )
                if entity.source_url:
                    traceable_sources.append(
                        {
                            "entity": str(entity.canonical_name),
                            "url": str(entity.source_url),
                            "source_type": str(entity.source_type),
                        }
                    )

            else:
                unverified_cmdlets.append(cmdlet)

        # Confidence calculation based on ratio of verified cmdlets
        total_cmdlets = len(invoked_cmdlets)
        confidence = 1.0 if total_cmdlets == 0 else round(len(verified_cmdlets) / total_cmdlets, 2)
        is_valid = len(unverified_cmdlets) == 0 or confidence >= 0.5

        return {
            "is_valid": is_valid,
            "confidence_score": confidence,
            "verified_cmdlets": verified_cmdlets,
            "unverified_cmdlets": unverified_cmdlets,
            "traceable_sources": traceable_sources,
            "validation_message": (
                f"Verified {len(verified_cmdlets)} of {total_cmdlets} cmdlets against authoritative knowledge base."
                if total_cmdlets > 0
                else "No external cmdlets detected."
            ),
            "semantics": self.validate_semantics(script_content, db, reviewed_facts),
        }


powershell_validator = PowerShellKnowledgeValidator()
