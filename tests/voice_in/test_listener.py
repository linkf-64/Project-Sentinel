import copy
import threading
import time

import numpy as np

from voice.audio_in import AudioSource
from voice.listener import Listener, is_stop_phrase


class FakeSTT:
    def __init__(self, text):
        self.text = text

    def transcribe(self, a, sr):
        return self.text


def feed(src, audio, chunk=512):
    for i in range(0, len(audio), chunk):
        src.push(audio[i:i + chunk])
    src.push(None)


def test_stop_phrase_matching():
    ph = ["sentinel stop", "stop sentinel"]
    assert is_stop_phrase("Sentinel, stop!", ph)
    assert is_stop_phrase("Okay stop sentinel now", ph)
    assert not is_stop_phrase("scan the lab web server", ph)
    assert not is_stop_phrase("", ph)


def test_vad_mode_yields_and_sets_event(vcfg, wav, pad):
    src = AudioSource()
    called = []
    L = Listener(vcfg, source=src, on_speech_start=lambda: called.append(1), enable_ptt_socket=False)
    threading.Thread(target=feed, args=(src, pad(wav("scan_lab"))), daemon=True).start()
    got = next(L.utterances())
    L.close()
    assert len(got) > 16000 and L.speech_started.is_set() and called


def test_stop_phrase_triggers_kill(vcfg, wav, pad):
    src = AudioSource()
    kills = []
    L = Listener(vcfg, stt=FakeSTT("Sentinel stop."), source=src,
                 on_kill=lambda: kills.append(1), enable_ptt_socket=False)
    audio = np.concatenate([pad(wav("stop")), pad(wav("scan_lab"))])
    threading.Thread(target=feed, args=(src, audio), daemon=True).start()
    out = []

    def run():
        for u in L.utterances():
            out.append(u)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    time.sleep(3)
    L.close()
    t.join(2)
    assert len(kills) == 2  # FakeSTT says stop for every utterance
    assert out == []


def test_ptt_mode(cfg, wav, tmp_path):
    c = copy.deepcopy(cfg)
    c["voice"]["activation"] = "push_to_talk"
    src = AudioSource()
    L = Listener(c, source=src, enable_ptt_socket=False)
    clip = wav("scan_lab")
    got = []
    t = threading.Thread(target=lambda: got.extend(L.utterances()), daemon=True)
    t.start()
    src.push(np.zeros(8000, np.float32))  # idle audio (pre-roll material)
    time.sleep(0.3)
    L.ptt_start()
    time.sleep(0.3)
    for i in range(0, len(clip), 512):
        src.push(clip[i:i + 512])
    time.sleep(0.3)
    L.ptt_stop()
    time.sleep(0.6)
    L.close()
    t.join(2)
    assert len(got) == 1
    assert len(got[0]) >= len(clip) and L.speech_started.is_set()
    assert len(got[0]) <= len(clip) + 8000


def test_listen_loop_reports_error_and_signals_main_loop():
    import queue

    from voice.voice_loop import LISTEN_FAILED, listen_loop

    class Boom:
        last_text = None

        def utterances(self):
            raise RuntimeError("no input device [x]")
            yield  # pragma: no cover

    class Con:
        def __init__(self):
            self.lines = []

        def print(self, *a, **k):
            self.lines.append(str(a[0]))

    q, con = queue.Queue(), Con()
    t = threading.Thread(target=listen_loop, args=(Boom(), q, con), daemon=True)
    t.start()
    t.join(2)
    assert not t.is_alive()
    assert q.get_nowait() is LISTEN_FAILED
    assert any("no input device" in line for line in con.lines)


def test_micstream_resamples_to_16k(vcfg):
    import copy

    from voice.audio_in import MicStream

    c = copy.deepcopy(vcfg)
    c["voice"]["sample_rate"] = 48000
    m = MicStream(c)
    m.push(np.zeros(1536, np.float32))
    assert len(m.read(0.1)) == 512
