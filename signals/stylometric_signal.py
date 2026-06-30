"""
signals/stylometric_signal.py

Signal 2: Stylometric heuristics (sentence-length variance + type-token
ratio). Measures structural, statistical properties of text — pure Python,
no LLM call, no external libraries.

Returns a score 0-1 where 1 = strongly reads as AI-generated (low
sentence-length variance, low lexical diversity).
"""

import re
import statistics


def _split_sentences(text: str) -> list[str]:
    """
    Naive sentence splitter: splits on ., !, ? followed by whitespace
    or end of string. Good enough for stylometric purposes — we don't
    need perfect sentence boundaries, just a reasonable approximation.
    """
    raw = re.split(r"(?<=[.!?])\s+", text.strip())
    return [s.strip() for s in raw if s.strip()]


def _tokenize_words(text: str) -> list[str]:
    """Lowercase word tokenizer, strips punctuation, keeps alphanumerics."""
    return re.findall(r"[a-z0-9']+", text.lower())


def _sentence_length_variance_score(sentences: list[str]) -> float:
    """
    Computes a 0-1 score from sentence-length variance, where 1 = very
    uniform (low variance, AI-leaning) and 0 = very erratic (high
    variance, human-leaning).

    Returns 0.5 (neutral) if there isn't enough data to compute variance
    meaningfully (fewer than 2 sentences).
    """
    if len(sentences) < 2:
        return 0.5

    lengths = [len(_tokenize_words(s)) for s in sentences]
    lengths = [l for l in lengths if l > 0]
    if len(lengths) < 2:
        return 0.5

    variance = statistics.variance(lengths)
    mean_length = statistics.mean(lengths)

    # Coefficient of variation normalizes variance by sentence length scale,
    # so a paragraph of short sentences isn't penalized just for having
    # naturally smaller absolute variance than one of long sentences.
    if mean_length == 0:
        return 0.5
    coefficient_of_variation = (variance ** 0.5) / mean_length

    # Low CoV (uniform rhythm) -> high AI-leaning score.
    # CoV of ~0.0 -> score ~1.0; CoV of ~0.6+ -> score ~0.0.
    # Threshold chosen as a reasonable starting point per planning.md;
    # intended to be tuned against the Milestone 4 test inputs.
    score = max(0.0, min(1.0, 1.0 - (coefficient_of_variation / 0.6)))
    return score


def _type_token_ratio_score(words: list[str], window: int = 100) -> float:
    """
    Computes a 0-1 score from type-token ratio (vocabulary diversity),
    where 1 = low diversity (repetitive, AI-leaning) and 0 = high
    diversity (varied, human-leaning).

    To reduce length sensitivity, TTR is computed over a fixed-size
    window of words (first `window` words) when the text is long enough;
    shorter texts use all available words but the result should be
    treated as less reliable (documented blind spot in planning.md).
    """
    if not words:
        return 0.5

    sample = words[:window] if len(words) > window else words
    unique_words = set(sample)
    ttr = len(unique_words) / len(sample)

    # Typical human TTR over a ~100 word window tends to fall roughly
    # 0.55-0.75; AI text tends to run lower, ~0.35-0.55, due to more
    # repetitive phrasing. Map TTR inversely onto the AI-leaning score:
    # low TTR -> high score, high TTR -> low score.
    score = max(0.0, min(1.0, 1.0 - ((ttr - 0.35) / (0.75 - 0.35))))
    return score


def get_stylometric_score(text: str) -> dict:
    """
    Compute the combined stylometric signal for the given text.

    Returns:
        dict with keys:
            score (float): 0-1, where 1 = strongly reads as AI-generated
            sentence_length_variance_score (float): sub-score, 0-1
            type_token_ratio_score (float): sub-score, 0-1
            sentence_count (int): number of sentences detected
            word_count (int): number of words detected
            low_confidence (bool): True if the text is too short for
                                    reliable stylometric analysis
            error (str | None): always None for this signal (pure Python,
                                 no external calls to fail) — kept for
                                 interface parity with the LLM signal
    """
    sentences = _split_sentences(text)
    words = _tokenize_words(text)

    sentence_score = _sentence_length_variance_score(sentences)
    ttr_score = _type_token_ratio_score(words)

    # Equal internal weighting between the two stylometric sub-signals;
    # this combined score is then weighted 0.35 against the LLM signal
    # in the overall confidence scorer (see confidence_scorer.py).
    combined = (sentence_score + ttr_score) / 2.0

    low_confidence = len(words) < 50 or len(sentences) < 3

    return {
        "score": combined,
        "sentence_length_variance_score": sentence_score,
        "type_token_ratio_score": ttr_score,
        "sentence_count": len(sentences),
        "word_count": len(words),
        "low_confidence": low_confidence,
        "error": None,
    }