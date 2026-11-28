from gui.render import render_html, strip_think_stream


def test_code_block_bold_list_and_escape():
    h = render_html("Hello **world** <b>x</b>\n\n- a\n- `b`\n\n```sh\nnmap -sV 10.0.0.1 <t>\n```\n")
    assert "<b>world</b>" in h and "&lt;b&gt;x&lt;/b&gt;" in h
    assert h.count("<li>") == 2 and "<ul" in h and "</ul>" in h
    assert "<pre" in h and "nmap -sV 10.0.0.1 &lt;t&gt;" in h


def test_unclosed_fence_streaming():
    assert "<pre" in render_html("text\n```\nls -la")


def test_strip_think_stream():
    assert strip_think_stream("<think>hmm</think>Answer") == "Answer"
    assert strip_think_stream("<think>still thinking") == ""
    assert strip_think_stream("plain") == "plain"
