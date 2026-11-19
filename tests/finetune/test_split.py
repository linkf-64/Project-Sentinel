import random

import pytest

from finetune.convert import split_examples


def make(n, files=3):
    return [{"messages": [], "_source": f"f{i % files}.md#h{i}"} for i in range(n)]


def test_split_is_deterministic_and_order_independent():
    ex = make(40)
    a = split_examples(ex, 0.25, 7)
    b = split_examples(list(reversed(ex)), 0.25, 7)
    assert [e["_source"] for e in a[1]] and sorted(e["_source"] for e in a[1]) == sorted(e["_source"] for e in b[1])
    assert a == split_examples(ex, 0.25, 7)


def test_split_sizes_partition_and_seed_changes_it():
    ex = make(40)
    tr, ev = split_examples(ex, 0.25, 1)
    assert len(ev) == 10 and len(tr) == 30
    assert not ({e["_source"] for e in tr} & {e["_source"] for e in ev})
    assert {e["_source"] for e in ev} != {e["_source"] for e in split_examples(ex, 0.25, 2)[1]}


def test_at_least_one_heldout_and_one_train():
    tr, ev = split_examples(make(2), 0.01, 0)
    assert len(tr) == 1 and len(ev) == 1
    tr, ev = split_examples(make(1), 0.5, 0)
    assert (len(tr), len(ev)) == (1, 0)
    tr, ev = split_examples(make(5), 0.0, 0)
    assert len(ev) == 0


def test_split_by_file_keeps_files_together():
    ex = make(30, files=5)
    tr, ev = split_examples(ex, 0.4, 3, by="file")
    tf, ef = {e["_source"].split("#")[0] for e in tr}, {e["_source"].split("#")[0] for e in ev}
    assert ef and tf and not (tf & ef)


def test_bad_fraction():
    with pytest.raises(ValueError):
        split_examples(make(3), 1.0, 0)
