import json

from finetune import filter_public as fp

PS_ANSWER = ("This lab covers SQL injection.\n\n## Solution steps\n\n1. Open the lab.\n"
             "2. Change the category parameter to `' OR 1=1--`.\n3. Observe the extra products.\n")
H1_ANSWER = ("**Vulnerability Class:** xss\n**CWE:** CWE-79\n**Weakness:** XSS - Reflected\n**Severity:** medium\n"
             "**Endpoint Pattern:** /search\n\n**Impact Assessment:**\n" + "An attacker can run script in the victim's "
             "browser session and read the session cookie, then act as that user on the site. " * 2 +
             "\n\n**Remediation:**\nEncode output.\n")


def ps_row(**over):
    row = {"messages": [{"role": "system", "content": "You teach labs."},
                        {"role": "user", "content": over.pop("user", "Solve the SQLi lab.")},
                        {"role": "assistant", "content": over.pop("answer", PS_ANSWER)}],
           "metadata": {"training_source": "portswigger_labs_sft",
                        "lab_url": over.pop("url", "https://portswigger.net/web-security/sql-injection/lab-x")}}
    return row


def h1_row(**over):
    meta = {"training_source": "h1", "quality_score": 13, "is_negative": False, "is_paraphrased": False, "id": 1}
    meta.update(over.pop("meta", {}))
    return {"messages": [{"role": "user", "content": over.pop("user", "Analyze this report.")},
                         {"role": "assistant", "content": over.pop("answer", H1_ANSWER)}], "metadata": meta}


def test_portswigger_checks():
    assert fp.check_portswigger(ps_row(), 3000) is None
    assert fp.check_portswigger(ps_row(url="https://evil.example/lab"), 3000) == "no official PortSwigger lab URL"
    assert fp.check_portswigger(ps_row(answer="Just do it."), 3000) == "no solution steps section"
    assert fp.check_portswigger(ps_row(), 50) == "answer too long"
    assert fp.check_portswigger(ps_row(answer=PS_ANSWER + "4. and then the"), 3000) == "answer looks cut off"


def test_h1_checks():
    assert fp.check_h1(h1_row(), 3000, 13) is None
    assert fp.check_h1(h1_row(meta={"quality_score": 10}), 3000, 13) == "quality score below threshold"
    assert fp.check_h1(h1_row(meta={"is_paraphrased": True}), 3000, 13) == "negative or paraphrased report"
    short = H1_ANSWER.split("**Impact Assessment:**")[0] + "**Impact Assessment:**\nbad.\n\n**Remediation:**\nx.\n"
    assert fp.check_h1(h1_row(answer=short), 3000, 13) == "impact text missing or too short"


def test_secret_is_rejected():
    ans = PS_ANSWER + "\nUse key AKIAABCDEFGHIJKLMNOP to log in.\n"
    assert fp.check_portswigger(ps_row(answer=ans), 3000) == "possible secret"


def test_run_end_to_end(tmp_path):
    src = tmp_path / "train.jsonl"
    rows = [ps_row(), ps_row(), ps_row(user="Other lab"), h1_row(), h1_row(user="Second report"),
            {"messages": [], "metadata": {"training_source": "qwen_cve"}}]
    src.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    out = tmp_path / "out.jsonl"
    rc = fp.main(["--input", str(src), "--output", str(out), "--review", str(tmp_path / "r.md"), "--h1-max", "1"])
    assert rc == 0
    kept = [json.loads(line) for line in out.read_text().splitlines()]
    assert [k["_source"] for k in kept] == ["OffsecCyber/portswigger_labs_sft"] * 2 + ["OffsecCyber/h1"]
    assert all(k["_license"].startswith("Apache-2.0") and "metadata" not in k for k in kept)
    assert kept[0]["_source_url"].startswith("https://portswigger.net/")
    assert (tmp_path / "r.md").read_text().startswith("# Review sample")


def test_missing_input(tmp_path):
    assert fp.main(["--input", str(tmp_path / "nope.jsonl"), "--output", str(tmp_path / "o.jsonl")]) == 1
