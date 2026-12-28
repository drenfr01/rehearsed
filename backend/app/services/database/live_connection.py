"""Async repository for multi-instance Gemini Live WebSocket leases and rate limits."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import delete, desc, func, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.models.simulation import ActiveLiveConnection

_PRUNE_RETENTION_HOURS = 24


class LiveLeaseStatus(StrEnum):
    """Outcome of attempting to acquire a Live WebSocket lease."""

    ACQUIRED = "acquired"
    RATE_LIMITED = "rate_limited"
    CONCURRENCY_EXCEEDED = "concurrency_exceeded"


@dataclass(frozen=True, slots=True)
class LiveLeaseLimits:
    """Quota and TTL parameters governing Live WebSocket lease acquisition."""

    max_concurrent: int
    rate_limit_max: int
    rate_limit_window_seconds: int
    lease_ttl_seconds: int


@dataclass(frozen=True, slots=True)
class LiveLeaseResult:
    """Result returned by ``LiveConnectionRepository.acquire_lease``."""

    status: LiveLeaseStatus
    connection_id: str | None = None


def _ensure_utc(value: datetime | None) -> datetime | None:
    """Normalize naive datetimes (SQLite) to timezone-aware UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class LiveConnectionRepository:
    """Manages Postgres-backed Live WebSocket concurrency leases, rate limits, and resumption handles."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind repository operations to the caller's async session."""
        self._session = session

    async def _lock_user(self, user_id: int) -> None:
        """Serialize concurrent lease checks per user on Postgres."""
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            await self._session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"live:{user_id}"},
            )

    async def _count_recent_attempts(self, user_id: int, window_start: datetime) -> int:
        """Count connection attempts by ``user_id`` since ``window_start``."""
        statement = (
            select(func.count())
            .select_from(ActiveLiveConnection)
            .where(
                col(ActiveLiveConnection.user_id) == user_id,
                col(ActiveLiveConnection.created_at) >= window_start,
            )
        )
        result = await self._session.execute(statement)
        return int(result.scalar_one())

    async def _reclaim_expired(self, user_id: int, now: datetime) -> int:
        """Mark expired active leases as disconnected and return the surviving active count."""
        statement = select(ActiveLiveConnection).where(
            col(ActiveLiveConnection.user_id) == user_id,
            col(ActiveLiveConnection.disconnected_at).is_(None),
        )
        result = await self._session.execute(statement)
        active_count = 0
        for row in result.scalars().all():
            expires_at = _ensure_utc(row.expires_at)
            if expires_at is None or expires_at <= now:
                row.disconnected_at = expires_at or now
                self._session.add(row)
            else:
                active_count += 1
        return active_count

    async def acquire_lease(
        self,
        *,
        user_id: int,
        run_id: str | None,
        limits: LiveLeaseLimits,
    ) -> LiveLeaseResult:
        """Check sliding-window rate limits, reclaim crashed leases, and acquire a slot."""
        await self._lock_user(user_id)
        now = datetime.now(UTC)
        window_start = now - timedelta(seconds=limits.rate_limit_window_seconds)
        if await self._count_recent_attempts(user_id, window_start) >= limits.rate_limit_max:
            return LiveLeaseResult(status=LiveLeaseStatus.RATE_LIMITED)

        active_count = await self._reclaim_expired(user_id, now)
        if active_count >= limits.max_concurrent:
            await self._session.flush()
            return LiveLeaseResult(status=LiveLeaseStatus.CONCURRENCY_EXCEEDED)

        row = ActiveLiveConnection(
            id=str(uuid.uuid4()),
            user_id=user_id,
            run_id=run_id,
            expires_at=now + timedelta(seconds=limits.lease_ttl_seconds),
        )
        self._session.add(row)
        await self._session.flush()
        return LiveLeaseResult(status=LiveLeaseStatus.ACQUIRED, connection_id=row.id)

    async def renew_lease(
        self,
        connection_id: str,
        *,
        ttl_seconds: int,
        resumption_handle: str | None = None,
    ) -> bool:
        """Extend an active lease's TTL and optionally persist its latest resumption handle."""
        row = await self._session.get(ActiveLiveConnection, connection_id)
        if row is None or row.disconnected_at is not None:
            return False
        row.expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        if resumption_handle:
            row.resumption_handle = resumption_handle
        self._session.add(row)
        await self._session.flush()
        return True

    async def get_latest_resumption_handle(self, run_id: str) -> str | None:
        """Return the most recent non-null session resumption handle recorded for ``run_id``."""
        statement = (
            select(ActiveLiveConnection.resumption_handle)
            .where(
                col(ActiveLiveConnection.run_id) == run_id,
                col(ActiveLiveConnection.resumption_handle).is_not(None),
            )
            .order_by(desc(col(ActiveLiveConnection.created_at)))
            .limit(1)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def release_lease(
        self,
        connection_id: str,
        *,
        resumption_handle: str | None = None,
    ) -> None:
        """Release a lease on disconnect and opportunistically prune stale rows."""
        now = datetime.now(UTC)
        row = await self._session.get(ActiveLiveConnection, connection_id)
        if row is not None:
            row.disconnected_at = now
            row.expires_at = now
            if resumption_handle:
                row.resumption_handle = resumption_handle
            self._session.add(row)

        cutoff = now - timedelta(hours=_PRUNE_RETENTION_HOURS)
        await self._session.execute(
            delete(ActiveLiveConnection).where(
                col(ActiveLiveConnection.disconnected_at).is_not(None),
                col(ActiveLiveConnection.disconnected_at) < cutoff,
            )
        )
        await self._session.flush()
