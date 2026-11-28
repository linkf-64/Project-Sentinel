"""Split fused qwen35 tensors in a GGUF so that older llama.cpp builds (such as the one in Ollama) can load it.

Newer llama.cpp converters write two fused tensors per linear-attention layer:
    blk.N.attn_qkv_gate.weight  = rows of attn_qkv.weight, then rows of attn_gate.weight
    blk.N.ssm_beta_alpha.weight = rows of ssm_beta.weight, then rows of ssm_alpha.weight
Older loaders expect the four split tensors. Quantized rows are independent, so the split is a
lossless byte copy (no re-quantization).

    uv run python -m finetune.gguf_split_fused IN.gguf OUT.gguf
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import gguf
import numpy as np

SPLITS = {
    # fused suffix: ((first part suffix, rows taken from config key), second part suffix)
    "attn_qkv_gate.weight": ("attn_qkv.weight", "attn_gate.weight"),
    "ssm_beta_alpha.weight": ("ssm_beta.weight", "ssm_alpha.weight"),
}


def _second_part_rows(reader: gguf.GGUFReader, arch: str, fused: str) -> int:
    """Rows of the second (gate / alpha) part, from the model metadata."""
    def kv(key: str) -> int:
        f = reader.fields.get(f"{arch}.{key}")
        if f is None:
            raise KeyError(f"metadata key {arch}.{key} is missing")
        return int(f.contents())
    if fused.startswith("attn_qkv_gate"):
        return kv("ssm.inner_size")              # gate = one value per inner channel
    return kv("ssm.time_step_rank")              # alpha = one value per value head


def split_file(src: Path, dst: Path, log=print) -> int:
    reader = gguf.GGUFReader(src)
    arch = reader.fields["general.architecture"].contents()
    writer = gguf.GGUFWriter(dst, arch=arch, endianess=reader.endianess)

    align = reader.fields.get("general.alignment")
    if align is not None:
        writer.data_alignment = int(align.contents())

    for field in reader.fields.values():
        if field.name == "general.architecture" or field.name.startswith("GGUF."):
            continue
        vtype = field.types[0]
        sub = field.types[-1] if vtype == gguf.GGUFValueType.ARRAY else None
        writer.add_key_value(field.name, field.contents(), vtype, sub_type=sub)

    out: list[tuple[str, np.ndarray, gguf.GGMLQuantizationType]] = []
    n_split = 0
    for t in reader.tensors:
        suffix = t.name.split(".", 2)[-1]
        if suffix in SPLITS:
            prefix = t.name[: -len(suffix)]
            first, second = SPLITS[suffix]
            rows = t.data.shape[0]
            n2 = _second_part_rows(reader, arch, suffix)
            if not 0 < n2 < rows:
                raise ValueError(f"{t.name}: cannot take {n2} rows from {rows}")
            out.append((prefix + first, t.data[: rows - n2], t.tensor_type))
            out.append((prefix + second, t.data[rows - n2:], t.tensor_type))
            n_split += 1
        else:
            out.append((t.name, t.data, t.tensor_type))

    for name, data, qtype in out:
        writer.add_tensor_info(name, data.shape, data.dtype, data.nbytes, qtype)

    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_ti_data_to_file()
    for _, data, _ in out:
        writer.write_tensor_data(np.ascontiguousarray(data))
    writer.close()
    log(f"{src.name}: split {n_split} fused tensor(s); {len(reader.tensors)} -> {len(out)} tensors -> {dst}")
    return n_split


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    a = ap.parse_args(argv)
    if a.src.resolve() == a.dst.resolve():
        print("error: dst must differ from src", file=sys.stderr)
        return 2
    split_file(a.src, a.dst)
    return 0


if __name__ == "__main__":
    sys.exit(main())
