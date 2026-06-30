"""
signals/llm_signal.py

Signal 1: LLM-based classification (Groq, llama-3.3-70b-versatile).
Measures holistic semantic/stylistic coherence — does the text read as
something a human would plausibly write.

Returns a score 0-1 where 1 = strongly reads as AI-generated.
"""

import json
import os
import re

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

MODEL = "llama-3.3-70b-versatile"


def _get_groq_client() -> Groq:
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise ValueError(
            "GROQ_API_KEY not set. Add it to a .env file in the project root."
        )
    return Groq(api_key=api_key)


def _build_prompt(text: str) -> str:
    return (
        "You are an expert at detecting AI-generated text. Analyze the "
        "following text and estimate the likelihood it was written by an "
        "AI language model rather than a human.\n\n"
        "Consider: overly balanced argumentation, hedging phrases like "
        "'it is important to note', unnaturally tidy structure, generic "
        "phrasing, and lack of authentic idiosyncrasy as signs of AI "
        "authorship. Consider specific personal detail, tangents, "
        "imperfect logic, and distinctive voice as signs of human "
        "authorship.\n\n"
        f"Text to analyze:\n\"\"\"\n{text}\n\"\"\"\n\n"
        "Respond with ONLY a JSON object in this exact format, no other "
        "text before or after:\n"
        '{"score": <float between 0.0 and 1.0, where 1.0 means certainly '
        'AI-generated and 0.0 means certainly human-written>, '
        '"rationale": "<one sentence explaining the score>"}'
    )


def _parse_response(raw_text: str) -> dict:
    """
    Extract {"score": float, "rationale": str} from the LLM's raw response.
    Handles markdown code fences and surrounding whitespace/text.
    """
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```json\s*|^```\s*|```$", "", cleaned, flags=re.MULTILINE).strip()

    # Try direct JSON parse first
    try:
        parsed = json.loads(cleaned)
        score = float(parsed["score"])
        rationale = str(parsed.get("rationale", ""))
        return {"score": max(0.0, min(1.0, score)), "rationale": rationale}
    except (json.JSONDecodeError, KeyError, ValueError, TypeError):
        pass

    # Fallback: try to find a JSON object anywhere in the text
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            score = float(parsed["score"])
            rationale = str(parsed.get("rationale", ""))
            return {"score": max(0.0, min(1.0, score)), "rationale": rationale}
        except (json.JSONDecodeError, KeyError, ValueError, TypeError):
            pass

    raise ValueError(f"Could not parse LLM response as expected JSON: {raw_text!r}")


def get_llm_score(text: str) -> dict:
    """
    Call Groq to classify the given text.

    Returns:
        dict with keys:
            score (float): 0-1, where 1 = strongly reads as AI-generated
            rationale (str): one-sentence explanation
            error (str | None): set if the call or parsing failed

    Does not raise — on failure, returns a neutral score (0.5) with the
    error captured, so a single signal failure doesn't crash the pipeline.
    """
    try:
        client = _get_groq_client()
        response = client.chat.completions.create(
            model=MODEL,
            max_tokens=300,
            temperature=0.0,
            messages=[{"role": "user", "content": _build_prompt(text)}],
        )
        raw_text = response.choices[0].message.content
        parsed = _parse_response(raw_text)
        return {"score": parsed["score"], "rationale": parsed["rationale"], "error": None}

    except Exception as e:
        return {
            "score": 0.5,
            "rationale": "Signal unavailable due to an error.",
            "error": str(e),
        }