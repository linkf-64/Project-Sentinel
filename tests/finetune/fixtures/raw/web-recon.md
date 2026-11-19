---
title: web recon
---
# Web recon

Notes from the lab. Start with ports, then fingerprint the web app, then look for hidden paths.

## Port scan

Always begin with a quick service scan of the web server. It shows which ports are open and which versions run on them.

```bash
# Scan the lab web server
nmap -sV -p 80,443 172.30.0.11
nmap -sU 172.30.0.12
nmap -sC -A 172.30.0.12
```

## Fingerprinting

Use whatweb to see the server, framework and CMS. Then search Exploit-DB for the versions that you find.

```bash
$ whatweb http://172.30.0.11
WhatWeb report for http://172.30.0.11
$ searchsploit apache 2.4.7
$ ffuf -u http://172.30.0.11/FUZZ -w /usr/share/wordlists/dirb/common.txt -mc 200,301
$ nikto -h http://172.30.0.11
```

## Secrets in my notes

```
# this must never reach a cloud GPU
export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE
password: S3cr3tP4ssw0rd!
```

Admin login for the lab is stored as api_key = "abcd1234efgh5678ijkl" in the old config file; rotate it.

```python
# a heading inside code must not split the section
# not a heading
print("hi")
```
