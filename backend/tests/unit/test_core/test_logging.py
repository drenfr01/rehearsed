"""Unit tests for environment-aware logging handler setup."""

import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from app.core.config import Environment
from app.core.logging import JsonlFileHandler, _build_log_handlers


@pytest.mark.unit
class TestBuildLogHandlers:
    """Ensure file logging is skipped in staging/production and enabled locally."""

    @pytest.mark.parametrize("env", [Environment.STAGING, Environment.PRODUCTION])
    def test_cloud_envs_skip_file_handler_and_mkdir(self, env: Environment):
        unwritable_dir = Path("/nonexistent/readonly/logs")
        with (
            patch("app.core.logging.settings") as mock_settings,
            patch.object(Path, "mkdir") as mock_mkdir,
        ):
            mock_settings.ENVIRONMENT = env
            mock_settings.LOG_LEVEL = "INFO"
            mock_settings.LOG_DIR = unwritable_dir

            handlers = _build_log_handlers()

        mock_mkdir.assert_not_called()
        assert len(handlers) == 1
        assert isinstance(handlers[0], logging.StreamHandler)
        assert not isinstance(handlers[0], JsonlFileHandler)

    @pytest.mark.parametrize("env", [Environment.DEVELOPMENT, Environment.TEST])
    def test_local_envs_create_log_dir_and_include_file_handler(self, env: Environment, tmp_path: Path):
        log_dir = tmp_path / "nested_logs"
        with patch("app.core.logging.settings") as mock_settings:
            mock_settings.ENVIRONMENT = env
            mock_settings.LOG_LEVEL = "DEBUG"
            mock_settings.LOG_DIR = log_dir

            handlers = _build_log_handlers()

        assert log_dir.is_dir()
        assert len(handlers) == 2
        assert any(isinstance(h, JsonlFileHandler) for h in handlers)
        assert any(isinstance(h, logging.StreamHandler) and not isinstance(h, JsonlFileHandler) for h in handlers)


@pytest.mark.unit
class TestQuietNoisyLoggers:
    """Clamp verbose third-party SDK and WebSocket loggers so DEBUG stays readable."""

    def test_clamps_websockets_and_adk_loggers_to_info(self) -> None:
        from app.core.logging import _quiet_noisy_loggers

        for name in ("websockets", "google_adk", "google_genai"):
            logging.getLogger(name).setLevel(logging.DEBUG)

        _quiet_noisy_loggers()

        assert logging.getLogger("websockets").level == logging.INFO
        assert logging.getLogger("google_adk").level == logging.INFO
        assert logging.getLogger("google_genai").level == logging.INFO
