# Not pinned on purpose: Kali is a rolling release and apt installs current packages anyway.
FROM kalilinux/kali-rolling

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates nmap gobuster ffuf nikto sqlmap hydra john hashcat \
      enum4linux-ng whatweb exploitdb metasploit-framework \
      dirb wordlists curl dnsutils iputils-ping netcat-openbsd \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*

# Runs idle; the tool layer uses `docker exec sentinel-kali ...`
CMD ["sleep", "infinity"]
