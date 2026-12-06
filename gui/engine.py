"""Qt-free logic layer for the Sentinel GUI.

Everything here is plain Python and unit-testable. The Qt window (gui/app.py)
only talks to :class:`Engine`. Callbacks (on_text, on_done, on_state, ...) are
called from worker threads; the UI must hand them over to the UI thread.
"""
from __future__ import annotations

import copy
import json
import queue
import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from core.config import load_config, resolve
from gui.voice_mode import VoiceMixin
from llm import ollama

CONFIRM_TIMEOUT_S = 120.0


class EngineBusy(RuntimeError):
    """A turn is already running."""


# ------------------------------------------------------------------ confirmer
class GuiConfirmer:
    """Implements core.interfaces.Confirmer for the GUI.

    confirm() runs in a worker thread. It hands the prompt to the UI through
    the handler and blocks until the UI answers. Only the exact word
    "confirm" (case-insensitive, trimmed, same rule as main.TypedConfirmer)
    approves. Timeout, a closed dialog (answer None), no handler: deny.
    """

    def __init__(self, timeout_s: float = CONFIRM_TIMEOUT_S) -> None:
        self.timeout_s = timeout_s
        self._handler: Callable[[str, Callable[[str | None], None]], None] | None = None
        self._pending: list[tuple[threading.Event, list, Callable]] = []
        self._lock = threading.Lock()
        # on_abort(reply, reason): the request ended without an answer ("timeout" | "cancelled");
        # the UI closes its dialog.
        self.on_abort: Callable[[Callable[[str | None], None], str], None] | None = None

    def set_handler(self, handler: Callable[[str, Callable[[str | None], None]], None] | None) -> None:
        """handler(prompt, reply): call reply(text) from the UI thread; reply(None) = closed/cancelled."""
        self._handler = handler

    def confirm(self, prompt: str) -> bool:
        handler = self._handler
        if handler is None:
            return False
        ev, box = threading.Event(), []

        def reply(answer: str | None) -> None:
            if not ev.is_set():
                box.append(answer)
                ev.set()

        with self._lock:
            self._pending.append((ev, box, reply))
        try:
            handler(prompt, reply)
            if not ev.wait(self.timeout_s):
                self._abort(reply, "timeout")
                return False
        except Exception:  # noqa: BLE001 - a broken UI must deny, never approve
            return False
        finally:
            with self._lock:
                self._pending = [p for p in self._pending if p[0] is not ev]
            ev.set()  # later replies are ignored
        ans = box[0] if box else None
        return isinstance(ans, str) and ans.strip().lower() == "confirm"

    def cancel_pending(self) -> None:
        """Deny every open request (kill switch)."""
        with self._lock:
            pending = list(self._pending)
        for ev, box, reply in pending:
            if not ev.is_set():
                box.append(None)
                ev.set()
                self._abort(reply, "cancelled")

    def _abort(self, reply, reason: str) -> None:
        cb = self.on_abort
        if cb is not None:
            try:
                cb(reply, reason)
            except Exception:  # noqa: BLE001 - a broken UI must not change the answer (deny)
                pass


# ------------------------------------------------------------------ helpers
def _default_session_factory(cfg, confirmer, history, sid):
    from agent.session import Session
    return Session(cfg, confirmer, history, sid)


def format_ts(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def compact_args(raw: Any, limit: int = 160) -> str:
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        d = raw
    if isinstance(d, dict):
        text = ", ".join(f"{k}={v}" for k, v in d.items())
    else:
        text = str(d)
    return text if len(text) <= limit else text[: limit - 1] + "..."


# ------------------------------------------------------------------ engine
class Engine(VoiceMixin):
    def __init__(self, cfg: dict, history=None, session_factory=None, confirmer: GuiConfirmer | None = None,
                 session_id: str | None = None, http_get: Callable[..., Any] | None = None,
                 http_post: Callable[..., Any] | None = None) -> None:
        self.cfg = cfg
        self.confirmer = confirmer or GuiConfirmer()
        self._factory = session_factory or _default_session_factory
        if history is None:
            from memory.history import History
            history = History(cfg=cfg)
        self.history = history
        self._http_get = http_get
        self._http_post = http_post
        self._keep_warm = False
        self._efforts: dict[str, str] = {}  # model -> effort level chosen in this app run
        self._compact_idle = threading.Event()  # cleared while a long chat is being summarized
        self._compact_idle.set()
        self._warm_stop = threading.Event()
        self.on_state: Callable[[str], None] = lambda s: None
        self.on_tool: Callable[[str, str, dict], None] = lambda phase, name, args: None
        self.on_warm: Callable[[str], None] = lambda state: None  # "warming" | "ready" | "failed"
        self.warm_state = "cold"
        self.speak_replies = False
        self.session = None
        self._busy = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self.tools_off: set[str] = set()
        self._index = None
        self._index_lock = threading.Lock()
        self._tts = None
        self._stt = None
        self._listener = None
        self._voice_on = False
        self._voice_q: queue.Queue[str | None] = queue.Queue()
        self._confirming = False
        self._ack_next = False  # the next spoken reply starts with a short pre-made phrase
        self._kali_starting = False
        try:
            self.history.prune_empty(keep=session_id)
        except Exception:  # noqa: BLE001  (cleanup only; never block start)
            pass
        self._build_session(session_id)

    # ---- session management
    def _build_session(self, sid: str | None) -> None:
        prev = self.session.sid if self.session else None
        from agent.effort import apply_effort
        sess = self._factory(apply_effort(self.cfg, self.effort), self.confirmer, self.history, sid)
        if prev and prev != sess.sid:
            try:
                if self.history.is_empty(prev):
                    self.history.delete_session(prev)
            except Exception:  # noqa: BLE001
                pass
        self.session = sess
        self._apply_tools_off()
        agent = getattr(sess, "agent", None)
        if agent is not None and hasattr(agent, "on_tool"):
            agent.on_tool = self._tool_event

    def set_tools_off(self, names) -> None:
        """Tools the user switched off in the GUI. The agent keeps them off when it reloads its tools."""
        self.tools_off = set(names)
        self._apply_tools_off()

    def _apply_tools_off(self) -> None:
        set_disabled = getattr(getattr(self.session, "agent", None), "set_disabled", None)
        if callable(set_disabled):
            set_disabled(self.tools_off)

    def _tool_event(self, phase: str, name: str, args: dict) -> None:
        self._set_state("tool" if phase == "start" else "thinking")
        self.on_tool(phase, name, args)

    def _set_state(self, state: str) -> None:
        try:
            self.on_state(state)
        except Exception:  # noqa: BLE001
            pass

    @property
    def model(self) -> str:
        return self.cfg["llm"]["model"]

    # ---- effort level (low | medium | high), remembered per model for this app run
    @property
    def effort(self) -> str:
        from agent.effort import default_effort
        return self._efforts.get(ollama.norm_model(self.model)) or default_effort(self.cfg)

    def set_effort(self, level: str) -> str:
        """Change the effort level of the current model; the session id and history stay."""
        from agent.effort import LEVELS
        if level not in LEVELS:
            raise ValueError(f"unknown effort level {level!r}; use one of {', '.join(LEVELS)}")
        self._require_idle()
        if level != self.effort:
            self._efforts[ollama.norm_model(self.model)] = level
            self._build_session(self.session_id)
            if self._keep_warm:
                self.warm_llm()  # new skill text: process the new prompt now
        return level

    @property
    def session_id(self) -> str:
        return self.session.sid

    @property
    def busy(self) -> bool:
        return self._busy.is_set()

    def new_session(self) -> str:
        self._require_idle()
        self._build_session(None)
        return self.session_id

    def open_session(self, sid: str) -> str:
        self._require_idle()
        self._build_session(sid)
        return self.session_id

    def ensure_kali(self, on_status: Callable[[str], None], on_done: Callable[[bool, str], None]) -> None:
        """Start the Kali box (and lab) in a background thread; report through the callbacks."""
        if self._kali_starting:
            return
        self._kali_starting = True
        cfg = self.cfg

        def work() -> None:
            from tools.kali_box import ensure_kali
            try:
                ok, msg = ensure_kali(cfg, on_status)
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"Could not start the Kali box: {type(e).__name__}: {e}"
            finally:
                self._kali_starting = False
            on_done(ok, msg)

        threading.Thread(target=work, daemon=True, name="sentinel-kali-start").start()

    def vm_started_by_app(self) -> bool:
        """True if this app booted the Kali VM (then it may offer to shut it down when Kali mode ends)."""
        from tools.kali_box import backend, started_here
        return backend(self.cfg) == "vm" and started_here(self.cfg)

    def shutdown_vm(self, on_done: Callable[[bool, str], None] = lambda ok, msg: None) -> None:
        cfg = self.cfg

        def work() -> None:
            from tools.kali_box import shutdown_vm
            try:
                ok, msg = shutdown_vm(cfg)
            except Exception as e:  # noqa: BLE001
                ok, msg = False, f"Could not shut down the VM: {type(e).__name__}: {e}"
            on_done(ok, msg)

        threading.Thread(target=work, daemon=True, name="sentinel-vm-shutdown").start()

    def rename_session(self, sid: str, title: str) -> str:
        """Rename a chat. Returns the stored title (trimmed, max 120 characters)."""
        t = " ".join((title or "").split())[:120]
        if not t:
            raise ValueError("the name cannot be empty")
        if not self.history.rename_session(sid, t):
            raise ValueError("this chat does not exist")
        return t

    def delete_sessions(self, sids: list[str]) -> str:
        """Delete several chats. When the open chat is one of them, a new empty chat opens. Returns the open id."""
        self._require_idle()
        cur = self.session_id
        for sid in sids:
            self.history.delete_session(sid)
        if cur in sids:
            self._build_session(None)
        return self.session_id

    def delete_session(self, sid: str) -> str:
        """Delete a chat. When it is the open chat, a new empty chat opens. Returns the open session id."""
        return self.delete_sessions([sid])

    # ---- model choices (llm.choices in config.yaml)
    def model_choices(self, installed: list[str] | None = None) -> list[dict]:
        """The app's model list: [{label, name, allowed (in the current mode), installed}]."""
        return ollama.model_choices(self.cfg, self.mode, installed)

    def allowed_models(self, mode: str | None = None) -> list[str] | None:
        """Model names allowed in `mode`, or None when there is no llm.choices list (all allowed)."""
        return ollama.allowed_models(self.cfg, mode or self.mode)

    def model_label(self, name: str | None = None) -> str:
        return ollama.model_label(self.cfg, name or self.model)

    def set_model(self, name: str) -> str:
        """Rebuild the Session/LLM for `name`; the session id and its history stay."""
        self._require_idle()
        allowed = self.allowed_models()
        if allowed is not None and name not in allowed:
            raise ValueError(f"{self.model_label(name)} does not work in {self.mode} mode; "
                             f"use {', '.join(self.model_label(n) for n in allowed)}")
        cfg = copy.deepcopy(self.cfg)
        old = self.model
        cfg["llm"]["model"] = name
        sid = self.session_id
        self.cfg = cfg
        self._build_session(sid)
        if self._keep_warm and ollama.norm_model(old) != ollama.norm_model(name):
            self.warm_llm(unload=old)  # free the old model's memory, load the new one now
        return name

    @property
    def mode(self) -> str:
        return self.cfg["agent"].get("mode") or "kali"

    @property
    def locked_mode(self) -> str | None:
        """agent.lock_mode: this machine runs Sentinel in one mode only (the Kali VM: "kali")."""
        return self.cfg["agent"].get("lock_mode") or None

    def set_mode(self, name: str) -> str:
        """Switch agent mode (regular | kali): new system prompt and tool set; the session id and history stay."""
        from agent.prompts import MODES
        if name not in MODES:
            raise ValueError(f"unknown mode {name!r}")
        if self.locked_mode and name != self.locked_mode:
            raise ValueError(f"this machine runs Sentinel in {self.locked_mode} mode only (agent.lock_mode)")
        self._require_idle()
        cfg = copy.deepcopy(self.cfg)
        cfg["agent"]["mode"] = name
        allowed = self.allowed_models(name)
        old = self.model
        if allowed and cfg["llm"]["model"] not in allowed:  # e.g. Kali mode: only Sentinel Heretic
            cfg["llm"]["model"] = allowed[0]
        sid = self.session_id
        self.cfg = cfg
        self._build_session(sid)
        if self._keep_warm:  # new system prompt and tools (and maybe a new model): process them now
            self.warm_llm(unload=old if ollama.norm_model(old) != ollama.norm_model(self.model) else None)
        return name

    def _require_idle(self) -> None:
        if self._busy.is_set():
            raise EngineBusy("a turn is running; stop it first")

    # ---- listing / search
    def list_sessions(self, limit: int = 200) -> list[dict]:
        cur = self.session_id if self.session else None
        out = []
        for s in self.history.list_sessions(limit=limit):
            if s["n"] == 0 and s["id"] != cur:
                continue
            out.append(self._row(s))
        return out

    @staticmethod
    def _row(s: dict, snippet: str | None = None) -> dict:
        return {"id": s["id"], "title": s.get("title") or "(new chat)", "created_at": s["created_at"],
                "date": format_ts(s["created_at"]), "n": s.get("n", 0), "snippet": snippet}

    def search_sessions(self, query: str, limit: int = 200) -> list[dict]:
        q = (query or "").strip()
        if not q:
            return self.list_sessions(limit)
        everything = {s["id"]: s for s in self.history.list_sessions(limit=5000) if s["n"] > 0}
        found: dict[str, str | None] = {}
        ql = q.lower()
        for sid, s in everything.items():
            if ql in (s.get("title") or "").lower():
                found[sid] = None
        for hit in self.history.search(q, limit=100):
            sid = hit.get("session_id")
            if sid in everything and hit.get("role") in ("user", "assistant"):
                snippet = _snippet(hit.get("content") or "", q)
                if found.get(sid) is None:
                    found[sid] = snippet
            elif sid in everything:
                found.setdefault(sid, None)
        rows = [self._row(everything[sid], snip) for sid, snip in found.items()]
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        return rows[:limit]

    def load_messages(self, sid: str) -> list[dict]:
        """Display list: {"role": user|assistant|tool, "text": str}. System and tool results are skipped."""
        out: list[dict] = []
        for m in self.history.load(sid):
            role, content = m.get("role"), m.get("content") or ""
            if role == "user":
                if content.startswith(("[system note]", "Tool result for ")):
                    continue
                out.append({"role": "user", "text": content})
            elif role == "assistant":
                if content.strip():
                    out.append({"role": "assistant", "text": content})
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    out.append({"role": "tool", "text": f"{fn.get('name', '?')}({compact_args(fn.get('arguments'))})"})
        return out

    # ---- turns
    def send(self, text: str, on_text: Callable[[str], None], on_done: Callable[[str | None], None]) -> None:
        """Run one agent turn in a worker thread. on_done(reply) is always called (reply None on crash)."""
        if self._busy.is_set():
            raise EngineBusy("a turn is already running")
        self._busy.set()
        self._idle.clear()
        sess = self.session
        sess.cancel.clear()  # here, not in turn(): a Stop pressed during the summary wait must still count
        threading.Thread(target=self._run_turn, args=(sess, text, on_text, on_done),
                         daemon=True, name="sentinel-turn").start()

    def _run_turn(self, sess, text, on_text, on_done) -> None:
        self._compact_idle.wait(120)  # a summary of the last turns may still run (usually done by now)
        reply: str | None = None
        if sess.cancel.is_set():  # stopped before the question started
            self._set_state("listening" if self._voice_on else "idle")
            try:
                on_done("")  # before _busy/_idle: the next turn must queue its events after this one
            except Exception:  # noqa: BLE001
                pass
            self._busy.clear()
            self._idle.set()
            return
        tts = self._tts if self.speak_replies else None
        ack, self._ack_next = self._ack_next, False
        self._set_state("thinking")
        try:
            if tts is None:
                reply = sess.turn(text, on_text, keep_cancel=True)
            else:
                from voice.turns import speak_turn
                reply = speak_turn(tts, lambda say: sess.turn(text, lambda c: (on_text(c), say(c)), keep_cancel=True),
                                   ack=ack, on_start=lambda: self._set_state("speaking"))
        except Exception as e:  # noqa: BLE001 - never crash the UI
            reply = None
            try:
                on_text(f"\n[error] {type(e).__name__}: {e}")
            except Exception:  # noqa: BLE001
                pass
        finally:
            self._set_state("listening" if self._voice_on else "idle")
            try:
                on_done(reply)  # first: a voice question that wakes on _idle must queue after this event
            except Exception:  # noqa: BLE001
                pass
            self._busy.clear()
            self._idle.set()
            if reply is not None:
                self._compact_later(sess)

    def _compact_later(self, sess) -> None:
        """Long chat: summarize the older turns in the background, then warm up the new prompt,
        so the next question stays fast and fits the model's context (agent.compact)."""
        c = self.cfg["agent"].get("compact") or {}
        agent = getattr(sess, "agent", None)
        if not c.get("enabled", True) or not hasattr(agent, "compact"):
            return
        limit, keep = int(c.get("max_history_chars", 6000)), int(c.get("keep_turns", 2))
        if agent.history_chars() <= limit:
            return
        self._compact_idle.clear()

        def work() -> None:
            try:
                if agent.compact(limit, keep) and self._keep_warm and sess is self.session:
                    self.warm_llm(wait=True)
            except Exception:  # noqa: BLE001  (a failed summary keeps the full history)
                pass
            finally:
                self._compact_idle.set()

        threading.Thread(target=work, daemon=True, name="sentinel-compact").start()

    def stop(self) -> None:
        """Kill switch: abort generation, running tool, speech and any open confirmation."""
        self.confirmer.cancel_pending()
        if self.session is not None:
            self.session.stop()  # cancel first: the turn thread must not queue a new sentence for the TTS
        self._stop_tts()

    def _stop_tts(self) -> None:
        if self._tts is not None:
            try:
                self._tts.stop()
            except Exception:  # noqa: BLE001
                pass

    # ---- notes
    def _notes(self):
        with self._index_lock:
            if self._index is None:
                from memory.rag import NotesIndex
                self._index = NotesIndex(self.cfg)
            return self._index

    def search_notes(self, query: str, k: int | None = None) -> list[dict]:
        idx = self._notes()
        if not query.strip() or idx.count() == 0:
            return []
        return [{"citation": h.citation, "score": h.score, "snippet": h.snippet.strip(), "path": h.path}
                for h in idx.search(query, k)]

    def reindex_notes(self, full: bool = False) -> dict:
        return self._notes().reindex(full=full)

    # ---- audit / scope
    def audit_path(self) -> Path:
        return resolve((self.cfg.get("tools") or {}).get("audit_log") or "logs/audit.jsonl")

    def audit_entries(self) -> list[dict]:
        """Rows for a table, newest last. Keys: n, time, tool, target, status, risk, scope, raw."""
        from tools import audit as av
        entries, _bad = av.load_entries(self.audit_path())
        rows = []
        for e in entries:
            args = e.get("args", {})
            target = av.short_args(args, 120) if args else str(e.get("command") or "")
            rows.append({"n": e["_n"], "time": av.local_time(e.get("timestamp")), "tool": str(e.get("tool", "-")),
                         "target": target, "status": av.status(e), "risk": str(e.get("risk", "-")),
                         "scope": str(e.get("scope_decision") or "-"), "raw": e})
        return rows

    def scope_path(self) -> Path:
        return resolve(self.cfg["tools"]["scope_file"])

    def scope_text(self) -> str:
        try:
            return self.scope_path().read_text(encoding="utf-8")
        except OSError as e:
            return f"Cannot read scope file: {e}"

    # ---- keep the model loaded (Ollama), so the first reply does not wait for a model load
    def _prefill_body(self) -> dict | None:
        """A 1-token request with the session's real system prompt and tool schemas. Ollama keeps the
        processed prompt in its cache, so the first real reply skips ~1,700 prompt tokens (~10 s on the iGPU)."""
        agent = getattr(self.session, "agent", None)
        payload = getattr(agent, "request_messages", None)
        if agent is None or payload is None:
            return None
        c = getattr(agent, "cfg", None) or self.cfg
        # Ollama (llama.cpp) keeps restore points at fixed distances from the END of a prompt (about 4
        # and 1024 tokens back). The placeholder message must be long enough that one of them lands
        # before it; else the next real message (which differs there) cannot reuse the cache. Measured
        # on qwen3.5:9b: "hi" -> 1,028 tokens again (12.3 s); ~1,000 filler words -> 29 tokens (4.4 s).
        n = ollama.prefill_filler_words(c)
        filler = ("ok " * n).strip() or "hi"
        body = {"model": c["llm"]["model"], "messages": [*payload(), {"role": "user", "content": filler}],
                "max_tokens": 1, "stream": False, "temperature": c["llm"].get("temperature", 0.4)}
        schemas = getattr(agent, "schemas", None)
        if schemas and not getattr(agent, "fallback", False):
            body["tools"] = schemas
        body.update(c["llm"].get("extra_body") or {})
        return body

    def warm_llm(self, unload: str | None = None, wait: bool = False, prefill: bool = True) -> None:
        """Ask Ollama to load the current model now and keep it for llm.keep_alive, then process the
        session's system prompt once (see _prefill_body). `unload`: a model to drop from memory first.
        Errors are ignored."""
        import httpx
        post = self._http_post or httpx.post
        cfg = self.cfg  # this model, even if the user switches model before the thread runs
        prefill = self._prefill_body() if prefill and cfg["llm"].get("prefill", True) else None

        def work() -> None:
            report = bool(prefill or unload)  # the 15-min refresh does not flash the status
            if report:
                self._warm_event("warming")
            try:
                ollama.warm(post, cfg, unload=unload, prefill=prefill)
            except Exception:  # noqa: BLE001  (Ollama down or not Ollama: the first reply just loads it)
                if report:
                    self._warm_event("failed")
                return
            if report:
                self._warm_event("ready")

        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True, name="sentinel-warm").start()

    def _warm_event(self, state: str) -> None:
        self.warm_state = state
        try:
            self.on_warm(state)
        except Exception:  # noqa: BLE001
            pass

    def start_keep_warm(self) -> None:
        """Load the model now and refresh it every llm.keep_warm_every_s while the app is open."""
        if self._keep_warm:
            return
        self._keep_warm = True
        every = float(self.cfg["llm"].get("keep_warm_every_s") or 900)

        def loop() -> None:
            self.warm_llm(wait=True)
            while not self._warm_stop.wait(every):
                if not self.busy:  # keep the model loaded only: a prefill would replace the open chat's cache
                    self.warm_llm(wait=True, prefill=False)

        threading.Thread(target=loop, daemon=True, name="sentinel-keep-warm").start()

    def stop_keep_warm(self) -> None:
        self._warm_stop.set()

    def list_models(self) -> tuple[list[str], bool]:
        """(model names, ollama reachable). Falls back to [current model] when Ollama is down."""
        import httpx
        return ollama.list_models(self._http_get or httpx.get, self.cfg)


def _snippet(text: str, query: str, width: int = 110) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    m = re.search(re.escape(query.split()[0]) if query.split() else "", flat, re.I)
    i = max(0, (m.start() if m else 0) - 30)
    s = flat[i:i + width]
    return ("..." if i else "") + s + ("..." if i + width < len(flat) else "")


def create_engine(config_path: str | None = None, model: str | None = None, session_id: str | None = None,
                  mode: str | None = None, effort: str | None = None, keep_warm: bool = True) -> Engine:
    """Engine from config.yaml with the CLI overrides. keep_warm=False: the caller starts it later."""
    cfg = load_config(config_path)
    if effort:
        cfg["agent"].setdefault("effort", {})["default"] = effort
    if model:
        cfg["llm"]["model"] = model
    if mode:
        cfg["agent"]["mode"] = mode
    if cfg["agent"].get("lock_mode"):  # e.g. the Kali VM: always Kali mode
        cfg["agent"]["mode"] = cfg["agent"]["lock_mode"]
    m = cfg["agent"].get("mode") or "kali"
    allowed = ollama.allowed_models(cfg, m)
    if allowed and cfg["llm"]["model"] not in allowed:  # e.g. --mode kali: only Sentinel Heretic
        cfg["llm"]["model"] = allowed[0]
    e = Engine(cfg, session_id=session_id)
    if keep_warm and cfg["llm"].get("keep_warm", True):
        e.start_keep_warm()
    return e

