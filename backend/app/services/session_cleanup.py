"""Cascade cleanup helper spanning GCS artifacts, ADK sessions, and Postgres run records."""

from dataclasses import dataclass

from google.adk.artifacts import BaseArtifactService

from app.core.adk.orchestrator import ADK_APP_NAME
from app.core.logging import logger
from app.core.protocols import ClassroomOrchestrator
from app.models.simulation import SimulationSession
from app.services.database.uow import UnitOfWork


@dataclass(frozen=True, slots=True)
class CascadeDeleteResult:
    """Summary of purged resources after deleting a simulation run."""

    run_id: str
    deleted_artifacts: int
    adk_session_cleared: bool


async def _delete_session_artifacts(
    artifact_service: BaseArtifactService,
    *,
    user_id: int,
    run_id: str,
) -> int:
    """List and delete every artifact scoped to ``(user_id, run_id)``."""
    keys = await artifact_service.list_artifact_keys(
        app_name=ADK_APP_NAME,
        user_id=str(user_id),
        session_id=run_id,
    )
    deleted_count = 0
    for filename in keys:
        await artifact_service.delete_artifact(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
            filename=filename,
        )
        deleted_count += 1
    return deleted_count


async def cascade_delete_simulation_run(
    *,
    run: SimulationSession,
    uow: UnitOfWork,
    orchestrator: ClassroomOrchestrator,
    artifact_service: BaseArtifactService,
) -> CascadeDeleteResult:
    """Purge GCS/artifact files, ADK session history, and cascading Postgres run rows."""
    deleted_artifacts = await _delete_session_artifacts(
        artifact_service,
        user_id=run.user_id,
        run_id=run.id,
    )
    await orchestrator.clear_session(run.id, run.user_id)
    await uow.simulation_sessions.delete_run(run)
    logger.info(
        "simulation_session_cascade_deleted",
        run_id=run.id,
        deleted_artifacts=deleted_artifacts,
        adk_session_cleared=True,
    )
    return CascadeDeleteResult(
        run_id=run.id,
        deleted_artifacts=deleted_artifacts,
        adk_session_cleared=True,
    )
