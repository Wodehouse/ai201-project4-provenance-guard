# Provenance Guard — Milestone 1 Draft



## 1. Architecture Narrative

A creator submits a piece of text (a poem, story excerpt, blog post) along with
their creator_id to POST /submit. The Flask app generates a unique content_id
for the submission and immediately writes a "received" entry to the audit log.

The raw text is passed to Signal 1 (Groq LLM classification), which returns a
score reflecting how strongly the text reads as AI-generated based on semantic
and stylistic coherence. The same raw text is independently passed to Signal 2
(stylometric heuristics), which computes sentence-length variance and
type-token ratio in pure Python and converts them into a second score.

Both signal scores are passed to the confidence scorer, which combines them
into a single calibrated confidence value between 0 and 1. This combined score
is passed to the label generator, which maps it to one of three transparency
label variants: high-confidence AI, high-confidence human, or uncertain.

The full result — content_id, both individual signal scores, the combined
confidence score, and the label text — is written to the audit log as a
"classified" entry, and returned to the caller as the API response.

Separately, a creator can contest a classification by submitting content_id
and their reasoning to POST /appeal. This updates the original submission's
status to "under_review" in storage, writes an "appeal" entry to the audit log
linking back to the original classification, and returns a confirmation to
the creator. No automated re-classification happens at this stage — a human
reviewer would act on this in a real deployment.

---

## 2. Detection Signals

### Signal 1: LLM-based classification (Groq, llama-3.3-70b-versatile)

**Measures:** Holistic semantic and stylistic coherence — whether the text
reads as something a human would plausibly write given its meaning, tone, and
internal logic, not just its surface patterns.

**Why it differs human vs. AI:** LLMs pick up on subtler tells humans
recognize intuitively but can't easily quantify — overly balanced
argumentation, hedging language ("it's important to note," "on the other
hand"), unnaturally tidy structure — or conversely, authentic idiosyncrasy,
tangents, and imperfect logic that read as human.

**Blind spot:** Black-box reasoning — can't point to which feature drove the
verdict, which makes it hard to validate or explain during an appeal. Can be
fooled by lightly-edited AI text, since human editing erases exactly the
tells the model looks for. No access to ground truth — it's pattern-matching
against its training distribution of "AI-sounding" text, which drifts as AI
writing styles evolve.

### Signal 2: Stylometric heuristics (sentence-length variance + type-token ratio)

**Measures:** Structural, statistical properties — how much sentence length
varies across the piece, and how lexically diverse the vocabulary is relative
to text length.

**Why it differs human vs. AI:** AI-generated text tends toward more uniform
sentence rhythm and somewhat repetitive word choice; human writing is
typically more erratic in both, reflecting less optimized, more spontaneous
composition.

**Blind spot:** Purely statistical, with zero understanding of meaning — a
human writing in a deliberately uniform style (technical documentation,
poetry with strict meter) scores the same as AI text. Length-sensitive: short
submissions produce noisy type-token ratio regardless of authorship, making
this signal unreliable on very short texts.

### Why this pairing is strong

The two signals are genuinely independent: Signal 1 evaluates meaning and
judgment; Signal 2 evaluates measurable structure with no understanding of
meaning at all. One is semantic, one is structural. When they agree, that's a
stronger combined signal than either alone. When they disagree, the
disagreement itself is informative (e.g., a technically uniform but
semantically coherent human essay) and worth surfacing rather than averaging
away silently.

---

## 3. False-Positive Trace

**Scenario:** A human creator submits a personal essay. It happens to be
formally written, with consistent sentence length and limited vocabulary
variation — maybe the creator is a non-native English speaker, or writing in
a technical/academic register. Signal 2 (stylometrics) scores this as
AI-leaning due to its structural uniformity. Signal 1 (LLM) is less certain —
the content itself feels authentic and specific, but the LLM still picks up
on the formal tone and assigns a moderate AI-leaning score too.

**How this should flow through the system:**

- The combined confidence score should land in the **uncertain** range
  (e.g., 0.45–0.65) rather than being pushed to "likely AI" — because the two
  signals, while both leaning AI-ish, are not in strong agreement, and
  Signal 2's blind spot (penalizing uniform-but-human writing) is a known,
  documented weakness.
- The transparency label shown to readers should reflect that ambiguity
  honestly: "This content's origin is uncertain — automated signals were
  inconclusive" — not a confident "likely AI-generated" claim.
- The creator should have a visible, low-friction path to appeal: they submit
  their reasoning ("I wrote this myself; I'm a non-native speaker and my
  writing tends to be more formal/uniform").
- The appeal updates the submission's status to "under_review" and logs the
  appeal text alongside the original signal scores, so a human reviewer can
  see exactly why the system was uncertain and weigh the creator's
  explanation against it.

This trace is why the confidence scorer should not aggressively push
mid-range disagreement toward a confident verdict in either direction, and
why the "uncertain" label must be a real, frequently-reachable outcome rather
than a rare edge state.

---

## 4. API Surface (sketch)

### POST /submit

The main entry point. Triggers both detection signals, the confidence
scorer, and the label generator, then logs and returns the full result in
one response.

**Accepts:** `{ "text": str, "creator_id": str }`
- `text` — the content being checked for AI attribution
- `creator_id` — who submitted it, for logging and rate-limit tracking

**Returns:**
```json
{
  "content_id": "uuid",
  "attribution": "likely_ai | likely_human | uncertain",
  "confidence": 0.0-1.0,
  "label": "exact label text shown to reader",
  "signals": { "llm_score": 0.0-1.0, "stylometric_score": 0.0-1.0 }
}
```
- `content_id` — generated UUID, the unique handle for this submission.
  Must be hung onto by the caller — it's required later to file an appeal.
- `attribution` — short category string summarizing the verdict
- `confidence` — the combined score from both signals, 0–1
- `label` — the exact human-facing transparency label text a reader would see
- `signals` — individual scores from each detector, included so the
  response is auditable rather than a black-box verdict

### POST /appeal

Lets a creator contest a classification. Does **not** re-run detection — it
only updates status and logs the appeal, so a human reviewer can later
compare the creator's reasoning against the original signal scores.

**Accepts:** `{ "content_id": str, "creator_reasoning": str }`
- `content_id` — which submission is being contested (from a prior /submit
  response)
- `creator_reasoning` — the creator's explanation for why they believe the
  classification was wrong

**Returns:**
```json
{
  "content_id": "uuid",
  "status": "under_review",
  "message": "Appeal received and logged."
}
```
- `status` — updated to `under_review` in storage
- `message` — confirmation the appeal was received

### GET /log

Returns the full audit trail. Exists so the system's behavior is
inspectable — graders (and, in a real deployment, auditors) can see the
complete decision history rather than trusting a black box. Both /submit and
/appeal write to the log this endpoint reads from; /appeal depends on a
content_id already existing from a prior /submit call.

**Accepts:** nothing (optionally a query param for limit/pagination later)

**Returns:**
```json
{ "entries": [ { ...audit log entry... }, ... ] }
```
- `entries` — list of structured log entries (timestamp, content_id, signal
  scores, combined confidence, label, status) covering both submissions and
  appeals

---

## 5. Architecture Diagram

```
SUBMISSION FLOW
─────────────────────────────────────────────────────────────────────
User
  │  POST /submit { text, creator_id }
  ▼
Flask: /submit
  │
  ├─ generate content_id
  ├─ log "received" entry ──────────────────────► Audit Log
  │
  ├─► Signal 1: LLM classification (Groq)
  │       │ raw text in
  │       ▼
  │   llm_score (0–1)
  │
  ├─► Signal 2: Stylometric heuristics
  │       │ raw text in
  │       ▼
  │   stylometric_score (0–1)
  │
  ▼
Confidence Scorer
  │  combines llm_score + stylometric_score
  ▼
combined_confidence (0–1)
  │
  ▼
Label Generator
  │  maps confidence → one of 3 label variants
  ▼
label_text
  │
  ├─ log "classified" entry (content_id, both scores,
  │     combined confidence, label) ──────────────► Audit Log
  │
  ▼
Response { content_id, attribution, confidence, label, signals }
  │
  ▼
User


APPEAL FLOW
─────────────────────────────────────────────────────────────────────
User
  │  POST /appeal { content_id, creator_reasoning }
  ▼
Flask: /appeal
  │
  ├─ look up content_id in storage
  ├─ update status → "under_review"
  ├─ log "appeal" entry (content_id, creator_reasoning,
  │     linked to original classification) ───────► Audit Log
  │
  ▼
Response { content_id, status: "under_review", message }
  │
  ▼
User
```

---

## Checkpoint self-check

- [x] Can describe the full submission path naming every component
- [x] Two signals chosen, with what they measure / why / blind spot for each
- [x] False-positive scenario traced through scoring → label → appeal
- [x] Rough endpoint list (POST /submit, POST /appeal, GET /log)
- [x] Diagram covering both submission and appeal flows
