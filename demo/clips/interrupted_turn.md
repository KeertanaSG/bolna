# One interrupted turn, as text

Clip: `interrupted_B_after.wav` (trace: `interrupted_B_after.json`). This is moment B, run through the real pipeline with
expressive delivery on. On the caller's third line, the caller cuts in 2.5 s after the agent's reply to "job chali gayi"
starts playing, instead of waiting for it to finish.

**The caller said:** "Dekho, job chali gayi last month. Abhi nahi ho payega."

## 1. What the LLM wrote

One `<<distressed>>` header at the start, then the reply. bolna's LiteLLM wrapper streams it in ~40-character chunks
(chunk boundaries shown as `|`):

```
<<distressed>>Rahul ji, job jaana bahut mushkil|hota hai, mujhe sunkar afsos hua. Aap|chahein toh hum dekh sakte hain ki EMI ki due|date aage badhai ja sakti hai ya nahi.
```

## 2. What the voice was sent

Four payloads to Cartesia sonic-3, all in one context. The header is never sent. The policy for `distressed` became:
- inline tags: a soft, slow opening sentence (speed 0.85, volume 0.85)
- a 450 ms beat
- the rest at speed 0.92 and normal volume

```
<speed ratio="0.85"/><volume ratio="0.85"/>Rahul ji, job jaana bahut mushkil
hota hai, mujhe sunkar afsos hua. <break time="450ms"/><speed ratio="0.92"/><volume ratio="1.0"/>Aap
chahein toh hum dekh sakte hain ki EMI ki due
date aage badhai ja sakti hai ya nahi.
```

The first payload went out as soon as the first LLM chunk arrived. Nothing waits for the full sentence.

## 3. What history kept

The caller started speaking ("Okay. Date aage kar do please.") partway through the slowed opening sentence. bolna
cleared the audio. History keeps only the part that played before the caller started talking:

```
assistant: Rahul ji, job jaana bahut mushkil hota hai,
```

The rest is gone from what the LLM sees next turn: "mujhe sunkar afsos hua", and the due-date offer after the beat.
So the next reply ("main check karti hoon ki EMI ki due date aage ho sakti hai…") doesn't assume the caller heard an
offer they never heard. Cartesia marks carry no text when streaming, so the heard part is estimated from playback time.
The estimate uses the reply's delivery timeline: the slower opening takes longer per character, and the beat is silence.

## 4. What the transcript showed

The call transcript is built from history (`format_messages`). It has no tone, no tags and no cue names:

```
assistant: Namaste Rahul ji, main Priya bol rahi hoon Sahayak Finance se. Aapki EMI ke baare mein call kiya tha.
user: Haan bolo, meeting mein hoon, jaldi.
assistant: Rahul ji, aapki Rs. 8,500 EMI 15 tarikh ko due hai. Abhi UPI se ya SMS payment link se pay kar sakte hain, kaunsa theek rahega?
user: Dekho, job chali gayi last month. Abhi nahi ho payega.
assistant: Rahul ji, job jaana bahut mushkil hota hai,
user: Okay. Date aage kar do please.
assistant: Ji Rahul ji, main check karti hoon ki EMI ki due date aage ho sakti hai ya nahi. Aap kis tarikh tak pay kar sakte hain?
user: Aur please, din mein paanch baar call mat karo.
assistant: Ji Rahul ji, maafi chahti hoon. Kya main kisi aur time par call karun, ya abhi rok doon?
```

## A bug this turn exposed (fixed)

The first render of this turn kept the **whole** reply in history. The cause is an existing bug in bolna's web output
handler, not in this feature. Unlike the telephony handler, it didn't record `turn_id` / `response_uid` on audio marks.
So on a barge-in `sync_history` couldn't tell which reply was cut, and it skipped the trim. Every web call had this
problem. The fix adds the same three fields telephony records (`bolna/output_handlers/default.py`), with a test in
`tests/test_web_output_handler_duration.py` that fails without it.
