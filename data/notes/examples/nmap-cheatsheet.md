<!-- EXAMPLE NOTE shipped with Sentinel. Replace or delete; add your own notes under data/notes/. -->
# Nmap cheatsheet (example note)

## Quick scans

- Top ports, fast: `nmap -T4 -F <target>`
- Full TCP: `nmap -p- --min-rate 1000 <target>`

## Service detection

`nmap -sV -sC -p 22,80,443 <target>` runs default scripts and version detection.

## Output

Save everything with `-oA scan` (normal, grepable, XML).
