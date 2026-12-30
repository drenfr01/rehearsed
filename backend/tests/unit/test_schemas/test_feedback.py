"""Unit tests for the surviving SummaryFeedbackResponse schema."""

import pytest
from pydantic import ValidationError

from app.schemas.feedback import SummaryFeedbackResponse


@pytest.mark.unit
class TestSummaryFeedbackResponse:
    """Test SummaryFeedbackResponse validation."""

    def test_valid_response(self):
        resp = SummaryFeedbackResponse(
            lesson_summary="The lesson covered fractions.",
            key_moments="Good questioning technique",
            overall_feedback="Well done overall",
            your_strengths="Clear explanations",
            areas_for_growth="More examples needed",
            next_steps="Try open-ended questions",
            celebration="Great engagement!",
        )

        assert resp.lesson_summary == "The lesson covered fractions."
        assert resp.celebration == "Great engagement!"

    def test_all_fields_required(self):
        required_fields = [
            "lesson_summary",
            "key_moments",
            "overall_feedback",
            "your_strengths",
            "areas_for_growth",
            "next_steps",
            "celebration",
        ]
        for field in required_fields:
            kwargs = {f: "test" for f in required_fields}
            del kwargs[field]
            with pytest.raises(ValidationError):
                SummaryFeedbackResponse(**kwargs)
