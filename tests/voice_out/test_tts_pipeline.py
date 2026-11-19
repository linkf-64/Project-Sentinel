import threading
import time
import wave

import numpy as np
import pytest

from voice.audio_out import FakeSink, WavSink
from voice.tts import _BaseTTS


class FakeTTS(_BaseTTS):
    """Engine stub: 0.5 s of audio per sentence, 50 ms synth time."""

    def __init__(self, sink, synth_s=0.05, dur=0.5):
        super().__init__({}, sink)
        self.synth_s, self.dur = synth_s, dur
        self.synthed: list[str] = []

    def _synth(self, text):
        time.sleep(self.synth_s)
        self.synthed.append(text)
        sr = 16000
        n = int(sr * self.dur)
        # encode the sentence index in the amplitude so order can be checked
        yield np.full(n, len(self.synthed), dtype=np.int16), sr


def slow_tokens(text, delay):
    for w in text.split(" "):
        time.sleep(delay)
        yield w + " "


def test_ordering():
    sink = FakeSink(realtime=False)
    tts = FakeTTS(sink)
    tts.speak_stream(iter(["One. Two. Three. Four."]))
    assert [int(c[0]) for c in sink.chunks] == [1, 2, 3, 4]
    assert tts.synthed == ["One.", "Two.", "Three.", "Four."]
    assert not tts.is_speaking


def test_first_audio_before_stream_end():
    sink = FakeSink(realtime=True)
    tts = FakeTTS(sink)
    t_end = {}

    def gen():
        yield from slow_tokens("First sentence here. ", 0.02)
        yield from slow_tokens("Second part is slow to arrive. ", 0.15)  # ~0.6 s
        yield from slow_tokens("Third.", 0.15)
        t_end["t"] = time.monotonic()

    tts.speak_stream(gen())
    assert sink.first_audio_at < t_end["t"] - 0.3


def test_overlap_synth_while_playing():
    sink = FakeSink(realtime=True)
    tts = FakeTTS(sink, synth_s=0.1, dur=0.3)
    t0 = time.monotonic()
    tts.speak_stream(iter(["A one. B two. C three. D four."]))
    total = time.monotonic() - t0
    # serial would be 4*(0.1+0.3)=1.6 s; pipelined ~ 0.1 + 4*0.3 = 1.3 s
    assert total < 1.5


def test_stop_latency():
    sink = FakeSink(realtime=True)
    tts = FakeTTS(sink, dur=2.0)
    th = threading.Thread(target=tts.speak_stream, args=(iter(["Long one. Another long one."]),))
    th.start()
    deadline = time.monotonic() + 2
    while not sink.played and time.monotonic() < deadline:
        time.sleep(0.005)
    assert tts.is_speaking
    time.sleep(0.2)
    t = time.monotonic()
    tts.stop()
    th.join(timeout=1)
    dt = time.monotonic() - t
    assert not th.is_alive()
    assert dt < 0.15, dt
    assert sink.last_sample_at - t < 0.1
    assert not tts.is_speaking


def test_stop_while_llm_stalled():
    sink = FakeSink(realtime=True)
    tts = FakeTTS(sink)

    def stalled():
        yield "Hello there. "
        time.sleep(5)
        yield "never"

    th = threading.Thread(target=tts.speak_stream, args=(stalled(),))
    th.start()
    time.sleep(0.4)
    t = time.monotonic()
    tts.stop()
    th.join(timeout=1)
    assert not th.is_alive()
    assert time.monotonic() - t < 0.15


def test_reusable_after_stop():
    sink = FakeSink(realtime=False)
    tts = FakeTTS(sink)
    tts.stop()
    tts.speak_stream(iter(["Hi there."]))
    assert len(sink.chunks) == 1


@pytest.fixture(scope="module")
def piper_tts():
    from core.config import resolve
    if not resolve("models/piper/en_US-lessac-medium.onnx").exists():
        pytest.skip("piper voice missing")
    from voice.tts import PiperTTS
    return PiperTTS({"voice": {"tts": {"speed": 1.0}}}, sink=FakeSink(realtime=False))


def test_piper_smoke_wav(tmp_path, piper_tts):
    sink = WavSink(tmp_path / "out.wav")
    piper_tts.sink = sink
    piper_tts.speak_stream(iter(["Port 80 is open on 172.30.0.11. ", "Apache 2.4.41 is running."]))
    sink.close()
    with wave.open(str(tmp_path / "out.wav")) as w:
        dur = w.getnframes() / w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    assert dur > 2.0
    assert np.abs(data).max() > 1000
