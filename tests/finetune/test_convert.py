import json
from pathlib import Path

import pytest

from finetune import convert
from finetune.schema import validate_example, validate_file

FIX = Path(__file__).parent / "fixtures" / "raw"


@pytest.fixture
def examples(ccfg):
    ex, stats = convert.convert_dir(FIX, ccfg, "SYS", "scrub", log=lambda *_: None)
    return ex, stats


def test_parse_markdown_heading_aware_and_fence_aware():
    md = "# A\ntext a\n## B\ntext b\n```py\n# not a heading\n## nor this\n```\n### C\nc"
    secs = convert.parse_markdown(md)
    assert [s.path for s in secs] == [["A"], ["A", "B"], ["A", "B", "C"]]
    assert "## nor this" in secs[1].body() and secs[1].body().count("```") == 2


def test_front_matter_skipped():
    secs = convert.parse_markdown("---\ntitle: x\n---\n# H\nbody")
    assert secs[0].path == ["H"]


def test_extract_commands_prompts_and_comments():
    assert convert.extract_commands("# scan it\nnmap -F 10.0.0.1\n\nls") == [
        ("scan it", "nmap -F 10.0.0.1"),
        ("", "ls"),
    ]
    assert convert.extract_commands("$ whatweb http://a\nWhatWeb report\n$ nmap \\\n  -F 10.0.0.1") == [
        ("", "whatweb http://a"), ("", "nmap -F 10.0.0.1")]


@pytest.mark.parametrize(
    "cmd,name,args",
    [
        (
            "nmap -sV -p 80,443 172.30.0.11",
            "nmap_scan",
            {"target": "172.30.0.11", "ports": "80,443", "profile": "service"},
        ),
        ("nmap -F 172.30.0.11", "nmap_scan", {"target": "172.30.0.11"}),
        ("nmap -p- -sV -T4 172.30.0.11", "nmap_scan", {"target": "172.30.0.11", "profile": "full_tcp"}),
        ("sudo nmap -sU 172.30.0.12", "nmap_scan", {"target": "172.30.0.12", "profile": "udp_top"}),
        ("whatweb http://172.30.0.11", "whatweb", {"target": "http://172.30.0.11"}),
        ("nikto -h http://172.30.0.11", "nikto", {"target": "http://172.30.0.11"}),
        ("searchsploit vsftpd 2.3.4", "searchsploit", {"query": "vsftpd 2.3.4"}),
        (
            "ffuf -u http://x/FUZZ -w /w.txt -mc 200",
            "ffuf",
            {"target": "http://x", "wordlist": "/w.txt", "match_codes": "200"},
        ),
        ("nmap -sC -A 10.0.0.1", "kali_shell", {"command": "nmap -sC -A 10.0.0.1"}),
        ("nmap -sV 10.0.0.1 | grep open", "kali_shell", {"command": "nmap -sV 10.0.0.1 | grep open"}),
        ("hydra -l a -P w ssh://10.0.0.1", "kali_shell", {"command": "hydra -l a -P w ssh://10.0.0.1"}),
    ],
)
def test_map_command(ccfg, cmd, name, args):
    assert convert.map_command(cmd, ccfg) == (name, args)


@pytest.mark.parametrize("cmd", ["cd /tmp", "echo hi", "rm -rf /", "PORT STATE SERVICE", "ls -la", "unbalanced 'quote"])
def test_unmapped_commands_give_none(ccfg, cmd):
    assert convert.map_command(cmd, ccfg) is None


def test_fixture_conversion_is_valid_and_has_both_kinds(examples):
    ex, stats = examples
    assert stats["qa"] >= 3 and stats["tool"] >= 7 and stats["files"] == 1
    for e in ex:
        assert validate_example(e).ok, validate_example(e).errors
    names = {e["messages"][-1]["tool_calls"][0]["function"]["name"] for e in ex if e["_kind"] == "tool"}
    assert {"nmap_scan", "whatweb", "searchsploit", "ffuf", "nikto", "kali_shell"} <= names
    assert all(e["messages"][0] == {"role": "system", "content": "SYS"} for e in ex)


def test_comment_becomes_user_task(examples):
    ex, _ = examples
    assert any(e["messages"][1]["content"] == "Scan the lab web server" for e in ex)


def test_tools_mode_used_vs_all(ccfg):
    md = "# T\n\n## S\n```sh\nwhatweb http://a\n```\n"
    all_ = convert.convert_text(md, "t.md", {**ccfg, "tools_mode": "all"})
    used = convert.convert_text(md, "t.md", {**ccfg, "tools_mode": "used"})
    assert len(all_[0]["tools"]) > 5 and [t["function"]["name"] for t in used[0]["tools"]] == ["whatweb"]


def test_secrets_scrubbed_from_output(examples):
    blob = json.dumps(examples[0])
    for secret in ("AKIAIOSFODNN7EXAMPLE", "S3cr3tP4ssw0rd", "abcd1234efgh5678ijkl"):
        assert secret not in blob
    assert examples[1]["secrets"] == 3


def test_secrets_fail_mode_and_warn_mode(ccfg):
    with pytest.raises(SystemExit):
        convert.convert_dir(FIX, ccfg, None, "fail", log=lambda *_: None)
    ex, _ = convert.convert_dir(FIX, ccfg, None, "warn", log=lambda *_: None)
    assert "AKIAIOSFODNN7EXAMPLE" in json.dumps(ex)   # warn mode leaves data alone
    assert not all(validate_example(e).ok for e in ex)  # ... and validate then rejects it


def test_conversion_is_deterministic(ccfg, tmp_path):
    outs = []
    for i in range(2):
        out = tmp_path / f"o{i}"
        rc = convert.main(
            ["convert", "--input", str(FIX), "--output", str(out / "t.jsonl"), "--eval-output", str(out / "e.jsonl")]
        )
        assert rc == 0
        outs.append(((out / "t.jsonl").read_bytes(), (out / "e.jsonl").read_bytes()))
    assert outs[0] == outs[1]
    for f in ("t.jsonl", "e.jsonl"):
        assert validate_file(tmp_path / "o0" / f)[0].ok


def test_empty_input_folder_fails(tmp_path):
    (tmp_path / "raw").mkdir()
    assert convert.main(["convert", "--input", str(tmp_path / "raw"), "--output", str(tmp_path / "t.jsonl")]) == 1


def test_cli_validate_exit_codes(tmp_path, good_example):
    ok, bad = tmp_path / "ok.jsonl", tmp_path / "bad.jsonl"
    ok.write_text(json.dumps(good_example) + "\n")
    bad.write_text(json.dumps({"messages": []}) + "\n")
    assert convert.main(["validate", str(ok)]) == 0
    assert convert.main(["validate", str(bad)]) == 1
    assert convert.main(["validate", str(tmp_path / "missing.jsonl")]) == 1
    good_example["_placeholder"] = True
    ok.write_text(json.dumps(good_example) + "\n")
    assert convert.main(["validate", str(ok)]) == 0
    assert convert.main(["validate", "--strict", str(ok)]) == 1


def test_long_answer_cut_at_paragraph_without_open_fence(ccfg):
    body = "para one " * 30 + "\n\n```sh\n" + "x\n" * 200 + "```\n\n" + "para two " * 200
    cut = convert._cut(body, 800)
    assert len(cut) <= 800 and cut.count("```") % 2 == 0


def test_cli_split_roundtrip(tmp_path, ccfg, examples):
    src = tmp_path / "all.jsonl"
    convert.write_jsonl(src, examples[0])
    assert convert.main(["split", str(src), "--train", str(tmp_path / "a.jsonl"), "--eval", str(tmp_path / "b.jsonl"),
                         "--val-fraction", "0.2"]) == 0
    n = lambda p: len(p.read_text().splitlines())  # noqa: E731
    assert n(tmp_path / "a.jsonl") + n(tmp_path / "b.jsonl") == len(examples[0]) and n(tmp_path / "b.jsonl") >= 1
