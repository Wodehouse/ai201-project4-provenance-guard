"""
tests/test_stylometric_signal.py

Unit tests for signals/stylometric_signal.py. Pure Python, no mocking
needed — all assertions run against real computed output.
"""

import pytest

from signals.stylometric_signal import (
    get_stylometric_score,
    _split_sentences,
    _tokenize_words,
)

UNIFORM_AI_LIKE_TEXT = (
    "Artificial intelligence represents a transformative shift in society. "
    "It is important to note that the benefits are numerous and significant. "
    "It is also essential to consider the ethical implications carefully. "
    "Stakeholders must collaborate to ensure responsible deployment occurs. "
    "This collaboration requires careful planning and sustained commitment."
)

VARIED_HUMAN_LIKE_TEXT = (
    "ok so i finally tried that new ramen place downtown. honestly? underwhelming. "
    "the broth was fine but they put WAY too much sodium in it and i was thirsty "
    "for like three hours after that meal ended, which was annoying given how "
    "much I'd been looking forward to it all week long. my friend got the spicy "
    "version. she said it was better. probably won't go back unless someone drags me there, "
    "honestly, because the wait was also forty-five minutes on a random Tuesday."
)


class TestSplitSentences:

    def test_splits_on_standard_punctuation(self):
        result = _split_sentences("One sentence. Two sentences! Three sentences?")
        assert len(result) == 3

    def test_empty_string_returns_empty_list(self):
        assert _split_sentences("") == []

    def test_single_sentence_no_terminal_punctuation(self):
        result = _split_sentences("just one fragment with no period")
        assert len(result) == 1


class TestTokenizeWords:

    def test_lowercases_and_strips_punctuation(self):
        result = _tokenize_words("Hello, World! This is GREAT.")
        assert result == ["hello", "world", "this", "is", "great"]

    def test_empty_string_returns_empty_list(self):
        assert _tokenize_words("") == []

    def test_handles_apostrophes(self):
        result = _tokenize_words("don't can't won't")
        assert "don't" in result


class TestGetStylometricScore:

    def test_returns_required_schema(self):
        """Result dict has all documented keys with correct types."""
        result = get_stylometric_score(VARIED_HUMAN_LIKE_TEXT)
        assert isinstance(result["score"], float)
        assert 0.0 <= result["score"] <= 1.0
        assert isinstance(result["sentence_count"], int)
        assert isinstance(result["word_count"], int)
        assert isinstance(result["low_confidence"], bool)
        assert result["error"] is None

    def test_uniform_text_scores_higher_than_varied_text(self):
        """
        Uniform, repetitive AI-like text should score higher (more
        AI-leaning) than varied, irregular human-like text of similar length.
        """
        uniform_result = get_stylometric_score(UNIFORM_AI_LIKE_TEXT)
        varied_result = get_stylometric_score(VARIED_HUMAN_LIKE_TEXT)
        assert uniform_result["score"] > varied_result["score"]

    def test_empty_text_does_not_raise(self):
        """Empty string input should not crash — should return a neutral-ish result."""
        try:
            result = get_stylometric_score("")
            assert 0.0 <= result["score"] <= 1.0
        except Exception as e:
            pytest.fail(f"get_stylometric_score raised on empty text: {e}")

    def test_single_sentence_does_not_raise(self):
        """A single sentence (no variance possible) should not crash."""
        try:
            result = get_stylometric_score("Just one short sentence here.")
            assert 0.0 <= result["score"] <= 1.0
        except Exception as e:
            pytest.fail(f"get_stylometric_score raised on single sentence: {e}")

    def test_short_text_flagged_as_low_confidence(self):
        """Text under the word/sentence thresholds should set low_confidence=True."""
        result = get_stylometric_score("Short text. Two sentences.")
        assert result["low_confidence"] is True

    def test_long_text_not_flagged_as_low_confidence(self):
        """Long, multi-sentence text should set low_confidence=False."""
        result = get_stylometric_score(VARIED_HUMAN_LIKE_TEXT)
        assert result["low_confidence"] is False

    def test_score_is_average_of_subscores(self):
        """Combined score should equal the mean of the two sub-scores."""
        result = get_stylometric_score(VARIED_HUMAN_LIKE_TEXT)
        expected = (
            result["sentence_length_variance_score"] + result["type_token_ratio_score"]
        ) / 2.0
        assert result["score"] == pytest.approx(expected)