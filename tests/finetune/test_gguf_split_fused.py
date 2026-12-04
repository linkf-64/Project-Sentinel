import numpy as np
import pytest

gguf = pytest.importorskip("gguf", reason="needs the finetune group: uv sync --group finetune")

from finetune.gguf_split_fused import split_file  # noqa: E402


def _write_fused(path, inner=8, rank=4, cols=16):
    w = gguf.GGUFWriter(path, arch="qwen35")
    w.add_uint32("qwen35.ssm.inner_size", inner)
    w.add_uint32("qwen35.ssm.time_step_rank", rank)
    w.add_string("general.name", "tiny")
    qkv = np.arange(2 * inner * cols, dtype=np.float32).reshape(2 * inner, cols)
    gate = -np.arange(inner * cols, dtype=np.float32).reshape(inner, cols) - 1
    beta = np.full((rank, cols), 3.0, dtype=np.float32)
    alpha = np.full((rank, cols), 7.0, dtype=np.float32)
    w.add_tensor("blk.0.attn_qkv_gate.weight", np.vstack([qkv, gate]))
    w.add_tensor("blk.0.ssm_beta_alpha.weight", np.vstack([beta, alpha]))
    w.add_tensor("blk.0.ffn_up.weight", np.ones((4, cols), dtype=np.float32))
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()
    return qkv, gate, beta, alpha


def test_split_is_lossless(tmp_path):
    src, dst = tmp_path / "fused.gguf", tmp_path / "split.gguf"
    qkv, gate, beta, alpha = _write_fused(src)

    assert split_file(src, dst, log=lambda *_: None) == 2

    r = gguf.GGUFReader(dst)
    t = {x.name: np.array(x.data) for x in r.tensors}
    assert set(t) == {
        "blk.0.attn_qkv.weight", "blk.0.attn_gate.weight",
        "blk.0.ssm_beta.weight", "blk.0.ssm_alpha.weight", "blk.0.ffn_up.weight",
    }
    np.testing.assert_array_equal(t["blk.0.attn_qkv.weight"], qkv)
    np.testing.assert_array_equal(t["blk.0.attn_gate.weight"], gate)
    np.testing.assert_array_equal(t["blk.0.ssm_beta.weight"], beta)
    np.testing.assert_array_equal(t["blk.0.ssm_alpha.weight"], alpha)
    assert r.fields["general.architecture"].contents() == "qwen35"
    assert r.fields["general.name"].contents() == "tiny"
    assert int(r.fields["qwen35.ssm.inner_size"].contents()) == 8
