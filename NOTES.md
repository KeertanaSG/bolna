# Notes: an agent that sounds right in the moment

One feature, opt-in per agent (`task_config.expressive_delivery: true`), plus one small, separate bolna bug fix.

- **Code:** branch [`takehome/expressive-delivery`](https://github.com/KeertanaSG/bolna/tree/takehome/expressive-delivery)
  on my fork; [all changes vs master](https://github.com/KeertanaSG/bolna/compare/master...takehome/expressive-delivery).
- **Tests**, one command from the repo root:
  `pytest tests/test_expressive_delivery.py tests/test_web_output_handler_duration.py` (44 tests:
  [feature](https://github.com/KeertanaSG/bolna/blob/takehome/expressive-delivery/tests/test_expressive_delivery.py),
  [web fix](https://github.com/KeertanaSG/bolna/blob/takehome/expressive-delivery/tests/test_web_output_handler_duration.py)).
- **Audio and the interrupted turn:** `demo/clips/` in this zip (also
  [on the branch](https://github.com/KeertanaSG/bolna/tree/takehome/expressive-delivery/demo/clips)). Each clip is a
  simulated call through bolna's real pipeline, with a `.json` trace next to it.
  - `moment_A_*` and `moment_B_*`: Hinglish, a lender's EMI reminder (both moments, before and after).
  - `moment_A_en_*`: English, a different agent, scenario (a power company's overdue bill) and voices. The bad line
    is tagged `cant_hear`. "What does an estimated reading mean?" got no tag: it's a plain question, not "I didn't
    follow", so I left the guide alone rather than loosen it.
  - `interrupted_B_after.wav` + `interrupted_turn.md`: the interrupted turn, as text.

## Which moments, and why
Both are everyday on Indian outbound calls, costly when wrong, and beyond a keyword rule: the right delivery depends
on *why* the caller said it.
- **A. Can't hear vs can't understand.** Both mean "what?", but need opposite fixes: a bad line needs louder, slower,
  the same words; confusion needs slower, simpler *different* words, not louder. Today both get the same sentence.
- **B. Tone through one collections call:** hurried → distressed ("job chali gayi") → cooperative → annoyed. The
  agent follows each shift, and the cooperative turn shows it lets go once the moment passes.

## How it works
- **The LLM understands.** When the caller clearly is hurried, distressed, annoyed, can't hear, or didn't follow, it
  opens its reply with one header (`<<distressed>>`); most turns have none. States are defined by meaning, with no
  example phrases.
- **A per-agent policy performs.** Each state maps to an opening tone, a beat after the acknowledgement, a body tone
  and sentence gaps (overridable in `delivery_policy`). Cartesia sonic-3 renders them as inline `<speed>`,
  `<volume>` and `<break>` tags; other voices get plain text and no guide.
- **Live-call rules.** The header is stripped as each chunk arrives; only an unfinished `<<…` is held, never a word.
  Neutral replies take today's path. History and transcripts see words only. On a barge-in, heard text follows the
  reply's timeline (slow stretches, silent beats) instead of a flat characters-per-second split.

## What didn't work, and what I changed
- **Three designs, each built and tested before the next.** (1) Regex rules on the caller's words, setting one speed
  per reply: dropped because rules can't see *why* the caller said it, and the brief's own example changes delivery
  within a reply. (2) The LLM writing inline prosody cues (`<<gentle>>`, `<<pause 400>>`) through the reply: it worked
  end to end with 27 tests, but it asked the model to pick prosody, which models do less reliably than naming a
  state. (3) This design, rebuilt from master: the LLM names the state, a per-agent policy performs it. The same state
  always sounds the same, it tunes per voice without touching the prompt, and the LLM's judgment can be benchmarked on
  its own: a 115-case bench plus an 80-case held-out set (next point).
- **Before building, I spiked the voice** with a live Cartesia key to see what sonic-3 can change mid-reply, and
  built a simulator that drives bolna's real call pipeline for the clips.
- **Example phrases in the guide:** 55/60 recall, and a second "kya?" after a repeat came back cant_hear, so the agent
  repeated itself. States defined **by meaning:** 60/60, but 7/55 false positives. Each exclusion moved into its own
  state's line: 60/60 and 0/55. A held-out set written afterwards: 50/50 and 2/30.
- **Per-frame voice settings** (Cartesia `generation_config`) were ignored mid-reply in a spike. Inline tags worked
  (−27% speed, −59% volume, accurate breaks).
- **My first latency comparison** mixed cases and ran all guided calls first, so API drift skewed it. Shuffled and
  compared case by case: no measurable cost.
- **"The flat heard-text estimate is wrong after a beat"** failed as first tested. Measured over every cut point, it
  credits unheard words on 10% of cuts of a distressed reply; a test pins that case.
- **A bolna bug the clips exposed:** web-call barge-ins kept the *whole* reply in history, because audio marks lacked
  `turn_id` / `response_uid`. Fixed in its own commit, with a test.

## What's still unsolved
- **Only tested with Claude Haiku 5.5**, a small, fast model, because it was the only LLM I had access to for this. The
  accuracy numbers are Haiku's; larger models weren't tried. Nothing in the design depends on a particular model.
- Defaults are mild on purpose and need tuning by ear. `<emotion>` is supported as an opt-in setting but unused by
  default: it didn't change pace or loudness, and I didn't check its effect on voice character.
- The state comes from words only, so a caller who *sounds* rushed isn't caught. Pace matching is the next step.
- Someone else's hardship is sometimes read as the caller's distress (about 5–7% on that look-alike).
- Heard text is still an estimate; only Cartesia renders delivery; the five states are fixed in code; "then it waits"
  after distress isn't built; English moment B wasn't rendered (Cartesia credits ran out).

## How I used AI tools, and how I checked their output
I built this with Claude Code (Claude Opus 5.5) as a pair. I set the direction: the moments, no keyword triggers, one
mechanism for both moments, English as well as Hinglish, and demo tooling kept out of the branch. It read the
codebase, wrote the code and tests, and ran the bench and simulated calls. The agent's LLM is Claude Haiku 5.5.
How I checked:
- **Tests fail without the change** (verified by removing the source); the full suite passes.
- **Measure, don't assume:** two confident claims were wrong and caught by measurement, the flat-estimate claim above
  and "bolna can't run Claude 5.x" (`"temperature": None` fixes it).
- **A held-out set** written after tuning, and **differential checks:** a refactor was accepted only after old and
  new code matched on 20,000 random inputs.
- **I read the full diff** for hard-coded triggers, and listened to the clips.
