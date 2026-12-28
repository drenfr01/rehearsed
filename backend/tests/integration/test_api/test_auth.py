"""Integration tests for authentication API endpoints."""

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.session import Session as ChatSession
from app.models.user import User
from app.utils.auth import create_access_token


def unique_email(prefix: str = "test") -> str:
    """Generate a unique email address for testing."""
    unique_id = str(uuid.uuid4()).replace("-", "")[:8]
    return f"{prefix}-{unique_id}@example.com"


@pytest.mark.integration
@pytest.mark.asyncio
class TestRegistration:
    """Test user registration endpoint."""

    async def test_register_success(self, async_client: AsyncClient):
        """Test successful user registration."""
        email = unique_email("register")
        response = await async_client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "SecurePassword123!",
            },
        )
        assert response.status_code == 201
        data = response.json()
        assert data["message"] == "Registration successful. Your account is pending admin approval."
        assert data["email"] == email

    async def test_register_duplicate_email(self, async_client: AsyncClient, test_user):
        """Test registration with duplicate email."""
        response = await async_client.post(
            "/api/v1/auth/register",
            json={
                "email": test_user.email,
                "password": "SecurePassword123!",
            },
        )
        assert response.status_code == 400

    async def test_register_weak_password(self, async_client: AsyncClient):
        """Test registration with weak password."""
        response = await async_client.post(
            "/api/v1/auth/register",
            json={
                "email": unique_email("weakpass"),
                "password": "123",
            },
        )
        assert response.status_code == 422


@pytest.mark.integration
@pytest.mark.asyncio
class TestLogin:
    """Test user login endpoint."""

    async def test_login_success(self, async_client: AsyncClient, test_user):
        """Test successful login."""
        response = await async_client.post(
            "/api/v1/auth/login",
            data={
                "username": test_user.email,
                "password": "testpassword123",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data

    async def test_login_invalid_credentials(self, async_client: AsyncClient, test_user):
        """Test login with invalid password."""
        response = await async_client.post(
            "/api/v1/auth/login",
            data={
                "username": test_user.email,
                "password": "wrongpassword",
            },
        )
        assert response.status_code == 401

    async def test_login_nonexistent_user(self, async_client: AsyncClient):
        """Test login with non-existent user."""
        response = await async_client.post(
            "/api/v1/auth/login",
            data={
                "username": "nonexistent@example.com",
                "password": "SomePassword123!",
            },
        )
        assert response.status_code == 401

    async def test_login_unapproved_user_returns_403(
        self,
        async_client: AsyncClient,
        test_unauthorized_user: User,
    ):
        """Unapproved user accounts are rejected with 403 on login."""
        response = await async_client.post(
            "/api/v1/auth/login",
            data={
                "username": test_unauthorized_user.email,
                "password": "testpassword123",
            },
        )
        assert response.status_code == 403


@pytest.mark.integration
@pytest.mark.asyncio
class TestSessions:
    """Test session lifecycle and authorization endpoints."""

    async def test_create_session_with_user_token(self, async_client: AsyncClient, test_user: User):
        """User token can mint a new chat session."""
        user_token = create_access_token(str(test_user.id), token_type="user")
        response = await async_client.post(
            "/api/v1/auth/session",
            headers={"Authorization": f"Bearer {user_token.access_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "session_id" in data
        assert "token" in data

    async def test_create_session_with_session_token(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
    ):
        """Existing session token can mint a new session."""
        response = await async_client.post("/api/v1/auth/session", headers=authenticated_headers)
        assert response.status_code == 200
        assert "session_id" in response.json()

    async def test_create_session_unauthenticated_and_expired(
        self,
        async_client: AsyncClient,
        test_user: User,
    ):
        """Missing or expired tokens are rejected with 401."""
        missing_resp = await async_client.post("/api/v1/auth/session")
        assert missing_resp.status_code == 401

        expired = create_access_token(str(test_user.id), token_type="user", expires_delta=timedelta(seconds=-1))
        expired_resp = await async_client.post(
            "/api/v1/auth/session",
            headers={"Authorization": f"Bearer {expired.access_token}"},
        )
        assert expired_resp.status_code == 401

    async def test_list_user_sessions(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_chat_session: ChatSession,
    ):
        """GET /sessions lists sessions owned by the authenticated user."""
        response = await async_client.get("/api/v1/auth/sessions", headers=authenticated_headers)
        assert response.status_code == 200
        session_ids = [item["session_id"] for item in response.json()]
        assert test_chat_session.id in session_ids

    async def test_update_session_name_and_cross_session_forbidden(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_chat_session: ChatSession,
        db_session: AsyncSession,
        test_user: User,
    ):
        """Owner can rename own session; attempting to rename another session returns 403."""
        update_resp = await async_client.patch(
            f"/api/v1/auth/session/{test_chat_session.id}/name",
            headers=authenticated_headers,
            data={"name": "Renamed Session"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Renamed Session"
        assert "token" in update_resp.json()

        other_session = ChatSession(id=str(uuid.uuid4()), user_id=test_user.id, name="Other")
        db_session.add(other_session)
        await db_session.commit()

        forbidden_resp = await async_client.patch(
            f"/api/v1/auth/session/{other_session.id}/name",
            headers=authenticated_headers,
            data={"name": "Hijacked"},
        )
        assert forbidden_resp.status_code == 403

    async def test_delete_session_and_cross_session_forbidden(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_chat_session: ChatSession,
        db_session: AsyncSession,
        test_user: User,
    ):
        """Owner can delete own session; deleting another session returns 403."""
        other_session = ChatSession(id=str(uuid.uuid4()), user_id=test_user.id, name="Other Delete")
        db_session.add(other_session)
        await db_session.commit()

        forbidden_resp = await async_client.delete(
            f"/api/v1/auth/session/{other_session.id}",
            headers=authenticated_headers,
        )
        assert forbidden_resp.status_code == 403

        ok_resp = await async_client.delete(
            f"/api/v1/auth/session/{test_chat_session.id}",
            headers=authenticated_headers,
        )
        assert ok_resp.status_code == 200

    async def test_get_sessions_accepts_user_token_and_missing_session(
        self,
        async_client: AsyncClient,
        test_user: User,
        test_chat_session: ChatSession,
    ):
        """GET /sessions accepts user tokens and rejects deleted sessions."""
        user_token = create_access_token(str(test_user.id), token_type="user")
        ok_resp = await async_client.get(
            "/api/v1/auth/sessions",
            headers={"Authorization": f"Bearer {user_token.access_token}"},
        )
        assert ok_resp.status_code == 200
        assert any(item["session_id"] == test_chat_session.id for item in ok_resp.json())

        missing_sess_tok = create_access_token("nonexistent-session", token_type="session")
        missing_sess = await async_client.get(
            "/api/v1/auth/sessions",
            headers={"Authorization": f"Bearer {missing_sess_tok.access_token}"},
        )
        assert missing_sess.status_code == 401

    async def test_get_sessions_malformed_jwt_returns_401(self, async_client: AsyncClient):
        """Malformed bearer tokens return uniform 401, not unhandled ValueError."""
        resp = await async_client.get(
            "/api/v1/auth/sessions",
            headers={"Authorization": "Bearer not-a-jwt"},
        )
        assert resp.status_code == 401

    async def test_session_auth_failures_are_uniform_401(self, async_client: AsyncClient):
        """Malformed or missing-session bearer tokens return 401 on session-protected routes."""
        bad = await async_client.delete(
            "/api/v1/auth/session/some-id",
            headers={"Authorization": "Bearer not-a-jwt"},
        )
        assert bad.status_code == 401

        missing_sess_tok = create_access_token("missing-session-id", token_type="session")
        missing = await async_client.delete(
            "/api/v1/auth/session/missing-session-id",
            headers={"Authorization": f"Bearer {missing_sess_tok.access_token}"},
        )
        assert missing.status_code == 401

    async def test_session_creation_with_deleted_session_returns_401(
        self,
        async_client: AsyncClient,
    ):
        """POST /auth/session with token for missing session returns 401."""
        missing_sess_tok = create_access_token("missing-session-id", token_type="session")
        resp = await async_client.post(
            "/api/v1/auth/session",
            headers={"Authorization": f"Bearer {missing_sess_tok.access_token}"},
        )
        assert resp.status_code == 401
