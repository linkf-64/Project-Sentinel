# Sentinel fine-tuning dataset schema

Format: JSONL. One JSON object per line. One training example per object. UTF-8, `\n` line ends.
The format is the OpenAI chat format, with tool calls.

```json
{"messages": [
  {"role": "system", "content": "You are Sentinel, ..."},
  {"role": "user", "content": "Scan the lab web server."},
  {"role": "assistant", "content": null, "tool_calls": [
    {"id": "call_1", "type": "function",
     "function": {"name": "nmap_scan", "arguments": "{\"target\": \"172.30.0.11\", \"profile\": \"service\"}"}}]},
  {"role": "tool", "tool_call_id": "call_1", "content": "80/tcp open http Apache httpd 2.4.7"},
  {"role": "assistant", "content": "Port 80 is open and runs Apache 2.4.7. Next, fingerprint it with whatweb."}
 ],
 "tools": [ {"type": "function", "function": {"name": "nmap_scan", "description": "...", "parameters": {"type": "object", "properties": {}}}} ]}
```

(The real file has each example on one line.)

## Fields

| Field | Required | Rule |
|---|---|---|
| `messages` | yes | Non-empty list of message objects. |
| `tools` | no | List of tool definitions the model can use in this example. Same shape as the `tools` argument of `/v1/chat/completions`. |
| `_*` (any key that starts with `_`) | no | Metadata. Training ignores it. `convert.py` writes `_source` and `_kind`. Placeholders have `"_placeholder": true`. |

Any other top-level key is an error.

### Messages

| Role | Fields | Rule |
|---|---|---|
| `system` | `content` | Optional. Only as the first message. Non-empty. |
| `user` | `content` | Non-empty string. |
| `assistant` | `content`, `tool_calls` | `content` is a string, or `null` when `tool_calls` is present. The message needs non-empty `content` or `tool_calls`. |
| `tool` | `tool_call_id`, `content` | Reply to one tool call. Non-empty string. |

`tool_calls` is a non-empty list. Each item has:

- `id`: a non-empty string, unique in the example (`call_1`, `call_2`, ...).
- `type`: always `"function"`.
- `function.name`: a tool name.
- `function.arguments`: a **string** that holds a JSON **object**. It is not a nested object.

## Tools that Sentinel uses

Tool names and arguments must match the tools in `tools/` and `memory/tools.py`. `validate` reads the real schemas from those classes, so the list below cannot go out of date.

| Tool | Arguments (required in bold) | Source |
|---|---|---|
| `kali_shell` | **command** | `tools/shell.py` |
| `host_shell` | **command** | `tools/shell.py` |
| `read_file` | **path** | `tools/files.py` |
| `write_file` | **path**, **content**, append | `tools/files.py` |
| `list_dir` | **path** | `tools/files.py` |
| `nmap_scan` | **target**, ports, profile (`quick`, `service`, `full_tcp`, `udp_top`) | `tools/nmap.py` |
| `whatweb` | **target** | `tools/web.py` |
| `ffuf` | **target**, wordlist, match_codes | `tools/web.py` |
| `nikto` | **target**, max_seconds (integer) | `tools/web.py` |
| `searchsploit` | **query** | `tools/exploitdb.py` |
| `search_notes` | **query**, k (integer) | `memory/tools.py` |

If an example has its own `tools` list, the calls in that example must use names from that list. If it has none, the names must come from the table.

## Validation rules

`uv run python -m finetune.convert validate FILE...` checks all of these. Exit code 0 means no errors. Add `--strict` to make warnings fail too.

Errors:

1. Every line is valid JSON and a JSON object. The file has at least one example.
2. Only `messages`, `tools` and `_*` keys at the top level.
3. `messages` is a non-empty list. Every `role` is `system`, `user`, `assistant` or `tool`.
4. A `system` message is only first. `user` content is not empty.
5. An `assistant` message appears only after a `user` message.
6. The last message has the role `assistant`. It may be a tool call without a result (single-step tool-call example).
7. Each tool call has a unique `id`, `type` `"function"`, a known `name`, and `arguments` as a JSON string that decodes to an object.
8. The arguments match the tool schema: all required arguments are present, no unknown arguments, types are right, enum values are allowed.
9. Every tool call gets exactly one `tool` message with the same `tool_call_id`, before the next `user` or `assistant` message. A `tool` message that answers nothing is an error.
10. Each `tool` definition in `tools` is `{"type": "function", "function": {"name", "parameters": {"type": "object", ...}}}`, with unique names.
11. No content is longer than 60000 characters.
12. No secret is found in any content (API keys, AWS keys, private keys, tokens, passwords, URL credentials). See `finetune/secrets.py`.

Warnings:

- `_placeholder` is set. The example is not real training data.
- A tool in `tools` has the same name as a Sentinel tool but a different schema.

## Training rules

- `train.py` makes one sample for each assistant message. The loss covers only that message (text or tool call and the end token). System, user and tool text are context only.
- `arguments` are parsed to objects before the chat template is applied. The template then writes the tool call in the model's own format.
- `chat_template_kwargs` in `config.yaml` (`enable_thinking: false`) match the runtime setting `llm.extra_body.think: false`.
- Put the real Sentinel system prompt (`agent/system_prompt.txt`) in the examples. The converter does this by default. The model then sees the same prompt in training and at runtime.
- Keep the held-out file (`eval.jsonl`) separate. Never train on it.
