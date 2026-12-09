"""Expressive delivery: the LLM names the caller's state in a header (``<<distressed>>``), a per-agent policy decides
how that state sounds, and each voice renders what it can. The header is stripped as chunks arrive, so history,
transcripts, marks and logs only see words; only an unfinished ``<<…`` is ever held back, never a word, and a pause
never comes before the first word or after the last.
"""

import re
from dataclasses import asdict, dataclass, field, replace
from typing import Dict, List, Optional

NEUTRAL = "neutral"
MAX_CUE_CHARS = 24  # an unclosed "<<" longer than this is not a cue: its words are spoken
MAX_PAUSES_PER_REPLY = 3  # Cartesia: several breaks close together can make the voice hallucinate
PAUSE_MS_RANGE = (0, 1200)
_TONE_FIELDS = ("speed", "volume", "emotion")


@dataclass(frozen=True)
class Tone:
    """Factors of the agent's own voice settings (1.0 = as configured)."""

    speed: float = 1.0
    volume: float = 1.0
    emotion: Optional[str] = None

    @property
    def is_plain(self):
        return self.speed == 1.0 and self.volume == 1.0 and not self.emotion


PLAIN = Tone()


@dataclass(frozen=True)
class StateStyle:
    opening: Tone = PLAIN  # the reply's first sentence
    body: Tone = PLAIN  # everything after it
    beat_ms: int = 0  # silence between the opening and the body
    sentence_gap_ms: int = 0  # silence between later sentences


# Starting points, tuned by ear per voice. annoyed is calm, not soft: soft-sorry reads as sarcasm there.
DEFAULT_POLICY: Dict[str, StateStyle] = {
    "hurried": StateStyle(opening=Tone(speed=1.12), body=Tone(speed=1.12)),
    "distressed": StateStyle(
        opening=Tone(speed=0.85, volume=0.85), body=Tone(speed=0.92), beat_ms=450, sentence_gap_ms=250
    ),
    "annoyed": StateStyle(opening=Tone(speed=0.95, volume=0.95), body=Tone(speed=0.95, volume=0.95)),
    "cant_hear": StateStyle(opening=Tone(speed=0.85, volume=1.35), body=Tone(speed=0.85, volume=1.35), sentence_gap_ms=300),
    "confused": StateStyle(opening=Tone(speed=0.85), body=Tone(speed=0.88), sentence_gap_ms=300),
}


def load_policy(overrides: Optional[dict] = None) -> Dict[str, StateStyle]:
    """The defaults with an agent's overrides; unknown states and fields are ignored."""
    policy = dict(DEFAULT_POLICY)
    for state, spec in (overrides or {}).items():
        if state not in policy or not isinstance(spec, dict):
            continue
        style = policy[state]
        changes = {p: replace(getattr(style, p), **{k: v for k, v in spec[p].items() if k in _TONE_FIELDS})
                   for p in ("opening", "body") if isinstance(spec.get(p), dict)}
        changes.update({gap: int(spec[gap]) for gap in ("beat_ms", "sentence_gap_ms") if gap in spec})
        policy[state] = replace(style, **changes)
    return policy


@dataclass(frozen=True)
class Segment:
    text: str
    tone: Tone = PLAIN
    pause_ms: int = 0  # silence before the text


_CUE = re.compile(r"<<[^<>]{0,%d}>>" % MAX_CUE_CHARS)
_STRAY = re.compile(r"<<|>>")
_SPACES = re.compile(r"[ \t]{2,}")
# A sentence ends at . ! ? or the danda, then space; not after a title or "Rs.", not before a digit ("Rs. 500").
_ABBREV = "".join(rf"(?<!\b{a}\.)" for a in ("Rs", "Dr", "Mr", "Ms", "St", "Mrs", "Smt", "Shri", "No", "vs"))
_BOUNDARY = re.compile(rf"(?<=[.!?।]){_ABBREV}\s+(?!\d)")
_ENDS_SENTENCE = re.compile(rf"[.!?।]{_ABBREV}['\")]?$")
# An unclosed "<<" and the one name-like token after it: prose never contains "<<", so that word is a cue name.
_UNCLOSED = re.compile(r"<<\s*(?:[A-Za-z_][\w-]*(?:\s*\d+\s*(?:ms)?)?)?\s*")


@dataclass
class ReplyDelivery:
    """One reply, fed its chunks as they stream; ``feed`` returns their words as segments."""

    policy: Dict[str, StateStyle] = field(default_factory=lambda: DEFAULT_POLICY)
    max_pauses: int = MAX_PAUSES_PER_REPLY
    state: Optional[str] = None  # the caller state the LLM named; None while undecided or neutral
    decided: bool = False  # whether the header question is settled
    timeline: List[tuple] = field(default_factory=list)  # (chars, speed, pause_s) per segment, for heard-text timing
    _held: str = ""
    _in_opening: bool = True
    _pending_pause: int = 0
    _pauses_left: int = MAX_PAUSES_PER_REPLY
    _spoke: bool = False

    def __post_init__(self):
        self._pauses_left = self.max_pauses

    style = property(lambda self: self.policy.get(self.state) if self.state else None)

    def feed(self, chunk: str, final: bool = False) -> List[Segment]:
        # A held fragment is part of a cue: rejoin without a space, which could split "<" "<".
        text, self._held = self._held + (chunk or ""), ""
        if not self.decided and (text := self._read_header(text, final)) is None:
            return []
        segments = self._shape(self._strip_cues(text, final), final)
        for i, s in enumerate(segments):  # characters counted as history joins chunks: one space between
            self.timeline.append((len(s.text) + (i == 0 and bool(self.timeline)), s.tone.speed, s.pause_ms / 1000))
        return segments

    def _read_header(self, text, final):
        """The text after the header, or None to hold the chunk while it may still be the start of one."""
        body = text.lstrip()
        end = body.find(">>") if body.startswith("<<") else -1
        if not final and (body in ("", "<") or (body.startswith("<<") and end < 0 and len(body) <= MAX_CUE_CHARS)):
            self._held = body or text
            return None
        self.decided = True
        if end >= 0:
            if (name := re.sub(r"\s+", "", body[2:end]).lower()) in self.policy:
                self.state = name  # "neutral" or anything unknown leaves the reply plain
            return body[end + 2 :]
        if body.startswith("<<"):
            return _UNCLOSED.sub("", body, count=1)  # an unclosed header: its words stay, the cue goes
        return text if body else ""

    def _strip_cues(self, text, final):
        """Words only: complete cues removed, an unfinished one at the end held, stray brackets dropped."""
        text = _CUE.sub(" ", text)
        if not final:
            start = text.rfind("<<")
            if start >= 0 and ">>" not in text[start:] and len(text) - start <= MAX_CUE_CHARS:
                text, self._held = text[:start], text[start:]
            elif text.endswith("<") and not text.endswith("<<"):
                text, self._held = text[:-1], "<"
        return _STRAY.sub("", _UNCLOSED.sub(" ", text) if "<<" in text else text)

    def _shape(self, text, final):
        text = _SPACES.sub(" ", text).strip()
        if not text:
            return []
        if (style := self.style) is None:
            self._spoke = True
            return [Segment(text)]
        segments, pieces = [], _BOUNDARY.split(text)
        for i, piece in enumerate(pieces):
            if not piece:
                continue
            pause, last = 0, i == len(pieces) - 1
            if self._pending_pause and self._spoke and self._pauses_left > 0:
                pause = min(max(self._pending_pause, PAUSE_MS_RANGE[0]), PAUSE_MS_RANGE[1])
                self._pauses_left -= 1
            self._pending_pause = 0
            tone = style.opening if self._in_opening else style.body
            segments.append(Segment(piece + ("" if last else " "), tone, pause))
            self._spoke = True
            if not last or _ENDS_SENTENCE.search(piece):
                self._pending_pause = style.beat_ms if self._in_opening else style.sentence_gap_ms
                self._in_opening = False
        if final:
            self._pending_pause = 0
        return _merge(segments)


def _merge(segments):
    """Neighbours that sound the same with no pause between them become one segment."""
    merged = []
    for seg in segments:
        if merged and seg.tone == merged[-1].tone and not seg.pause_ms:
            merged[-1] = replace(merged[-1], text=merged[-1].text + seg.text)
        else:
            merged.append(seg)
    if merged:
        merged[-1] = replace(merged[-1], text=merged[-1].text.rstrip())
    return merged


def words(segments: List[Segment]) -> str:
    return "".join(seg.text for seg in segments)


def is_plain(segments: List[Segment]) -> bool:
    return all(seg.tone.is_plain and not seg.pause_ms for seg in segments)


def to_meta(segments: List[Segment]) -> list:
    return [asdict(seg) for seg in segments]


def from_meta(data) -> List[Segment]:
    return [Segment(d["text"], Tone(**d.get("tone", {})), d.get("pause_ms", 0)) for d in (data or [])]


def strip_cues(text: str) -> str:
    """A whole text without its cues, for text that never streamed through a ReplyDelivery (e.g. pre-tool-call)."""
    return words(ReplyDelivery().feed(text, final=True))


def heard_chars(timeline: List[tuple], heard_s: float, total_s: float) -> Optional[int]:
    """Characters spoken after heard_s of total_s: time per char ∝ 1/speed, pauses silent. None if unknown."""
    weight = sum(chars / max(speed, 0.1) for chars, speed, _ in timeline)
    speech_total = total_s - sum(p for _, _, p in timeline)
    if weight <= 0 or speech_total <= 0:
        return None
    per_unit = speech_total / weight  # seconds per (character / speed)
    t, done = 0.0, 0
    for chars, speed, pause in timeline:
        if heard_s <= t + pause:
            return done  # inside the silence before this segment
        t += pause
        seg_s = chars / max(speed, 0.1) * per_unit
        if heard_s < t + seg_s:
            return done + int(chars * (heard_s - t) / seg_s)
        t += seg_s
        done += chars
    return done


CARTESIA_SPEED_RANGE = (0.6, 1.5)
CARTESIA_VOLUME_RANGE = (0.5, 2.0)


def _clamp(value, lo_hi):
    return round(max(lo_hi[0], min(lo_hi[1], value)), 2)


def render_cartesia(segments: List[Segment], base_speed: float, base_volume: Optional[float], current: dict):
    """The segments as Sonic-3 text with inline tags, and the voice state after; a tag only when a value changes."""
    out, state = [], dict(current)
    for seg in segments:
        tags = [f'<break time="{int(seg.pause_ms)}ms"/>'] if seg.pause_ms else []
        speed = _clamp(base_speed * seg.tone.speed, CARTESIA_SPEED_RANGE)
        if speed != state.get("speed"):
            tags.append(f'<speed ratio="{speed}"/>')
            state["speed"] = speed
        if base_volume is not None:
            volume = _clamp(base_volume * seg.tone.volume, CARTESIA_VOLUME_RANGE)
            if volume != state.get("volume"):
                tags.append(f'<volume ratio="{volume}"/>')
                state["volume"] = volume
        emotion = seg.tone.emotion or "neutral"
        if emotion != (state.get("emotion") or "neutral"):
            tags.append(f'<emotion value="{emotion}"/>')
            state["emotion"] = emotion
        out.append("".join(tags) + seg.text)
    return "".join(out), state


def cartesia_initial_state(base_speed: float, base_volume: Optional[float]) -> dict:
    """What a fresh context speaks at: the generation_config every frame carries."""
    state = {"speed": _clamp(base_speed, CARTESIA_SPEED_RANGE), "emotion": "neutral"}
    if base_volume is not None:
        state["volume"] = _clamp(base_volume, CARTESIA_VOLUME_RANGE)
    return state


PROMPT_GUIDE = """
## How the caller is doing, and how you sound
Most turns: start your reply directly with your words, no tag.
Only when the caller's latest turn, read with the whole conversation, clearly shows one of these states, start your
reply with that one tag and nothing before it:
<<hurried>> they are still listening but want you to get to the point fast, right now. (Asking you to call back
later is not this.) Then: very short, the key point only, no filler.
<<distressed>> the caller is upset or struggling themselves, and it shows in what they say now. (Mentioning someone
else's hardship while saying they themselves are fine is not this.) Then: first a short, sincere acknowledgement in its own sentence, then one clear, low-pressure next
step. Don't push.
<<annoyed>> they are fed up with this call or with being called. Then: acknowledge briefly, no cheerful pitch, no
over-apologising, offer to stop or call at a better time.
<<cant_hear>> the line or the audio is the problem: they say they can't hear you, you're breaking up, or you're too
quiet. Then: repeat the key point in the same simple words, in two or three very short sentences.
<<confused>> they could hear you but didn't follow, including asking again after you have already repeated yourself.
Then: don't repeat your sentence; say it more simply, with different and easier words, one idea per sentence.
The state is about the caller, now. Someone else's trouble, a calm request for more time, a question that is just a
question, or a problem they have already said is sorted is not a state. When unsure, use no tag. Write at most one
tag, only at the very start, never anywhere else, and never mention it.
"""


def prompt_guide() -> str:
    return PROMPT_GUIDE
