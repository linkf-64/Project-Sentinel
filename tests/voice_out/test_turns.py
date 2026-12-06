"""voice.turns: speak_turn and the barge-in rule."""
from voice.turns import make_barge_in, speak_turn


class FakeTTS:
    def __init__(self, speaking=False):
        self.spoken, self.ack, self.is_speaking, self.stopped = [], None, speaking, False

    def speak_stream(self, chunks, ack=False):
        self.ack = ack
        self.spoken.extend(chunks)

    def stop(self):
        self.stopped = True


def test_speak_turn_speaks_chunks_and_returns_result():
    tts, order = FakeTTS(), []
    res = speak_turn(tts, lambda say: (say("a"), say("b"), "reply")[2], ack=True, on_start=lambda: order.append(1))
    assert res == "reply" and tts.spoken == ["a", "b"] and tts.ack is True and order == [1]


def test_speak_turn_returns_none_when_turn_raises(monkeypatch):
    import threading
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    tts = FakeTTS()

    def boom(say):
        say("x")
        raise RuntimeError("llm down")

    assert speak_turn(tts, boom) is None and tts.spoken == ["x"]


def test_barge_in_stops_playback_and_cancels():
    tts, cancelled = FakeTTS(speaking=True), []
    make_barge_in({"voice": {"tts": {}}}, lambda: tts, lambda: False, lambda: cancelled.append(1))()
    assert tts.stopped and cancelled == [1]


def test_barge_in_off_while_confirming_disabled_or_silent():
    cancelled = []
    for cfg, confirming, speaking in (({"voice": {"tts": {"barge_in": False}}}, False, True),
                                      ({"voice": {"tts": {}}}, True, True),
                                      ({"voice": {"tts": {}}}, False, False)):
        tts = FakeTTS(speaking=speaking)
        make_barge_in(cfg, lambda t=tts: t, lambda c=confirming: c, lambda: cancelled.append(1))()
        assert not tts.stopped
    make_barge_in({"voice": {}}, lambda: None, lambda: False, lambda: cancelled.append(1))()  # no TTS loaded
    assert cancelled == []
