"""
confidence_scorer.py

Combines Signal 1 (LLM) and Signal 2 (stylometric) scores into a single
confidence value, and maps that confidence to an attribution category
and transparency label, per the thresholds defined in planning.md.
"""

LLM_WEIGHT = 0.8
STYLOMETRIC_WEIGHT = 0.2

LIKELY_HUMAN_MAX = 0.35
LIKELY_AI_MIN = 0.70

LABEL_TEXT = {
    "likely_ai": (
        "Our automated signals strongly suggest this content was AI-generated. "
        "This assessment is not certain — if you believe this is incorrect, you "
        "can appeal this classification."
    ),
    "likely_human": (
        "Our automated signals suggest this content was written by a human. "
        "Automated detection is not perfect — this assessment reflects our "
        "current confidence, not a guarantee."
    ),
    "uncertain": (
        "Our automated signals were inconclusive about this content's origin. "
        "We can't confidently determine whether this was AI-generated or "
        "human-written."
    ),
}


def compute_confidence(llm_score: float, stylometric_score: float) -> float:
    """
    Combine the two signal scores into a single confidence value, 0-1,
    using the weighting defined in planning.md: LLM signal weighted
    higher (0.65) because it's holistic, stylometric signal still
    meaningfully weighted (0.35) since it catches a different failure
    mode than the LLM signal.
    """
    combined = (llm_score * LLM_WEIGHT) + (stylometric_score * STYLOMETRIC_WEIGHT)
    return max(0.0, min(1.0, combined))


def get_attribution(confidence: float) -> str:
    """
    Map a confidence score to one of three attribution categories,
    using a deliberately wide 'uncertain' band (0.35-0.70) to avoid
    confidently mislabeling ambiguous cases — see the false-positive
    trace in planning.md for the reasoning.
    """
    if confidence <= LIKELY_HUMAN_MAX:
        return "likely_human"
    elif confidence >= LIKELY_AI_MIN:
        return "likely_ai"
    else:
        return "uncertain"


def generate_label(confidence: float) -> str:
    """Return the exact transparency label text for a given confidence score."""
    attribution = get_attribution(confidence)
    return LABEL_TEXT[attribution]


def classify(
    llm_score: float,
    stylometric_score: float,
    llm_error: str | None = None,
    stylometric_low_confidence: bool = False,
) -> dict:
    """
    Convenience function combining all three steps: confidence scoring,
    attribution mapping, and label generation.

    llm_error and stylometric_low_confidence are optional pass-through
    flags from the signal functions (get_llm_score / get_stylometric_score).
    They don't affect the confidence formula or thresholds — they're
    surfaced here so the audit log can distinguish a genuine neutral
    score from one computed off a failed LLM call or an unreliably
    short text, rather than logging a 0.5 that looks like a normal result.

    Returns:
        dict with keys: confidence, attribution, label, llm_error,
        stylometric_low_confidence
    """
    confidence = compute_confidence(llm_score, stylometric_score)
    attribution = get_attribution(confidence)
    label = LABEL_TEXT[attribution]
    return {
        "confidence": confidence,
        "attribution": attribution,
        "label": label,
        "llm_error": llm_error,
        "stylometric_low_confidence": stylometric_low_confidence,
    }