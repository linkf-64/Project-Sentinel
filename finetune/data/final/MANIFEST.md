# Final training set

Built by `finetune.compile_dataset`. 754 rows: 672 train, 82 eval.

| Source | Train | Eval |
|---|---|---|
| OffsecCyber/h1 | 117 | 9 |
| OffsecCyber/portswigger_labs_sft | 188 | 24 |
| audit/blocked | 4 | 2 |
| audit/multistep | 24 | 7 |
| sentinel | 43 | 5 |
| sentinel-v2/scope_refusals | 48 | 5 |
| sentinel-v2/short_answers | 90 | 10 |
| sentinel-v2/tool_calls | 125 | 14 |
| user synthetic (build.py) | 33 | 6 |

Long written rows: 377 of 754 (50%). Public rows left out by the cap: 24. Duplicates removed: 0.

## v2 tool-call mapping

| v2 tool -> real tool | Calls |
|---|---|
| ffuf -> ffuf | 9 |
| ffuf -> kali_shell | 15 |
| kali_shell -> kali_shell | 24 |
| nikto -> kali_shell | 8 |
| nikto -> nikto | 7 |
| nmap_scan -> kali_shell | 41 |
| nmap_scan -> nmap_scan | 6 |
| searchsploit -> kali_shell | 5 |
| searchsploit -> searchsploit | 13 |
| whatweb -> kali_shell | 5 |
| whatweb -> whatweb | 12 |

A call that became `kali_shell` keeps its original command. Production nmap scans stay `kali_shell` because `nmap_scan` always uses -T4.
