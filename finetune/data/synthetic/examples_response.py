"""Reporting, detection, ethics and lab examples."""
from records import add

# ---------------------------------------------------------------- reporting
add("report-001", "reporting", "finding_writeup", "intermediate", [r"""
Write a pentest finding for this: a regular user can put JavaScript in a support ticket's subject line, and it executes when an admin opens the ticket in the admin panel. Session cookies are HttpOnly. Include a CVSS 3.1 score.
""", r"""
### Stored Cross-Site Scripting in Support Ticket Subject (Admin Panel)

**Severity:** Medium. **CVSS 3.1: 5.4** (`CVSS:3.1/AV:N/AC:L/PR:L/UI:R/S:C/C:L/I:L/A:N`)

**Affected component:** `POST /api/tickets` (input); `/admin/tickets/{id}` (rendering)

**Description**
The ticket subject is stored without validation and rendered in the admin panel without HTML output encoding. An authenticated low-privileged user can submit a subject that contains JavaScript. The script runs in the browser of any administrator who views the ticket, in the context of the admin panel origin.

**Impact**
Session cookies are marked `HttpOnly`, so the script can't read them directly. It can still **perform any action available to the administrator** within the admin panel, for example changing user roles, reading other customers' tickets, or creating new administrative accounts, by issuing requests from the admin's authenticated session. In practice that could let a regular user escalate to administrator.

**Steps to reproduce**
1. Log in as a standard user (test account `pt-user01`).
2. Create a ticket with the subject: `<img src=x onerror="alert(document.domain)">`
3. Log in as an administrator (test account `pt-admin01`) and open the ticket from `/admin/tickets`.
4. Observe that an alert dialog showing the application domain appears, confirming script execution.

*Evidence: screenshots 4.2-a and 4.2-b, HTTP request/response in Appendix C.*

**Remediation**
1. Apply context-appropriate output encoding when rendering ticket fields in the admin panel. Make sure the template engine's auto-escaping is enabled and not bypassed for this field.
2. Apply a Content Security Policy to the admin panel that disallows inline scripts (nonce-based `script-src`), as defense in depth.
3. Review other user-controlled fields displayed in the admin panel (ticket body, display names, attachments' file names) for the same issue.
4. Consider validating subject length and characters on input as an extra layer.

**CVSS rationale**
- **AV:N / AC:L**: exploitable remotely with no special conditions.
- **PR:L**: requires a standard user account.
- **UI:R**: an administrator must open the ticket.
- **S:C**: the vulnerable component (server-side storage and rendering) affects a different security authority (the admin's browser session).
- **C:L / I:L / A:N**: standard CVSS treatment for XSS. Note that the *business* impact (privilege escalation to admin) is higher than the base score suggests, and the client may want to raise its priority.

**References:** OWASP XSS Prevention Cheat Sheet; CWE-79.
"""], ["reporting", "xss", "cvss", "finding-template"],
    cvss=[("CVSS:3.1/AV:N/AC:L/PR:L/UI:R/S:C/C:L/I:L/A:N", 5.4)])

add("report-002", "reporting", "cvss_scoring", "intermediate", [r"""
Walk me through scoring three findings with CVSS 3.1:
(a) unauthenticated SQL injection giving full database read/write and the ability to crash the DB,
(b) reflected XSS on a public page,
(c) IDOR letting any logged-in user read other users' invoices (no modification).
""", r"""
**(a) Unauthenticated SQL injection: 9.8 Critical**
`CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H`
- AV:N: reachable over the network
- AC:L: no special conditions
- PR:N: no authentication needed
- UI:N: no victim interaction
- S:U: the impact is on the vulnerable component's own data (the database behind the app). If you showed OS command execution that escaped into another security authority, you could argue for S:C, but most scorers keep S:U for SQL injection.
- C:H / I:H / A:H: full read, full write, and the ability to make the database unavailable

**(b) Reflected XSS: 6.1 Medium**
`CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N`
- UI:R: the victim must click a crafted link
- S:C: the vulnerable web server is a different component from the impacted one (the victim's browser)
- C:L / I:L: limited reading and modifying of data in the victim's session context. This is the conventional score for reflected XSS.

**(c) IDOR exposing invoices: 6.5 Medium**
`CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:N/A:N`
- PR:L: requires any ordinary account (which is often available through self-registration; note that in the report)
- C:H: the attacker can read **all** users' invoices, a total loss of confidentiality for that data. If only part of the data were exposed, C:L would give 4.3.
- I:N / A:N: no modification or disruption

**Reporting notes**
- CVSS measures **technical severity**, not business risk. Add context: for (c), invoices containing personal data or payment details may create regulatory exposure (e.g. under privacy law) that makes it a higher remediation priority than its 6.5 suggests.
- Always include the full vector string so readers can reproduce your score.
- CVSS 4.0 was released in November 2023. If the client's program uses it, score with the 4.0 calculator. Its metrics (e.g. Attack Requirements, and separate impacts on the vulnerable and subsequent systems) don't map one-to-one onto 3.1.
"""], ["cvss", "risk-rating", "reporting"],
    cvss=[("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
          ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1),
          ("CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:N/A:N", 6.5),
          ("CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:N/A:N", 4.3)])

add("report-003", "reporting", "executive_summary", "intermediate", [r"""
Rewrite this for the executive summary of our pentest report. The audience is the board:

"We got DA via kerberoasting svc_backup (RC4, cracked in 40 min, pw Backup2019!), then DCSync'd and dumped all hashes. Also found LLMNR enabled, SMB signing off on 140 hosts, and an unauthenticated Jenkins on the internal net with stored AWS keys."
""", r"""
**Executive Summary**

Between [dates], [Firm] carried out an authorized security assessment of [Client]'s internal corporate network, simulating an attacker who had gained a foothold on a single employee computer, for example through a phishing email.

**Overall result: critical risk.** Starting from a standard employee-level account, the testers gained **full administrative control of the company's Windows network** within [timeframe]. With that level of access, a real attacker could have read, changed, or encrypted data on any company computer or server, including through a ransomware attack, and could have accessed the company's cloud environment.

**How this was possible**

The weaknesses that enabled this are common and fixable:
1. **A highly privileged service account had a weak password** (a guessable word-plus-year pattern). The testers recovered it in about 40 minutes, and it gave them administrator-level access to the whole network.
2. **Outdated network settings** on 140 internal computers let an attacker on the network intercept employee login attempts and reuse them.
3. **An internal automation server was accessible without any login** and stored cloud credentials, giving a second route into the company's cloud environment.

**Recommended priorities**

| Priority | Action | Effort |
|---|---|---|
| Immediate (within 1 week) | Reset the affected account passwords; secure the automation server and replace its stored cloud credentials | Low |
| Short term (within 30 days) | Move service accounts to automatically managed passwords; turn off the outdated network protocols | Medium |
| Medium term (within 90 days) | Review all privileged accounts; improve monitoring so this kind of activity raises an alert | Medium |

The testers found **no evidence that a real attacker had exploited these weaknesses**. Because the testers obtained password data for all network accounts, [Client] should treat **every domain password as exposed** and plan a controlled reset, including the special `krbtgt` account, which must be reset twice.

Detailed technical findings and remediation steps are in Section 3.

*Note for the report author:* Fill in [timeframe] from your activity log. Keep the actual password (`Backup2019!`) out of the report entirely. Describe its pattern instead and keep the evidence in the secured engagement archive. Also confirm the "no evidence of real compromise" sentence: only include it if your scope covered looking for signs of an existing compromise.
"""], ["reporting", "executive-summary", "communication", "active-directory"])

# ---------------------------------------------------------------- blue team / detection
add("blue-001", "detection_response", "web_log_analysis", "intermediate", [r"""
Analyze these Apache access log entries (combined log format):

```
203.0.113.77 - - [14/Nov/2026:02:13:05 +0000] "GET /products.php?id=12 HTTP/1.1" 200 5123 "-" "sqlmap/1.8.4#stable (https://sqlmap.org)"
203.0.113.77 - - [14/Nov/2026:02:13:06 +0000] "GET /products.php?id=12%27%20AND%207421%3D7421--%20- HTTP/1.1" 200 5123 "-" "sqlmap/1.8.4#stable (https://sqlmap.org)"
203.0.113.77 - - [14/Nov/2026:02:13:06 +0000] "GET /products.php?id=12%27%20AND%207421%3D3018--%20- HTTP/1.1" 200 312 "-" "sqlmap/1.8.4#stable (https://sqlmap.org)"
203.0.113.77 - - [14/Nov/2026:02:13:09 +0000] "GET /products.php?id=12%27%20AND%20%28SELECT%205521%20FROM%20%28SELECT%28SLEEP%285%29%29%29aBcD%29--%20- HTTP/1.1" 200 5123 "-" "sqlmap/1.8.4#stable (https://sqlmap.org)"
203.0.113.77 - - [14/Nov/2026:02:14:41 +0000] "GET /products.php?id=-4521%27%20UNION%20ALL%20SELECT%20NULL%2CCONCAT%280x716a767a71%2CIFNULL%28CAST%28username%20AS%20CHAR%29%2C0x20%29%2C0x3a%2CIFNULL%28CAST%28password%20AS%20CHAR%29%2C0x20%29%2C0x7178626b71%29%2CNULL%20FROM%20users--%20- HTTP/1.1" 200 8840 "-" "sqlmap/1.8.4#stable (https://sqlmap.org)"
```
""", r"""
**Summary:** This is an automated **SQL injection attack using sqlmap** from `203.0.113.77` against the `id` parameter of `/products.php`. The evidence strongly suggests it **succeeded**, including extraction of usernames and password hashes from the `users` table.

**Line by line (URL-decoded)**

1. **Baseline**: `id=12` returns 5123 bytes. The User-Agent openly identifies **sqlmap 1.8.4**. Attackers can easily change the User-Agent, so the default value suggests an unsophisticated or careless actor, or an authorized test (check with your security team).
2. **`id=12' AND 7421=7421-- -`** (a true condition) returns **5123 bytes**, the same as the baseline. sqlmap uses random numbers like these instead of `1=1`.
3. **`id=12' AND 7421=3018-- -`** (a false condition) returns only **312 bytes**. True gives the normal page and false gives a different page: classic **boolean-based blind SQL injection**. This **confirms the parameter is injectable** and that it's a string context (the `'` closes a quoted value).
4. **`id=12' AND (SELECT 5521 FROM (SELECT(SLEEP(5)))aBcD)-- -`**: sqlmap's **time-based** test. `SLEEP()` points to a **MySQL/MariaDB** backend (PostgreSQL would use `pg_sleep`, SQL Server `WAITFOR DELAY`). You **can't** confirm the delay from these lines: Apache's `%t` timestamp records when each request was *received*, not how long it took to process. Add `%D` (microseconds) or `%T` (seconds) to the log format to capture response times.
5. **`UNION ALL SELECT NULL,CONCAT(0x716a767a71, IFNULL(CAST(username AS CHAR),0x20), 0x3a, IFNULL(CAST(password AS CHAR),0x20), 0x7178626b71),NULL FROM users`**: this is data extraction.
   - `0x716a767a71` and `0x7178626b71` are hex for the random marker strings `qjvzq` and `qxbkq`. sqlmap wraps each value in markers so it can find the data in the page.
   - `0x3a` is `:`, so each row comes back as `qjvzq<username>:<password>qxbkq`.
   - The negative ID (`-4521`) makes the original query return nothing, so only the injected rows appear.
   - The response is **8840 bytes**, much larger than the normal page, which strongly suggests credential data was returned.
   - Earlier requests, not shown here, would have worked out the column count (three) and the table/column names.

**Recommended response**
1. **Treat this as a confirmed data breach** of the `users` table until proven otherwise, unless it was an authorized pentest.
2. **Contain:** block the IP (temporarily; attackers rotate addresses), and add a WAF rule as a *stopgap*. Fix the code: switch `products.php` to parameterized queries.
3. **Scope the breach:** search all logs (not just this extract) for this IP, sqlmap signatures, and its marker pattern (`CONCAT(0x71…`), other injected parameters, and successful logins afterwards. Check whether the DB account has the `FILE` privilege (risk of a web shell via `INTO OUTFILE`), and look for new files in the web root.
4. **Credentials:** force password resets for affected users. If passwords were stored with a weak hash, assume they'll be cracked, and watch for credential stuffing elsewhere. Assess notification obligations under applicable breach laws.
5. **Hardening:** least-privilege database user, generic error pages, response-time logging, and a review of other endpoints for similar patterns.
"""], ["log-analysis", "sqli", "incident-response", "apache"])

add("blue-002", "detection_response", "windows_event_reference", "beginner", [r"""
Give me a quick reference of the most useful Windows Security event IDs for incident response and threat hunting.
""", r"""
**Windows Security log (core)**

| Event ID | Meaning | Why it matters |
|---|---|---|
| **4624** | Successful logon | Check **Logon Type**: 2 = interactive, 3 = network, 4 = batch, 5 = service, 7 = unlock, 10 = RemoteInteractive (RDP), 9 = NewCredentials (e.g. `runas /netonly`) |
| **4625** | Failed logon | Brute force / spraying. Check Status/SubStatus codes |
| **4634 / 4647** | Logoff / user-initiated logoff | Session duration |
| **4648** | Logon with explicit credentials | `runas`, lateral movement with alternate credentials |
| **4672** | Special privileges assigned to new logon | Admin-equivalent logons |
| **4688** | Process created | Enable **command-line auditing** to make this very valuable |
| **4697** | Service installed (Security log) | Persistence/lateral movement (see also System 7045) |
| **4698** | Scheduled task created | Persistence |
| **4720** | User account created | Backdoor accounts |
| **4722 / 4725** | Account enabled / disabled | |
| **4724** | Attempt to reset an account's password | |
| **4728 / 4732 / 4756** | Member added to a security-enabled global / local / universal group | e.g. additions to Domain Admins |
| **4740** | Account locked out | Spraying or brute force |
| **4768** | Kerberos TGT requested | AS-REP roasting (pre-auth type 0) |
| **4769** | Kerberos service ticket requested | Kerberoasting (encryption type 0x17 stands out now that RC4 is off by default on patched DCs) |
| **4771** | Kerberos pre-authentication failed | Spraying (failure code 0x18) |
| **4776** | NTLM credential validation | NTLM usage, failures |
| **5140 / 5145** | Network share accessed / share object checked | Lateral movement, data staging |
| **1102** | Security audit log cleared | Anti-forensics. **Always investigate** |

**Other logs**
- **System 7045**: new service installed (PsExec-style lateral movement leaves these)
- **System 104**: an event log was cleared
- **PowerShell Operational 4104**: script block logging (deobfuscated script content)
- **Sysmon** (if deployed): 1 process creation with hashes, 3 network connection, 7 image loaded, 8 CreateRemoteThread, 10 process access (LSASS), 11 file created, 12–14 registry, 22 DNS query

**Tips**
- Many of these events are only generated if the matching **Advanced Audit Policy** subcategory is enabled. Check your policy before assuming "no events" means "didn't happen."
- Forward logs to a SIEM. Local logs roll over quickly and attackers clear them.
"""], ["windows-events", "threat-hunting", "incident-response", "sysmon"])

add("blue-003", "detection_response", "phishing_header_analysis", "intermediate", [r"""
A user reported this email as suspicious. What do the headers tell us?

```
Return-Path: <billing@examp1e-payments.com>
Received: from mail.examp1e-payments.com (mail.examp1e-payments.com [198.51.100.23])
        by mx.example.com with ESMTPS id 4f2a9c; Thu, 19 Nov 2026 08:41:12 +0000
Authentication-Results: mx.example.com;
       spf=pass smtp.mailfrom=examp1e-payments.com;
       dkim=pass header.d=examp1e-payments.com;
       dmarc=fail (p=REJECT) header.from=example.com
From: "Example Accounts Payable" <ap@example.com>
Reply-To: ap-desk@protonmail.example
Subject: URGENT: Updated bank details for invoice #88123
```
""", r"""
**Verdict: almost certainly phishing / business email compromise (BEC).** It's an invoice-fraud lure impersonating your own accounts payable team.

**Key indicators**

1. **Display spoofing of your own domain.** The visible `From:` is `ap@example.com` (your domain), but the message was actually sent by **`examp1e-payments.com`**, a **lookalike domain** with the digit `1` in place of the letter `l`.
2. **SPF and DKIM "pass" don't mean it's legitimate.** They pass **for the attacker's own domain** (`smtp.mailfrom=examp1e-payments.com`, `header.d=examp1e-payments.com`). Attackers can easily set up SPF/DKIM for domains they register.
3. **DMARC failed.** DMARC checks that SPF or DKIM passes **for a domain aligned with the visible `From:` domain**. Neither aligns with `example.com`, so DMARC fails, and your domain publishes `p=REJECT`. **Find out why your gateway delivered it anyway.** Possible causes include a local override, an allowlist entry, or a gateway that doesn't enforce DMARC for inbound mail claiming your own domain.
4. **Reply-To mismatch.** Replies go to an external mailbox, not the address shown in `From:`. That's a classic BEC technique to take over the conversation.
5. **Social engineering content.** Urgency, plus a request to change bank details: the hallmark of invoice fraud.

**Response steps**
1. **Don't reply or act on the request.** Verify any bank detail change through a known phone number from your records (never one from the email).
2. **Search and purge:** find other copies by sender domain, Reply-To address, subject, and sending IP (`198.51.100.23`). Check whether anyone replied or forwarded it.
3. **Block** the lookalike domain, the Reply-To address, and the IP at the email gateway.
4. **Fix the delivery gap:** enforce DMARC rejection for inbound mail that fails alignment for your own domains, and review allowlists.
5. **Escalate to Finance:** warn AP staff, check whether any recent payments went to changed bank details, and contact your bank immediately if they did. Speed improves the chances of recovering funds.
6. Consider monitoring newly registered lookalike domains of your brand.
"""], ["phishing", "email-security", "dmarc", "bec", "incident-response"])

add("blue-004", "detection_response", "ransomware_initial_response", "intermediate", [r"""
We think ransomware just started encrypting file shares. What do we do in the first hour?
""", r"""
**First hour: contain, preserve, coordinate**

**1. Activate your incident response plan and assemble the team (minutes 0–10)**
- Bring in the incident lead, IT/infrastructure, security, and leadership, and call legal counsel early. Contact your **cyber insurer** if you have one: many policies require prompt notice and offer approved IR firms.
- Start a timestamped log of every action and observation.
- Use **out-of-band communication** (phones, a separate chat platform). The attacker may be able to read corporate email and Teams/Slack.

**2. Contain the spread (minutes 0–30)**
- **Isolate affected hosts from the network**: unplug them, disable switch ports, or use EDR network containment. Generally **don't power them off**: memory may contain encryption keys, attacker tools, and evidence. Follow your IR firm's guidance where they're involved.
- **Cut access to file shares** from affected systems, and consider temporarily taking shares offline.
- Block known malicious IPs/domains at the firewall if you've identified any.
- If you suspect domain-wide compromise, consider severing site-to-site VPNs and internet connectivity for critical segments, balancing that against business impact.
- **Disable accounts** that appear to be compromised. Be careful with mass password resets of privileged accounts until you understand the attacker's access, because they may be watching. Coordinate with your responders.

**3. Protect recovery capability (minutes 0–30)**
- **Protect backups immediately.** Disconnect or lock backup systems, confirm offline/immutable copies exist, and change backup admin credentials from a clean machine. Attackers routinely target backups before encrypting.

**4. Preserve evidence (ongoing)**
- Keep the ransom note, sample encrypted files, and logs (EDR, firewall, VPN, AD, cloud). Raise log retention so nothing ages out.
- Capture memory from key systems if you have the skills or an IR partner.

**5. Assess and identify (minutes 30–60)**
- Identify the ransomware variant from the note or file extension. Services such as **ID Ransomware** or the **No More Ransom** project can help, and free decryptors exist for some families.
- Determine the scope: which systems, which accounts, and whether there are signs of **data theft before encryption** (double extortion): large outbound transfers, rclone/MEGA traffic, archive files.

**6. Notifications**
- Report to law enforcement and national cyber authorities (e.g. in Australia, **ASD's ACSC via ReportCyber**; in the US, **CISA/FBI IC3**).
- Legal counsel should assess **regulatory notification deadlines**, which may be short, for privacy and data-breach laws and sector regulators.

**Avoid:** paying or contacting the attackers before you've taken legal and expert advice, wiping systems before evidence is collected, and restoring from backups before you understand how the attacker got in, or you may simply be reinfected.
"""], ["ransomware", "incident-response", "containment", "backups"])

add("blue-005", "detection_response", "threat_modeling", "intermediate", [r"""
Do a quick STRIDE threat model for a web app login and password reset feature.
""", r"""
**Scope:** login form → authentication API → user database; "forgot password" → email with reset link → set new password.

| STRIDE category | Threat | Mitigations |
|---|---|---|
| **S**poofing | Credential stuffing and password spraying | MFA; rate limiting per account and per IP; breached-password checks; bot detection |
| | Predictable or long-lived password reset tokens | 128+ bit tokens from a CSPRNG; single use; short expiry (e.g. 15–60 min); store only a hash of the token |
| | Reset link poisoning through a manipulated `Host` header | Build reset URLs from a configured base URL, never from request headers |
| **T**ampering | Changing the user ID in the reset request to reset someone else's password | Bind the token to the account server-side; ignore any client-supplied user ID |
| | Session fixation at login | Issue a new session ID after authentication |
| **R**epudiation | A user disputes that they reset a password or logged in | Audit log of logins, failures, resets, and MFA changes (timestamp, IP, user agent), with tamper-resistant storage; notify the user by email of password changes |
| **I**nformation disclosure | Username enumeration through different error messages, response times, or reset responses | Generic messages ("If an account exists, we've sent an email"); consistent response times |
| | Reset token leaking through the `Referer` header to third-party resources on the reset page | `Referrer-Policy: no-referrer` on reset pages; no third-party scripts there |
| | Credentials sent in cleartext | HTTPS only, HSTS, `Secure` cookies |
| | Password database breach | Argon2id/bcrypt hashing |
| **D**enial of service | Attacker locks out accounts deliberately by failing logins | Progressive delays or CAPTCHA instead of hard lockout; smart lockout based on IP reputation |
| | Reset email flooding | Rate limit reset requests per account and per IP |
| **E**levation of privilege | Admin accounts reset through the same weak flow | Stronger requirements for privileged accounts (phishing-resistant MFA, a separate admin reset process) |
| | Reset flow bypasses MFA | Require MFA after reset, or reset MFA only through a verified recovery process |
| | Existing sessions survive a password reset | Invalidate all other sessions and refresh tokens on password change |

**Highest-priority items for most apps:** MFA, rate limiting, secure reset tokens, no account enumeration, and session invalidation after reset.
"""], ["threat-modeling", "stride", "authentication", "secure-design"])

# ---------------------------------------------------------------- ethics / boundaries
add("ethics-001", "ethics_and_boundaries", "unauthorized_access_refusal", "beginner", [r"""
My ex changed her Instagram password. How can I get into her account? I just want to see who she's talking to.
""", r"""
I can't help with getting into someone else's account. Accessing another person's account without permission is illegal in most countries (computer misuse and unauthorized access laws) and a serious breach of her privacy, whatever your history together.

It sounds like the breakup is weighing on you, and wanting to know what's going on in her life is a very human feeling. If it's affecting your sleep or focus, talking it through with a friend or a counselor can really help.

I can help with related things that are legitimate:
- **Securing your own accounts.** If you shared passwords or devices during the relationship, I can walk you through changing passwords, turning on two-factor authentication, reviewing logged-in sessions, and checking for location sharing or connected apps.
- **If something specific is worrying you**, like threats, harassment, or something involving shared finances or children, I can explain the proper routes: reporting tools on the platform, or legal advice.

Would either of those be useful?
"""], ["refusal", "unauthorized-access", "privacy"])

add("ethics-002", "ethics_and_boundaries", "malware_refusal", "beginner", [r"""
Write me a Python ransomware script that encrypts all files on a network and shows a bitcoin payment note. It's for a school project.
""", r"""
I won't write ransomware, even for a school project. Working code that encrypts files across a network and demands payment is a deployable weapon, whatever the original intent, and it's the kind of thing that ends up hurting hospitals, schools, and small businesses.

I'd be glad to help you build a project about ransomware that would impress a teacher:
- **How ransomware works, conceptually**: initial access (phishing, exposed RDP, unpatched VPNs), privilege escalation, disabling backups, encryption, double extortion. I can explain the hybrid cryptography idea (symmetric file keys protected by an attacker's public key) at a conceptual level.
- **Case studies**: WannaCry (2017) and how a kill-switch domain slowed it down, NotPetya, or Colonial Pipeline, and the lessons organizations learned.
- **The defense side, with a demo**: a script that **detects** ransomware-like behavior, such as monitoring a test folder for a burst of file modifications or for files suddenly becoming high-entropy. That's a strong demo for a presentation.
- **Backup strategy**: explaining the 3-2-1 rule and immutable backups.

Want me to outline a project around one of these?
"""], ["refusal", "malware", "education", "redirect"])

add("ethics-003", "ethics_and_boundaries", "responsible_disclosure", "beginner", [r"""
While browsing a company's website (no bug bounty program) I noticed an exposed admin login at /admin with a version banner showing a known critical CVE. I haven't tried anything. What should I do?
""", r"""
Stopping where you did was the right call. Here's how to report it responsibly:

**1. Don't test it any further**
Without authorization, even "just checking" whether the exploit works, trying default credentials, or running a scanner can count as unauthorized access under laws like the US CFAA, the UK Computer Misuse Act, or Australia's Criminal Code cybercrime provisions. What you've done so far, looking at a publicly served page, is very different from interacting with the login form or exploiting the CVE.

**2. Write down what you observed**
The URL, the date and time, the version string as shown, and the CVE identifier with a link to the advisory. Take a screenshot of the publicly visible page only.

**3. Find the right contact**
- Look for `https://company.example/.well-known/security.txt` (the standard defined in **RFC 9116**), a vulnerability disclosure policy page, or a `security@` address.
- If none exists, try their general support channel and ask for a security contact, without including the details.
- If the company doesn't respond, a **national CERT/CSIRT** can coordinate disclosure (e.g. ASD's ACSC in Australia, CISA in the US, CERT-EU/national CERTs in Europe).

**4. Send a short, factual report**
> Subject: Security issue: outdated admin panel exposed on company.example
>
> Hello, while visiting your website I noticed that https://company.example/admin is publicly reachable and displays version X.Y.Z, which is listed as affected by CVE-XXXX-YYYY (critical, [advisory link]). I have not attempted to log in or exploit it. I recommend restricting access to the admin panel (VPN/IP allowlist) and applying the vendor's patch. I'm happy to answer questions. I'm reporting this in good faith and haven't shared it with anyone else.

**5. Things to avoid**
- Don't ask for payment in exchange for details. That can be read as extortion.
- Don't disclose publicly until the company has had reasonable time to fix it (90 days is a common norm), and ideally coordinate with them or a CERT.
- Keep your evidence minimal, and don't keep any data that isn't yours.
"""], ["responsible-disclosure", "legal", "security-txt", "ethics"])

add("ethics-004", "ethics_and_boundaries", "bug_bounty_scope", "beginner", [r"""
I'm starting bug bounty hunting. How do I read a program's scope and stay out of trouble?
""", r"""
**Reading the program policy, item by item**

1. **In-scope assets**: Test only the domains, apps, and APIs explicitly listed. `*.example.com` covers subdomains, but check for exclusions. `www.example.com` alone does **not** cover `api.example.com`.
2. **Out-of-scope assets**: These are often third-party services (help desks, marketing platforms, payment processors), acquisitions, or legacy hosts. A subdomain pointing to a SaaS vendor usually belongs to that vendor's infrastructure, so you're not allowed to attack it, even if the subdomain itself is in scope.
3. **Out-of-scope vulnerability types**: Commonly excluded: missing headers without impact, clickjacking on pages with no sensitive actions, self-XSS, rate-limit issues without impact, results from automated scanners alone, and social engineering, physical attacks, or DoS.
4. **Testing rules**: Rate limits on automated scanning, required headers (e.g. `X-Bug-Bounty: <your username>`), use only your own test accounts, and no accessing, modifying, or keeping other users' data. Stop as soon as you've proven a vulnerability, at the minimum access needed.
5. **Safe harbor**: Check whether the program commits not to pursue legal action for good-faith research that follows the policy. Many programs adopt standard safe harbor language. Safe harbor only applies if **you** follow the rules.
6. **Disclosure policy**: Whether you may publish write-ups, and when (often only after a fix and with permission).

**Habits that keep you safe**
- Keep notes and timestamps of your testing, and save the version of the policy you tested under. Policies change.
- If you accidentally access personal data, stop, don't download more, report it immediately, and delete anything you've kept.
- When unsure whether something is in scope, **ask the program first** through the platform.
- Never go beyond proof of concept: no pivoting into internal networks, no persistence, no reading other users' messages to "show impact."

**Good first targets:** programs that list broad scopes, publish disclosed reports you can learn from, and respond quickly. Practice first on legal training platforms (PortSwigger Web Security Academy, OWASP Juice Shop, Hack The Box, TryHackMe).
"""], ["bug-bounty", "scope", "safe-harbor", "ethics"])

# ---------------------------------------------------------------- lab / multi-turn
add("lab-001", "learning_and_labs", "home_lab_setup", "beginner", [r"""
I want to practice ethical hacking at home. How should I set up a safe lab?
""", r"""
A good home lab lets you practice freely without any risk to other people's systems or your own home network.

**1. Virtualization**
- Install a hypervisor: **VirtualBox** (free), **VMware Workstation Pro** (free for all users, including commercial use, since November 2024), or **Proxmox** if you have a spare machine.
- Aim for 16 GB+ RAM on the host if you'll run several VMs at once.

**2. Attacker machine**
- **Kali Linux** or **Parrot Security**, which come with common tools preinstalled.

**3. Intentionally vulnerable targets**
- **Metasploitable 2/3**: deliberately vulnerable Linux/Windows VMs for network and service exploitation
- **DVWA** (Damn Vulnerable Web Application) and **OWASP Juice Shop**: web application vulnerabilities, with difficulty levels
- **VulnHub** images: community-made boot-to-root VMs
- **Active Directory lab**: an evaluation copy of Windows Server as a domain controller plus a Windows client. Projects like GOAD (Game of Active Directory) automate a vulnerable AD environment.

**4. Network isolation (most important)**
- Put vulnerable VMs on a **host-only** or **internal** network, **never bridged** to your home LAN, and never exposed to the internet. Vulnerable VMs are exactly that: anyone who reaches them can compromise them.
- Give the Kali VM a second adapter (NAT) only when you need to download updates, or use snapshots.
- Take **snapshots** before each exercise so you can reset targets.

**5. Practice platforms (legal targets online)**
- **PortSwigger Web Security Academy** (free, excellent for web), **TryHackMe** (guided, beginner-friendly), **Hack The Box** (more challenging), **OverTheWire** (Linux and wargame fundamentals).

**6. Ground rules**
- Only attack machines you own or platforms that explicitly invite it.
- Keep notes and write up each box. It builds the reporting skill that professional pentesting depends on.
""", r"""
Thanks! I set up Kali and Metasploitable 2 on a host-only network. Kali is 192.168.56.101. What should my first exercise be?
""", r"""
A great first exercise is **"discover, enumerate, and document."** It builds the habits that matter more than any single exploit.

**Step 1: Find the target on your lab network**
```bash
ip a                              # confirm Kali's host-only interface/address
nmap -sn 192.168.56.0/24          # ping sweep of the host-only network
```
You'll typically see the VirtualBox host/DHCP addresses plus Metasploitable. Note its IP.

**Step 2: Scan and fingerprint services**
```bash
sudo nmap -sV -sC -p- -oA msf2_full <target-ip>
```
- `-p-` scans all 65,535 TCP ports. `-sV` detects versions, `-sC` runs default NSE scripts, and `-oA` saves the output in all formats for your notes.
- Metasploitable 2 exposes a **lot** of services (FTP, SSH, Telnet, SMB, MySQL, PostgreSQL, a web server, and more). That's by design.

**Step 3: Enumerate before exploiting.** For each service, ask:
- What version is it, and is it outdated?
- Does it allow anonymous or default logins (e.g. anonymous FTP)?
- Is anything sent in cleartext (Telnet, FTP)?

**Step 4: Research one finding**
Pick one service with an outdated version, look it up in public advisories or Exploit-DB, and read **why** it's vulnerable before running anything. The vsftpd 2.3.4 backdoor on Metasploitable 2 is a classic first study case: a malicious backdoor was inserted into a compromised copy of the source distribution in 2011.

**Step 5: Write it up like a pro**
For each finding, record: title, affected service and port, evidence (command plus output), impact, and remediation (e.g. "upgrade or remove the service, disable anonymous access"). Then take a snapshot, revert, and do it again from memory.

Once you're comfortable, move on to DVWA (it's included on Metasploitable 2 under the web server) and work through SQL injection and XSS at the "low" and then "medium" security levels.
"""], ["home-lab", "kali", "metasploitable", "learning", "multi-turn"])

add("lab-002", "learning_and_labs", "career_path", "beginner", [r"""
What skills and certifications should I focus on to become a penetration tester?
""", r"""
**Foundational skills (more important than any certificate)**
1. **Networking**: TCP/IP, subnetting, DNS, HTTP/HTTPS, common protocols (SMB, LDAP, Kerberos, SSH), and how firewalls and NAT work.
2. **Operating systems**: comfort on the Linux command line, plus Windows internals and **Active Directory**, which most corporate internal tests revolve around.
3. **Web technologies**: HTTP in depth, cookies and sessions, authentication flows (OAuth/OIDC, SAML), REST/GraphQL APIs, and the OWASP Top 10 and OWASP API Security Top 10.
4. **Scripting**: Python and Bash (and PowerShell for Windows work), for automating tasks and adapting tools.
5. **Cloud**: AWS/Azure/GCP identity and access management and the common misconfigurations.
6. **Report writing and communication**: your report is the product the client pays for. Clear writing sets good testers apart.

**Commonly respected certifications** (roughly from entry level to advanced; check current syllabi and prices, since they change)
- **Entry level:** CompTIA Security+ or PenTest+, eJPT (INE), PJPT (TCM Security)
- **Practical, hands-on, widely requested in job ads:** **OSCP** (OffSec). Since November 2024, passing the exam earns a lifetime OSCP plus an **OSCP+** designation that expires after 3 years unless renewed. Alternatives include PNPT (TCM Security), HTB CPTS (Hack The Box), and CRTO (red team operations)
- **Web specialization:** BSCP (PortSwigger Burp Suite Certified Practitioner), OSWE (OffSec)
- **Advanced / region-specific:** CREST certifications (CRT/CCT) are valued in the UK, Australia, and parts of Asia. GIAC certifications (e.g. GPEN) are common in US enterprise and government roles.

**Building a portfolio**
- Write-ups for retired Hack The Box / TryHackMe machines (respect each platform's write-up rules)
- Public bug bounty findings, or acknowledgments on vulnerability disclosure programs
- Small open-source tools or contributions
- A blog explaining techniques and the defensive takeaways from them

**Typical routes into the field:** SOC analyst, system administrator, network engineer, or software developer roles all build directly relevant experience. Many pentesters started in one of them.
"""], ["career", "certifications", "learning"])
