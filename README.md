# Provenance Guard — README

---

## Architecture Overview

A creator submits a piece of text (a poem, story excerpt, blog post) along
with their `creator_id` to `POST /submit`. The Flask app generates a unique
`content_id` and immediately writes a "received" entry to the audit log.

The raw text is passed independently to two signals:
- **Signal 1** (Groq LLM classification) returns a score reflecting how
  strongly the text reads as AI-generated based on semantic and stylistic
  coherence.
- **Signal 2** (stylometric heuristics) computes sentence-length variance and
  type-token ratio in pure Python and converts them into a second score.

Both scores are passed to the confidence scorer, which combines them into a
single calibrated value between 0 and 1. That value is passed to the label
generator, which maps it to one of three transparency label variants:
high-confidence AI, high-confidence human, or uncertain.

The full result — `content_id`, both individual signal scores, the combined
confidence, and the label text — is written to the audit log as a
"classified" entry, and returned to the caller as the API response.

Separately, a creator can contest a classification via `POST /appeal`. This
updates the original submission's status to `under_review`, writes an
"appeal" entry to the audit log linking back to the original classification,
and returns a confirmation. No automated re-classification happens — a human
reviewer would act on this in a real deployment.

```
SUBMISSION FLOW
─────────────────────────────────────────────────────────────────────
User → POST /submit { text, creator_id }
  → generate content_id, log "received"
  → Signal 1 (Groq LLM)        → llm_score (0–1)
  → Signal 2 (stylometrics)    → stylometric_score (0–1)
  → Confidence Scorer: (llm_score * 0.8) + (stylometric_score * 0.2)
  → Label Generator: maps confidence → one of 3 label variants
  → log "classified" entry (both scores, confidence, label)
  → Response { content_id, attribution, confidence, label, signals }

APPEAL FLOW
─────────────────────────────────────────────────────────────────────
User → POST /appeal { content_id, creator_reasoning }
  → look up content_id, update status → "under_review"
  → log "appeal" entry (linked to original classification)
  → Response { content_id, status: "under_review", message }
```

---

## Detection Signals

### Signal 1: LLM-based classification (Groq, llama-3.3-70b-versatile)

**Measures:** Holistic semantic and stylistic coherence — whether the text
reads as something a human would plausibly write given its meaning, tone, and
internal logic, not just its surface patterns.

**Output:** A score 0–1, where 1 = strongly reads as AI-generated, plus a
short rationale.

**Why it differs human vs. AI:** Picks up on subtler tells — overly balanced
argumentation, hedging language ("it's important to note"), unnaturally tidy
structure — versus authentic idiosyncrasy, tangents, and imperfect logic that
read as human.

**Blind spot:** Black-box reasoning — can't point to which feature drove the
verdict, making it hard to validate during an appeal. Can be fooled by
lightly-edited AI text, since human editing erases exactly the tells the
model looks for. Pattern-matches against its training distribution of
"AI-sounding" text, which drifts as AI writing styles evolve.

### Signal 2: Stylometric heuristics (sentence-length variance + type-token ratio)

**Measures:** Structural, statistical properties — how much sentence length
varies, and how lexically diverse the vocabulary is relative to text length.

**Output:** Two raw metrics normalized and combined into a single 0–1 score,
where 1 = strongly reads as AI-generated (low variance, low diversity).

**Why it differs human vs. AI:** AI-generated text tends toward more uniform
sentence rhythm and repetitive word choice; human writing is typically more
erratic in both.

**Blind spot:** Purely statistical, zero understanding of meaning — a human
writing in a deliberately uniform style (technical documentation, poetry with
strict meter) scores the same as AI text. Length-sensitive: short submissions
produce noisy type-token ratio regardless of authorship.

### Why this pairing is strong

The two signals are genuinely independent: Signal 1 evaluates meaning and
judgment; Signal 2 evaluates measurable structure with no understanding of
meaning at all. When they agree, that's a stronger combined signal than
either alone. When they disagree, the disagreement is informative rather
than something to silently average away.

---

## Confidence Scoring

Confidence is computed as a weighted average of the two signals:

```
combined_confidence = (llm_score * 0.8) + (stylometric_score * 0.2)
```

The LLM signal is weighted heavily (0.8) because it evaluates meaning and
holistic coherence; the stylometric signal is weighted lightly (0.2) — enough
to shift a genuinely borderline LLM score across a threshold, but not enough
to override a confident LLM verdict on its own.

**This weighting was not the original design** — see Spec Reflection below
for why it changed.

### Two example submissions with different confidence scores

| Case | llm_score | stylometric_score | combined | attribution |
|---|---|---|---|---|
| Obvious AI-generated text | 0.90 | 0.11 | 0.74 | likely_ai |
| Borderline formal/uniform human writing (false-positive trace) | 0.55 | 0.75 | 0.59 | uncertain |

The first row shows the system committing to a confident verdict when the LLM
signal is strongly confident, even though stylometrics disagreed. The second
shows the system still appropriately hedging on a genuinely ambiguous case
rather than forcing a confident call either signal alone might get wrong.

### How we validated the scores are meaningful

We tested against a real submission that exposed a calibration problem. A
clearly AI-generated submission scored `llm_score = 0.9` but
`stylometric_score = 0.113` (stylometrics read it as human-leaning, likely
because the AI output had unusually varied sentence structure and diverse
vocabulary). Under our original 0.65/0.35 weighting, the combined score was
≈0.62 — landing in the **uncertain** band and producing the "inconclusive"
label for text that was, in fact, obviously AI-generated.

This told us the original weighting let a disagreeing low-weight signal
override a highly confident LLM verdict too easily. We re-weighted to 0.8/0.2
so a confident LLM verdict can carry a decision through stylometric
disagreement, while the lighter stylometric weight still has enough pull to
move genuinely borderline cases (see the false-positive trace in planning.md,
which still resolves correctly to "uncertain" at 0.59 under the new weights).

---

## Transparency Label

The label is generated by `generate_label(confidence: float) -> str`. Exact
text for each variant:

**High-confidence AI** (confidence ≥ 0.70):
> "Our automated signals strongly suggest this content was AI-generated.
> This assessment is not certain — if you believe this is incorrect, you
> can appeal this classification."

**High-confidence human** (confidence ≤ 0.35):
> "Our automated signals suggest this content was written by a human.
> Automated detection is not perfect — this assessment reflects our
> current confidence, not a guarantee."

**Uncertain** (0.35 < confidence < 0.70):
> "Our automated signals were inconclusive about this content's origin.
> We can't confidently determine whether this was AI-generated or
> human-written."

All three variants acknowledge the system's fallibility and, for the
AI-leaning case, surface the appeal path — since a false "likely AI" label is
the most consequential failure mode for a real human creator.

---

## Rate Limiting

`/submit` is limited to **10 requests per minute and 100 per day per client**,
using Flask-Limiter with in-memory storage.

**Reasoning:** a real creator checking their own work would do so a handful
of times per session. 10/minute comfortably covers that without feeling
restrictive, while making it impractical for a script to flood the endpoint.
The 100/day ceiling covers a creator submitting many pieces in one day
without allowing sustained abuse over a full day at the per-minute limit
(14,400 requests if unconstrained).

`/appeal` and `/log` are not rate-limited: appeals are inherently rare
per-user events, and `/log` is a read-only documentation/grading endpoint
with no meaningful abuse surface in this prototype.

**Verified:** running 12 rapid sequential requests against `/submit`:

```bash
for i in $(seq 1 12); do
  curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:5000/submit \
    -H "Content-Type: application/json" \
    -d '{"text": "This is a test submission for rate limit testing purposes only.", "creator_id": "ratelimit-test"}'
done
```

Actual output:

```
200
200
200
200
200
200
200
200
200
200
429
429
```

Confirms the 10/minute limit triggers correctly under burst load — the first
10 requests succeed, the 11th and 12th are rejected.

---

## Appeals Workflow

`POST /appeal` accepts `content_id` and `creator_reasoning`. On receipt, it:

1. Looks up the submission by `content_id` (returns 404 if not found).
2. Updates the submission's status to `under_review`.
3. Writes an `appeal` audit log entry linking back to the original
   classification's signal scores and confidence.
4. Returns a confirmation to the creator.

No automated re-classification occurs — a human reviewer would act on the
appeal, comparing the creator's reasoning against the original signal scores
and confidence shown side-by-side in the log.

**Verified end-to-end.** Submitted a piece of content, then filed an appeal
against it using the real `content_id` returned from `/submit`:

```bash
curl -s -X POST http://localhost:5000/appeal \
  -H "Content-Type: application/json" \
  -d '{"content_id": "c74b7928-2c9f-4ca4-a7d7-9785b801fb2a", "creator_reasoning": "I wrote this myself."}'
```

Response:
```json
{
    "content_id": "c74b7928-2c9f-4ca4-a7d7-9785b801fb2a",
    "message": "Appeal received and logged.",
    "status": "under_review"
}
```

Confirmed via `GET /log` — the appeal is recorded as its own entry, linked
back to the original classification's scores:

```json
{
    "content_id": "c74b7928-2c9f-4ca4-a7d7-9785b801fb2a",
    "creator_id": "test-user-1",
    "creator_reasoning": "I wrote this myself.",
    "event": "appeal",
    "original_attribution": "likely_human",
    "original_confidence": 0.05,
    "original_llm_score": 0.0,
    "original_stylometric_score": 0.25,
    "status": "under_review",
    "timestamp": "2026-06-30T13:13:45.873040+00:00"
}
```

This sits directly above the original "classified" log entry for the same
`content_id`, so a human reviewer sees the appeal and the decision it's
contesting together.

---

## Spec Reflection

**One way the spec helped:** Writing out the false-positive trace in
planning.md *before* writing any scoring code forced us to think through what
"meaningfully weighted" should actually mean for the stylometric signal,
rather than picking weights arbitrarily. When we later found a real
miscalibration (see Confidence Scoring above), having that trace already
documented made it easy to check whether the fix (0.8/0.2) preserved the
original protection against false positives on formal human writing, instead
of just patching the one case we noticed.

**One way implementation diverged from the spec:** The original spec
weighted the two signals 0.65/0.35. After testing against a clearly
AI-generated submission, we found this let the stylometric signal pull a
0.9-confidence LLM verdict down into the "uncertain" band, producing a
misleadingly hedged label. We changed the weighting to 0.8/0.2 — a real
divergence from the original spec, made because testing surfaced a case the
original reasoning hadn't accounted for: a confident LLM signal being
overridden by a much-less-confident, disagreeing stylometric signal.

---

## AI Usage

**Instance 1 — Confidence scorer pass-through fields:**
We directed Claude to extend the `classify()` function so it would accept and
pass through `llm_error` and `stylometric_low_confidence` flags from the two
signal functions, so the audit log could distinguish a genuine neutral 0.5
confidence score from one computed off a failed LLM call or an unreliably
short text. Claude added two optional keyword arguments with safe defaults so
existing calls to `classify()` wouldn't break, and returned them in the
result dict. We verified this by running both an old-style call (no new
arguments) and a new-style call with the flags set, confirming the original
call still worked unchanged and the new call surfaced the flags correctly.

**Instance 2 — Diagnosing and fixing the confidence weighting:**
After noticing a clearly AI-generated submission (llm_score=0.9) received the
"uncertain" label instead of "likely AI," we asked Claude to identify why.
Claude traced it to the 0.65/0.35 weighting formula and showed the exact
arithmetic producing a combined score of ≈0.62. We directed Claude to propose
the smallest code change that would fix it; Claude recommended adjusting the
weights to 0.8/0.2 rather than restructuring the scoring logic, and flagged
that this required updating planning.md's documented formula and re-checking
the false-positive trace example for consistency — which we then did. We
verified the fix by recomputing the original failing case (0.9/0.11 →
combined 0.74, correctly "likely_ai") rather than just trusting the new
formula on its face. We also asked Claude to stress-test the new weighting
against several disagreement scenarios beyond the one we noticed, which
surfaced a secondary tradeoff (see Known Limitations) we then chose to accept
rather than further tune.

**Instance 3 — Appeals endpoint and rate limiting:**
We directed Claude to implement the `/appeal` endpoint and rate limiting on
`/submit` per the planning.md spec (Appeals Workflow section + Flask-Limiter
setup from the project doc). Claude added an in-memory `SUBMISSIONS` store
populated at the end of `/submit` so `/appeal` could look up original
text/scores/status by `content_id` — a storage decision not explicitly
specified in planning.md, which we reviewed and accepted since the audit log
alone (append-only events) wasn't suited to looking up current submission
state. We verified the appeal flow end-to-end with curl (submit → appeal →
check `/log`) and the rate limit with the 12-request burst test from the
project doc.

---

## Known Limitations

1. **Type-token ratio is unreliable on short submissions.** A ~40-word
   excerpt can produce an artificially high or low TTR purely from sample
   size, independent of authorship. There is no minimum-length guard, so
   short submissions feed an unreliable stylometric score into an
   otherwise-normal-looking combined confidence number. (The
   `stylometric_low_confidence` flag surfaces this in the audit log, but
   does not currently change the scoring behavior.)

2. **Uniform-but-human technical/academic writing can still score
   AI-leaning on the stylometric signal.** A non-native English speaker or
   someone writing in a formal register naturally produces low
   sentence-length variance and lower lexical diversity. The wide uncertain
   band (0.35–0.70) absorbs most of this risk rather than eliminating it —
   the appeals workflow is the actual backstop, not the scoring thresholds.

3. **The 0.8/0.2 reweighting (changed from 0.65/0.35 — see Spec Reflection)
   reduces stylometrics' ability to override a moderately-confident,
   disagreeing LLM verdict.** Testing against several disagreement scenarios
   showed that while the reweighting correctly fixed the original
   high-confidence-LLM case (0.9 LLM / 0.11 stylometric → now correctly
   `likely_ai`), it also shifted at least one moderate-disagreement case
   (LLM≈0.65, stylometric≈0.80) from `likely_ai` under the old weights into
   `uncertain` under the new weights — the opposite direction from what that
   case's LLM confidence alone would suggest. We accepted this tradeoff
   because it still resolves toward caution rather than introducing a new
   false-positive risk, but we have not separately re-tuned the weights to
   address it.