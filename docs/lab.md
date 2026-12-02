# Sentinel practice lab

Isolated Docker lab for practising with Sentinel. Everything lives in `docker/docker-compose.yml` (project name `sentinel`).

## Contents

| Container | Image | IP | Hostname | Profile |
|---|---|---|---|---|
| sentinel-kali | built from `docker/kali/Dockerfile` | 172.30.0.5 | - | always on |
| sentinel-juice | bkimminich/juice-shop | 172.30.0.10 (port 3000) | juice.lab.local | `juice` |
| sentinel-dvwa | ghcr.io/digininja/dvwa | 172.30.0.11 (port 80) | dvwa.lab.local | `dvwa` |
| sentinel-dvwa-db | mariadb:10 | 172.30.0.13 | - | `dvwa` (DVWA's database) |
| sentinel-msf2 | tleemcjr/metasploitable2 | 172.30.0.12 | msf2.lab.local | `msf2` |

The hostnames are defined via `extra_hosts` inside sentinel-kali only (they match `scope.yaml`). Kali has nmap, gobuster, ffuf, nikto, sqlmap, hydra, john, hashcat (CPU), enum4linux-ng, whatweb, searchsploit, metasploit, dirb/wordlists, curl, dig, ping, nc.

## Start / stop

```sh
cd docker
docker compose up -d                          # only sentinel-kali
docker compose --profile juice up -d          # kali + Juice Shop
docker compose --profile dvwa --profile msf2 up -d
docker compose --profile all up -d            # everything
docker compose --profile all down             # stop and remove containers (images are kept)
docker compose stop msf2             # stop one (service names: kali juice dvwa dvwa-db msf2)
```

`down` needs the same `--profile` flags (or `--profile all`) to remove profile services. First build of Kali: `docker compose build kali` (needs internet, about 5.7 GB image).

Try it: `docker exec sentinel-kali nmap -sV -T4 172.30.0.11`

## DVWA first-time setup

DVWA is reachable only from inside the lab (e.g. `docker exec sentinel-kali curl -s http://dvwa.lab.local/`). Visit `/setup.php`, click "Create / Reset Database", then log in at `/login.php` with `admin` / `password`. Reset the DB the same way after destructive tests. The DB container is at 172.30.0.13 (db `dvwa`, user `dvwa`, password `p@ssw0rd`).

## Browsing targets from your host

Nothing is published, and an `internal` Docker network cannot forward ports to the host, so targets are reachable only through sentinel-kali (curl, or the Sentinel tool layer). Do not add `ports:` mappings or a second network to get a GUI: that breaks the isolation. If you ever do publish something, bind to `127.0.0.1` only, never `0.0.0.0`.

## RAM (16 GB shared with the local LLM)

Memory limits in the compose file: kali 2 GB, juice 1 GB, dvwa 512 MB + db 512 MB, msf2 1 GB. Typical idle use is well below that (Juice ~200-400 MB, DVWA+DB ~200 MB, Metasploitable ~300 MB). Start only the targets you are practising on. Metasploit and hashcat in Kali are the heaviest items.

## Safety

- `sentinel-lab` is `internal: true`: targets and Kali have no internet and no route to your LAN; the LAN cannot reach them.
- Kali is only on the lab network at runtime. Internet is needed just to build and pull.
- Metasploitable 2 is deliberately, trivially exploitable. Never publish its ports, never attach it to another network, never run it with `network_mode: host`.
- The host is 172.30.0.1 and is excluded in `scope.yaml`. That only stops Sentinel's own tools. A lab box (or an exploit you run there) can still open connections to any host service that listens on `0.0.0.0` (today: KDE Connect on 1716, LLMNR on 5355; Ollama listens on 127.0.0.1 only). Block that with `sudo scripts/lab_firewall.sh install` (an nftables rule on `br-sentinel` plus a systemd unit; `status` and `uninstall` also exist). SSH from Sentinel to the Kali VM still works, because the host opens that connection.
- The target images are pinned by digest in `docker/docker-compose.yml` (2026-12-02). To update one: `docker pull <image>:<tag>`, then `docker image inspect <image>:<tag> --format '{{index .RepoDigests 0}}'`, and put the new digest in the compose file. The Kali base (`kalilinux/kali-rolling`) is not pinned: it is a rolling release and `apt` installs current packages anyway.
