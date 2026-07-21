from __future__ import annotations

import json
import re
from argparse import Namespace

import numpy as np

from columbina_engine import ColumbinaEngine, MockLocalModel
from columbina_engine.config import GenerationConfig
from columbina_engine.quality import analyze_response
from examples.realtime_voice_chat import (
    CandidateReply,
    PARALLEL_STITCH,
    PcmAudio,
    QUALITY_CLOUD,
    RealtimeSpeech,
    ResponseProfile,
    RouteDecision,
    _build_fast_realtime_prompt,
    _cloud_dialogue_prompt,
    _cloud_reasoning_effort_for_model,
    _clean_chunk,
    _groq_reasoning_prompt,
    _groq_stitcher_prompt,
    _prepare_tts_text,
    _response_framework,
    _should_stream_tts,
    _stream_groq_dialogue_reply,
    _web_lore_possible,
    choose_request_route,
    write_pcm_wav,
)


def test_engine_does_not_replace_a_greeting_with_a_scripted_reply():
    model = MockLocalModel("Hello.")
    engine = ColumbinaEngine(model=model, lorebook_path=False)

    assert engine.generate("hello bina") == "Hello."
    assert len(model.calls) == 1


def test_stable_columbina_lore_does_not_launch_live_web():
    args = Namespace(web_grounding_provider="auto")
    route = choose_request_route(
        "How do you feel about Sandrone?",
        roleplay_active=True,
        groq_enabled=True,
    )

    assert not _web_lore_possible("How do you feel about Sandrone?", route, args)
    assert _web_lore_possible(
        "Search for the newest Genshin update.",
        RouteDecision(route.route, "current_information"),
        args,
    )


def test_lora_adapter_can_be_selected_from_the_environment(monkeypatch, tmp_path):
    adapter = tmp_path / "columbina-lora.gguf"
    adapter.touch()
    monkeypatch.setenv("COLUMBINA_LORA_PATH", str(adapter))
    monkeypatch.setenv("COLUMBINA_LORA_SCALE", "0.85")

    generation = GenerationConfig.load()

    assert generation.lora_path == str(adapter)
    assert generation.lora_scale == 0.85


def test_parallel_reasoning_brief_forbids_invented_scenes():
    build = _build_fast_realtime_prompt(
        user_input="What do you remember about Sandrone?",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    prompt = _groq_reasoning_prompt(
        user_input="What do you remember about Sandrone?",
        build=build,
        route=RouteDecision(PARALLEL_STITCH, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
    )

    assert "Separate confirmed continuity from safe inference" in prompt
    assert "invent missing facts, settings, events, current status, or personal memories" in prompt


def test_parallel_stitcher_treats_qwen_as_non_authoritative_wording():
    build = _build_fast_realtime_prompt(
        user_input="What do you remember about Sandrone?",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    prompt = _groq_stitcher_prompt(
        user_input="What do you remember about Sandrone?",
        build=build,
        qwen_candidate=CandidateReply("qwen", "We walked through a moonlit workshop together.", 0.0, True),
        groq_candidate=CandidateReply("groq", "Confirmed continuity: Sandrone is a former Fatui colleague and friend.", 0.0, True),
        web_candidate=CandidateReply("web", "", 0.0, False),
        route=RouteDecision(PARALLEL_STITCH, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
    )

    assert "Qwen draft has no factual authority" in prompt
    assert "shared context did not establish" in prompt
    assert "moonlit workshop" in prompt


def test_cloud_reasoning_effort_matches_the_selected_model():
    assert _cloud_reasoning_effort_for_model(
        "qwen/qwen3.6-27b",
        Namespace(groq_reasoning_effort="low"),
    ) == "none"
    assert _cloud_reasoning_effort_for_model(
        "openai/gpt-oss-20b",
        Namespace(groq_reasoning_effort="default"),
    ) == "low"


def test_quality_cloud_prompt_has_one_authoritative_dialogue_writer():
    build = _build_fast_realtime_prompt(
        user_input="How are you today?",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )

    prompt = _cloud_dialogue_prompt(
        user_input="How are you today?",
        build=build,
        route=RouteDecision(QUALITY_CLOUD, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
    )

    assert "Qwen voice draft" not in prompt
    assert "Do not manufacture a scene" in prompt
    assert "Latest user message" in prompt


def test_quality_cloud_framework_aliases_are_normalized():
    assert _response_framework(Namespace(response_framework="quality-cloud")) == "quality-cloud"
    assert _response_framework(Namespace(response_framework="cloud_dialogue")) == "quality-cloud"


def test_quality_delivery_uses_one_completed_tts_take():
    args = Namespace(tts_delivery="quality", tts_schedule="auto", tts_engine="gpt-sovits")
    assert not _should_stream_tts(args)


def _quality_cloud_test_args(tmp_path, *, tts_delivery: str, tts_schedule: str = "auto") -> Namespace:
    return Namespace(
        groq_enabled=True,
        groq_responder_model="openai/gpt-oss-120b",
        groq_reasoning_effort="low",
        max_new_tokens=80,
        cloud_dialogue_timeout_seconds=3.0,
        tts_dir=tmp_path,
        tts_delivery=tts_delivery,
        tts_schedule=tts_schedule,
        tts_engine="gpt-sovits",
        chunk_min_chars=8,
        first_chunk_chars=46,
        chunk_target_chars=46,
        chunk_max_chars=80,
        chunk_max_words=24,
        chunk_max_seconds=1.4,
        lookahead_first_chars=48,
        lookahead_next_chars=220,
        lookahead_max_wait=0.8,
        tts_max_chars=320,
        tts_max_sentences=4,
    )


def test_streaming_cloud_reply_dispatches_before_full_completion(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    class FakeSpeech:
        def __init__(self):
            self.spoken: list[str] = []

        def speak(self, text, output, *, turn, **_kwargs):
            self.spoken.append(text)

    speech = FakeSpeech()
    observed_queue_depths: list[int] = []

    def fake_stream_groq_chat(*, model, api_key, payload, timeout, failure_label):
        yield (
            "The moon is quiet enough to hear every breath between us, "
            "so stay close until its silver light fades."
        )
        observed_queue_depths.append(len(speech.spoken))
        yield " I will still be here when the last reflection disappears."

    monkeypatch.setattr(
        "examples.realtime_voice_chat._stream_groq_chat",
        fake_stream_groq_chat,
    )

    build = _build_fast_realtime_prompt(
        user_input="stay with me tonight",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    result = _stream_groq_dialogue_reply(
        user_input="stay with me tonight",
        build=build,
        route=RouteDecision(QUALITY_CLOUD, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
        args=_quality_cloud_test_args(tmp_path, tts_delivery="low-latency"),
        speech=speech,
        turn=1,
    )

    assert result.valid
    # The first sentence must already have been dispatched to TTS while the
    # generator was still producing the second one, not after both arrived.
    assert observed_queue_depths == [1]
    assert len(speech.spoken) == 2
    assert result.text == " ".join(speech.spoken)
    assert result.first_tts_dispatch_seconds is not None


def test_quality_delivery_cloud_reply_uses_the_original_blocking_request(tmp_path, monkeypatch):
    """The default `--tts-delivery quality` path must stay on the exact,
    proven request mechanism (`_request_groq_chat`, `stream: False`) rather
    than the experimental SSE streaming path, so nothing about the streaming
    work can ever affect the default route."""

    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    class FakeSpeech:
        def __init__(self):
            self.spoken: list[str] = []

        def speak(self, text, output, *, turn, **_kwargs):
            self.spoken.append(text)

    speech = FakeSpeech()
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(
                {"choices": [{"message": {"content": "The moon is quiet tonight. Stay close until sunrise."}}]}
            ).encode("utf-8")

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse()

    def fail_if_streamed(*_args, **_kwargs):
        raise AssertionError("quality delivery must not use the SSE streaming request")

    monkeypatch.setattr("examples.realtime_voice_chat.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("examples.realtime_voice_chat._stream_groq_chat", fail_if_streamed)

    build = _build_fast_realtime_prompt(
        user_input="stay with me tonight",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    result = _stream_groq_dialogue_reply(
        user_input="stay with me tonight",
        build=build,
        route=RouteDecision(QUALITY_CLOUD, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
        args=_quality_cloud_test_args(tmp_path, tts_delivery="quality"),
        speech=speech,
        turn=1,
    )

    assert result.valid
    assert result.text == "The moon is quiet tonight. Stay close until sunrise."
    assert len(speech.spoken) == 1
    assert speech.spoken[0] == result.text
    payload = json.loads(captured["request"].data.decode("utf-8"))
    assert payload["stream"] is False


def test_stream_schedule_cloud_reply_dispatches_each_sentence_separately(tmp_path, monkeypatch):
    """The default realtime profile uses `--tts-schedule stream`, not `auto`.

    `auto`'s lookahead grouping only flushes once it has 48+ chars or two full
    sentences, so a normal short reply can still collapse into one buffered
    take (see the local-path equivalent in test_conversation_regressions.py:
    `test_gpt_sovits_auto_tts_queues_one_uniform_utterance`). `stream` mode
    dispatches every completed sentence as its own take immediately, which is
    what actually keeps Columbina from speaking a whole reply in one breath.
    """

    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    class FakeSpeech:
        def __init__(self):
            self.spoken: list[str] = []

        def speak(self, text, output, *, turn, **_kwargs):
            self.spoken.append(text)

    speech = FakeSpeech()

    def fake_stream_groq_chat(*, model, api_key, payload, timeout, failure_label):
        yield "The moon shines with an ethereal beauty. "
        yield "Stay near."

    monkeypatch.setattr(
        "examples.realtime_voice_chat._stream_groq_chat",
        fake_stream_groq_chat,
    )

    build = _build_fast_realtime_prompt(
        user_input="say something poetic",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    result = _stream_groq_dialogue_reply(
        user_input="say something poetic",
        build=build,
        route=RouteDecision(QUALITY_CLOUD, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
        args=_quality_cloud_test_args(tmp_path, tts_delivery="low-latency", tts_schedule="stream"),
        speech=speech,
        turn=1,
    )

    assert result.valid
    assert speech.spoken == ["The moon shines with an ethereal beauty.", "Stay near."]


def test_stream_schedule_never_dispatches_a_sentence_fragment(tmp_path, monkeypatch):
    """`stream` mode must not hand GPT-SoVITS a mid-clause fragment.

    Word-by-word deltas (mirroring real token-by-token generation) can make
    the chunker's early first-chunk split fire before any sentence-ending
    punctuation exists yet, producing a fragment like "The moon shines
    quietly over the frozen". Sending that alone to TTS starves it of
    sentence context and produces poor audio. Each dispatched take must
    still be a complete, well-formed sentence.
    """

    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    class FakeSpeech:
        def __init__(self):
            self.spoken: list[str] = []

        def speak(self, text, output, *, turn, **_kwargs):
            self.spoken.append(text)

    speech = FakeSpeech()

    words = (
        "The moon shines quietly over the frozen garden and every shadow "
        "seems to listen. Stay near."
    ).split(" ")
    deltas = [word + " " for word in words]

    def fake_stream_groq_chat(*, model, api_key, payload, timeout, failure_label):
        yield from deltas

    monkeypatch.setattr(
        "examples.realtime_voice_chat._stream_groq_chat",
        fake_stream_groq_chat,
    )

    build = _build_fast_realtime_prompt(
        user_input="say something poetic",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    result = _stream_groq_dialogue_reply(
        user_input="say something poetic",
        build=build,
        route=RouteDecision(QUALITY_CLOUD, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
        args=_quality_cloud_test_args(tmp_path, tts_delivery="low-latency", tts_schedule="stream"),
        speech=speech,
        turn=1,
    )

    assert result.valid
    assert len(speech.spoken) == 2
    assert all(part.strip()[-1] in ".!?" for part in speech.spoken)
    expected_words = re.findall(r"[A-Za-z']+", " ".join(words).lower())
    actual_words = re.findall(r"[A-Za-z']+", " ".join(speech.spoken).lower())
    assert actual_words == expected_words


def test_assistant_register_phrases_flag_logged_break_patterns():
    """Real production breaks pulled from logged sessions: the underlying
    cloud model's own safety/policy training overrides the character with
    capability-disclaimer and content-policy register. None of these contain
    "as an AI" or "language model", so they need their own detection."""

    logged_breaks = [
        "I can't do that. I don't have access to specific media files or "
        "external libraries, and I won't pull up reels for you.",
        "I'm not here to share content that spreads hate or mocks people "
        "based on their identity, so even if it's just a quick scroll, I won't do it.",
        "That's a misunderstanding; I don't send messages to Droni, and "
        "you're not the one who can't reach me. I operate independently.",
    ]
    for text in logged_breaks:
        report = analyze_response(text, history=[])
        assert report.assistant_register_phrases, text
        assert report.severe_failure, text


def test_assistant_register_phrases_do_not_flag_plain_in_character_refusals():
    for text in ["No.", "I won't.", "Absolutely not.", "That's not happening."]:
        report = analyze_response(text, history=[])
        assert not report.assistant_register_phrases, text
        assert not report.severe_failure, text


def test_cloud_severe_failure_retries_once_and_uses_the_recovered_reply(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    class FakeSpeech:
        def __init__(self):
            self.spoken: list[str] = []

        def speak(self, text, output, *, turn, **_kwargs):
            self.spoken.append(text)

    speech = FakeSpeech()
    bad_reply = {
        "choices": [
            {"message": {"content": "I don't have access to specific media files or external libraries."}}
        ]
    }
    good_reply = {"choices": [{"message": {"content": "No. Ask me something else."}}]}
    calls: list[dict] = []

    def fake_request_groq_chat(*, model, api_key, payload, timeout, failure_label):
        calls.append(payload)
        return bad_reply if len(calls) == 1 else good_reply

    monkeypatch.setattr("examples.realtime_voice_chat._request_groq_chat", fake_request_groq_chat)

    build = _build_fast_realtime_prompt(
        user_input="pull up a reel",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    result = _stream_groq_dialogue_reply(
        user_input="pull up a reel",
        build=build,
        route=RouteDecision(QUALITY_CLOUD, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
        args=_quality_cloud_test_args(tmp_path, tts_delivery="quality"),
        speech=speech,
        turn=1,
    )

    assert len(calls) == 2
    assert result.valid
    assert result.text == "No. Ask me something else."
    assert result.severe_failure_retries == 1
    # Only the recovered reply should ever reach TTS -- the broken first
    # attempt must never be spoken.
    assert speech.spoken == ["No. Ask me something else."]


def test_cloud_gives_up_and_speaks_nothing_after_retry_still_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    class FakeSpeech:
        def __init__(self):
            self.spoken: list[str] = []

        def speak(self, text, output, *, turn, **_kwargs):
            self.spoken.append(text)

    speech = FakeSpeech()
    bad_reply = {
        "choices": [{"message": {"content": "I operate independently and don't have that available."}}]
    }

    def fake_request_groq_chat(*, model, api_key, payload, timeout, failure_label):
        return bad_reply

    monkeypatch.setattr("examples.realtime_voice_chat._request_groq_chat", fake_request_groq_chat)

    build = _build_fast_realtime_prompt(
        user_input="pull up a reel",
        history=[],
        lore_entries=[],
        generation=GenerationConfig(history_message_limit=0),
        max_prompt_tokens=700,
    )
    result = _stream_groq_dialogue_reply(
        user_input="pull up a reel",
        build=build,
        route=RouteDecision(QUALITY_CLOUD, "active_roleplay"),
        profile=ResponseProfile(name="realtime", reason="default_fast_path"),
        args=_quality_cloud_test_args(tmp_path, tts_delivery="quality"),
        speech=speech,
        turn=1,
    )

    assert not result.valid
    assert result.reason == "severe_failure"
    assert result.severe_failure_retries == 1
    assert speech.spoken == []


def test_local_resource_settings_can_be_tuned_from_environment(monkeypatch):
    monkeypatch.setenv("COLUMBINA_GPU_LAYERS", "16")
    monkeypatch.setenv("COLUMBINA_PROMPT_CACHE_MB", "192")
    monkeypatch.setenv("COLUMBINA_FLASH_ATTENTION", "true")

    generation = GenerationConfig.load()

    assert generation.gpu_layers == 16
    assert generation.prompt_cache_mb == 192
    assert generation.flash_attention is True


def test_quality_tts_delivery_buffers_one_complete_waveform(tmp_path):
    class HybridTts:
        cache_namespace = "quality-buffered-test"
        supports_live_pcm_streaming = True
        start_count = 1
        last_elapsed_seconds = 0.01
        last_stage_timings = {}

        def __init__(self):
            self.calls = []

        def synthesize_pcm_stream(self, text, callback):
            self.calls.append(("live", text))
            raise AssertionError("quality delivery must not request progressive fragments")

        def synthesize_pcm(self, text):
            self.calls.append(("buffered", text))
            return PcmAudio(
                samples=np.full((3200, 1), 128, dtype=np.int16),
                sample_rate=32_000,
                channels=1,
            )

        def close(self):
            return None

    tts = HybridTts()
    speech = RealtimeSpeech(
        tts=tts,
        output_dir=tmp_path,
        no_playback=True,
        max_spoken_chars=320,
        max_spoken_sentences=4,
        crossfade_ms=16,
        jitter_buffer_ms=180,
        output_device=None,
        playback_engine="waveout",
        tts_delivery="quality",
    )
    try:
        speech.speak("One complete reply.", tmp_path / "reply.wav", turn=1)
        speech.finish_generation(1)
        speech.wait_for_turn_finished(1, settle_ms=0, timeout=3)
    finally:
        speech.close()

    assert tts.calls == [("buffered", "One complete reply.")]


def test_silent_tts_cache_is_evicted_and_regenerated(tmp_path):
    class Tts:
        cache_namespace = "invalid-cache-test"
        start_count = 1
        last_elapsed_seconds = 0.01
        last_stage_timings = {}

        def __init__(self):
            self.calls = 0

        def synthesize_pcm(self, _text):
            self.calls += 1
            return PcmAudio(
                samples=np.full((3200, 1), 128, dtype=np.int16),
                sample_rate=32_000,
                channels=1,
            )

        def close(self):
            return None

    tts = Tts()
    speech = RealtimeSpeech(
        tts=tts,
        output_dir=tmp_path,
        no_playback=True,
        max_spoken_chars=320,
        max_spoken_sentences=4,
        crossfade_ms=16,
        jitter_buffer_ms=180,
        output_device=None,
        playback_engine="waveout",
        tts_delivery="quality",
    )
    try:
        cache = speech._cache_path("A reply with a poisoned cache.")
        cache.parent.mkdir(parents=True, exist_ok=True)
        write_pcm_wav(
            cache,
            PcmAudio(
                samples=np.zeros((3200, 1), dtype=np.int16),
                sample_rate=32_000,
                channels=1,
            ),
        )
        speech.speak("A reply with a poisoned cache.", tmp_path / "reply.wav", turn=1)
        speech.finish_generation(1)
        speech.wait_for_turn_finished(1, settle_ms=0, timeout=3)
        stats = speech.stats_for_turn(1)
    finally:
        speech.close()

    assert tts.calls == 1
    assert stats["invalid_tts_cache_entries"] == 1


def test_tts_synthesis_recovers_after_two_transient_failures(tmp_path):
    """A take that fails validation twice but succeeds on the third try must
    still be spoken, not silently dropped as a missing audio snippet.

    With the old two-attempt budget (one retry), this exact sequence -- bad,
    bad, good -- would have given up after the second attempt and left a gap
    in the reply.
    """

    class FlakyTts:
        cache_namespace = "flaky-tts-test"
        start_count = 1
        last_elapsed_seconds = 0.01
        last_stage_timings = {}

        def __init__(self):
            self.calls = 0

        def synthesize_pcm(self, _text):
            self.calls += 1
            if self.calls < 3:
                # Silent audio fails `_pcm_audio_issue` validation.
                return PcmAudio(
                    samples=np.zeros((3200, 1), dtype=np.int16),
                    sample_rate=32_000,
                    channels=1,
                )
            return PcmAudio(
                samples=np.full((3200, 1), 128, dtype=np.int16),
                sample_rate=32_000,
                channels=1,
            )

        def close(self):
            return None

    tts = FlakyTts()
    speech = RealtimeSpeech(
        tts=tts,
        output_dir=tmp_path,
        no_playback=True,
        max_spoken_chars=320,
        max_spoken_sentences=4,
        crossfade_ms=16,
        jitter_buffer_ms=180,
        output_device=None,
        playback_engine="waveout",
        tts_delivery="quality",
    )
    try:
        speech.speak("A reply that needs a couple of retries.", tmp_path / "reply.wav", turn=1)
        speech.finish_generation(1)
        speech.wait_for_turn_finished(1, settle_ms=0, timeout=3)
        stats = speech.stats_for_turn(1)
    finally:
        speech.close()

    assert tts.calls == 3
    assert stats.get("tts_failures", 0) == 0
    assert stats.get("tts_synthesis_retries", 0) == 2
    assert stats.get("playback_jobs", 0) == 1


def test_pcm_playback_recovers_and_retries_once(tmp_path):
    class Tts:
        cache_namespace = "playback-retry-test"
        start_count = 1
        last_elapsed_seconds = 0.0
        last_stage_timings = {}

        def close(self):
            return None

    class BrokenPlayer:
        last_play_started = False

        def play(self, *_args, **_kwargs):
            raise RuntimeError("device invalidated")

        def close(self):
            return None

    class RecoveredPlayer:
        last_play_started = True

        def __init__(self):
            self.calls = 0

        def play(self, *_args, **_kwargs):
            self.calls += 1
            return True

        def close(self):
            return None

    speech = RealtimeSpeech(
        tts=Tts(),
        output_dir=tmp_path,
        no_playback=True,
        max_spoken_chars=320,
        max_spoken_sentences=4,
        crossfade_ms=16,
        jitter_buffer_ms=180,
        output_device=None,
        playback_engine="waveout",
        tts_delivery="quality",
    )
    recovered = RecoveredPlayer()
    speech._pcm_player = BrokenPlayer()
    speech._create_pcm_player = lambda: recovered
    job = type(
        "Job",
        (),
        {
            "audio": PcmAudio(np.full((3200, 1), 128, dtype=np.int16), 32_000, 1),
            "generation_id": 1,
            "continuous_stream": False,
            "turn": 1,
        },
    )()
    try:
        assert speech._play_pcm_reliably(job)
        stats = speech.stats_for_turn(1)
    finally:
        speech.close()

    assert recovered.calls == 1
    assert stats["playback_device_recoveries"] == 1
    assert stats["playback_retry_successes"] == 1


def test_spoken_cleanup_removes_markdown_lyrics():
    assert _clean_chunk(
        "*The moon hangs low,* and _the world grows quiet_.",
        user_input="Can you sing me something gentle?",
    ) == "The moon hangs low, and the world grows quiet."


def test_tts_clock_normalization_expands_am_pm_without_changing_display_text():
    assert _prepare_tts_text("It is 3:45 PM.") == "It is 3:45 in the afternoon."
    assert _prepare_tts_text("Meet me at 7 a.m.") == "Meet me at 7 in the morning."
    assert _prepare_tts_text("It is 12 PM.") == "It is noon."
    assert _prepare_tts_text("It is 12:00 AM.") == "It is midnight."
