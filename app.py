"""
app.py

Provenance Guard Flask app.

Milestone 5 status: /appeal and rate limiting added on top of the
Milestone 4 /submit + /log endpoints.
"""

import uuid

from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from audit_log import log_entry, get_log
from signals.llm_signal import get_llm_score
from signals.stylometric_signal import get_stylometric_score
from confidence_scorer import classify

app = Flask(__name__)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

# In-memory store of submissions, keyed by content_id. Holds everything
# an appeal needs to look up: original text, scores, confidence, label,
# and current status. A real deployment would use a database; for this
# prototype, in-memory is sufficient and matches the audit log's own
# storage approach.
SUBMISSIONS = {}


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute;100 per day")
def submit():
    data = request.get_json(silent=True) or {}
    text = data.get("text")
    creator_id = data.get("creator_id")

    if not text or not text.strip():
        return jsonify({"error": "Field 'text' is required and cannot be empty."}), 400
    if not creator_id:
        return jsonify({"error": "Field 'creator_id' is required."}), 400

    content_id = str(uuid.uuid4())

    log_entry({
        "content_id": content_id,
        "creator_id": creator_id,
        "event": "received",
        "status": "processing",
    })

    llm_result = get_llm_score(text)
    stylometric_result = get_stylometric_score(text)

    result = classify(
        llm_result["score"],
        stylometric_result["score"],
        llm_error=llm_result["error"],
        stylometric_low_confidence=stylometric_result["low_confidence"],
    )

    log_entry({
        "content_id": content_id,
        "creator_id": creator_id,
        "event": "classified",
        "status": "classified",
        "attribution": result["attribution"],
        "confidence": result["confidence"],
        "llm_score": llm_result["score"],
        "llm_rationale": llm_result["rationale"],
        "llm_error": result["llm_error"],
        "stylometric_score": stylometric_result["score"],
        "stylometric_low_confidence": result["stylometric_low_confidence"],
    })

    # Store everything an appeal would need to look up later.
    SUBMISSIONS[content_id] = {
        "content_id": content_id,
        "creator_id": creator_id,
        "text": text,
        "attribution": result["attribution"],
        "confidence": result["confidence"],
        "label": result["label"],
        "llm_score": llm_result["score"],
        "stylometric_score": stylometric_result["score"],
        "status": "classified",
    }

    return jsonify({
        "content_id": content_id,
        "attribution": result["attribution"],
        "confidence": result["confidence"],
        "label": result["label"],
        "signals": {
            "llm_score": llm_result["score"],
            "stylometric_score": stylometric_result["score"],
        },
    }), 200


@app.route("/appeal", methods=["POST"])
def appeal():
    data = request.get_json(silent=True) or {}
    content_id = data.get("content_id")
    creator_reasoning = data.get("creator_reasoning")

    if not content_id:
        return jsonify({"error": "Field 'content_id' is required."}), 400
    if not creator_reasoning or not creator_reasoning.strip():
        return jsonify({"error": "Field 'creator_reasoning' is required and cannot be empty."}), 400

    submission = SUBMISSIONS.get(content_id)
    if submission is None:
        return jsonify({"error": f"No submission found for content_id '{content_id}'."}), 404

    # Update status to under_review. No automated re-classification —
    # a human reviewer acts on this in a real deployment.
    submission["status"] = "under_review"

    log_entry({
        "content_id": content_id,
        "creator_id": submission["creator_id"],
        "event": "appeal",
        "status": "under_review",
        "creator_reasoning": creator_reasoning,
        # Linked back to the original classification, so a reviewer can
        # see the appeal alongside the decision it's contesting.
        "original_attribution": submission["attribution"],
        "original_confidence": submission["confidence"],
        "original_llm_score": submission["llm_score"],
        "original_stylometric_score": submission["stylometric_score"],
    })

    return jsonify({
        "content_id": content_id,
        "status": "under_review",
        "message": "Appeal received and logged.",
    }), 200


@app.route("/log", methods=["GET"])
def get_log_route():
    limit = request.args.get("limit", type=int)
    return jsonify({"entries": get_log(limit=limit)}), 200


if __name__ == "__main__":
    app.run(debug=True, port=5000)