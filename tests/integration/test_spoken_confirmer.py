import queue

from rich.console import Console

from voice.voice_loop import SpokenConfirmer


def make(answer):
    q, said, state = queue.Queue(), [], {"confirming": False}
    q.put(("stale speech from before the prompt", 0.0))
    c = SpokenConfirmer(q, Console(quiet=True), state, timeout_s=0.3)
    c.say = lambda s: (said.append(s), answer is not None and q.put((answer, 1.0)))
    return c, said, state


def test_confirm_word_approves_and_stale_speech_ignored():
    c, said, state = make("Confirm.")
    assert c.confirm("nmap 10.0.0.1 is out of scope") is True
    assert said and not state["confirming"]


def test_other_words_and_silence_cancel():
    assert make("yes do it")[0].confirm("x") is False
    assert make("confirm the scan")[0].confirm("x") is False
    assert make(None)[0].confirm("x") is False
