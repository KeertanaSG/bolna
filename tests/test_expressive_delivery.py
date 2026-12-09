"""Expressive delivery's live-call rules: a header split anywhere is never spoken, neutral replies are untouched and never
held, first words go out on their own chunk, history sees words only, and a barge-in keeps only what was heard."""

import copy
import random
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from bolna.agent_manager.interruption_manager import InterruptionManager
from bolna.agent_manager.task_manager import TaskManager
from bolna.helpers import expressive_delivery as ed
from bolna.helpers.conversation_history import ConversationHistory
from bolna.helpers.mark_event_meta_data import MarkEventMetaData
from bolna.llms.types import LatencyData, LLMStreamChunk
from bolna.synthesizer.cartesia_synthesizer import CartesiaSynthesizer
from bolna.synthesizer.stream_synthesizer import StreamSynthesizer

DISTRESSED = (
    "<<distressed>> I'm really sorry to hear that. There's no pressure to sort it out today. "
    "I can check whether we can move the date."
)
DISTRESSED_WORDS = (
    "I'm really sorry to hear that. There's no pressure to sort it out today. I can check whether we can move the date."
)
CANT_HEAR = "<<cant_hear>> Your EMI is eight thousand five hundred rupees. It is due on the fifteenth."
NEUTRAL = "Your EMI of Rs. 8,500 is due on the 15th. Would you like to pay by UPI?"
REPLIES = [DISTRESSED, CANT_HEAR, NEUTRAL, "<<hurried>>Rs. 8,500, due on the 15th.", "<<annoyed>> Understood. I won't call again today."]


def run(chunks):
    """Feed chunks the way the pipeline does; return (clean text as history would join it, segments, delivery)."""
    delivery = ed.ReplyDelivery()
    out, segs = [], []
    for i, chunk in enumerate(chunks):
        s = delivery.feed(chunk, final=i == len(chunks) - 1)
        segs += s
        out.append(ed.words(s))
    return " ".join(" ".join(out).split()), segs, delivery


def spoken(text):
    return " ".join(text.replace("<<", " ").split())


def expected_words(reply):
    return " ".join(ed.strip_cues(reply).split())



def test_header_names_the_state_and_never_reaches_the_words():
    words, segs, delivery = run([DISTRESSED])
    assert delivery.state == "distressed"
    assert words == DISTRESSED_WORDS
    assert "<" not in words and ">" not in words and "distressed" not in words


@pytest.mark.parametrize("reply", REPLIES)
def test_every_two_way_split_gives_the_same_words_and_state(reply):
    whole_words, _, whole = run([reply])
    for cut in range(1, len(reply)):
        words, _, delivery = run([reply[:cut], reply[cut:]])
        # The pipeline rejoins chunks with a space; the LLM wrapper only cuts at spaces, a test may cut mid-word.
        assert words.replace(" ", "") == whole_words.replace(" ", ""), cut
        assert delivery.state == whole.state, cut
        assert "<" not in words and ">" not in words


@pytest.mark.parametrize("reply", REPLIES)
def test_single_character_chunks(reply):
    words, _, delivery = run(list(reply))
    # One-character chunks lose the spaces the LLM cut would drop: compare without spaces.
    assert words.replace(" ", "") == expected_words(reply).replace(" ", "")
    assert delivery.state == run([reply])[2].state


def test_random_many_way_splits_never_speak_a_cue():
    rng = random.Random(7)
    replies = REPLIES + [
        "Okay. <<pause 700>> Let me check. <<gentle>> Done.",  # cues the vocabulary doesn't have, mid-reply
        "<<distressed I am so sorry. We can help.",  # an unclosed header
        "Sure, that works <<hurr",  # a cue cut off at the end of the reply
    ]
    for _ in range(600):
        reply = rng.choice(replies)
        cuts = sorted(rng.sample(range(1, len(reply)), k=rng.randint(1, min(8, len(reply) - 1))))
        chunks = [reply[a:b] for a, b in zip([0] + cuts, cuts + [len(reply)])]
        words, _, _ = run(chunks)
        assert "<" not in words and ">" not in words, chunks
        for cue_name in ("pause", "gentle", "hurr", "distressed", "700"):
            assert cue_name not in words, (chunks, words)


def test_unknown_or_neutral_header_leaves_the_reply_plain():
    for header in ("<<neutral>>", "<<happy>>", "<< Distressed >>"):
        words, segs, delivery = run([f"{header} Sure, I can help with that."])
        assert words == "Sure, I can help with that."
        if "Distressed" in header:
            assert delivery.state == "distressed"  # case and spaces inside a cue don't matter
        else:
            assert delivery.state is None and ed.is_plain(segs)


def test_unclosed_header_keeps_its_words_and_drops_the_cue():
    words, segs, delivery = run(["<<distressed I am so sorry to hear that, truly. We can move the date."])
    assert words == "I am so sorry to hear that, truly. We can move the date."
    assert delivery.state is None  # a broken header is not trusted


def test_a_cue_left_open_at_the_end_of_a_reply_is_not_spoken():
    assert run(["Sure, that works.", "<<pause"])[0] == "Sure, that works."



def test_neutral_reply_is_forwarded_on_its_first_chunk_unchanged():
    delivery = ed.ReplyDelivery()
    first = delivery.feed("Your EMI of Rs. 8,500 is")
    assert ed.words(first) == "Your EMI of Rs. 8,500 is"
    assert ed.is_plain(first)


def test_header_reply_forwards_its_first_words_on_the_chunk_they_arrive_in():
    delivery = ed.ReplyDelivery()
    assert delivery.feed("<<distre") == []  # only an unfinished cue is held, there are no words yet
    first_words = delivery.feed("ssed>> I'm really sorry to")
    assert ed.words(first_words) == "I'm really sorry to"



def test_distressed_reply_has_a_soft_opening_a_beat_then_a_steady_body():
    _, segs, _ = run(["<<distressed>> I'm really sorry to", "hear that. There's no pressure today.", "We can move it."])
    style = ed.DEFAULT_POLICY["distressed"]
    assert segs[0].pause_ms == 0  # never a pause before the first word
    opening = [s for s in segs if s.tone == style.opening]
    assert "".join(s.text for s in opening).strip() == "I'm really sorry to" + "hear that."
    body = [s for s in segs if s.tone == style.body]
    assert body[0].pause_ms == style.beat_ms  # the beat sits between the acknowledgement and the next step
    assert body[1].pause_ms == style.sentence_gap_ms


def test_no_pause_after_the_last_word():
    _, segs, delivery = run(["<<cant_hear>> It is due on the fifteenth."])
    assert len(segs) == 1 and segs[0].pause_ms == 0
    assert delivery.feed("", final=True) == []


def test_amounts_titles_and_decimals_are_not_split_by_a_gap():
    _, segs, _ = run(["<<confused>> Mr. Rao, it is Rs. 8,500 at 3.5 percent. Okay?"])
    assert [s.text.strip() for s in segs] == ["Mr. Rao, it is Rs. 8,500 at 3.5 percent.", "Okay?"]


def test_pauses_are_capped_per_reply():
    reply = "<<cant_hear>> " + " ".join(f"Point {n}." for n in range(8))
    _, segs, _ = run([reply])
    assert sum(1 for s in segs if s.pause_ms) == ed.MAX_PAUSES_PER_REPLY


def test_policy_overrides_merge_and_cannot_invent_a_state():
    policy = ed.load_policy(
        {"distressed": {"beat_ms": 700, "opening": {"speed": 0.8, "pitch": 3}}, "sarcastic": {"beat_ms": 1}}
    )
    assert policy["distressed"].beat_ms == 700
    assert policy["distressed"].opening == ed.Tone(speed=0.8, volume=0.85)
    assert "sarcastic" not in policy
    assert policy["hurried"] == ed.DEFAULT_POLICY["hurried"]



def cartesia(model="sonic-3", speed=1.0, volume=1.0):
    s = CartesiaSynthesizer.__new__(CartesiaSynthesizer)
    s.model, s.speed, s.volume = model, speed, volume
    s._delivery_state = s._initial_delivery_state()
    return s


def render_chunks(synth, chunks):
    delivery, pieces = ed.ReplyDelivery(), []
    for i, chunk in enumerate(chunks):
        segs = delivery.feed(chunk, final=i == len(chunks) - 1)
        meta = {"delivery": ed.to_meta(segs)} if not ed.is_plain(segs) else {}
        pieces.append(synth._render_delivery(ed.words(segs), meta))
    return pieces


def test_cartesia_sends_whole_tags_only_when_a_value_changes():
    pieces = render_chunks(cartesia(), ["<<distressed>> I'm really sorry to", "hear that. There's no", "pressure today."])
    assert pieces[0] == '<speed ratio="0.85"/><volume ratio="0.85"/>I\'m really sorry to'
    assert pieces[1] == 'hear that. <break time="450ms"/><speed ratio="0.92"/><volume ratio="1.0"/>There\'s no'
    assert pieces[2] == "pressure today."  # same tone: no repeated tags
    for piece in pieces:
        assert piece.count("<") == piece.count("/>")  # every tag is whole inside its own piece


def test_cartesia_scales_the_agents_own_voice_and_clamps_to_its_range():
    pieces = render_chunks(cartesia(speed=1.4, volume=1.8), ["<<cant_hear>> Can you hear me now?"])
    assert pieces[0].startswith('<speed ratio="1.19"/><volume ratio="2.0"/>')


def test_a_neutral_reply_reaches_cartesia_byte_for_byte():
    assert render_chunks(cartesia(), ["Your EMI is due", "on the 15th."]) == ["Your EMI is due", "on the 15th."]


def test_a_new_context_starts_from_the_configured_voice():
    synth = cartesia()
    synth.ws_request_id = None
    render_chunks(synth, ["<<distressed>> I'm sorry."])
    synth._update_context({"turn_id": 2, "sequence_id": 2})
    assert synth._delivery_state == ed.cartesia_initial_state(1.0, 1.0)


def test_voices_without_support_speak_the_plain_words():
    old_cartesia = cartesia(model="sonic-2")
    assert not old_cartesia.renders_delivery()
    assert render_chunks(old_cartesia, ["<<distressed>> I'm sorry."]) == ["I'm sorry."]
    base = StreamSynthesizer.__new__(StreamSynthesizer)
    meta = {"delivery": ed.to_meta(ed.ReplyDelivery().feed("<<hurried>> Quick one.", final=True))}
    assert not base.renders_delivery()
    assert base._render_delivery("Quick one.", meta) == "Quick one."


def test_words_changed_after_shaping_go_out_plain():
    """Stop-word trimming can edit a chunk after it was shaped: render the words, never stale segments."""
    meta = {"delivery": ed.to_meta(ed.ReplyDelivery().feed("<<hurried>> Quick one user", final=True))}
    assert cartesia()._render_delivery("Quick one", meta) == "Quick one"



def generation_tm(conversation_config):
    tm = TaskManager.__new__(TaskManager)
    tm.hangup_triggered = tm.conversation_ended = tm.turn_based_conversation = False
    tm.stream = True
    tm.language = "en"
    tm.llm_config = {"model": "llama"}
    tm.task_config = {"task_type": "conversation"}
    tm.conversation_config = conversation_config
    tm.llm_latencies = SimpleNamespace(turn_latencies=[{"sequence_id": 4}])
    tm._delivery_timelines = {}
    tm.tools = {"input": MagicMock(reset_response_heard_by_user=MagicMock())}
    tm._stamp_llm_latency_dict = MagicMock()
    tm._inject_language_instruction = lambda messages: messages
    tm.prompt_transcript_due = lambda speculative=False: False
    tm._TaskManager__process_stop_words = lambda data, meta_info: data
    tm._TaskManager__store_into_history = MagicMock()
    tm.sent = []

    async def handle(next_step, text_chunk, should_bypass_synth, meta_info, **kwargs):
        tm.sent.append((text_chunk, copy.deepcopy(meta_info)))

    tm._handle_llm_output = handle
    return tm


async def generate_reply(tm, chunks, on_yield=None):
    async def generate(messages, synthesize, meta_info):
        for i, chunk in enumerate(chunks):
            last = i == len(chunks) - 1
            yield LLMStreamChunk(data=chunk, end_of_stream=last, latency=LatencyData(sequence_id=4) if last else None)
            if on_yield:
                on_yield(i)

    tm.tools["llm_agent"] = MagicMock(generate=generate)
    meta_info = {"llm_start_time": time.time(), "sequence_id": 4, "turn_id": 6, "response_uid": "r6"}
    with patch("bolna.agent_manager.task_manager.convert_to_request_log"):
        await TaskManager._TaskManager__do_llm_generation_impl(
            tm, [{"role": "user", "content": "job chali gayi"}], meta_info, "synthesizer"
        )
    return meta_info


CHUNKS = ["<<distre", "ssed>> I'm really sorry to", "hear that. There's no pressure", "today."]


async def test_history_and_transcript_get_words_only_and_the_voice_gets_the_delivery():
    tm = generation_tm({"expressive_delivery": True})
    meta_info = await generate_reply(tm, CHUNKS)

    texts = [text for text, _ in tm.sent]
    assert all("<" not in t and "distressed" not in t for t in texts)
    history_text = tm._TaskManager__store_into_history.call_args.args[2]
    assert " ".join(history_text.split()) == "I'm really sorry to hear that. There's no pressure today."
    delivered = [m.get("delivery") for _, m in tm.sent if m.get("delivery")]
    assert delivered and delivered[0][0]["tone"]["speed"] == 0.85
    assert tm.llm_latencies.turn_latencies[-1]["caller_state"] == "distressed"  # its own field, not the transcript
    assert "delivery" not in meta_info  # nothing leaks into the next reply


async def test_first_words_go_to_the_voice_before_the_llm_writes_more():
    tm = generation_tm({"expressive_delivery": True})
    seen_when_yielding = {}
    await generate_reply(tm, CHUNKS, on_yield=lambda i: seen_when_yielding.setdefault(i, [t for t, _ in tm.sent]))
    assert seen_when_yielding[1] == ["", "I'm really sorry to"]  # forwarded before chunk 3 was even generated


async def test_with_the_flag_off_the_pipeline_is_unchanged():
    tm = generation_tm({})
    await generate_reply(tm, ["Your EMI is due", "on the 15th."])
    assert [t for t, _ in tm.sent] == ["Your EMI is due", "on the 15th."]
    assert all("delivery" not in m and "caller_state" not in m for _, m in tm.sent)
    assert "caller_state" not in tm.llm_latencies.turn_latencies[-1]


async def test_a_neutral_reply_with_the_flag_on_carries_no_delivery():
    tm = generation_tm({"expressive_delivery": True})
    await generate_reply(tm, ["Your EMI is due", "on the 15th."])
    assert [t for t, _ in tm.sent] == ["Your EMI is due", "on the 15th."]
    assert all("delivery" not in m for _, m in tm.sent)
    assert tm.llm_latencies.turn_latencies[-1]["caller_state"] == "neutral"


def test_prompt_guide_only_when_every_voice_can_perform_it():
    tm = generation_tm({"expressive_delivery": True})
    tm.tools["synthesizer"] = cartesia()
    assert "<<distressed>>" in tm._with_delivery_guide("### Note:\n")
    tm.tools["synthesizer"] = cartesia(model="sonic-2")
    assert tm._with_delivery_guide("### Note:\n") == "### Note:\n"
    tm.tools["synthesizer"] = cartesia()
    tm.turn_based_conversation = True  # text chat: no voice to perform it
    assert tm._with_delivery_guide("### Note:\n") == "### Note:\n"



class InputStub:
    last_heard_turn_id = 6
    last_heard_response_uid = "r6"
    response_heard_by_user = ""

    def get_response_heard_for_response(self, uid):
        return ""

    def get_response_heard_for_turn(self, turn_id):
        return ""

    def get_current_mark_started_time(self):
        return 0.0


SECONDS_PER_CHAR = 0.065  # at speed 1.0


def audio_marks(timeline, mark_s=0.1):
    """Cartesia-style marks (no text) for a reply's audio, laid out as the voice speaks it: slower stretches take
    longer per character and a beat is silence. Returns [(start_s, duration_s)] and the total."""
    total = sum(chars / speed * SECONDS_PER_CHAR + pause for chars, speed, pause in timeline)
    n = int(total / mark_s) + 1
    return [(i * mark_s, min(mark_s, total - i * mark_s)) for i in range(n)], total


def distressed_turn():
    delivery = ed.ReplyDelivery()
    chunks = ["<<distressed>> I'm really sorry to", "hear that. There's no pressure to sort", "it out today."]
    clean = " ".join(ed.words(delivery.feed(c, final=i == 2)) for i, c in enumerate(chunks))
    return delivery, clean


async def interrupt_at(cut_s):
    """A real sync_history on a distressed reply, after the caller cuts in cut_s into its audio."""
    delivery, clean = distressed_turn()
    tm = TaskManager.__new__(TaskManager)
    tm.interruption_manager = InterruptionManager()
    history = ConversationHistory()
    history.append_user("job chali gayi, abhi nahi ho payega")
    history.append_assistant(clean, turn_id=6, response_uid="r6")
    tm.conversation_history = history
    tm.tools = {"input": InputStub()}
    tm._turn_msg_map = {6: history.messages[-1]}  # filled when the reply is stored, as in a live call
    tm._pending_assistant_history = {}
    tm._last_spoken_assistant = None
    tm._delivery_timelines = {6: delivery.timeline}
    marks = tm.mark_event_meta_data = MarkEventMetaData()
    layout, total = audio_marks(delivery.timeline)
    for i, (start, dur) in enumerate(layout):
        marks.update_data(f"m{i}", {"type": "", "turn_id": 6, "response_uid": "r6", "sequence_id": 4, "duration": dur})
        if start + dur <= cut_s:
            marks.fetch_data(f"m{i}")  # played and acknowledged

    await tm.sync_history(marks.mark_event_meta_data.items(), time.time())

    heard = next(m["content"] for m in reversed(history.messages) if m["role"] == "assistant")
    heard_s = sum(d for s, d in layout if s + d <= cut_s)
    flat = TaskManager._trim_partial_to_complete_words(clean[: int(len(clean) * heard_s / total)])
    return heard, flat


async def test_barge_in_during_the_beat_keeps_only_the_acknowledgement():
    delivery, _ = distressed_turn()
    opening_s = sum(c / s * SECONDS_PER_CHAR for c, s, p in delivery.timeline[:2])
    heard, _ = await interrupt_at(opening_s + 0.2)  # 0.2s into the 450ms beat
    assert heard == "I'm really sorry to hear that."


async def test_barge_in_mid_word_after_the_beat_does_not_credit_the_unfinished_word():
    # 3.2s in, "There's" is still being spoken. The flat time-to-characters split runs ahead after the slow
    # opening and the beat, and would put "There's" in history although the caller never heard it whole.
    heard, flat = await interrupt_at(3.25)
    assert heard == "I'm really sorry to hear that."
    assert flat == "I'm really sorry to hear that. There's"


def test_heard_chars_inside_a_beat_stops_at_the_end_of_the_opening():
    timeline = [(30, 0.85, 0.0), (40, 0.92, 0.45)]
    opening_s = 30 / 0.85 * 0.065
    total = opening_s + 0.45 + 40 / 0.92 * 0.065
    assert ed.heard_chars(timeline, opening_s + 0.3, total) == 30
    assert ed.heard_chars(timeline, total, total) == 70
    assert abs(ed.heard_chars(timeline, opening_s / 2, total) - 15) <= 1
