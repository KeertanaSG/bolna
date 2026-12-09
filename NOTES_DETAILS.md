# Expressive delivery: the details

The in-depth companion to the one-page `NOTES.md`.

Branch `takehome/expressive-delivery`. Off by default. One flag turns it on per agent:
`task_config.expressive_delivery: true`. With the flag off, or on a voice that can't perform it, bolna behaves exactly
as it does today.

**In one paragraph.** On each turn the LLM decides whether the caller is in one of five states: hurried, distressed,
annoyed, can't hear, or didn't follow. If so, it opens its reply with a short header naming that state. bolna strips
the header as the chunk arrives. A per-agent policy then turns the state into delivery: a slower or louder opening, a
beat after the acknowledgement, a steadier body. Cartesia sonic-3 performs it with inline tags. History, transcripts
and marks only ever see the words. Two moments are demonstrated end to end, in bolna's real call pipeline, with
before/after audio.

---

## 1. Reading the brief

The ask, as I read it: the agent changes **how it sounds** when the moment calls for it, and sounds like today
everywhere else. A few tensions in the brief shaped the design before any code:

- **"A short pause, then…" vs "first word no later than today".** A pause at the start of a reply *is* a delay. So
  every pause in this design comes *after* the first words: the beat sits between the acknowledgement and the next
  step.
- **Moments depend on state across turns.** A second "what?" after the agent already repeated itself is
  comprehension, not audio. "I've parked now" ends a hurry. Keyword rules can't see that; the LLM, which reads the
  whole conversation, can.
- **Voices differ.** A voice that can't perform a delivery must sound exactly like today, never read out markup.
- **"Then it waits"** in the loan example is turn-taking (not refilling the silence), not voice. It's noted under
  next steps, not faked here.

## 2. The two moments, and why these

What I looked for: frequent on real Indian outbound calls (collections, COD, insurance, lead qualification), costly
when wrong, needing context a keyword rule can't see, and audible within a few seconds. The shortlist was: hardship in
collections, can't hear vs can't understand, the fed-up caller, matching the caller's pace, and reading back one
critical detail. Hardship (the brief's own example) went into moment B rather than standing alone. Readback is closer
to text formatting than to understanding the moment.

**A. Can't hear vs can't understand.** "Hello? Awaaz kat rahi hai" and "EMI kis cheez ki hai? Samjha nahi" both mean
"what?", but they need opposite fixes:
- **Can't hear** is a channel problem: louder, slower, short sentences, the same simple words.
- **Didn't follow** is a comprehension problem: slower, simpler *different* words, a pause between ideas, but **not**
  louder. Repeating the same sentence louder is exactly the failure.

Today both get the same sentence at the same pace and volume. Indian mobile networks make the first one an everyday
case.

**B. Following the caller's intent and tone through one collections call.** Intent (what they want) changes the
words, which the LLM already handles. Tone (how they feel) should change the *sound*, and today it doesn't. One call,
four turns:

| caller | agent |
|---|---|
| hurried ("meeting mein hoon, jaldi") | brisker and shorter |
| distressed ("job chali gayi, abhi nahi ho payega") | a soft, slow acknowledgement, a beat, then one low-pressure next step at a gentler pace |
| cooperative ("date aage kar do") | back to normal |
| annoyed ("din mein paanch baar call mat karo") | calm and steady, a touch quieter, brief, offers to stop |

The third turn matters as much as the others: the delivery has to *let go* once the moment passes, or it sounds
overdone. Annoyed is deliberately calm rather than soft: a soft, sorry voice reads as sarcasm to someone who is fed up.

Together: the caller can't hear it, can't follow it, or isn't in the mood for it.

## 3. Design: the LLM understands, a policy performs

1. **Understand.** When the caller's latest turn, read with the whole conversation, clearly shows one of the five
   states, the LLM writes one header at the very start of its reply: `<<hurried>>`, `<<distressed>>`,
   `<<annoyed>>`, `<<cant_hear>>` or `<<confused>>`. Otherwise it writes nothing, which is most turns. The guide
   describes each state by *meaning*, with no example phrases, and says what each state is *not* (§7).
2. **Perform.** A per-agent policy maps each state to an **opening** tone (the first sentence, usually the
   acknowledgement), a **beat** after it, a **body** tone, and a gap between later sentences. Where the beat and gaps
   go comes from sentence boundaries in the clean text, never from the LLM.
3. **Render.** The synthesizer turns segments into what its voice understands. For Cartesia sonic-3 these are inline
   `<speed ratio>`, `<volume ratio>` and `<break time>` tags, scaled from the agent's own voice settings, clamped to
   Cartesia's range, and sent only when a value changes.

**Why split it this way:**
- Models name states far more reliably than they choose prosody numbers or place pauses.
- The same state always sounds the same way, and a team can tune it per agent and per voice without touching the
  prompt.
- Understanding and performance can each be tested on their own.
- `caller_state` is logged per turn on the LLM latency row: product data about where calls go wrong. It is never
  part of a transcript.

**Alternatives I rejected:**
- *The LLM placing inline cues itself* (`<<pause>>`, `<<slow>>` mid-text): inconsistent placement, more ways to break
  the format, and more tokens before the first word.
- *Keyword or rule triggers:* they can't see context (the second "what?"), and they are what the brief warns against.
- *Changing the voice per frame through Cartesia's `generation_config`* instead of inline tags: tested, and Cartesia
  effectively ignores it mid-context (§6).

**Default policy** (ratios relative to the agent's own voice; each is overridable per agent):

| state | opening | beat | body | sentence gap |
|---|---|---|---|---|
| hurried | speed 1.12 | – | speed 1.12 | – |
| distressed | speed 0.85, volume 0.85 | 450 ms | speed 0.92 | 250 ms |
| annoyed | speed 0.95, volume 0.95 | – | speed 0.95, volume 0.95 | – |
| cant_hear | speed 0.85, volume 1.35 | – | same as opening | 300 ms |
| confused | speed 0.85 | – | speed 0.88 | 300 ms |

**Configuration:**

```json
"task_config": {
  "expressive_delivery": true,
  "delivery_policy": {"distressed": {"beat_ms": 600, "opening": {"speed": 0.8}}}
}
```

Unknown states and fields in `delivery_policy` are ignored, so config can never introduce a state the prompt doesn't
teach. The prompt guide is only added when the flag is on, the call is a voice call (not text chat), and **every**
voice in the agent's synthesizer pool can render delivery.

## 4. How one reply flows through the pipeline

1. `TaskManager.__do_llm_generation_impl` creates one `ReplyDelivery` per reply, when the flag is on.
2. Each LLM chunk is fed to it as it arrives. It reads the header if there is one, removes any other cue, and returns
   the chunk's words as **segments** (text, tone, pause before).
3. The plain words continue down bolna's existing path unchanged: history, transcript, stop-word handling, marks,
   logs. The segments ride along in `meta_info["delivery"]`, only when they aren't plain. A neutral reply carries
   nothing extra.
4. `StreamSynthesizer` calls a new provider hook, `_render_delivery(text, meta_info)`, just before sending. By default
   it returns the text unchanged. `CartesiaSynthesizer` overrides it to add the inline tags, and falls back to plain
   text if the words were changed after shaping (e.g. by stop-word trimming).
5. On a barge-in, `sync_history` uses the reply's delivery **timeline** to work out how much was heard (§5).
6. The latency row gets `caller_state`. `meta_info["delivery"]` is cleared in a `finally`, so it can't leak into the
   next reply. A reply with delivery skips the fixed-line response cache, which is keyed on words alone.

| file | change |
|---|---|
| `bolna/helpers/expressive_delivery.py` (new, 285 lines) | `ReplyDelivery` (header, cue stripping, shaping, timeline), the policy, `heard_chars`, the Cartesia renderer, the prompt guide |
| `bolna/agent_manager/task_manager.py` (+74 / −2) | the per-reply hookup above; the guide in all three prompt-assembly paths; timeline-aware heard text |
| `bolna/synthesizer/stream_synthesizer.py` (+10 / −3) | `renders_delivery()` / `_render_delivery()` hooks, off by default |
| `bolna/synthesizer/cartesia_synthesizer.py` (+24) | renders inline tags for sonic-3 models; resets its voice state on each new context |
| `bolna/models.py` (+4) | `expressive_delivery`, `delivery_policy` on `ConversationConfig` |
| `bolna/output_handlers/default.py` (+5) | **an existing bolna bug fix**, independent of the feature (§9) |

## 5. The live-call rules, and how each is held

- **Chunks can split anywhere.** The header is parsed incrementally. Only an unfinished `<<…` (at most 24
  characters) is held back, never a word. A reply that doesn't start with `<` is never held at all. Tests: every
  two-way split of five replies, one-character chunks, and 600 random multi-way splits including broken cues.
- **First word no later than today.** A neutral reply's path is unchanged. A header is about 4 tokens and arrives in
  the same first chunk as the first words, which are forwarded on that chunk. A test drives the real generation loop
  and checks that the first words reach the voice *before* the LLM yields its next chunk. The beat never comes
  before the first word, and no pause ever follows the last.
- **Nothing that isn't speech is spoken.** The header is stripped before the voice. Any other `<<…>>`, closed or
  not, is dropped along with its name (`<<pause 700`, `<<hurr` at the end of a reply). Tags go only to voices that
  render them. Pauses are capped at 3 per reply, because several breaks close together can make Cartesia hallucinate.
- **No tone in transcripts.** History and transcripts get the clean words only; the state goes in its own field.
  Checked in a test on the real generation loop, and in every clip trace.
- **Barge-in keeps only what was heard.** Cartesia marks carry no text when streaming, so bolna estimates the heard
  part from playback time as a flat characters-per-second split. A slow opening and a silent beat break that
  estimate. Each reply now keeps a timeline of (characters, speed, pause), counted exactly the way history joins
  chunks. `heard_chars` walks it: time per character ∝ 1/speed, and beats are silence. A cut inside a beat lands
  between words, so bolna's usual "drop the last, possibly half-spoken word" trim is skipped there, and only there.

**Was the timeline needed? Measured, not assumed.** My first test claimed the flat estimate would get a beat
interruption wrong, and it didn't: in that case the slow opening and the beat cancel out. So I simulated every cut
point (20 ms steps) on four replies, scoring "words whose last letter was spoken":

| reply | flat estimate exact | timeline exact | flat estimate credits unheard words |
|---|---|---|---|
| distressed | 73% | 100% | **10% of cuts** |
| cant_hear | 47% | 100% | 0% (it under-credits instead) |
| confused | 54% | 100% | 0% |
| hurried | 57% | 100% | 0% |

The flat estimate's misses on the hurried reply come from the existing last-word trim, not from delivery. The real
problem is the distressed over-credit: history claims words the caller never heard, during and just after the beat.
The timeline is 100% here only because the simulation matches the estimator; real TTS timing is less even, so the
real gain is smaller. A test pins the over-crediting case: a cut 3.25 s in, during "There's".

## 6. What the voice can actually do (Cartesia spike)

Before building the renderer, I streamed one reply as ~40-character continuations on a single Cartesia context, the
way bolna does, and measured the second half against a baseline (voice "Kavita", sonic-3):

| approach | effect | verdict |
|---|---|---|
| inline `<speed ratio="0.7"/>` | 3.12 → 2.28 words/s (−27%) | works |
| per-frame `generation_config.speed` 0.7 | 3.12 → 2.98 words/s (−4%, within noise) | effectively ignored mid-context |
| inline `<volume ratio="0.6"/>` | loudness (RMS) 3606 → 1480 (−59%) | works |
| inline `<break time="700ms"/>` | gap 588 → 1335 ms | works, and accurately |
| inline `<emotion>` sad / excited | no clear pace or loudness change | not relied on |
| any tag read aloud | never, in any case | safe |

Run-to-run noise is large: the identical first sentence ranged 2.92–3.76 words/s across cases. That's why the
defaults stay moderate and why they are per-agent config.

## 7. Getting the LLM to name states reliably

A local bench ran a fictional collections agent through bolna's own `LiteLLM` wrapper with real ~40-character
chunking. Every reply went through the real `ReplyDelivery`, with Claude Haiku 5.5 and 5 runs per case. The 23
tuning cases cover each state, the second "what?" after a repeat, recovery turns where the state has passed, and
look-alikes (the same words without the state). Caller lines deliberately avoid the guide's own wording.

| version | change | recall on state turns | false positives on neutral turns |
|---|---|---|---|
| v1 | guide with example phrases | 55/60 | 2/55 |
| v2 | states described by **meaning**, examples removed | 60/60 | 7/55 |
| v3 | each exclusion moved into its own state's line | 60/60 | 0/55 |
| v3, held out | 16 new cases written after tuning, never used to change the guide | 50/50 | 2/30 |

- **v1** failed the hardest case. On a second "kya? phir se" after a repeat, it said cant_hear 5 of 5 times, and
  every reply repeated the same sentence: exactly the brief's failure.
- **v2** fixed that but over-fired. My wording "busy or doing something else right now" literally described a
  callback request ("in office, call me in the evening?"), which came back hurried.
- **v3** put each exclusion next to its state: hurried is "still listening but wants the point fast (asking you to
  call back later is not this)"; distressed is "upset or struggling *themselves* (someone else's hardship while
  saying they're fine is not this)".
- **Held out:** both misses are the same case. "My brother *was* in hospital, now fine" was tagged distressed 2 of 5
  times. Someone else's trouble is the weak spot, at about 5–7% on that look-alike. I didn't tune further, so the
  held-out set stays honest.
- Malformed headers: 0 in every version. Cue text reaching speech: 0 in every version.
- Removing the example phrases cost nothing once each state's definition was sharp.

**Latency, and a measurement mistake I caught.** My first comparison mixed different cases in its medians, and showed
"+109 ms with the guide"; compared case by case it was −22 ms. Even case by case, the difference swung from +282 ms
to −152 ms across near-identical prompts, because all guided calls ran before all baseline calls and API load
drifted between them. With guided and baseline calls shuffled together (seeded), 3+3 runs over 39 cases: guided
replies were 63 ms (neutral) and 92 ms (header) *faster*. I read that as **no measurable cost**, not as faster; the
noise is bigger than the effect. Structurally it can't cost much: a neutral reply's path is unchanged, and a header
is ~4 tokens sharing the first chunk with the first words.

## 8. The clips

Everything in `demo/clips/` is a full simulated web call through the real `AssistantManager` / `TaskManager`, real
Claude Haiku 5.5 and real Cartesia sonic-3. Only the two ends are stand-ins, in a local harness kept out of this
change:
- **a browser** that plays audio on a real-time clock, acks each mark once its audio has played, and obeys "clear";
- **a scripted transcriber** that emits Deepgram's events for each caller line: speech started, word-by-word
  interims, the final transcript, speech ended.

Caller lines are voiced by a second Cartesia voice, for the recording only. Each `.wav` has a `.json` trace: the
caller state per reply, every payload sent to Cartesia, and the final history.

| clip | scenario | caller states detected |
|---|---|---|
| `moment_A_before` / `moment_A_after` | Hinglish: a lender's EMI reminder (agent Kavita, caller Rohan) | – / none → cant_hear → confused → none |
| `moment_B_before` / `moment_B_after` | the same | – / hurried → distressed → none → annoyed |
| `moment_A_en_before` / `moment_A_en_after` | English: a power company's overdue bill (agent Jacqueline, caller Corey) | – / none → cant_hear → none → none |
| `interrupted_B_after` + `interrupted_turn.md` | Hinglish moment B, with the caller cutting into the distressed reply | see below |

**What changes between before and after.** In the after clips, the bad-line reply comes out louder and slower. The
"samjha nahi" reply is slower and paced, and the LLM explains in simpler words instead of repeating itself. The
hurried reply is quicker and shorter. The distressed reply has a soft, slow acknowledgement, then a 450 ms beat, then
the offer. The annoyed reply is slightly quieter, with an apology first. Turns where nothing is going on sound
identical to before. The after clips also *word* things differently (shorter when hurried, simpler when confused),
because the guide asks for that. So the before/after pair isn't a pure voice-only comparison.

**The English moment A** gave no tag to "what does an estimated reading mean? why is it so high?". That's
defensible: it's a plain question, not "I didn't follow you" (the Hinglish line says "samjha nahi" outright). I left
the guide alone rather than loosen it and risk tagging ordinary questions.

**The interrupted turn** (`interrupted_turn.md`) shows the four views of one cut-off distressed reply. In short:
- **The LLM wrote** `<<distressed>>Rahul ji, job jaana bahut mushkil hota hai, mujhe sunkar afsos hua. Aap chahein toh…`
- **The voice was sent** `<speed ratio="0.85"/><volume ratio="0.85"/>Rahul ji, job jaana bahut mushkil` … `<break time="450ms"/><speed ratio="0.92"/>…`
- **History and the transcript kept** `Rahul ji, job jaana bahut mushkil hota hai,`: exactly what played before the
  caller started talking, with no tags anywhere.

## 9. Bugs found

**In bolna itself (fixed, separately from the feature): web calls kept unheard words after every barge-in.** The
first render of the interrupted turn kept the *whole* reply in history. The cause: bolna's web output handler
(`output_handlers/default.py`) leaves `turn_id`, `response_uid` and `response_group_uid` out of each audio mark,
though the telephony handler includes them. `sync_history` saw 139 pending marks with no turn, so it took its
"blind fallback, skip trim" branch. The fix adds the same three fields telephony records, with a test in
`tests/test_web_output_handler_duration.py` that fails without it.

**In bolna itself (no code change needed):** `LiteLLM` sends `temperature` (default 0.1), and Claude 5.x rejects it
with a 400. `"temperature": None` in the agent's `llm_config` leaves it out. Also, Haiku 5.5's default adaptive
thinking counts against `max_tokens`; at 200 a reply was cut off mid-sentence, and 400 was enough.

**In my own first draft (fixed before the tests went green):**
1. The sentence-boundary lookbehinds checked the wrong characters, so "Hi. How…" wouldn't split. Replaced with an
   explicit abbreviation list (Rs, Dr, Mr, Ms, St, Mrs, Smt, Shri, No, vs), and no split before a digit ("Rs. 500").
2. An unclosed `<<pause` at the end of a reply spoke "pause". Stripping only *known* names isn't enough, so any
   name-like token after an unclosed `<<` is now dropped.
3. A chunk that was only a held cue added a stray double space to history.
4. The heard-text timeline first scaled by length and was off by one character; it now counts the join space
   exactly as history does.

**Getting a faithful simulated call** surfaced several non-obvious requirements of bolna's web path, worth knowing
for anyone testing it:
- the welcome only plays after the browser's `init` event, which needs `context_data.recipient_data`;
- the transcriber config needs `endpointing` (Deepgram configs always set it);
- the synthesizer config needs `buffer_size`, which sets the LLM's chunk size;
- a client must ack marks in send order: acking a pre-mark after its final mark sets "audio playing" back to True,
  and bolna then ignores the caller's next turn as a false interruption.

## 10. Tests

```bash
pytest tests/test_expressive_delivery.py tests/test_web_output_handler_duration.py
```

Run it from the repo root: the async tests rely on `asyncio_mode = "auto"` in `pyproject.toml`. That runs 44 tests: the 36 feature tests, and the web-handler file (7 existing tests plus 1 new one for the fix).

- **Header and cues:** every two-way split, one-character chunks, 600 random splits, unknown/neutral/unclosed
  headers, a cue cut off at the end of a reply.
- **Neutral replies** are forwarded on their first chunk, unchanged.
- **Shape:** soft opening, beat, steady body; no pause first or last; amounts, titles and decimals not split; pause
  cap; policy overrides merge and can't invent a state.
- **Cartesia:** whole tags only when a value changes; scaling and clamping; neutral replies byte for byte; reset on a
  new context; non-sonic-3 voices and the base synthesizer speak plain words; words changed after shaping go out
  plain.
- **The real generation loop:** history gets words only and the voice gets the delivery; first words go out before
  the LLM writes more; with the flag off nothing changes; the guide is only added when every voice can perform it.
- **Interruption:** a real `sync_history` on a distressed reply, cut inside the beat and mid-word after it (the case
  where the flat estimate credits "There's").

With the source change removed, the file doesn't import; with only the new module present and the pipeline
unchanged, the 12 pipeline, voice and interruption tests fail. The full suite passes: 3745 passed, 1 skipped.

## 11. Limits, honestly

- **Only tested with Claude Haiku 5.5.** It was the only LLM I had access to for this take-home, so every number here
  (recall, false positives, latency) is Haiku's. Haiku is small and fast, which suits a voice turn, but larger models
  weren't tried and might separate the look-alike cases better. The design itself is model-agnostic: the LLM only
  writes one header, and any model behind bolna's wrappers can do that.
- **The voice changes are deliberately mild.** The tags clearly work, but the defaults (0.85–1.12) are a judgment
  call between audible and overdone. They are one config change per agent, and need tuning by ear on real calls.
- **`<emotion>` isn't used**, since it made no measurable difference in the spike.
- **Heard text is still an estimate**, better placed around beats and slow stretches but not exact.
- **The state comes from words only**, not from how the caller sounds. A caller who sounds rushed but doesn't say so
  isn't caught.
- **Someone else's hardship** is sometimes read as the caller's distress (about 5–7% on that look-alike).
- **Only Cartesia sonic-3 renders delivery** today. Other voices are unaffected, and the guide is never added for
  them.
- **The five states and the guide's wording are fixed in code** (the sound of each state is configurable; the set is
  not). The guide is in English. It worked on Hinglish and English calls, but other languages are untested.
- **The English material is thinner.** English moment B wasn't rendered, because the Cartesia credits ran out
  mid-batch.

## 12. What I'd do next

1. **Pace matching** from transcriber word timings (speaking rate as a signal to the LLM), so "sounds rushed" works
   without the caller saying it.
2. **"Then it waits"** after a distressed reply: hold off the silence re-prompt longer for that turn.
3. **States and guide in per-agent config**, with today's five as defaults.
4. **Renderers for other voices** (ElevenLabs, Azure SSML) behind the same hook.
5. **A control clip** (the same words with and without delivery) and tuning of the defaults by ear on real calls.
6. **`caller_state` in analytics**, so where calls go wrong is visible per turn.
