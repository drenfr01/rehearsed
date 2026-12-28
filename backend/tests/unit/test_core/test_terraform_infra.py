"""Static invariant checks for Terraform infra security, scaling, secrets, and App Engine hosting."""

import re
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[4]
_TF_DIR = _REPO_ROOT / "infra" / "terraform"
_FRONTEND_DIR = _REPO_ROOT / "frontend"


@pytest.mark.unit
class TestTerraformAndHostingInfra:
    """Ensure GCS storage, Cloud Run production tuning, and App Engine hosting stay hardened."""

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

    def test_cloud_run_configures_scaling_locations_caps_and_secrets(self) -> None:
        cloud_run_tf = (_TF_DIR / "cloud_run.tf").read_text(encoding="utf-8")
        variables_tf = (_TF_DIR / "variables.tf").read_text(encoding="utf-8")

        assert re.search(r"min_instance_count\s*=\s*var\.min_instance_count", cloud_run_tf)
        assert re.search(r"max_instance_count\s*=\s*var\.max_instance_count", cloud_run_tf)
        for env_name in (
            "ORCHESTRATOR_BACKEND",
            "GOOGLE_CLOUD_PROJECT",
            "GOOGLE_CLOUD_LOCATION",
            "GEMINI_LIVE_BACKEND",
            "GEMINI_LIVE_MODEL",
            "GEMINI_LIVE_LOCATION",
            "MODEL_ARMOR_TEMPLATE",
            "APP_VERSION",
            "MAX_TURNS_PER_SESSION",
            "MAX_SESSION_TOTAL_TOKENS",
            "GEMINI_LIVE_API_KEY",
            "LANGFUSE_PUBLIC_KEY",
            "LANGFUSE_SECRET_KEY",
            "RESEARCH_SUBJECT_SALT",
        ):
            assert env_name in cloud_run_tf, f"Missing {env_name} wiring in cloud_run.tf"
        assert 'dynamic "env"' in cloud_run_tf
        assert 'default     = "global"' in variables_tf

    def test_app_engine_hosting_targets_angular_22_output_and_retires_firebase(self) -> None:
        app_yaml = (_FRONTEND_DIR / "app.yaml").read_text(encoding="utf-8")
        assert "runtime: nodejs24" in app_yaml
        assert "dist/frontend/browser" in app_yaml
        assert "dist/browser/" not in app_yaml
        assert "/worklets/" in app_yaml
        for ext in ("mjs", "webp", "woff2", "js", "css"):
            assert ext in app_yaml, f"Missing .{ext} handler in frontend/app.yaml"
        assert "secure: always" in app_yaml
        assert not (_FRONTEND_DIR / "firebase.json").exists()
        assert not (_FRONTEND_DIR / ".firebaserc").exists()
