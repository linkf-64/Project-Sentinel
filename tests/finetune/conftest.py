import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def ft():
    from finetune import cfg
    return cfg.load_ft_config()


@pytest.fixture
def ccfg(ft):
    return ft["convert"]


def call(name, args, cid="call_1"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


@pytest.fixture
def good_example():
    return {"messages": [
        {"role": "system", "content": "You are Sentinel."},
        {"role": "user", "content": "scan the web server"},
        {"role": "assistant", "content": None, "tool_calls": [call("nmap_scan", {"target": "172.30.0.11"})]},
        {"role": "tool", "tool_call_id": "call_1", "content": "80/tcp open http"},
        {"role": "assistant", "content": "Port 80 is open."},
    ]}
