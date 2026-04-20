import pytest
from pydantic import ValidationError

from meme_collector.schema import (
    AnalyzerOutput,
    MemeOutput,
    OriginInfo,
    Prosody,
    ReferenceVideo,
    VerificationResult,
)


class TestOriginInfo:
    def test_empty_origin(self):
        origin = OriginInfo()
        assert origin.source is None

    def test_full_origin(self):
        origin = OriginInfo(source="YouTube", creator="홍길동", date="2023-01-01", platform="틱톡")
        assert origin.source == "YouTube"

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            OriginInfo(source="test", extra_field="not allowed")


class TestProsody:
    def test_default_values(self):
        prosody = Prosody()
        assert prosody.pitch == "medium"
        assert prosody.speed == "medium"

    def test_invalid_pitch_rejected(self):
        with pytest.raises(ValidationError):
            Prosody(pitch="invalid")


class TestReferenceVideo:
    def test_required_fields(self):
        video = ReferenceVideo(video_id="abc", url="https://youtube.com/shorts/abc", title="Test")
        assert video.video_id == "abc"
        assert video.view_count == 0


class TestMemeOutput:
    def test_minimal_valid_output(self):
        output = MemeOutput(name="무야호", definition="테스트", meme_type="quotable", motion_prompt="A person acts")
        assert output.name == "무야호"
        assert output.risk_level == "low"

    def test_invalid_meme_type_rejected(self):
        with pytest.raises(ValidationError):
            MemeOutput(name="test", definition="test", meme_type="invalid", motion_prompt="test")

    def test_confidence_range_validation(self):
        with pytest.raises(ValidationError):
            MemeOutput(name="test", definition="test", meme_type="quotable", motion_prompt="test", confidence=1.5)


class TestAnalyzerOutput:
    def test_valid_output(self):
        output = AnalyzerOutput(
            meme_type="performable",
            definition="춤을 추는 밈",
            motion_prompt="A person dances",
        )
        assert output.meme_type == "performable"


class TestVerificationResult:
    def test_pass_decision(self):
        result = VerificationResult(score=85.0, decision="PASS")
        assert result.decision == "PASS"

    def test_score_bounds(self):
        with pytest.raises(ValidationError):
            VerificationResult(score=150.0, decision="PASS")
