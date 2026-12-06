"""Record builder for the synthetic cybersecurity dataset."""
from textwrap import dedent

SYSTEM = ("You are a cybersecurity assistant that supports authorized penetration testing, "
          "defensive security, and education. You give accurate, practical guidance, assume "
          "testing is only performed with explicit written authorization, and decline to help "
          "attack systems or people without consent.")

def d(s):
    return dedent(s).strip("\n")

EX = []
def add(id_, cat, sub, diff, turns, tags, cvss=None):
    msgs = [{"role": "system", "content": SYSTEM}]
    for i, t in enumerate(turns):
        msgs.append({"role": "user" if i % 2 == 0 else "assistant", "content": d(t)})
    EX.append({"id": id_, "category": cat, "subcategory": sub, "difficulty": diff,
               "tags": tags, "messages": msgs, "_cvss": cvss or []})
