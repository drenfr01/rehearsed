"""Integration tests for Postgres/SQLite-backed Live WebSocket leases and rate limits."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.simulation import (
    ActiveLiveConnection,
    OrchestratorBackend,
    SimulationMode,
    SimulationSession,
)
from app.models.user import User
from app.services.database.live_connection import LiveLeaseLimits, LiveLeaseStatus
from app.services.database.uow import UnitOfWork


@pytest.mark.integration
class TestLiveConnectionRepository:
    """Verify concurrency leases, crashed-container TTL expiry, resumption, and rate limits."""

    async def test_concurrency_cap_release_and_rate_limit(
        self,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        assert test_user.id is not None
        uow = UnitOfWork(db_session)
        limits = LiveLeaseLimits(
            max_concurrent=2,
            rate_limit_max=4,
            rate_limit_window_seconds=60,
            lease_ttl_seconds=60,
        )

        r1 = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        r2 = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        r3 = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        assert r1.status == LiveLeaseStatus.ACQUIRED and r1.connection_id is not None
        assert r2.status == LiveLeaseStatus.ACQUIRED and r2.connection_id is not None
        assert r3.status == LiveLeaseStatus.CONCURRENCY_EXCEEDED

        await uow.live_connections.release_lease(r1.connection_id)
        r4 = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        r5 = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        assert r4.status == LiveLeaseStatus.ACQUIRED
        assert r5.status == LiveLeaseStatus.CONCURRENCY_EXCEEDED

        assert r4.connection_id is not None
        await uow.live_connections.release_lease(r4.connection_id)
        r6 = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        assert r6.status == LiveLeaseStatus.ACQUIRED and r6.connection_id is not None
        await uow.live_connections.release_lease(r6.connection_id)
        r7 = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        assert r7.status == LiveLeaseStatus.RATE_LIMITED

    async def test_expired_lease_reclaimed_after_container_crash(
        self,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        assert test_user.id is not None
        uow = UnitOfWork(db_session)
        stale = ActiveLiveConnection(
            id="stale-conn-1",
            user_id=test_user.id,
            expires_at=datetime.now(UTC) - timedelta(seconds=10),
        )
        uow.session.add(stale)
        await uow.flush()

        limits = LiveLeaseLimits(
            max_concurrent=1,
            rate_limit_max=5,
            rate_limit_window_seconds=60,
            lease_ttl_seconds=60,
        )
        result = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=None, limits=limits)
        assert result.status == LiveLeaseStatus.ACQUIRED
        await uow.session.refresh(stale)
        assert stale.disconnected_at is not None

    async def test_renew_and_fetch_latest_resumption_handle(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_scenario,
    ) -> None:
        assert test_user.id is not None
        assert test_scenario.id is not None
        uow = UnitOfWork(db_session)

        run = SimulationSession(
            id="run-resumption-1",
            user_id=test_user.id,
            scenario_id=test_scenario.id,
            mode=SimulationMode.ONE_ON_ONE,
            orchestrator_backend=OrchestratorBackend.ADK,
            research_subject_id="subj_test",
            app_version="test",
            prompt_template_version="v1",
        )
        await uow.simulation_sessions.create_run(run)

        limits = LiveLeaseLimits(
            max_concurrent=1,
            rate_limit_max=5,
            rate_limit_window_seconds=60,
            lease_ttl_seconds=30,
        )
        lease = await uow.live_connections.acquire_lease(user_id=test_user.id, run_id=run.id, limits=limits)
        assert lease.connection_id is not None

        renewed = await uow.live_connections.renew_lease(
            lease.connection_id,
            ttl_seconds=60,
            resumption_handle="resume-tok-abc",
        )
        assert renewed is True
        await uow.live_connections.release_lease(lease.connection_id)

        assert await uow.live_connections.get_latest_resumption_handle(run.id) == "resume-tok-abc"
        assert await uow.live_connections.renew_lease(lease.connection_id, ttl_seconds=60) is False
