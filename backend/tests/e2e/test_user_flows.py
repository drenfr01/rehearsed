"""End-to-end tests for complete user workflows."""

import uuid

import pytest
from httpx import AsyncClient


def unique_email(prefix: str = "test") -> str:
    """Generate a unique email address for testing."""
    unique_id = str(uuid.uuid4()).replace("-", "")[:8]
    return f"{prefix}-{unique_id}@example.com"


@pytest.mark.e2e
@pytest.mark.slow
@pytest.mark.asyncio
class TestUserRegistrationFlow:
    """Test complete user registration and approval flow."""

    async def test_user_registration_to_approval_flow(self, async_client: AsyncClient, admin_headers):
        """Test complete flow: register -> admin approval -> login."""
        email = unique_email("newflow")
        # Step 1: Register new user
        register_response = await async_client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "SecurePassword123!",
            },
        )
        assert register_response.status_code == 201
        user_data = register_response.json()
        assert user_data["message"] == "Registration successful. Your account is pending admin approval."
        assert user_data["email"] == email

        # Step 2: Admin gets pending users to find the newly registered user
        pending_users_response = await async_client.get(
            "/api/v1/admin/users/pending",
            headers=admin_headers,
        )
        assert pending_users_response.status_code == 200
        pending_users = pending_users_response.json()

        # Find the user we just registered
        new_user = next((u for u in pending_users if u["email"] == email), None)
        assert new_user is not None, f"Newly registered user {email} not found in pending users"
        user_id = new_user["id"]

        # Step 3: Admin approves user
        approve_response = await async_client.post(
            f"/api/v1/admin/users/{user_id}/approve",
            headers=admin_headers,
        )
        assert approve_response.status_code == 200
        approved_user = approve_response.json()
        assert approved_user["is_approved"] is True
        assert approved_user["email"] == email

        # Step 4: User logs in after approval
        login_response = await async_client.post(
            "/api/v1/auth/login",
            data={
                "username": email,
                "password": "SecurePassword123!",
            },
        )
        assert login_response.status_code == 200


@pytest.mark.e2e
@pytest.mark.slow
@pytest.mark.asyncio
class TestSessionCreationFlow:
    """Test complete auth session creation, rotation, simulation run creation, and teardown."""

    async def test_create_and_use_session(
        self,
        async_client: AsyncClient,
        test_user,
        test_scenario,
    ):
        """Log in, create & rename an auth session, create a simulation run, and delete the auth session."""
        # Step 1: Login with real credentials to obtain a user JWT
        login_resp = await async_client.post(
            "/api/v1/auth/login",
            data={"username": test_user.email, "password": "testpassword123"},
        )
        assert login_resp.status_code == 200
        user_token = login_resp.json()["access_token"]
        user_headers = {"Authorization": f"Bearer {user_token}"}

        # Step 2: Create an auth session using the user JWT
        session_resp = await async_client.post("/api/v1/auth/session", headers=user_headers)
        assert session_resp.status_code == 200
        session_payload = session_resp.json()
        session_id = session_payload["session_id"]
        session_headers = {"Authorization": f"Bearer {session_payload['token']['access_token']}"}

        # Step 3: Rename the auth session and verify it appears in session listing
        rename_resp = await async_client.patch(
            f"/api/v1/auth/session/{session_id}/name",
            headers=session_headers,
            data={"name": "Algebra Rehearsal"},
        )
        assert rename_resp.status_code == 200
        assert rename_resp.json()["name"] == "Algebra Rehearsal"

        list_resp = await async_client.get("/api/v1/auth/sessions", headers=session_headers)
        assert list_resp.status_code == 200
        assert any(
            item["session_id"] == session_id and item["name"] == "Algebra Rehearsal" for item in list_resp.json()
        )

        # Step 4: Create and fetch a simulation run using the active session token
        run_resp = await async_client.post(
            "/api/v1/sessions",
            headers=session_headers,
            json={"scenario_id": test_scenario.id},
        )
        assert run_resp.status_code == 201
        run_id = run_resp.json()["id"]

        get_run_resp = await async_client.get(f"/api/v1/sessions/{run_id}", headers=session_headers)
        assert get_run_resp.status_code == 200
        assert get_run_resp.json()["scenario_id"] == test_scenario.id

        # Step 5: Delete the auth session and verify its token is immediately rejected
        delete_resp = await async_client.delete(f"/api/v1/auth/session/{session_id}", headers=session_headers)
        assert delete_resp.status_code == 200

        after_delete = await async_client.get(f"/api/v1/sessions/{run_id}", headers=session_headers)
        assert after_delete.status_code == 401
