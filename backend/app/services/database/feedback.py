"""Feedback database repository (async)."""

from fastapi import HTTPException
from sqlalchemy import asc, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.feedback import Feedback, FeedbackType
from app.services.database.params import FeedbackCreateData, FeedbackUpdateData


def _check_owner(owner_id: int | None, resource_owner_id: int | None, action: str) -> None:
    """Raise 403 when an owner-scoped operation targets another user's feedback."""
    if owner_id is not None and resource_owner_id != owner_id:
        raise HTTPException(status_code=403, detail=f"You don't have permission to {action} this feedback")


def _coerce_feedback_type(feedback_type: FeedbackType | str) -> FeedbackType:
    """Normalize a string or enum value into a FeedbackType."""
    return FeedbackType(feedback_type) if isinstance(feedback_type, str) else feedback_type


class FeedbackRepository:
    """Async repository for Feedback model database operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def get_feedback(self, feedback_id: int) -> Feedback | None:
        """Get a feedback record by ID."""
        return await self._session.get(Feedback, feedback_id)

    async def get_feedback_by_type(self, feedback_type: FeedbackType | str, scenario_id: int) -> Feedback | None:
        """Get feedback configuration by type and scenario."""
        resolved_type = _coerce_feedback_type(feedback_type)
        statement = select(Feedback).where(
            col(Feedback.feedback_type) == resolved_type,
            col(Feedback.scenario_id) == scenario_id,
        )
        result = await self._session.execute(statement)
        return result.scalars().first()

    async def get_all_feedback(self) -> list[Feedback]:
        """Get all feedback records ordered by creation timestamp."""
        result = await self._session.execute(select(Feedback).order_by(asc(col(Feedback.created_at))))
        return list(result.scalars().all())

    async def create_feedback(self, data: FeedbackCreateData) -> Feedback:
        """Create global or user-local feedback configuration."""
        resolved_type = _coerce_feedback_type(data.feedback_type)
        feedback = Feedback(
            feedback_type=resolved_type,
            scenario_id=data.scenario_id,
            objective=data.objective,
            instructions=data.instructions,
            constraints=data.constraints,
            context=data.context,
            output_format=data.output_format,
            owner_id=data.owner_id,
        )
        self._session.add(feedback)
        await self._session.flush()
        await self._session.refresh(feedback)
        logger.info(
            "feedback_created",
            feedback_id=feedback.id,
            feedback_type=resolved_type.value,
            scenario_id=data.scenario_id,
            owner_id=data.owner_id,
        )
        return feedback

    async def update_feedback(
        self,
        feedback_id: int,
        data: FeedbackUpdateData,
        *,
        owner_id: int | None = None,
    ) -> Feedback:
        """Update feedback configuration with optional ownership enforcement."""
        feedback = await self._session.get(Feedback, feedback_id)
        if not feedback:
            raise HTTPException(status_code=404, detail="Feedback not found")
        _check_owner(owner_id, feedback.owner_id, "edit")

        if data.feedback_type is not None:
            feedback.feedback_type = _coerce_feedback_type(data.feedback_type)
        for field_name in ("scenario_id", "objective", "instructions", "constraints", "context", "output_format"):
            value = getattr(data, field_name)
            if value is not None:
                setattr(feedback, field_name, value)

        self._session.add(feedback)
        await self._session.flush()
        await self._session.refresh(feedback)
        logger.info("feedback_updated", feedback_id=feedback_id, owner_id=owner_id)
        return feedback

    async def delete_feedback(self, feedback_id: int, *, owner_id: int | None = None) -> bool:
        """Delete feedback configuration with optional ownership enforcement."""
        feedback = await self._session.get(Feedback, feedback_id)
        if not feedback:
            if owner_id is not None:
                raise HTTPException(status_code=404, detail="Feedback not found")
            return False
        _check_owner(owner_id, feedback.owner_id, "delete")

        await self._session.delete(feedback)
        await self._session.flush()
        logger.info("feedback_deleted", feedback_id=feedback_id, owner_id=owner_id)
        return True

    async def get_feedback_for_user(self, user_id: int) -> list[Feedback]:
        """Get all feedback available to a user (global + user's local)."""
        statement = (
            select(Feedback)
            .where(or_(col(Feedback.owner_id).is_(None), col(Feedback.owner_id) == user_id))
            .order_by(asc(col(Feedback.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def get_user_local_feedback(self, user_id: int) -> list[Feedback]:
        """Get only a user's local feedback records."""
        statement = select(Feedback).where(col(Feedback.owner_id) == user_id).order_by(asc(col(Feedback.created_at)))
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def copy_feedback_to_user(self, feedback_id: int, user_id: int) -> Feedback:
        """Copy an accessible feedback configuration to a user's local feedback."""
        original = await self._session.get(Feedback, feedback_id)
        if not original:
            raise HTTPException(status_code=404, detail="Feedback not found")
        if original.owner_id is not None and original.owner_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to this feedback")

        new_feedback = Feedback(
            feedback_type=original.feedback_type,
            scenario_id=original.scenario_id,
            objective=original.objective,
            instructions=original.instructions,
            constraints=original.constraints,
            context=original.context,
            output_format=original.output_format,
            owner_id=user_id,
        )
        self._session.add(new_feedback)
        await self._session.flush()
        await self._session.refresh(new_feedback)
        logger.info("feedback_copied_to_user", original_id=feedback_id, new_id=new_feedback.id, user_id=user_id)
        return new_feedback
