# agent + llm client

- `llm/client.py` `OpenAICompatLLM(cfg)`: streaming OpenAI-compatible client. Yields `{"content"}` deltas, then one
  `{"tool_calls": [{"id","name","arguments": dict}]}`. Strips `<think>` blocks (also across chunk boundaries).
  `cfg["llm"]`: base_url, api_key / api_key_env, model, temperature, max_tokens, timeout_s,
  tool_calling (auto | native | json_fallback), extra_body (e.g. `{"think": false}` for Ollama).
- `agent.quick` ("quick answers" skill): `skills/quick_answers.txt` is added to the system prompt;
  `tool_rounds` caps tool rounds per question; `max_think_chars` restarts a reply that overthinks.
  Text tool calls (`{"tool":..,"arguments":..}`, fenced json, `<tool_call>`) are parsed in `json_fallback`/`auto`
  and are never emitted as content.
- `agent/loop.py` `Agent(llm, tools, cfg, history=None).run(text, on_text, cancel)`: multi-step loop. It only relays
  ToolResult (ok/blocked/needs_confirmation/summary/output); confirmation lives in the tool layer.
- `agent/prompts.py`: system prompt loading and the json_fallback tool block.
- `scripts/bakeoff.py`: model comparison; writes `docs/bakeoff.md` and `docs/bakeoff.json`.

Tests: `uv run pytest tests/agent`.
