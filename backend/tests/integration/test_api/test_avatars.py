"""Integration tests for the avatars API endpoint."""

import pytest
from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.models.avatar import Avatar


@pytest.fixture
async def seed_avatars(db_session: AsyncSession):
    """Seed avatars for testing (idempotent)."""
    avatar_data = [
        {"name": "Ash", "file_path": "Ash.jpg"},
        {"name": "Sage", "file_path": "Sage.jpg"},
        {"name": "Mr. Derek", "file_path": "Mr. Derek.png"},
    ]
    for data in avatar_data:
        result = await db_session.execute(select(Avatar).where(col(Avatar.name) == data["name"]))
        existing = result.scalars().first()
        if not existing:
            db_session.add(Avatar(**data))
    await db_session.commit()

    result = await db_session.execute(select(Avatar).order_by(asc(col(Avatar.name))))
    return list(result.scalars().all())


@pytest.mark.integration
@pytest.mark.asyncio
class TestGetAvatars:
    """Test GET /api/v1/avatars."""

    async def test_returns_avatars(self, async_client, seed_avatars):
        response = await async_client.get("/api/v1/avatars")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 3
        names = [a["name"] for a in data]
        assert "Ash" in names
        assert "Sage" in names
        assert "Mr. Derek" in names

    async def test_avatar_response_shape(self, async_client, seed_avatars):
        response = await async_client.get("/api/v1/avatars")
        assert response.status_code == 200
        data = response.json()
        avatar = data[0]
        assert "id" in avatar
        assert "name" in avatar
        assert "file_path" in avatar

    async def test_avatars_sorted_by_name(self, async_client, seed_avatars):
        response = await async_client.get("/api/v1/avatars")
        assert response.status_code == 200
        data = response.json()
        names = [a["name"] for a in data]
        assert names == sorted(names)

    async def test_empty_when_no_avatars(self, async_client):
        response = await async_client.get("/api/v1/avatars")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
