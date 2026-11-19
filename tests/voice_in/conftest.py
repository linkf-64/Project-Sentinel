import sys
from pathlib import Path as _P

sys.path.insert(0, str(_P(__file__).resolve().parents[2]))

import copy
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from core.config import load_config

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def pytest_configure(config):
    config.addinivalue_line("markers", "whisper_model: needs the faster-whisper model (downloads on first run)")


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture
def vcfg(cfg):
    c = copy.deepcopy(cfg)
    c["voice"]["activation"] = "always"
    return c


def load_wav(name):
    a, sr = sf.read(FIX / f"{name}.wav", dtype="float32")
    assert sr == 16000
    return a


@pytest.fixture
def wav():
    return load_wav


def padded(clip, lead=1.0, trail=1.5, seed=1):
    rng = np.random.default_rng(seed)
    n = lambda s: rng.normal(0, 0.002, int(s * 16000)).astype(np.float32)
    return np.concatenate([n(lead), clip, n(trail)]).astype(np.float32)


@pytest.fixture
def pad():
    return padded


@pytest.fixture(scope="session")
def stt(cfg):
    from voice.stt import WhisperSTT

    return WhisperSTT(cfg)
