# Tiny DHCP server for the lab network: gives the Kali VM's lab NIC its fixed address.
FROM alpine:3.20
RUN apk add --no-cache dnsmasq
ENTRYPOINT ["dnsmasq", "--no-daemon", "--user=root", "--port=0", "--log-dhcp", "--dhcp-authoritative", \
            "--dhcp-range=172.30.0.0,static,255.255.255.0,12h", \
            "--dhcp-host=52:54:00:30:00:06,172.30.0.6,kali-vm", \
            "--dhcp-option=3", "--dhcp-option=6"]
