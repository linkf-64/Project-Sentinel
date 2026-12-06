
## TTS (voice/tts.py, voice/text_clean.py, voice/audio_out.py)

- `PiperTTS(cfg, sink=None)` implements the `TTS` protocol: `speak_stream(chunks)` blocks until audio finishes; `stop()` silences within ~100 ms and makes `speak_stream` return; `is_speaking` property. `make_tts(cfg)` picks Piper or Kokoro (`voice.tts.engine`).
- Pipeline: `SentenceSplitter` (token stream -> speakable sentences) -> synthesis thread -> playback thread. Sentence N+1 is synthesized while N plays.
- Text cleaning strips markdown, drops fenced code (says "I've put the command on screen." once), speaks CIDR as "slash", and never splits on IPs, versions, paths, URLs, e.g./i.e./vs., or CVE ids. Unpunctuated text flushes at a clause boundary after ~200 chars.
- Sinks (`voice/audio_out.py`): `SoundDeviceSink`, `FakeSink` (tests), `WavSink` (file).
- Optional config keys: `voice.tts.piper_dir` (default `models/piper`), `voice.tts.kokoro_dir` (`models/kokoro`), `voice.tts.output_device` (default system).
- `voice/turns.py`: `speak_turn(tts, turn)` runs one agent turn in a worker thread and speaks its text as it streams;
  `make_barge_in(...)` is the barge-in rule; `text_bridge()` turns on_text calls into a TTS chunk iterator.
  The text CLI (`--speak`), the voice CLI (`voice_loop.py`) and the GUI (`gui/voice_mode.py`) all use them.
- Demo: `uv run python scripts/tts_demo.py [--stop-after 2] [--wav out.wav]`. Tests: `uv run pytest tests/voice_out`.

# Voice input (STT / VAD / PTT)

Modules: `stt.py` (WhisperSTT), `vad.py` (Silero ONNX, no torch, `Endpointer`),
`audio_in.py` (MicStream + 300 ms RingBuffer), `ptt.py` (socket + CLI), `listener.py`.

```python
L = Listener(cfg, stt=WhisperSTT(cfg), on_kill=tts.stop, on_speech_start=tts.stop)
for audio in L.utterances():      # np.float32, 16 kHz
    text = L.last_text            # already transcribed when stt= is given
```
`L.speech_started` (threading.Event) is set when the user starts speaking or presses PTT;
clear it yourself after handling. Activation `push_to_talk` = PTT only; any other value
(`wakeword`, `both`, `always`) = always-on VAD stand-in (PTT socket also active).
Use headphones or the TTS will trigger the VAD (no echo cancellation yet).

## Push-to-talk on KDE Wayland
The app creates `$XDG_RUNTIME_DIR/sentinel.sock` (mode 0600). Bind a shortcut to
`uv run --project <path-to-sentinel> python -m voice.ptt toggle`:
System Settings -> Keyboard -> Shortcuts -> Add New -> Command or Script ->
command above -> assign e.g. Ctrl+Alt+Space. Add a second one with `kill` for the kill switch.
Commands: `toggle | start | stop | kill | ping`. For hold-to-talk, bind `start` to press and
`stop` to release is not possible in KDE; use toggle. Terminal fallback: `PTTServer.start_terminal()`
(Enter toggles).

## Optional config keys (defaults in code)
voice.stt.beam_size (1), voice.stt.cpu_threads (8), voice.stt.initial_prompt,
voice.vad.min_speech_ms (160), voice.ptt_socket (path).

## Benchmarks (Core Ultra 7 155H, int8, cpu_threads=8, ~5 s clip, warm)
base.en 0.4 s, small.en 1.1-1.4 s, distil-small.en 0.9 s (worse on "Kerberoasting"). Cached model load ~1 s.
