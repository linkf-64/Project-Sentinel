import difflib
import re

import numpy as np
import pytest

pytestmark = pytest.mark.whisper_model


def sim(a, b):
    n = lambda s: re.sub(r"[^a-z0-9 ]", "", s.lower())
    return difflib.SequenceMatcher(None, n(a), n(b)).ratio()


@pytest.mark.parametrize("name,expected", [
    ("scan_lab", "scan the lab web server"),
    ("kerberoast", "what did my notes say about kerberoasting"),
    ("stop", "sentinel stop"),
    ("nmap_ip", "run an nmap scan on 192.168.56.10 and check port 80"),
])
def test_transcribe_fixtures(stt, wav, pad, name, expected):
    text = stt.transcribe(pad(wav(name), 0.5, 0.5), 16000)
    assert sim(text, expected) > 0.75, text


def test_resample_from_48k(stt, wav):
    a = wav("scan_lab")
    up = np.repeat(a, 3)  # crude 48 kHz
    assert sim(stt.transcribe(up, 48000), "scan the lab web server") > 0.75


def test_silence_is_empty(stt, wav):
    assert len(stt.transcribe(wav("silence"), 16000).strip(" .")) < 5
