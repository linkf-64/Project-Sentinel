import numpy as np

from voice.audio_in import RingBuffer
from voice.vad import Endpointer

SR = 16000


def run(ep, audio, chunk=480):
    evs = []
    for i in range(0, len(audio), chunk):
        for e in ep.process(audio[i:i + chunk]):
            evs.append((i / SR, e))
    return evs


def test_endpoints_with_padding(vcfg, wav, pad):
    clip = wav("scan_lab")
    ep = Endpointer(vcfg)
    evs = run(ep, pad(clip, 1.0, 1.5))
    starts = [t for t, e in evs if e.kind == "start"]
    ends = [(t, e) for t, e in evs if e.kind == "end" and e.audio is not None]
    assert len(starts) == 1 and len(ends) == 1
    assert 0.9 < starts[0] < 1.4
    t_end, e = ends[0]
    # end fires ~700 ms after the clip ends (1.0 + len)
    clip_end = 1.0 + len(clip) / SR
    assert clip_end + 0.5 < t_end < clip_end + 1.2
    dur = len(e.audio) / SR
    assert len(clip) / SR < dur < len(clip) / SR + 0.3 + 0.5  # preroll + kept tail


def test_preroll_not_clipped(vcfg, wav, pad):
    clip = wav("kerberoast")
    ep = Endpointer(vcfg)
    e = [e for _, e in run(ep, pad(clip, 1.0, 1.5)) if e.kind == "end"][0]
    # utterance must contain the whole clip start: some pre-roll before onset
    onset = np.argmax(np.abs(clip) > 0.02)
    assert e.audio is not None
    corr = np.correlate(e.audio[: int(0.6 * SR) + len(clip) // 4], clip[onset:onset + 8000], "valid")
    lead = int(np.argmax(corr))
    assert lead >= int(0.1 * SR)  # >=100 ms of lead-in kept before the first sound


def test_no_speech_in_silence_or_noise(vcfg, wav):
    for name in ("silence", "noise"):
        ep = Endpointer(vcfg)
        assert run(ep, wav(name)) == [], name


def test_two_utterances(vcfg, wav, pad):
    a = np.concatenate([pad(wav("scan_lab"), 0.5, 1.2), pad(wav("stop"), 0.2, 1.2)])
    evs = run(Endpointer(vcfg), a)
    assert sum(1 for _, e in evs if e.kind == "end" and e.audio is not None) == 2


def test_max_length(vcfg, wav):
    vcfg["voice"]["vad"]["max_utterance_s"] = 3
    long = np.tile(wav("nmap_ip"), 2)
    evs = run(Endpointer(vcfg), long)
    assert any(e.reason == "max_length" for _, e in evs if e.kind == "end")


def test_ring_buffer():
    r = RingBuffer(0.3)
    for i in range(100):
        r.push(np.full(480, i, np.float32))
    s = r.snapshot()
    assert len(s) == 4800 and s[-1] == 99
