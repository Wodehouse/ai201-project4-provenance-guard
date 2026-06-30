"""
tests/test_llm_signal.py

Unit tests for signals/llm_signal.py. Mocks the Groq client so no API
calls are made and tests run instantly with no credits used.
"""

from unittest.mock import patch, MagicMock

import pytest

from signals.llm_signal import get_llm_score, _parse_response


def _mock_groq(response_text: str):
    """Groq client mock that returns response_text from chat.completions.create()."""
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content=response_text))]
    )
    return mock_client


class TestParseResponse:

    def test_parses_clean_json(self):
        """Straightforward JSON response should parse directly."""
        result = _parse_response('{"score": 0.8, "rationale": "Sounds AI-generated."}')
        assert result["score"] == 0.8
        assert result["rationale"] == "Sounds AI-generated."

    def test_parses_json_wrapped_in_markdown_fence(self):
        """A response wrapped in ```json ... ``` should still parse."""
        raw = '```json\n{"score": 0.3, "rationale": "Reads as human."}\n```'
        result = _parse_response(raw)
        assert result["score"] == 0.3

    def test_parses_json_with_surrounding_text(self):
        """A response with extra prose around the JSON object should still parse."""
        raw = 'Here is my analysis:\n{"score": 0.6, "rationale": "Mixed signals."}\nHope that helps!'
        result = _parse_response(raw)
        assert result["score"] == 0.6

    def test_clamps_out_of_range_score(self):
        """Scores outside 0-1 should be clamped, not passed through raw."""
        result = _parse_response('{"score": 1.5, "rationale": "test"}')
        assert result["score"] == 1.0

        result = _parse_response('{"score": -0.2, "rationale": "test"}')
        assert result["score"] == 0.0

    def test_missing_rationale_defaults_to_empty_string(self):
        """A response missing 'rationale' should not crash parsing."""
        result = _parse_response('{"score": 0.5}')
        assert result["rationale"] == ""

    def test_unparseable_text_raises_value_error(self):
        """Completely non-JSON text should raise ValueError, to be caught by get_llm_score."""
        with pytest.raises(ValueError):
            _parse_response("I cannot determine a score for this text.")


class TestGetLlmScore:

    def test_returns_score_rationale_and_no_error_on_success(self):
        """A normal successful call returns score, rationale, and error=None."""
        mock_client = _mock_groq('{"score": 0.72, "rationale": "Uniform phrasing throughout."}')
        with patch("signals.llm_signal._get_groq_client", return_value=mock_client):
            result = get_llm_score("Some text to classify.")

        assert result["score"] == 0.72
        assert result["rationale"] == "Uniform phrasing throughout."
        assert result["error"] is None

    def test_llm_is_actually_called_with_the_text(self):
        """The input text should be included in the prompt sent to Groq."""
        mock_client = _mock_groq('{"score": 0.5, "rationale": "test"}')
        with patch("signals.llm_signal._get_groq_client", return_value=mock_client):
            get_llm_score("a very distinctive sentence about jellyfish")

        call_args = mock_client.chat.completions.create.call_args
        messages = call_args.kwargs.get("messages", [])
        prompt_text = " ".join(m["content"] for m in messages if isinstance(m.get("content"), str))
        assert "jellyfish" in prompt_text

    def test_malformed_llm_response_returns_neutral_score_not_exception(self):
        """If the LLM returns unparseable garbage, get_llm_score should not raise."""
        mock_client = _mock_groq("I refuse to give you a score.")
        with patch("signals.llm_signal._get_groq_client", return_value=mock_client):
            try:
                result = get_llm_score("Some text.")
            except Exception as e:
                pytest.fail(f"get_llm_score raised on malformed response: {e}")

        assert result["score"] == 0.5
        assert result["error"] is not None

    def test_missing_api_key_returns_neutral_score_not_exception(self):
        """If _get_groq_client raises (e.g. missing API key), get_llm_score should not crash."""
        with patch("signals.llm_signal._get_groq_client", side_effect=ValueError("GROQ_API_KEY not set")):
            try:
                result = get_llm_score("Some text.")
            except Exception as e:
                pytest.fail(f"get_llm_score raised when client init failed: {e}")

        assert result["score"] == 0.5
        assert result["error"] is not None
        assert "GROQ_API_KEY" in result["error"]

    def test_score_is_within_valid_range(self):
        """Returned score should always be in [0, 1], even on the fallback path."""
        mock_client = _mock_groq('{"score": 0.9, "rationale": "test"}')
        with patch("signals.llm_signal._get_groq_client", return_value=mock_client):
            result = get_llm_score("Some text.")
        assert 0.0 <= result["score"] <= 1.0