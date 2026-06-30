# Provenance Guard — planning.md

---

## Architecture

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
  │  weighted average: (llm_score * 0.8) + (stylometric_score * 0.2)
  ▼
combined_confidence (0–1)
  │
  ▼
Label Generator
  │  maps confidence → one of 3 label variants (wide uncertain band)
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

## 1. Detection Signals

### Signal 1: LLM-based classification (Groq, llama-3.3-70b-versatile)

**Measures:** Holistic semantic and stylistic coherence — whether the text
reads as something a human would plausibly write given its meaning, tone, and
internal logic, not just its surface patterns.

**Output format:** A score between 0–1, where 1 = strongly reads as AI-generated.
The prompt will ask the model to return a numeric score plus a short rationale,
parsed and validated before use.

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

**Output format:** Two raw metrics (sentence-length variance, type-token ratio)
normalized and combined into a single 0–1 score, where 1 = strongly reads as
AI-generated (low variance, low lexical diversity).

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

### Combining into one confidence score

```
combined_confidence = (llm_score * 0.8) + (stylometric_score * 0.2)
```

The LLM signal is weighted higher because it's holistic — it can pick up on
semantic context the stylometric signal has no access to at all. The stylometric signal is weighted lightly (0.2) rather than equally — heavy enough to shift a borderline LLM verdict across a threshold (see false-positive trace), but not heavy enough to override a confident LLM verdict on its own. This was a deliberate tradeoff after observing that the initial 0.65/0.35 split let a disagreeing stylometric score pull a high-confidence LLM verdict into the uncertain band — see Known limitations or changes.

---

## 2. Uncertainty Representation

A confidence score is the system's estimate of how strongly the combined
evidence points toward AI authorship — 0 = strongly reads as human, 1 =
strongly reads as AI. It is explicitly **not** a probability of ground truth;
it's a calibrated combination of two imperfect, independent signals.

**Thresholds** (uncertain band deliberately wide, favoring caution over false
positives — directly motivated by the false-positive trace below):

| Range | Attribution |
|---|---|
| 0.00 – 0.35 | likely_human |
| 0.35 – 0.70 | uncertain |
| 0.70 – 1.00 | likely_ai |

A wide uncertain band means the system only commits to a confident verdict
when both signals are in real agreement, and defaults to honesty about
ambiguity in all the mid-range cases where one signal is noisy or the two
disagree. This is a deliberate asymmetry: it costs us some willingness to
make confident calls, in exchange for fewer cases where a real human creator
gets a wrongly confident "likely AI" label.

---

## 3. Transparency Label Design

The label is generated by `generate_label(confidence: float) -> str` based on
the threshold table above. Exact text for each variant:

**high-confidence AI** (confidence ≥ 0.70):
> "Our automated signals strongly suggest this content was AI-generated.
> This assessment is not certain — if you believe this is incorrect, you
> can appeal this classification."

**high-confidence human** (confidence ≤ 0.35):
> "Our automated signals suggest this content was written by a human.
> Automated detection is not perfect — this assessment reflects our
> current confidence, not a guarantee."

**uncertain** (0.35 < confidence < 0.70):
> "Our automated signals were inconclusive about this content's origin.
> We can't confidently determine whether this was AI-generated or
> human-written."

All three variants explicitly acknowledge the system's fallibility and (for
the AI-leaning case) surface the appeal path, since a false "likely AI" label
is the most consequential failure mode for a real human creator.

---

## 4. Appeals Workflow

**Who can appeal:** any creator whose own content (matched by content_id) has
received a classification. No authentication is implemented in this version —
content_id functions as the access token for the prototype.

**What they provide:** content_id (from their original /submit response) and
creator_reasoning — free text explaining why they believe the classification
is wrong.

**What the system does on receipt:**
1. Looks up the content_id in storage; if not found, returns an error.
2. Updates that submission's status to "under_review".
3. Writes a structured "appeal" audit log entry containing: content_id,
   creator_reasoning, timestamp, and a reference back to the original
   classification's signal scores and confidence.
4. Returns a confirmation response to the creator.

**What a human reviewer would see in the appeal queue:** the original
submitted text, both individual signal scores, the combined confidence score,
the label that was shown, and the creator's reasoning — side by side, so the
reviewer can judge whether the creator's explanation plausibly accounts for
why a signal (especially the stylometric one) might have misfired. No
automated re-classification occurs; a human makes the final call.

---

## 5. Anticipated Edge Cases

1. **Uniform-but-human technical/academic writing** (the primary
   false-positive scenario — see trace below). A non-native English speaker,
   or someone writing in a formal/technical register, naturally produces
   low sentence-length variance and lower lexical diversity. Signal 2 will
   score this as AI-leaning even though it's entirely human-written.

2. **Very short submissions.** Type-token ratio is inherently noisy on short
   text — a 40-word excerpt can have artificially high or low TTR just from
   sample size, independent of authorship. The system has no minimum-length
   guard yet, which means short submissions will produce unreliable
   stylometric scores feeding into an otherwise-normal-looking confidence
   number.

---

## False-Positive Trace

**Scenario:** A human creator submits a personal essay. It happens to be
formally written, with consistent sentence length and limited vocabulary
variation — maybe the creator is a non-native English speaker, or writing in
a technical/academic register. Signal 2 (stylometrics) scores this as
AI-leaning due to its structural uniformity. Signal 1 (LLM) is less certain —
the content itself feels authentic and specific, but the LLM still picks up
on the formal tone and assigns a moderate AI-leaning score too.

**How this flows through the system:**

- llm_score ≈ 0.55, stylometric_score ≈ 0.75 →
  combined = (0.55 × 0.8) + (0.75 × 0.2) ≈ 0.59 → lands in the
  **uncertain** band, not likely_ai, because the wide uncertain band absorbs
  exactly this kind of mid-range, partially-disagreeing case.
- The label shown is the honest "inconclusive" variant, not a confident
  AI claim.
- The creator appeals with context ("I wrote this myself; I'm a non-native
  speaker and my writing tends to be more formal/uniform").
- The appeal updates status to under_review and logs the appeal alongside
  the original signal scores, so a human reviewer can see exactly why the
  system was uncertain and weigh the creator's explanation against it.

This scenario is the direct justification for both the 0.8/0.2 signal
weighting (LLM gets more say) and the wide uncertain band (0.35–0.70) — a narrower band would have
pushed this combined score of 0.59 into "likely_ai" territory, which is
exactly the wrongful-confidence outcome this design is trying to avoid.

---

## API Surface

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

## AI Tool Plan

**M3 (submission endpoint + first signal):**
I'll give Claude the Detection Signals section (Signal 1 spec specifically)
and the Architecture diagram, and ask it to generate: the Flask app skeleton
with the POST /submit route stub, and the Signal 1 (Groq LLM) function. I'll
verify the generated function returns a score in the 0–1 range matching the
spec before wiring it into the endpoint, and test it directly with 2–3 known
inputs (clearly AI text, clearly human text) to sanity-check the scores
before connecting it to the route.

**M4 (second signal + confidence scoring):**
I'll give Claude the Detection Signals section (Signal 2 spec + the combining formula) and the Uncertainty Representation section, and ask it to generate the stylometric heuristics function and the confidence-scoring function. I'll verify the generated scoring function actually implements the 0.8/0.2
weighting I specified — not a default equal-weight average — and check that the four test inputs from the assignment (clearly AI, clearly human, two borderline) produce scores that land in the expected bands before trusting
the function.

**M5 (production layer):**
I'll give Claude the Transparency Label Design and Appeals Workflow sections plus the Architecture diagram, and ask it to generate the label-generation function and the POST /appeal endpoint. I'll verify the label function against my threshold table by testing confidence values just inside and just outside each boundary (e.g. 0.34 vs 0.36) to confirm the label text matches exactly what I specified, and confirm the /appeal endpoint actually updates status and writes a linked audit log entry before considering it done.

---

## Known limitations or changes
- The wide uncertain band reduces how often a human writer with uniform/formal style receives a confident "likely AI" label, but does not eliminate the possibility; the appeals workflow is the system's actual backstop against this failure mode, not the scoring thresholds set up.
- `classify()` function was extended to accept and pass through llm_error and stylometric_low_confidence so the audit log can distinguish a genuine neutral 0.5 score from one computed off a failed LLM call or unreliably short text. No change to the confidence formula or thresholds.
- Initial weighting (0.65/0.35) allowed a high-confidence LLM verdict (llm_score=0.9) to be pulled down to combined confidence ≈0.62 by a disagreeing stylometric score (0.11), landing in the uncertain band and producing an inconclusive label for clearly AI-generated text. Weighting was changed to 0.8/0.2 so a confident LLM verdict can carry through even when stylometrics disagrees, while stylometrics still meaningfully shifts genuinely borderline cases (see false-positive trace, which still lands at 0.59/uncertain under the new weights).
