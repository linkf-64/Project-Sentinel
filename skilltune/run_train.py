"""Start SkillOpt training with the Sentinel environment registered (run with SkillOpt's venv)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import scripts.train as train  # noqa: E402  (SkillOpt's train script)
from sentinel_env.adapter import SentinelAdapter  # noqa: E402

_orig = train._register_builtins


def _register() -> None:
    _orig()
    train._ENV_REGISTRY["sentinel"] = SentinelAdapter


train._register_builtins = _register

if __name__ == "__main__":
    train.main()
