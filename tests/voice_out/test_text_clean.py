import pytest

from voice.text_clean import CODE_NOTICE, SentenceSplitter, clean_for_speech, split_stream, split_text


@pytest.mark.parametrize("text", [
    "Host 172.30.0.11 is up and has port 80 open.",
    "It runs Apache 2.4.41 on Ubuntu.",
    "The load was 3.14 percent of capacity.",
    "Scan 172.30.0.0/24 for live hosts.",
    "Read /etc/passwd and /var/www/html/index.php next.",
    "Visit http://172.30.0.11:8080/dvwa/login.php for the page.",
    "Use a tool, e.g. nmap or nikto, to check.",
    "That is, i.e. the default config, vulnerable.",
    "It supports ssh, http, etc. and more services.",
    "Compare nmap vs. masscan for speed.",
    "This matches CVE-2021-41773 exactly.",
])
def test_no_split(text):
    out = split_text(text)
    assert len(out) == 1, out


def test_basic_split():
    out = split_text("First one. Second one! Third? Fourth.")
    assert out == ["First one.", "Second one!", "Third?", "Fourth."]


def test_split_after_version_and_ip():
    out = split_text("Found Apache 2.4.41. Next, host 172.30.0.11. Done.")
    assert out == ["Found Apache 2.4.41.", "Next, host 172.30.0.11.", "Done."]


def test_etc_at_sentence_end():
    assert len(split_text("Try nmap, nikto, etc. Then report.")) == 2


def test_long_text_clause_flush():
    text = ("the scan shows many services running on the target " * 5 + ", and then "
            + "more findings about the target host appear here " * 3 + "without end")
    out = split_text(text)
    assert len(out) >= 2
    assert all(len(s) < 400 for s in out)


def test_long_flush_happens_while_streaming():
    sp = SentenceSplitter()
    got = []
    text = "word " * 45 + "and, then more words " + "word " * 10
    for ch in text:
        got += sp.feed(ch)
    assert got, "clause flush should emit before end of stream"


def test_markdown_stripping():
    md = "## Results\n\n**Bold** and `code` and [the link](http://x.io/a).\n- item one\n* item two\n"
    out = split_text(md)
    assert out == ["Results", "Bold and code and the link.", "item one", "item two"]


def test_table():
    t = "| Port | Service |\n|---|---|\n| 80 | http |\n"
    out = split_text(t)
    assert out == ["Port, Service", "80, http"]


def test_cidr_and_ports_spoken():
    assert "slash 24" in clean_for_speech("Scan 172.30.0.0/24 now")
    assert clean_for_speech("80/tcp open") == "80 tcp open"


def test_code_fence_dropped_with_single_notice():
    text = "Run this:\n```bash\nnmap -sV 10.0.0.1. foo\n```\nThen this:\n```\nls\n```\nDone."
    out = split_text(text)
    assert out.count(CODE_NOTICE) == 1
    assert not any("nmap" in s or "ls" == s for s in out)
    assert out[0] == "Run this:" and out[-1] == "Done."


@pytest.mark.parametrize("text", [
    "Hello world. The host 172.30.0.11 runs Apache 2.4.41, e.g. the stock build. Done!\n\nNext **para** here.",
    "Intro:\n```bash\nnmap -sV 1.2.3.4\n```\nAfter the code. More text? Yes.",
    "- a list item\n- another item\n1. numbered one\n2. numbered two\nEnd.",
])
def test_streaming_equals_batch(text):
    batch = split_text(text)
    for size in (1, 2, 3, 7):
        toks = [text[i:i + size] for i in range(0, len(text), size)]
        assert list(split_stream(toks)) == batch, size


def test_emits_sentence_before_stream_ends():
    sp = SentenceSplitter()
    assert sp.feed("Hello there") == []
    assert sp.feed(".") == []          # undecided until whitespace
    assert sp.feed(" Next") == ["Hello there."]


# ---------------------------------------------------------------- first clause early (S6)
def _feed_words(sp, text):
    out = []
    for w in text.split(" "):
        out += sp.feed(w + " ")
    return out


def test_long_first_sentence_spoken_from_first_clause():
    sp = SentenceSplitter()
    text = "A reverse shell is a connection from the target back to you, so your listener gets a shell."
    out = _feed_words(sp, text) + sp.flush()
    assert out[0] == "A reverse shell is a connection from the target back to you,"
    assert out[1].startswith("so your listener")


def test_short_first_sentence_and_later_sentences_not_split():
    sp = SentenceSplitter()
    text = "SMB uses port 445, mostly. Later sentences stay whole, even with commas, until they end."
    out = _feed_words(sp, text) + sp.flush()
    assert out[0] == "SMB uses port 445, mostly."
    assert out[1] == "Later sentences stay whole, even with commas, until they end."


def test_first_clause_split_can_be_off():
    sp = SentenceSplitter(first_clause_min=0)
    text = "A reverse shell is a connection from the target back to you, so your listener gets a shell."
    assert (_feed_words(sp, text) + sp.flush()) == [text]
