# Sentinel Phase 0: Hardware Report and Model Recommendation

Generated 2026-11-18. Detection was read-only. Nothing was installed or downloaded.
Items marked (unverified) came from aggregator pages or search snippets, not primary sources.

## 1. Hardware summary

| Item | Value |
|---|---|
| CPU | Intel Core Ultra 7 155H (Meteor Lake), 16 cores / 22 threads, AVX2, AVX-VNNI, FMA. No AVX-512. |
| GPU | Intel Arc Graphics (MTL iGPU, PCI 8086:7d55), integrated, no dedicated VRAM (shares system RAM). Vulkan 1.4 via Mesa 26.2.6 (`vulkan-intel`). No NVIDIA or AMD GPU. |
| RAM | 15 GiB total (about 7.9 GiB available at detection time), 15 GiB swap |
| Disk | /home on NVMe, 473 GB total, 431 GB free |
| OS / kernel | CachyOS, Linux 7.3.4-1-cachyos |
| Audio | Intel SOF HDA DSP (`sof-hda-dsp`): analog capture, DMIC, analog and HDMI playback. PipeWire 1.6.11 with pipewire-pulse (pactl works) |
| Python | System python3 is 3.14.10. python311 and python313 are in the repos. pipx is not installed. |
| Installed | mesa, vulkan-intel, vulkan-tools, intel-media-driver, pipewire stack |
| Not installed | uv, docker, podman, ollama, llama.cpp, rocm, cuda, pipx |

## 2. Tier and backend

- **Tier S** (CPU / iGPU only, no dedicated VRAM). The real limit is about 15 GB of shared RAM, and about 8 GB of it is usually free once the desktop is running. Plan for model weights plus KV cache of 7 GB or less. That means 8-9B at Q4 is the ceiling. A 14B model at Q4 (9+ GB) will swap or crowd out the voice stack.
- **Backend: Vulkan** (Mesa ANV) on the Arc iGPU, with CPU as fallback. CUDA and ROCm do not apply. SYCL/oneAPI and OpenVINO exist for Intel but are heavier to set up, so treat them as optional later experiments.
- **Runtime:** Arch ships `ollama-vulkan` (0.40.16) and the llama.cpp Vulkan build is available as well.
  - Ollama: simplest, OpenAI-compatible `/v1`, model library included. Use `ollama-vulkan`.
  - `llama-server` (llama.cpp, Vulkan): better for custom or abliterated GGUFs, with `--jinja` for tool calling.
  - Recommendation: start with Ollama-vulkan and keep llama-server as the alternative. Benchmark both on first run. Meteor Lake iGPU Vulkan token generation is memory-bandwidth bound (LPDDR5, about 100 GB/s) and may be only modestly faster than the CPU. Expect roughly 5-12 tok/s for a 9B Q4 (estimate, unverified).

## 3. LLM candidates

Sizes are approximate. Ollama sizes come from the ollama.com library pages. HF repo ids came from the HF API.

| # | Model | HF repo id | Params / quant / size | License | Tool calling | GGUF / Ollama | Note |
|---|---|---|---|---|---|---|---|
| 1 | Qwen3.5 9B Instruct (base pick) | `Qwen/Qwen3.5-9B`, GGUF: `unsloth/Qwen3.5-9B-GGUF` | 9B, Q4_K_M, about 5.5-6.5 GB | Apache-2.0 | Native, tagged `tools` and `thinking` on Ollama. Strong. | Yes. `ollama run qwen3.5:9b` (6.6-7.6 GB tag) | Released 2026-02-27, the most downloaded (6.5M) in its family. It is multimodal (vision) and has thinking mode, which you should disable for voice latency. |
| 2 | Huihui Qwen3.5 9B abliterated | `mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF` (also `lukey03/Qwen3.5-9B-abliterated-GGUF`) | 9B, Q4_K_M, about 5.5-6.5 GB | Apache-2.0 inherited (verify per repo) | Template inherited, so tool calling should work. Abliteration may degrade it slightly (unverified). | GGUF yes. Ollama via Modelfile or `hf.co/...` pull | Community abliteration of the base for low refusal, 478k downloads, created 2026-03-10. Best match for the "low refusal" requirement. |
| 3 | Qwen3 8B | `Qwen/Qwen3-8B-GGUF`, `unsloth/Qwen3-8B-GGUF` | 8B, Q4_K_M, about 5.0 GB | Apache-2.0 | Native and well tested. Docker's evaluation found Qwen3 8B/14B were the best local tool callers. | Yes. `qwen3:8b` is 5.2 GB | Older and smaller, with a proven track record. Good fallback. |
| 4 | Qwen3 8B abliterated | `mlabonne/Qwen3-8B-abliterated` via `mradermacher/Qwen3-8B-abliterated-GGUF`, `mradermacher/Huihui-Qwen3-8B-abliterated-v2-GGUF` | 8B, Q4_K_M, about 5.0 GB | Apache-2.0 | Good, inherited | GGUF yes | Low-refusal fallback in the lighter, stabler family. |
| 5 | WhiteRabbitNeo 2.5 Qwen2.5-Coder 7B | `WhiteRabbitNeo/WhiteRabbitNeo-2.5-Qwen-2.5-Coder-7B`, GGUF: `mradermacher/WhiteRabbitNeo-2.5-Qwen-2.5-Coder-7B-GGUF` | 7B, Q4_K_M, about 4.7 GB | Apache-2.0 (per HF tag) | Weak or untested. Not trained for function calling, so use the JSON-in-text fallback. | GGUF community only. Not an official Ollama library model. | Security and offensive-focused fine-tune. Official repo last updated Oct 2024, so it is stale (2024-era base). |
| 6 | Llama-3.1-WhiteRabbitNeo-2 8B | `WhiteRabbitNeo/Llama-3.1-WhiteRabbitNeo-2-8B`, GGUF: Nekuromento quants (unverified exact id) | 8B, Q4_K_M, about 4.9 GB | Llama 3.1 community license | Llama 3.1 base has tool tokens, but the fine-tune is untested | Community GGUF | Aug 2024. Only 227 downloads. Dated. |
| 7 | Granite 4 (IBM) | `ibm-granite/granite-4.0-*` (exact id unverified) | 3B (2.1 GB), 7B-A1B hybrid ("tiny-h"), 32B-A9B (too big) | Apache-2.0 | Designed for tool use and RAG, 128K context | Ollama: `granite4:3b` and `:latest`, 2.1 GB | Light, fast option for CPU. Weaker general reasoning and not security-tuned. |
| 8 | LFM2.5-8B-A1B (Liquid AI) | Liquid AI repo (exact id unverified) | 8B total, 1B active MoE, about 5 GB | LFM Open License (verify) | Built for tool calling, released 2026-05-28 (unverified). Needs a current llama.cpp build because the tokenizer was patched. | Official GGUF reportedly exists | MoE with 1B active parameters should be much faster on this iGPU or CPU. Worth benchmarking for voice latency. |

No dedicated 2026 security-tuned model with solid tool calling turned up in the searches. WhiteRabbitNeo is the only well-known pentest fine-tune, and it is stale. Abliterated Qwen plus a pentest system prompt (plus later your own LoRA) is the practical route.

## 4. Recommendation

- **Top pick:** `Qwen3.5-9B` abliterated (Huihui) at Q4_K_M, about 6 GB. Load it through llama-server with `--jinja`, or import it into Ollama. If a quick tool-calling test shows the abliterated build degrades tool calls, use stock `unsloth/Qwen3.5-9B-GGUF` Q4_K_M (Ollama `qwen3.5:9b`) plus the system prompt. Disable thinking for voice use.
- **Fallback:** `Qwen3-8B` Q4_K_M, about 5 GB (`ollama pull qwen3:8b`, or the abliterated GGUF). The smaller memory footprint leaves more room for STT and TTS.
- **Speed option:** also benchmark LFM2.5-8B-A1B. Test speed on this iGPU before committing.
- Keep the LLM client OpenAI-compatible, per CLAUDE.md, so Kimi K2 or another endpoint can replace the model later.
- Per CLAUDE.md, no model download over 10 GB is planned. All picks are under 8 GB. Confirmation is still required before any download.

## 5. Voice stack

| Component | Pick | Version / status |
|---|---|---|
| STT | faster-whisper | 1.2.1 (2025-10-31, still the latest on PyPI). CTranslate2 has no Intel iGPU backend, so it runs on CPU with int8. Use `small.en` or `distil-large-v3` int8 to start. `medium` is the upper bound, and `large-v3` is too slow on CPU for voice. whisper.cpp with Vulkan is an alternative. |
| VAD | Silero VAD (`silero-vad`) | 6.2.3 (2026-09-23) |
| Wake word | openWakeWord | 0.6.0 (2024-02-11). The project is effectively unmaintained. Use the ONNX inference framework, because tflite-runtime is unavailable on newer Python. Custom "Hey Sentinel" needs training with its synthetic-data notebook. Fallback: push-to-talk. |
| TTS (primary) | Piper | The original rhasspy/piper is archived (Oct 2025, MIT). Development moved to **OHF-Voice/piper1-gpl** (GPL-3.0), v1.8.0, AUR `piper-tts` 1.8.0-1. Note the GPL license. |
| TTS (optional) | Kokoro | `kokoro` 0.9.4 (2025-04-05), requires Python <3.13 and >=3.10. Alternatively `kokoro-onnx`. Use it for higher quality. |

Python must be pinned to **3.12** (or 3.11) in the uv project. System Python 3.14 breaks Kokoro and probably other audio and ML wheels.

## 6. Install list (needs your approval, nothing has been installed)

| Package | Source | Purpose |
|---|---|---|
| `uv` | pacman (extra, 0.13.8) | Environments. Run `uv python install 3.12` or use `python312` |
| `ollama-vulkan` | pacman (extra, 0.40.16) | LLM runtime on the Intel iGPU. Do not install plain `ollama` (CPU) as well. |
| `llama.cpp-vulkan` | pacman or AUR (name to confirm; the `pacman -Si` check did not return it) | Alternative runtime for custom GGUFs |
| `podman` (6.2.0) or `docker` (29.9.3) | pacman | Kali tool container. Podman is rootless and easier on security. Docker needs the `docker` group and service. |
| `piper-tts` | AUR (1.8.0-1), or `pip install piper-tts` in the uv env | TTS |
| `portaudio`, `libsndfile`, `ffmpeg` | pacman | Audio I/O for sounddevice and similar libraries (check which are already present) |
| `python-pipx` | pacman, optional | Not needed if you use uv |
| PyPI (inside uv env) | | `faster-whisper`, `silero-vad`, `openwakeword`, `kokoro` (optional), `sounddevice`, `openai`, `chromadb` or `lancedb`, `pytest` |

Sudo is needed for pacman, with `sudo -A`.

## 7. Risks

1. **Memory.** 15 GB shared between OS, iGPU, LLM, Whisper, TTS and Chroma/Lance. With the desktop running, about 8 GB is free. The model plus KV cache must stay at 7 GB or less. Limit the context to 4-8K and avoid 256K contexts. Add zram or rely on the existing 15 GB swap, but swapping will hurt latency.
2. **iGPU performance and Vulkan.** Ollama Vulkan support may need `OLLAMA_VULKAN=1` or a recent version. Verify with `ollama ps`, which should show GPU. If Vulkan is slower or unstable on Mesa ANV, fall back to CPU (AVX2 + VNNI is decent). Expect end-to-end voice latency of several seconds on a 9B model. A 3-4B or MoE model may feel more conversational.
3. **Abliterated models.** They may have worse tool-calling JSON and slightly lower quality. Test with the real tool schemas. Qwen3.5 thinking mode can emit long reasoning, which must be disabled for voice.
4. **Python 3.14 system default.** Pin 3.12 via uv. Several audio and ML wheels are not available for 3.14.
5. **Wake word.** openWakeWord is stale and custom-word training is manual. Ship push-to-talk first.
6. **Audio.** PipeWire works and ALSA sees the SOF DMIC. Laptop DMIC quality, echo and barge-in over speakers are weak, so a headset is recommended. Check that SOF firmware exposes the mic through PipeWire (`pactl list sources`) before building on it.
7. **Licenses.** Piper (GPL-3.0) is fine for local use but note it if you ever distribute Sentinel. Llama-based WhiteRabbitNeo models carry the Llama community license.
8. **Research gaps.** Exact HF ids for Granite 4 and LFM2.5, plus the 7-9B generation of Qwen after 3.5 (if any, as of Nov 2026), were not confirmed. Re-check HF "trending" before downloading.
