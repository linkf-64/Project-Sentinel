"""fetch_llama_cpp: pinned checksums, and no binary download for direct GGUF outtypes. No network."""
import hashlib
import io
import tarfile

import pytest

from finetune import export


def _tar_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


SRC = _tar_bytes({"llama.cpp-b1/convert_hf_to_gguf.py": b"# converter\n",
                  "llama.cpp-b1/gguf-py/gguf/__init__.py": b"",
                  "llama.cpp-b1/tests/test_x.py": b"skip me"})
BIN = _tar_bytes({"build/bin/llama-quantize": b"\x7fELF fake"})
SHA = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731


def _lc(tmp_path, **kw):
    lc = {"tag": "b1", "dir": str(tmp_path / "lc"), "bin_asset": "llama-{tag}-bin.tar.gz",
          "source_url": "https://example.invalid/src/{tag}.tar.gz",
          "release_url": "https://example.invalid/rel/{tag}/{asset}",
          "source_sha256": SHA(SRC), "bin_sha256": SHA(BIN)}
    lc.update(kw)
    return lc


@pytest.fixture
def fake_download(monkeypatch):
    calls = []

    def dl(url, dest):
        data = BIN if "/rel/" in url else SRC
        dest.write_bytes(data)
        calls.append(url)
        return SHA(data)

    monkeypatch.setattr(export, "_download", dl)
    return calls


def test_direct_outtype_does_not_fetch_binary(tmp_path, fake_download):
    d = export.fetch_llama_cpp(_lc(tmp_path), need_quantize=export.needs_quantize("Q8_0"), log=lambda *_: None)
    assert (d / "convert_hf_to_gguf.py").is_file()
    assert not list(d.rglob("llama-quantize"))
    assert not (d / "tests").exists()
    assert len(fake_download) == 1 and "/src/" in fake_download[0]


def test_quantized_outtype_fetches_verified_binary(tmp_path, fake_download):
    d = export.fetch_llama_cpp(_lc(tmp_path), need_quantize=export.needs_quantize("Q4_K_M"), log=lambda *_: None)
    assert list(d.rglob("llama-quantize"))
    # second call reuses what is there: no new downloads
    export.fetch_llama_cpp(_lc(tmp_path), need_quantize=True, log=lambda *_: None)
    assert len(fake_download) == 2


def test_existing_converter_is_reused(tmp_path, fake_download):
    lc = _lc(tmp_path)
    export.fetch_llama_cpp(lc, need_quantize=False, log=lambda *_: None)
    export.fetch_llama_cpp(lc, need_quantize=True, log=lambda *_: None)
    assert ["/src/" in u for u in fake_download] == [True, False]


@pytest.mark.parametrize("bad", ["source_sha256", "bin_sha256"])
def test_checksum_mismatch_deletes_and_fails(tmp_path, fake_download, bad):
    lc = _lc(tmp_path, **{bad: "0" * 64})
    with pytest.raises(export.ChecksumError, match="mismatch"):
        export.fetch_llama_cpp(lc, need_quantize=True, log=lambda *_: None)
    d = tmp_path / "lc"
    assert not list(d.glob("*.tar.gz"))             # bad download removed
    assert not list(d.rglob("llama-quantize"))      # never extracted


def test_missing_pin_refuses(tmp_path, fake_download):
    with pytest.raises(export.ChecksumError, match="no pinned sha256"):
        export.fetch_llama_cpp(_lc(tmp_path, source_sha256=None), need_quantize=False, log=lambda *_: None)
    assert fake_download == []


def test_needs_quantize():
    assert not export.needs_quantize("Q8_0")
    assert not export.needs_quantize("f16")
    assert export.needs_quantize("Q4_K_M")
