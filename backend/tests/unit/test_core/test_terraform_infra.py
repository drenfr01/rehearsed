"""Static invariant checks for Terraform GCS artifact bucket security and IAM wiring."""

import re
from pathlib import Path

import pytest

_TF_DIR = Path(__file__).resolve().parents[4] / "infra" / "terraform"


@pytest.mark.unit
class TestTerraformArtifactsInfra:
    """Ensure the GCS artifacts bucket remains private, IAM-only, and wired to Cloud Run."""

    def test_storage_bucket_enforces_private_iam_and_retention(self) -> None:
        storage_tf = (_TF_DIR / "storage.tf").read_text(encoding="utf-8")
        assert re.search(r"uniform_bucket_level_access\s*=\s*true", storage_tf)
        assert re.search(r'public_access_prevention\s*=\s*"enforced"', storage_tf)
        assert re.search(r'role\s*=\s*"roles/storage\.objectAdmin"', storage_tf)
        assert "serviceAccount:${var.cloud_run_service_account_email}" in storage_tf
        assert re.search(r"age\s*=\s*var\.artifacts_retention_days", storage_tf)
        assert re.search(r'force_destroy\s*=\s*var\.environment\s*!=\s*"production"', storage_tf)

    def test_cloud_run_wires_artifacts_bucket_and_iam_dependency(self) -> None:
        cloud_run_tf = (_TF_DIR / "cloud_run.tf").read_text(encoding="utf-8")
        assert '"GCS_ARTIFACTS_BUCKET"' in cloud_run_tf
        assert "value = google_storage_bucket.artifacts.name" in cloud_run_tf
        assert "google_storage_bucket_iam_member.cloud_run_artifacts_object_admin" in cloud_run_tf

