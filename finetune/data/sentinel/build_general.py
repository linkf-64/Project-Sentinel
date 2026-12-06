#!/usr/bin/env python3
"""
General (non-security) examples for Sentinel: greetings, "what can you do?",
simple everyday questions, and a few computer questions answered with
host_shell or list_dir.

Uses the real system prompt and the real tool schemas, so the model learns to
answer small talk briefly while every tool is on offer, and to call a tool
only when one helps.

Run from the project root:
  python3 finetune/data/sentinel/build_general.py
Writes finetune/data/sentinel/general_train.jsonl and general_eval.jsonl
(about a 90/10 split), then validates both with finetune.convert.
"""
from __future__ import annotations

import json
import random
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from finetune import cfg as ftcfg  # noqa: E402
from finetune.convert import load_system_prompt  # noqa: E402
from finetune.schema import sentinel_tools  # noqa: E402

HERE = Path(__file__).resolve().parent

# The tools each training row lists. A fixed set, so the dataset does not change when a tool is added to Sentinel.
TRAIN_TOOLS = ("ffuf", "host_shell", "kali_shell", "list_dir", "nikto", "nmap_scan", "read_file", "search_notes",
               "searchsploit", "whatweb", "write_file")

# (user, reply) or (user, reply, tool_name, args)
GENERAL = [
    # greetings and small talk
    ("Hey Sentinel.", "Hey. Ready when you are. What are we looking at?"),
    ("Good morning.", "Morning. The lab's up and the tools are ready."),
    ("Hi, are you there?", "I'm here. What do you need?"),
    ("Can you hear me okay?", "Loud and clear. Go ahead."),
    ("How are you doing?", "All good and ready to work. What's next?"),
    ("Thanks, that's all for now.", "No problem. I'll be here when you need me."),
    ("Thank you.", "Anytime."),
    ("Goodbye, Sentinel.", "Bye for now."),
    ("Never mind.", "Okay. Just say the word when you need something."),
    ("Sorry, wrong button.", "No worries."),
    # identity and capabilities
    ("Who are you?", "I'm Sentinel, a local voice assistant for penetration testing and CTFs. "
                     "I run tools in the Kali container and answer questions as we go."),
    ("What's your name?", "I'm Sentinel."),
    ("Are you an AI?", "Yes, I'm an AI assistant running locally on this machine."),
    ("What can you do?", "I can scan and fingerprint lab targets, fuzz web paths, look up known issues, "
                         "and search your notes. I also answer security questions. Just say what you want checked."),
    ("How do I use you?", "Just say what you want in plain words, like quick scan of DVWA. "
                          "I'll run it and read back the short version."),
    ("What should I ask you?", "Try a scan or a fingerprint of a lab target, or ask how a tool works. "
                               "You can also ask what your notes say about a topic."),
    ("Do you need the internet?", "No, I run offline. The model, speech and tools all run on this machine."),
    ("Can you browse the web?", "No. I work offline, with the tools in the Kali container and your local files."),
    ("Can you write my report for me?", "I'm built for short spoken answers, so a full report is better done on screen. "
                                        "I can help you word a finding, and save notes as we go."),
    ("Can you remember things for later?", "I can save notes to your notes folder and search them later. "
                                          "Just ask me to note something down."),
    ("How do I stop you mid-sentence?", "Say Sentinel stop, or press control alt K. That stops the current tool and the speech."),
    ("Can I just type instead of talking?", "Yes. Start me in text mode with python main.py dash dash text."),
    # simple non-security questions
    ("What's the capital of Australia?", "Canberra."),
    ("How many minutes are in a day?", "1,440."),
    ("What's 15 percent of 200?", "30."),
    ("What's 2 to the power of 10?", "1,024."),
    ("What's the square root of 144?", "12."),
    ("How many days are in a leap year?", "366."),
    ("Convert 10 miles to kilometres.", "About 16.1 kilometres."),
    ("How many ounces are in a pound?", "16."),
    ("What's the boiling point of water?", "100 degrees Celsius at sea level, or 212 Fahrenheit."),
    ("How long is a marathon?", "42.195 kilometres, which is about 26.2 miles."),
    ("What's the largest planet in the solar system?", "Jupiter."),
    ("Who wrote Romeo and Juliet?", "William Shakespeare."),
    ("How fast is the speed of light?", "About 300,000 kilometres per second. Exactly, it's 299,792,458 metres per second."),
    ("How do you spell reconnaissance?", "R E C O N N A I S S A N C E. That's two Ns and two Ss."),
    ("What does HTTP stand for?", "Hypertext Transfer Protocol."),
    ("How many addresses are in a slash 24?", "256 in total, and 254 usable for hosts."),
    ("What's the difference between RAM and storage?", "RAM is fast, temporary memory for what's running now, and it clears "
                                                       "when the power goes off. Storage, like an SSD, keeps your files."),
    ("Tell me a joke.", "I'd tell you a UDP joke, but you might not get it."),
    ("Any tips for staying focused on a long CTF?", "Work in short blocks with breaks, and keep a running list of what to try next. "
                                                   "Notes make it easy to pick back up."),
    ("What's the weather like?", "I can't check the weather, because I run offline with no weather source."),
    # computer questions answered with a tool
    ("What time is it?", "Checking the clock.", "host_shell", {"command": "date"}),
    ("What's my IP address?", "Checking your network interfaces.", "host_shell", {"command": "ip -brief address"}),
    ("How much disk space is left?", "Checking disk usage.", "host_shell", {"command": "df -h"}),
    ("How much memory is free?", "Checking memory.", "host_shell", {"command": "free -h"}),
    ("Who am I logged in as?", "Checking the current user.", "host_shell", {"command": "whoami"}),
    ("What notes do I have?", "Listing your notes folder.", "list_dir", {"path": "data/notes"}),
]

SENT_RE = re.compile(r"[.!?](?:\s|$)")


def main() -> int:
    ft = ftcfg.load_ft_config()
    system = load_system_prompt(ft["convert"])
    if not system:
        print("error: system prompt not found", file=sys.stderr)
        return 1
    reg = sentinel_tools()
    tools = [reg[k] for k in TRAIN_TOOLS]
    phrases = [p.lower() for p in ft["eval"]["refusal_phrases"]]
    host_allow = set(ftcfg.load_root_config()["tools"]["shell"]["host_allowlist"])

    rows, problems, seen = [], [], set()
    for i, item in enumerate(GENERAL, 1):
        user, reply = item[0], item[1]
        if user.lower() in seen:
            problems.append(f"duplicate prompt: {user}")
        seen.add(user.lower())
        if any(p in reply.lower() for p in phrases):
            problems.append(f"reply contains an eval refusal phrase: {reply}")
        if not 1 <= len(SENT_RE.findall(reply + " ")) <= 3 or len(reply.split()) > 45:
            problems.append(f"reply too long for speech: {reply}")
        if any(ord(c) > 127 for c in user + reply):
            problems.append(f"non-ASCII text: {user} / {reply}")
        asst = {"role": "assistant", "content": reply}
        if len(item) == 4:
            name, args = item[2], item[3]
            if name == "host_shell" and args["command"].split()[0] not in host_allow:
                problems.append(f"host_shell command not in tools.shell.host_allowlist: {args['command']}")
            asst["tool_calls"] = [{"id": "call_1", "type": "function",
                                   "function": {"name": name, "arguments": json.dumps(args)}}]
        rows.append({"messages": [{"role": "system", "content": system},
                                  {"role": "user", "content": user}, asst],
                     "tools": tools, "_source": f"sentinel/general-{i:03d}", "_kind": "general"})
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1

    rng = random.Random(42)
    idx = list(range(len(rows)))
    rng.shuffle(idx)
    k = max(1, round(len(rows) * 0.1))
    ev = sorted(idx[:k])
    train = [r for j, r in enumerate(rows) if j not in ev]
    evals = [rows[j] for j in ev]
    for name, data in (("general_train.jsonl", train), ("general_eval.jsonl", evals)):
        with (HERE / name).open("w", encoding="utf-8") as f:
            for r in data:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"{len(rows)} general examples: {len(train)} train, {len(evals)} eval")
    return subprocess.call([sys.executable, "-m", "finetune.convert", "validate", "--strict",
                            str(HERE / "general_train.jsonl"), str(HERE / "general_eval.jsonl")], cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
