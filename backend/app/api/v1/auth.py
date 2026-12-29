"""Authentication and authorization endpoints for the API.

This module provides endpoints for user registration, login, session management,
and token verification.
"""

import uuid
from datetime import timedelta

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Request,
)

from app.api.v1.deps import (
    get_current_session,
    get_current_user,
    get_current_user_from_any_token,
    get_uow,
)
from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import logger
from app.models.session import Session
from app.models.user import User
from app.schemas.auth import (
    RegistrationResponse,
    SessionListItem,
    SessionResponse,
    TokenResponse,
    UserCreate,
)
from app.services.database.exceptions import EntityNotFoundError
from app.services.database.uow import UnitOfWork
from app.utils.auth import TokenType, create_access_token
from app.utils.sanitization import (
    sanitize_email,
    sanitize_string,
    validate_password_strength,
)

router = APIRouter()

__all__ = [
    "get_current_session",
    "get_current_user",
    "get_current_user_from_any_token",
    "router",
]


@router.post("/register", response_model=RegistrationResponse, status_code=201)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["register"][0])
async def register(
    request: Request,
    user_data: UserCreate,
    uow: UnitOfWork = Depends(get_uow),
):
    """Register a new user account (requires admin approval).

    Creates an unapproved user account that must be approved by an admin
    before the user can log in.

    Args:
        request: The FastAPI request object for rate limiting.
        user_data: User registration data containing email and password.
        uow: The request-scoped Unit of Work.

    Returns:
        RegistrationResponse: Success message and registered email.

    Raises:
        HTTPException: If email is already registered or validation fails.
    """
    try:
        # Sanitize email
        sanitized_email = sanitize_email(user_data.email)

        # Check if user exists
        if await uow.users.get_user_by_email(sanitized_email):
            raise HTTPException(status_code=400, detail="Email already registered")

        # Extract and validate password
        password = user_data.password.get_secret_value()
        validate_password_strength(password)

        # Create unapproved user
        user = await uow.users.create_user(
            email=sanitized_email,
            password=User.hash_password(password),
            is_approved=False,
        )

        logger.info("user_registered_pending_approval", user_id=user.id)

        return RegistrationResponse(
            message="Registration successful. Your account is pending admin approval.",
            email=sanitized_email,
        )
    except HTTPException:
        raise
    except ValueError as ve:
        logger.error("registration_validation_failed", error=str(ve), exc_info=True)
        raise HTTPException(status_code=422, detail=str(ve))
    except Exception as e:
        logger.error("registration_failed", error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail="Registration failed")


@router.post("/login", response_model=TokenResponse, status_code=200)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["login"][0])
async def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    grant_type: str = Form(default="password"),
    uow: UnitOfWork = Depends(get_uow),
):
    """Login a user.

    Args:
        request: The FastAPI request object for rate limiting.
        username: User's email
        password: User's password
        grant_type: Must be "password"
        uow: The request-scoped Unit of Work.

    Returns:
        TokenResponse: Access token information

    Raises:
        HTTPException: If credentials are invalid or account not approved
    """
    try:
        # Sanitize inputs
        username = sanitize_string(username)
        password = sanitize_string(password)
        grant_type = sanitize_string(grant_type)

        # Verify grant type
        if grant_type != "password":
            raise HTTPException(
                status_code=400,
                detail="Unsupported grant type. Must be 'password'",
            )

        user = await uow.users.get_user_by_email(username)
        if not user or not user.verify_password(password):
            raise HTTPException(
                status_code=401,
                detail="Incorrect email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Check if user account is approved
        if not user.is_approved:
            raise HTTPException(
                status_code=403,
                detail="Your account is pending admin approval",
            )

        token = create_access_token(
            str(user.id),
            token_type=TokenType.USER,
            expires_delta=timedelta(minutes=settings.JWT_USER_TOKEN_EXPIRE_MINUTES),
        )
        return TokenResponse(access_token=token.access_token, expires_at=token.expires_at, is_admin=user.is_admin)
    except HTTPException:
        raise
    except ValueError as ve:
        logger.error("login_validation_failed", error=str(ve), exc_info=True)
        raise HTTPException(status_code=422, detail=str(ve))


@router.post("/session", response_model=SessionResponse)
async def create_session(
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
):
    """Create a new chat session for the authenticated user.

    Args:
        user: The authenticated user (resolved from user or session token)
        uow: The request-scoped Unit of Work.

    Returns:
        SessionResponse: The session ID, name, and access token
    """
    try:
        # Generate a unique session ID
        session_id = str(uuid.uuid4())
        if user.id is None:
            raise RuntimeError("User is missing primary key")

        # Create session in database
        session = await uow.sessions.create_session(session_id, user.id)

        # Create access token for the session with is_admin claim
        token = create_access_token(
            session_id,
            token_type=TokenType.SESSION,
            extra_claims={"is_admin": user.is_admin},
        )

        logger.info(
            "session_created",
            session_id=session_id,
            user_id=user.id,
            name=session.name,
            expires_at=token.expires_at.isoformat(),
        )

        return SessionResponse(session_id=session_id, name=session.name, token=token)
    except ValueError as ve:
        logger.error("session_creation_validation_failed", error=str(ve), user_id=user.id, exc_info=True)
        raise HTTPException(status_code=422, detail=str(ve))


@router.patch("/session/{session_id}/name", response_model=SessionResponse)
async def update_session_name(
    session_id: str,
    name: str = Form(...),
    current_session: Session = Depends(get_current_session),
    uow: UnitOfWork = Depends(get_uow),
):
    """Update a session's name.

    Args:
        session_id: The ID of the session to update
        name: The new name for the session
        current_session: The current session from auth
        uow: The request-scoped Unit of Work.

    Returns:
        SessionResponse: The updated session information
    """
    try:
        # Sanitize inputs
        sanitized_session_id = sanitize_string(session_id)
        sanitized_name = sanitize_string(name)
        sanitized_current_session = sanitize_string(current_session.id)

        # Verify the session ID matches the authenticated session
        if sanitized_session_id != sanitized_current_session:
            raise HTTPException(status_code=403, detail="Cannot modify other sessions")

        # Update the session name
        try:
            session = await uow.sessions.update_session_name(sanitized_session_id, sanitized_name)
        except EntityNotFoundError as err:
            raise HTTPException(status_code=404, detail=str(err)) from err

        # Re-mint session token with is_admin claim
        user = await uow.users.get_user(current_session.user_id)
        token = create_access_token(
            sanitized_session_id,
            token_type=TokenType.SESSION,
            extra_claims={"is_admin": user.is_admin if user else False},
        )

        return SessionResponse(session_id=sanitized_session_id, name=session.name, token=token)
    except ValueError as ve:
        logger.error("session_update_validation_failed", error=str(ve), session_id=session_id, exc_info=True)
        raise HTTPException(status_code=422, detail=str(ve))


@router.delete("/session/{session_id}")
async def delete_session(
    session_id: str,
    current_session: Session = Depends(get_current_session),
    uow: UnitOfWork = Depends(get_uow),
):
    """Delete a session for the authenticated user.

    Args:
        session_id: The ID of the session to delete
        current_session: The current session from auth
        uow: The request-scoped Unit of Work.

    Returns:
        None
    """
    try:
        # Sanitize inputs
        sanitized_session_id = sanitize_string(session_id)
        sanitized_current_session = sanitize_string(current_session.id)

        # Verify the session ID matches the authenticated session
        if sanitized_session_id != sanitized_current_session:
            raise HTTPException(status_code=403, detail="Cannot delete other sessions")

        # Delete the session
        await uow.sessions.delete_session(sanitized_session_id)

        logger.info("session_deleted", session_id=session_id, user_id=current_session.user_id)
    except ValueError as ve:
        logger.error("session_deletion_validation_failed", error=str(ve), session_id=session_id, exc_info=True)
        raise HTTPException(status_code=422, detail=str(ve))


@router.get("/sessions", response_model=list[SessionListItem])
async def get_user_sessions(
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
):
    """Get all session IDs for the authenticated user.

    Args:
        user: The authenticated user (resolved from user or session token)
        uow: The request-scoped Unit of Work.

    Returns:
        List[SessionListItem]: List of sessions (without tokens)
    """
    try:
        if user.id is None:
            raise RuntimeError("User is missing primary key")
        sessions = await uow.sessions.get_user_sessions(user.id)
        return [
            SessionListItem(
                session_id=sanitize_string(session.id),
                name=sanitize_string(session.name),
            )
            for session in sessions
        ]
    except ValueError as ve:
        logger.error("get_sessions_validation_failed", user_id=user.id, error=str(ve), exc_info=True)
        raise HTTPException(status_code=422, detail=str(ve))
