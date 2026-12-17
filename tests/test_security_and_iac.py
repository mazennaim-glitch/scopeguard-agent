"""Security hygiene, public-repo compliance, IaC integrity, and golden eval regression tests."""

from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path

from eval.run_eval import run_offline_golden_regression

REPO_ROOT = Path(__file__).resolve().parents[1]

# Patterns that must NEVER appear in a public synthetic submission repository.
_FORBIDDEN_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"BEGIN\s+PRIVATE\s+KEY"),
    re.compile(r"GOCSPX-[0-9A-Za-z_-]{20,}"),
]

_FORBIDDEN_INTERNAL_PATTERNS = [
    re.compile(r"corp\.google\.com", re.IGNORECASE),
    re.compile(r"googleplex\.com", re.IGNORECASE),
    re.compile(r"\bgoogle3\b", re.IGNORECASE),
    re.compile(r"\bg3doc\b", re.IGNORECASE),
    re.compile(r"\bbuganizer\b", re.IGNORECASE),
    re.compile(r"\bcitc\b", re.IGNORECASE),
    re.compile(r"\bpiper\b", re.IGNORECASE),
]


class TestSecurityIaCAndGoldenEvals(unittest.TestCase):
    """Enforces public-repo safety, zero bare prints, Terraform completeness, and evals."""

    def _iter_repo_text_files(self) -> list[Path]:
        excluded_dirs = {".git", ".venv", "__pycache__", ".pytest_cache", ".scopeguard_data"}
        files: list[Path] = []
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in excluded_dirs for part in path.parts):
                continue
            if path.suffix in {".py", ".tf", ".json", ".yaml", ".yml", ".md", ".toml"}:
                files.append(path)
        return files

    def test_zero_hardcoded_secrets_or_internal_leaks(self) -> None:
        self_file = Path(__file__).resolve()
        for path in self._iter_repo_text_files():
            if path.resolve() == self_file:
                continue
            content = path.read_text(encoding="utf-8")
            for pattern in _FORBIDDEN_SECRET_PATTERNS:
                self.assertIsNone(
                    pattern.search(content),
                    f"Potential secret detected in {path.relative_to(REPO_ROOT)}",
                )
            for pattern in _FORBIDDEN_INTERNAL_PATTERNS:
                self.assertIsNone(
                    pattern.search(content),
                    f"Forbidden internal reference ({pattern.pattern}) in {path.relative_to(REPO_ROOT)}",
                )

    def test_zero_bare_print_calls_in_application_package(self) -> None:
        app_dir = REPO_ROOT / "scopeguard"
        for py_file in app_dir.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "print"
                ):
                    self.fail(
                        f"Bare print() found in {py_file.relative_to(REPO_ROOT)}:{node.lineno}; "
                        "use structured JSON logging instead."
                    )

    def test_terraform_iac_provisions_required_resources(self) -> None:
        tf_dir = REPO_ROOT / "terraform"
        expected_files = [
            "versions.tf",
            "variables.tf",
            "apis.tf",
            "iam.tf",
            "secrets.tf",
            "storage.tf",
            "observability.tf",
            "agent_engine.tf",
            "outputs.tf",
            "terraform.tfvars.example",
        ]
        for filename in expected_files:
            self.assertTrue((tf_dir / filename).is_file(), f"Missing terraform/{filename}")

        combined_tf = "\n".join(
            (tf_dir / f).read_text(encoding="utf-8") for f in expected_files if f.endswith(".tf")
        )
        for expected_resource in (
            "google_project_service",
            "google_service_account",
            "google_secret_manager_secret",
            "google_storage_bucket",
            "google_logging_metric",
            "google_discovery_engine_data_store",
        ):
            self.assertIn(expected_resource, combined_tf)

    def test_golden_eval_dataset_passes_offline_regression_100_pct(self) -> None:
        evalset = json.loads(
            (REPO_ROOT / "eval" / "golden_dataset.evalset.json").read_text(encoding="utf-8")
        )
        self.assertGreaterEqual(len(evalset["eval_cases"]), 6)

        passed, total, results = run_offline_golden_regression()
        self.assertEqual(passed, total, f"Golden regression failures: {results}")


if __name__ == "__main__":
    unittest.main()
