"""Build and validate a synthetic cybersecurity / ethical hacking instruction dataset."""
import hashlib, json, math, re, struct, sys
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

# ---------------------------------------------------------------- methodology
add("meth-001", "methodology", "pentest_phases", "beginner", [r"""
What are the phases of a professional penetration test?
""", r"""
Most professional engagements follow a structure close to the Penetration Testing Execution Standard (PTES):

1. **Pre-engagement**: Agree on scope (targets, IP ranges, applications), testing windows, rules of engagement, emergency contacts, and get **written authorization** from someone with the authority to grant it.
2. **Intelligence gathering (reconnaissance)**: Passive OSINT (DNS, certificate transparency, public code repositories, job postings), then active discovery (host and port scanning, service fingerprinting) within scope.
3. **Threat modeling**: Identify the assets that matter (customer data, payment flows, domain admin) and the likely attackers, then decide where testing effort is best spent.
4. **Vulnerability analysis**: Combine automated scanning with manual verification to find weaknesses. Discard false positives before reporting.
5. **Exploitation**: Confirm that a vulnerability can actually be exploited, in a controlled way that respects the rules of engagement (for example, no denial of service unless explicitly permitted).
6. **Post-exploitation**: Show business impact (lateral movement, privilege escalation, access to sensitive data) while minimizing changes to the environment and recording every action.
7. **Reporting**: Write an executive summary for leadership, technical findings with evidence and reproduction steps, risk ratings, and prioritized remediation guidance.

Many engagements add an eighth step, **remediation verification (retest)**, to confirm that the fixes work. Throughout the test, keep timestamped activity logs. They help with deconfliction if the client's SOC detects you, and they make cleanup verifiable.
"""], ["ptes", "methodology", "scoping"])

add("meth-002", "methodology", "rules_of_engagement", "intermediate", [r"""
I'm drafting the rules of engagement for an external network and web app pentest. What should the document cover?
""", r"""
A solid Rules of Engagement (RoE) document should cover at least the following:

**Authorization and parties**
- Legal names of the client and testing firm, and a signature from someone with the authority to approve testing of *every* asset in scope
- Third-party permissions where needed: cloud providers, hosting companies, MSPs, SaaS vendors. A client can't authorize testing of infrastructure it doesn't own or control. Check each provider's current penetration-testing policy.

**Scope**
- In-scope assets listed explicitly: IP ranges/CIDRs, hostnames, URLs, application environments (production vs. staging)
- Explicitly **out-of-scope** assets (for example, a shared payment gateway or a partner's API)
- Test accounts that will be provided and their roles

**Timing**
- Testing window (dates, hours, time zone) and any blackout periods such as release freezes or peak sales days

**Permitted and prohibited activities**
- Whether denial-of-service, social engineering, phishing, physical testing, password spraying, or brute force are allowed, and under what limits (for example, stay below lockout thresholds)
- Rules for data handling: whether you may exfiltrate sample data, how much, and how it's stored and destroyed

**Communication and escalation**
- Primary and emergency contacts on both sides, available 24/7 during testing
- What triggers an immediate stop and phone call: discovery of a critical vulnerability, evidence of a prior compromise, an unintended outage
- Deconfliction process with the SOC/MDR (whether they're informed, and the source IPs you'll test from)

**Evidence and reporting**
- Report format, delivery method (encrypted), deadlines, retest terms
- Data retention and secure deletion of findings, credentials, and screenshots

**Legal**
- Confidentiality, liability limits, and reference to the master services agreement/statement of work

List your testing source IP addresses in the RoE so the client can tell your traffic apart from a real attack.
"""], ["rules-of-engagement", "scoping", "legal"])

add("meth-003", "methodology", "assessment_types", "beginner", [r"""
What's the difference between a vulnerability scan, a penetration test, and a red team engagement?
""", r"""
| | Vulnerability scan | Penetration test | Red team engagement |
|---|---|---|---|
| **Goal** | Find known weaknesses at scale | Find and **validate** exploitable weaknesses in a defined scope | Test the organization's **detection and response** against a realistic adversary |
| **Method** | Mostly automated (e.g. Nessus, OpenVAS, Qualys) | Automated tools + substantial manual testing | Objective-driven, stealthy, multi-vector (technical, social, sometimes physical) |
| **Exploitation** | No; findings are based on version and configuration checks | Yes, in a controlled way, to prove impact | Yes, chained toward specific objectives ("access the payroll database") |
| **Breadth vs depth** | Broad, shallow | Focused, deeper | Narrow objective, deep and covert |
| **Defender awareness** | Usually known | Usually known | Typically only a small "white cell" knows |
| **Frequency** | Continuous or frequent | Periodic (e.g. annually, after major changes) | Less frequent, for mature security programs |
| **Output** | List of potential vulnerabilities, often with false positives | Verified findings, risk ratings, remediation | Attack narrative, detection gaps, response metrics |

They build on each other. Scanning covers basic hygiene, a pentest shows what an attacker could actually do, and a red team exercise shows whether your blue team would notice. An organization that can't yet keep up with routine patching usually gets more value from scanning and pentests than from a red team exercise.
"""], ["vulnerability-scanning", "red-team", "fundamentals"])

# ---------------------------------------------------------------- recon
add("recon-001", "reconnaissance", "passive_vs_active", "beginner", [r"""
Explain passive vs. active reconnaissance with examples.
""", r"""
**Passive reconnaissance** collects information without sending traffic to the target's systems. You rely on third-party sources instead:
- **Certificate Transparency logs** (e.g. crt.sh): list TLS certificates issued for a domain, which often reveal subdomains such as `vpn.example.com` or `staging.example.com`
- **DNS data from public resolvers and passive DNS databases**: historical records, mail servers (MX), SPF records that reveal email providers
- **WHOIS/RDAP and regional internet registry data**: netblocks owned by the organization
- **Search engines and code hosting**: exposed documents, leaked config files, API keys accidentally committed to public repositories
- **Job postings and LinkedIn**: technologies in use ("experience with Palo Alto firewalls and Okta")
- **Internet-wide scan datasets** (e.g. Shodan, Censys): services that others have already observed

**Active reconnaissance** interacts with the target directly and can be logged or detected:
- Port and service scanning (e.g. `nmap -sV`)
- Banner grabbing and web crawling
- DNS zone transfer attempts (`dig axfr @ns1.example.com example.com`), brute-forcing subdomains against the target's own name servers
- Directory/content discovery on web servers

**Practical notes**
- Do active recon only against in-scope assets, after authorization is in place. Data from passive sources can include assets the client doesn't own, such as a subdomain pointing to a third-party SaaS platform. **Verify ownership** before touching anything you find.
- Passive recon isn't automatically harmless. Collecting personal data about employees can raise privacy and legal issues, so agree up front on what OSINT about people is in scope.
"""], ["osint", "recon", "dns", "certificate-transparency"])

add("recon-002", "reconnaissance", "nmap_interpretation", "intermediate", [r"""
Here's an nmap result from an in-scope host on our authorized external test. What stands out and what should I check next?

```
Nmap scan report for 192.0.2.25
Host is up (0.012s latency).
Not shown: 993 closed tcp ports (reset)
PORT     STATE    SERVICE    VERSION
22/tcp   open     ssh        OpenSSH 7.4 (protocol 2.0)
80/tcp   open     http       Apache httpd 2.4.6 ((CentOS))
111/tcp  open     rpcbind    2-4 (RPC #100000)
443/tcp  open     ssl/http   Apache httpd 2.4.6 ((CentOS))
3306/tcp open     mysql      MySQL 5.5.68-MariaDB
6379/tcp open     redis      Redis key-value store 3.2.12
8080/tcp filtered http-proxy
```
""", r"""
**Overall picture:** The banners (OpenSSH 7.4, Apache 2.4.6 "CentOS", MariaDB 5.5.68) match the stock packages of **CentOS 7**, which reached end of life on **30 June 2024**. Unless the client pays for extended support from a third party, the host no longer gets security updates. That's a reportable finding on its own.

**Highest-priority observations**

1. **Redis (6379) exposed to the internet**. This is the most serious item. Check whether it requires authentication (an unauthenticated `INFO` or `PING` that succeeds is a finding). Unauthenticated Redis is well known for leading to data exposure and often remote code execution. Redis 3.2 introduced "protected mode," which refuses remote clients when no password is set and no explicit `bind` is configured. If this instance runs commands for you without `AUTH`, someone has disabled protected mode or bound it to a public interface, without setting a password. Confirm access without modifying any data unless the RoE explicitly permits it.
2. **MySQL/MariaDB (3306) exposed to the internet**. Databases should rarely be reachable from the internet. Check whether remote root or anonymous login is permitted, and whether TLS is enforced. Don't brute force unless the RoE permits it and you understand the lockout policy.
3. **rpcbind (111)**. This suggests possible NFS/RPC services. Enumerate with `rpcinfo -p 192.0.2.25` and `showmount -e 192.0.2.25`. A world-readable NFS export is a common high-severity finding. rpcbind exposure is also a DDoS-amplification concern (UDP).

**Other notes**
- **Don't rate findings on version numbers alone.** Red Hat-family distributions **backport security patches** without changing the upstream version string, so "Apache 2.4.6" may still include fixes for CVEs published long after 2.4.6. Map possible CVEs and validate them, or get the package release (e.g. `httpd-2.4.6-99.el7`) through authenticated scanning.
- **SSH 7.4**: check the allowed authentication methods (is password auth enabled?) and the algorithms on offer (`ssh-audit` is useful).
- **80/443**: enumerate virtual hosts, check whether HTTP redirects to HTTPS, review the TLS configuration, and look for default pages, `/server-status`, and directory listing.
- **8080 filtered**: A firewall is dropping probes. The port may be reachable from other source networks, so note it for internal testing.
- **"993 closed (reset)"**: The host answers closed ports with RST, which suggests it has no host firewall dropping traffic. Defense in depth is weak, and the services above are probably exposed by accident rather than by design.

**Suggested finding titles:** "Internet-exposed Redis without authentication" (if confirmed), "Database service exposed to the internet", "End-of-life operating system", and "NFS exports accessible" (if confirmed).
"""], ["nmap", "enumeration", "redis", "end-of-life", "backporting"])

add("recon-003", "reconnaissance", "subdomain_takeover", "intermediate", [r"""
During recon I found `shop.example.com` has a CNAME to a cloud storage/hosting endpoint that returns a "no such bucket / site not found" error. Why does that matter and how do I verify it safely?
""", r"""
That pattern points to a possible **subdomain takeover**. A DNS record still points to a third-party resource that has been deleted. If anyone can claim a resource with that same name on the provider, they control the content served under `shop.example.com`. That enables convincing phishing pages, cookie theft (if cookies are scoped to `.example.com`), and bypasses of CORS or CSP rules that trust `*.example.com`.

**How to verify (in scope and with permission):**
1. Confirm the DNS chain: `dig shop.example.com CNAME` and follow it to the provider endpoint.
2. Compare the error response with the provider's known "unclaimed resource" fingerprint. Community references (such as the "can-i-take-over-xyz" project) list which services can be claimed and what their errors look like. Error pages alone can produce false positives.
3. Check whether the provider allows anyone to register the name. Some providers have added ownership verification, which makes takeover impossible.
4. **Proof of concept, only if the RoE or program allows it:** claim the resource and serve a harmless, non-indexed file (e.g. a random-token text file at an obscure path). Don't host anything interactive and don't collect visitor data. Report immediately, and release the resource when the client asks you to.

**Remediation for the client:**
- Remove dangling DNS records when decommissioning cloud resources. Delete the DNS record *before* deleting the resource.
- Keep an inventory of DNS records mapped to cloud assets, and monitor for dangling CNAMEs continuously.
- Avoid broad cookie scoping (`Domain=.example.com`) and avoid wildcard trust of subdomains where possible.
"""], ["subdomain-takeover", "dns", "cloud"])

# ---------------------------------------------------------------- web
add("web-001", "web_application", "sql_injection", "beginner", [r"""
Explain SQL injection using this Python code and show how to fix it.

```python
def get_user(cur, username):
    cur.execute(f"SELECT id, email FROM users WHERE username = '{username}'")
    return cur.fetchone()
```
""", r"""
**Why it's vulnerable**

The function builds the query by pasting `username` directly into the SQL string, so the database can't tell code from data. If an attacker submits:

```
' OR '1'='1
```

the query becomes:

```sql
SELECT id, email FROM users WHERE username = '' OR '1'='1'
```

The condition is always true, so the query returns rows the caller shouldn't see. Depending on the database, its permissions, and how results are used, SQL injection can lead to reading entire tables (e.g. via `UNION SELECT`), modifying data, authentication bypass, and sometimes command execution on the database server.

**The fix: parameterized queries**

```python
def get_user(cur, username):
    cur.execute("SELECT id, email FROM users WHERE username = %s", (username,))
    return cur.fetchone()
```

The driver sends the SQL and the value separately, so the value is always treated as data. Two details:
- The placeholder style depends on the driver: `%s` for psycopg2/PyMySQL, `?` for `sqlite3`, and `:name` style is also common. **Don't** use Python `%` or f-string formatting with the placeholder. Pass the parameters as the second argument to `execute`.
- Parameters work for **values**, not identifiers. If table or column names (such as a sort column) come from user input, validate them against a fixed allowlist:

```python
SORTABLE = {"username", "created_at"}
if sort_col not in SORTABLE:
    raise ValueError("invalid sort column")
cur.execute(f"SELECT id, username FROM users ORDER BY {sort_col}")
```

**Defense in depth**
- Connect with a least-privilege database account (no DDL rights, no access to unrelated schemas).
- Use an ORM's query builder correctly, but remember that ORMs still have raw-query escape hatches that can be misused.
- Return generic error messages. Detailed database errors make exploitation easier.
- Use input validation (type, length, format) as an extra layer, not as the primary defense.
"""], ["sqli", "owasp", "secure-coding", "python"])

add("web-002", "web_application", "xss", "intermediate", [r"""
What are the main types of XSS and what actually prevents them?
""", r"""
**Types of cross-site scripting**

| Type | Where the payload lives | Example |
|---|---|---|
| **Reflected** | In the request (usually a URL parameter), echoed back in the response | `/search?q=<script>…</script>` rendered without encoding |
| **Stored** | Saved on the server (comments, profile fields, support tickets) and served to other users | Malicious "display name" that runs in every viewer's browser |
| **DOM-based** | Client-side JavaScript moves attacker-controlled data (e.g. `location.hash`) into a dangerous sink without the server being involved | `el.innerHTML = location.hash.slice(1)` |

**What prevents XSS**

1. **Context-aware output encoding** (primary defense). Encode data for the context where it's placed: HTML body, HTML attribute, JavaScript string, URL, or CSS. Modern templating engines (React JSX, Jinja2 with autoescape, Razor, Go `html/template`) escape by default. Most real-world XSS comes from **bypassing** that escaping (`dangerouslySetInnerHTML`, `|safe`, `Html.Raw`, `v-html`).
2. **Safe DOM APIs.** Use `textContent`, `setAttribute` for non-URL/non-event attributes, and `createElement` instead of `innerHTML`, `outerHTML`, `document.write`, or `eval`. Validate URLs to allow only `http:`/`https:` before putting them in `href`/`src`, because `javascript:` URLs run code.
3. **HTML sanitization**, when users genuinely must submit rich HTML. Use a maintained sanitizer such as DOMPurify (client) or an allowlist-based server library. Don't try to write your own regex filter.
4. **Content Security Policy** as defense in depth. A strict nonce- or hash-based policy (e.g. `script-src 'nonce-…' 'strict-dynamic'; object-src 'none'; base-uri 'none'`) can block injected scripts from running. Policies that allow `'unsafe-inline'` give little protection against XSS.
5. **Trusted Types** (`require-trusted-types-for 'script'` in CSP) locks down DOM sinks so that only vetted values reach them. It's supported in all major browsers since early 2026 (Chromium 83+, Safari 26+, Firefox 148+).

**What does *not* prevent XSS**
- **`HttpOnly` cookies** stop scripts from *reading* the session cookie, but injected script can still act as the user within the page.
- **`X-XSS-Protection`**: modern browsers have removed the XSS auditor, and the header is deprecated. Don't rely on it.
- **Blocklist input filters** (stripping `<script>`): trivially bypassed with event handlers, SVG, alternative encodings, and so on.
"""], ["xss", "owasp", "csp", "secure-coding"])

add("web-003", "web_application", "idor", "intermediate", [r"""
How do I test for IDOR / broken object level authorization, and what's the correct fix? Our API uses UUIDs, so are we safe?
""", r"""
**UUIDs don't make you safe.** They make IDs harder to guess, but IDs leak through URLs, logs, shared links, browser history, API responses (e.g. lists of "team members"), and referrer headers. Authorization has to be enforced on every request, whatever the ID format.

**Testing approach (with authorization and test accounts)**
1. Get **two accounts at the same privilege level** (User A, User B), plus a lower-privileged and an unauthenticated session if possible.
2. With User A, record every request that references an object identifier: path parameters (`/api/invoices/{id}`), query strings, JSON bodies, headers, GraphQL variables.
3. Replay User A's requests with **User B's session**, and vice versa. Use only objects that belong to your own test accounts so you never touch real customer data.
4. Test every HTTP method. Teams often protect `GET` but forget `PUT`, `PATCH`, and `DELETE` on the same resource.
5. Look for indirect references: `?user_id=`, `"ownerId"` inside JSON bodies (mass-assignment style), export/download endpoints, and batch endpoints that accept arrays of IDs.
6. Burp Suite extensions such as Autorize, or Burp's built-in session handling, make this kind of comparison efficient.

**Correct fix**

Scope every data access to the authenticated principal, on the server:

```python
@app.get("/api/invoices/<invoice_id>")
@login_required
def get_invoice(invoice_id):
    invoice = Invoice.query.filter_by(id=invoice_id,
                                      org_id=current_user.org_id).first()
    if invoice is None:
        abort(404)   # don't disclose whether the object exists
    return invoice.to_dict()
```

**Make it systematic**
- Centralize authorization in a policy layer or repository methods (`invoices.for_user(user).get(id)`) rather than adding checks endpoint by endpoint.
- Add automated tests that call each endpoint as a non-owner and assert a 403/404.
- Log and alert on many access-denied responses from one user. They can indicate someone is enumerating IDs.

This class of bug is listed first in the OWASP API Security Top 10 as **Broken Object Level Authorization (BOLA)**.
"""], ["idor", "bola", "authorization", "api-security"])

add("web-004", "web_application", "ssrf", "advanced", [r"""
Our app fetches a user-supplied URL to generate link previews. A tester reported SSRF. How serious is it in AWS, and how do we fix it properly?
""", r"""
**Why it's serious in AWS**

With SSRF, the attacker makes your server send requests on their behalf, from inside your network. In AWS the classic target is the **Instance Metadata Service (IMDS)** at `http://169.254.169.254/`. With IMDSv1, a simple GET to `/latest/meta-data/iam/security-credentials/<role-name>` returns **temporary credentials for the instance's IAM role**. The attacker then gets whatever that role can do (S3 buckets, databases, secrets). SSRF can also reach internal admin panels, cloud-internal endpoints, and services that trust requests coming from inside the network.

**Fix in layers**

1. **Require IMDSv2 on every instance** (`HttpTokens=required`). IMDSv2 requires a session token obtained with an HTTP `PUT` carrying the `X-aws-ec2-metadata-token-ttl-seconds` header, which a typical GET-based SSRF can't produce. Keep the PUT response hop limit at `1` where containers don't need metadata access. This mitigates the worst outcome but doesn't fix the SSRF.
2. **Validate the destination, not the string.**
   - Allow only `http`/`https`.
   - Resolve the hostname, then **check every resolved IP**. Reject loopback (127.0.0.0/8, ::1), link-local (169.254.0.0/16, fe80::/10), private ranges (10/8, 172.16/12, 192.168/16, fc00::/7), and other reserved ranges.
   - **Connect to the IP you validated** (pin it), so a second DNS lookup can't return a different address (DNS rebinding).
   - Disable automatic redirects, or re-validate every hop. A public URL can redirect to `169.254.169.254`.
   - Don't rely on regex blocklists. Decimal (`2852039166`), octal, IPv6-mapped (`::ffff:169.254.169.254`) and similar encodings bypass them.
3. **Isolate the fetcher.** Run preview generation in a separate service or subnet whose egress allows only the internet (no routes to internal subnets), with an IAM role that has **no permissions** it doesn't need, or no role at all.
4. **Limit what comes back.** Set timeouts, cap response size, and accept only expected content types (HTML/images). Never return raw response bodies or detailed error messages to the user, because blind SSRF becomes much easier when errors reveal internal responses.
5. **Detect.** Alert on outbound connections from the fetcher to internal ranges, and watch CloudTrail for the instance role's credentials being used from unexpected IP addresses. GuardDuty has findings for EC2 instance credentials used from outside AWS or from another account.

**Retest checklist:** cloud metadata IPs (including IPv6 metadata endpoints if enabled), localhost services, internal hostnames, redirect chains, alternative IP encodings, and DNS-rebinding domains.
"""], ["ssrf", "aws", "imds", "cloud-security"])

add("web-005", "web_application", "csrf", "intermediate", [r"""
Do we still need CSRF tokens now that browsers default to SameSite=Lax cookies?
""", r"""
In most cases, yes, though SameSite cookies have greatly reduced the risk. Here's why tokens still matter:

**What SameSite=Lax gives you**
- Browsers don't send `Lax` cookies on cross-site **subrequests** (forms that POST, `fetch`, images, iframes). They do send them on **top-level navigations using safe methods** (e.g. clicking a link, which is a GET).
- That blocks the classic "auto-submitting cross-site form POST" attack, provided the cookie is actually treated as `Lax`.

**Where it falls short**
1. **Not every browser applies Lax by default** when the attribute is missing, and behavior differs across browsers and versions. Set `SameSite` explicitly rather than relying on defaults.
2. **State-changing GET requests** (`/account/delete?confirm=1`) are still exploitable through top-level navigation. Don't change state with GET.
3. **Same-site is not same-origin.** Requests from `evil.example.com` to `app.example.com` count as *same-site*, so a compromised or attacker-controlled subdomain (see subdomain takeover) bypasses SameSite completely.
4. **`SameSite=None`** cookies, which some SSO, embedded, or cross-site flows need, get no CSRF protection from SameSite at all.
5. Chrome briefly allowed cross-site top-level POSTs for very recently set cookies without an explicit `SameSite` attribute (the "Lax+POST" behavior). Edge cases like this are another reason to set the attribute explicitly.

**Recommended approach**
- Set `SameSite=Lax` (or `Strict` for sensitive apps where it doesn't break UX), plus `Secure` and `HttpOnly`, on session cookies.
- Use **synchronizer tokens** (or your framework's built-in CSRF protection) on all state-changing requests.
- For APIs authenticated with an `Authorization: Bearer` header (not cookies), classic CSRF largely doesn't apply, because the browser doesn't attach the header automatically. Keep CORS strict.
- As extra layers, check `Origin` / `Sec-Fetch-Site` headers on state-changing requests.
"""], ["csrf", "samesite", "cookies", "web-security"])

add("web-006", "web_application", "jwt", "advanced", [r"""
What are the common JWT implementation mistakes I should look for when reviewing an API's authentication?
""", r"""
**Checklist for JWT security reviews**

1. **Algorithm `none` accepted**: The token header says `"alg": "none"` with an empty signature, and the library accepts it. Test whether the server accepts an unsigned token.
2. **Algorithm confusion (RS256 → HS256)**: The server verifies with whatever algorithm the token *header* names. If it uses the RSA **public** key as an HMAC secret, an attacker who knows the public key can forge tokens. **Fix:** configure the expected algorithm(s) on the server, e.g. `jwt.decode(token, key, algorithms=["RS256"])` in PyJWT, and never take the algorithm from the token.
3. **Weak HMAC secrets**: HS256 tokens signed with short or guessable secrets can be brute-forced offline from a single token. Use a high-entropy secret (at least 256 random bits) or asymmetric keys.
4. **Signature not verified at all**: Code calls a "decode" function that skips verification (e.g. `verify_signature: False`), or only validates tokens on some routes.
5. **Missing claim validation**: `exp` not enforced, or no `aud`/`iss` checks. A token issued for one service is then accepted by another that shares the key.
6. **`kid`/`jku`/`x5u` header injection**: The server uses the `kid` value in a file path or SQL query (path traversal/injection), or fetches keys from a URL the attacker supplies in `jku`/`x5u`. Only resolve keys from a fixed, trusted key set.
7. **Sensitive data in the payload**: JWTs (JWS) are signed, **not encrypted**. Anyone holding the token can base64url-decode the payload. Don't put secrets or unnecessary personal data in claims.
8. **No revocation strategy**: Long-lived access tokens can't be invalidated after logout or compromise. Use short access-token lifetimes (minutes) with rotating refresh tokens, and a denylist for high-risk events.
9. **Insecure storage on the client**: Tokens in `localStorage` can be stolen by any XSS. Consider `HttpOnly`, `Secure`, `SameSite` cookies, and add CSRF protection if you do.
10. **Trusting claims for authorization without server-side checks**: e.g. `"role": "admin"` in a token signed by a key shared across many services.

**Testing tips (authorized):** Decode tokens in Burp's JWT editor or jwt.io, check what the server does with tampered headers and claims, and confirm that expired tokens are rejected.
"""], ["jwt", "authentication", "api-security"])

add("web-007", "web_application", "security_headers", "beginner", [r"""
Review these response headers from our login page:

```
HTTP/1.1 200 OK
Server: nginx/1.18.0 (Ubuntu)
X-Powered-By: PHP/7.4.3
Set-Cookie: PHPSESSID=8f2c1e0d9b7a6f5e4d3c2b1a0f9e8d7c; path=/
Content-Type: text/html; charset=UTF-8
```
""", r"""
**Findings**

1. **Session cookie is missing security attributes** (highest priority)
   - No `Secure`: the cookie can be sent over plain HTTP and intercepted.
   - No `HttpOnly`: JavaScript can read it, so any XSS can steal the session.
   - No `SameSite`: CSRF protection depends on browser defaults.
   - **Fix:** `session.cookie_secure=1`, `session.cookie_httponly=1`, `session.cookie_samesite=Lax` (or `Strict`) in `php.ini`, and also enable `session.use_strict_mode=1`.

2. **Unsupported PHP version**: PHP 7.4 reached end of life on **28 November 2022** and no longer gets upstream security fixes. The banners (nginx 1.18.0, PHP 7.4.3) match **Ubuntu 20.04 LTS**, whose standard support ended in **May 2025**. Unless the host is enrolled in Ubuntu Pro/ESM (which backports patches without changing the version string), both the OS and PHP packages are unpatched. Check the package versions, and plan an upgrade to a supported OS and PHP branch either way.

3. **No `Strict-Transport-Security`**: Without HSTS, a user's first plain-HTTP request can be intercepted (SSL stripping). Add, over HTTPS only:
   `Strict-Transport-Security: max-age=31536000; includeSubDomains`
   Only add `includeSubDomains` and `preload` once every subdomain supports HTTPS.

4. **No `Content-Security-Policy`**: There's no defense in depth against XSS, and no clickjacking protection on the login page. At a minimum, add `frame-ancestors 'none'` (or `X-Frame-Options: DENY` for older clients). Work toward a nonce-based `script-src`.

5. **No `X-Content-Type-Options: nosniff`**: This stops browsers from MIME-sniffing responses into executable types.

6. **Version disclosure**: `Server: nginx/1.18.0 (Ubuntu)` and `X-Powered-By: PHP/7.4.3` help attackers target known CVEs. Set `server_tokens off;` in nginx and `expose_php = Off` in PHP. This is low severity on its own.

**Optional:** `Referrer-Policy: strict-origin-when-cross-origin` and a `Permissions-Policy` that disables browser features you don't use.

**Don't add** `X-XSS-Protection: 1; mode=block`. It's deprecated, modern browsers ignore it, and older implementations could be abused. Leave it out or set it to `0`.
"""], ["http-headers", "cookies", "hsts", "csp", "end-of-life"])

add("web-008", "web_application", "file_upload", "intermediate", [r"""
We're adding profile picture uploads. What are the security risks and what controls should we implement?
""", r"""
**Risks**
- **Remote code execution**: An uploaded `.php`/`.jsp`/`.aspx` file stored in a web-served directory and executed by the server
- **Stored XSS**: SVG or HTML files served from your origin can run JavaScript
- **Path traversal / overwrite**: File names like `../../app/config.php` overwriting server files
- **Parser exploits**: Malicious images targeting vulnerable image libraries (e.g. historical ImageMagick issues)
- **Denial of service**: Huge files, "decompression bomb" images (small file, enormous pixel dimensions), zip bombs
- **Malware distribution**: Your domain hosting malicious files

**Controls**
1. **Allowlist file types** (e.g. JPEG, PNG, WebP), and check the **actual content** (magic bytes / decoding), not just the extension or the client-supplied `Content-Type`.
2. **Re-encode images server-side** (decode and save as a fresh PNG/JPEG with a maintained library). This strips embedded payloads and metadata such as EXIF GPS location. Keep image libraries patched.
3. **Generate your own file names** (random UUIDs) and never use the user-supplied name in file paths.
4. **Store outside the web root**, ideally in object storage (e.g. S3) with no execute permissions. Serve files through a handler or from a **separate cookieless domain** (e.g. `usercontent-example.net`), so any script that slips through can't reach your main origin's cookies.
5. **Serve with safe headers**: correct `Content-Type`, `X-Content-Type-Options: nosniff`, and `Content-Disposition: attachment` for anything that isn't displayed inline. A restrictive CSP on the user-content domain helps too.
6. **Avoid SVG** for user uploads unless you sanitize it thoroughly, or rasterize it.
7. **Enforce limits**: maximum bytes (at the reverse proxy *and* in the app), maximum pixel dimensions, and rate limits per user.
8. **Malware scanning** where your threat model calls for it.
9. **Authorization**: users can only replace their own avatar, and private files aren't reachable by guessable URLs.

**Pentest checks:** double extensions (`avatar.php.jpg`), case variants (`.pHp`), null bytes and trailing dots in legacy stacks, polyglot files, SVG with script, oversized dimensions, and whether uploaded files are reachable and executed.
"""], ["file-upload", "rce", "secure-design"])

# ---------------------------------------------------------------- network / AD
add("net-001", "network_infrastructure", "llmnr_nbtns", "intermediate", [r"""
Our internal pentest report says "LLMNR/NBT-NS poisoning allowed credential capture." What does that mean and how do we fix it?
""", r"""
**What happened**

When a Windows host can't resolve a name through DNS (for example, someone mistypes `\\fileserv` instead of `\\fileserver`), it can fall back to broadcast/multicast protocols: **LLMNR** (UDP 5355) and **NetBIOS Name Service** (UDP 137). Any machine on the local network segment can answer *"that's me."* The tester ran a responder tool, answered those queries, and the victim's computer then tried to authenticate to the tester's machine, sending a **NetNTLMv2 challenge-response**. That response can be:
- **Cracked offline** if the password is weak, giving the cleartext password, or
- **Relayed** in real time to another server that doesn't require SMB signing or other relay protections, so the tester authenticates as the victim without cracking anything.

**Remediation**
1. **Disable LLMNR** with Group Policy: *Computer Configuration → Administrative Templates → Network → DNS Client → Turn off multicast name resolution = Enabled*.
2. **Disable NetBIOS over TCP/IP** on interfaces: through DHCP option (Microsoft vendor option 001 = 2), per-adapter settings, or a startup script. Test legacy dependencies first.
3. **Consider mDNS** too. Newer Windows versions also use multicast DNS (UDP 5353), which can be abused in a similar way, so evaluate disabling it where it isn't needed.
4. **Reduce the value of captured hashes:**
   - **Require SMB signing** on all servers and clients, and enable **LDAP signing and channel binding** and **Extended Protection for Authentication** on web services (e.g. AD CS web enrollment, Exchange), to block relay.
   - Enforce long passphrases so NetNTLMv2 responses can't realistically be cracked.
   - Restrict and audit NTLM usage, moving toward Kerberos-only where you can.
5. **Detection:** IDS signatures or tools that send decoy LLMNR/NBT-NS queries for names that don't exist and alert when something answers. That reveals poisoning on the network.

**Verify the fix** by re-running the tester's capture from the same network segment. No queries should appear.
"""], ["active-directory", "llmnr", "ntlm-relay", "smb-signing"])

add("net-002", "network_infrastructure", "kerberoasting", "advanced", [r"""
Explain Kerberoasting for our blue team: how it works, how to detect it, and how to mitigate it.
""", r"""
**How it works**
1. Any authenticated domain user can request a Kerberos **service ticket (TGS)** for any account that has a **Service Principal Name (SPN)** registered.
2. Part of that ticket is encrypted with a key derived from the **service account's password**.
3. The attacker requests tickets for service accounts (often user accounts with SPNs, e.g. `svc_sql`) and **cracks them offline**. The domain controller never sees a failed login.
4. Tickets encrypted with **RC4 (etype 23 / 0x17)** are much faster to crack than AES-encrypted ones, but **AES tickets can still be cracked** if the password is weak. Service accounts with weak, old passwords and high privileges (frequently over-privileged, sometimes Domain Admin) make this one of the most common AD escalation paths.

**2026 change:** Under CVE-2026-20833, Windows updates from April 2026 put domain controllers into enforcement mode, and the July 2026 updates removed the option to roll back. For accounts **without** an explicit `msDS-SupportedEncryptionTypes` value, a patched KDC now assumes AES-SHA1 only (`DefaultDomainSupportedEncTypes` = 0x18). RC4 tickets are still issued where admins have explicitly allowed RC4 on an account or on the DC. Those exceptions, and any unpatched DCs, are exactly what attackers look for.

**Detection**
- **Event ID 4769** ("A Kerberos service ticket was requested") on domain controllers. Look for:
  - **Ticket Encryption Type 0x17 (RC4)**. On DCs with the 2026 RC4 enforcement updates this should be rare, so each one deserves a look. Recent Windows updates (part of the same RC4 rollout) added fields to 4768/4769 events showing which encryption types the account supports, which helps you find accounts still allowed to use RC4.
  - One account requesting tickets for **many different SPNs** in a short period
  - Requests for service accounts that are rarely used
- Exclude computer accounts (names ending in `$`) and known-good services to reduce noise.
- **Honeypot SPN:** create a decoy user account with an SPN that nothing legitimate ever uses, and alert on any 4769 for it. This gives very high signal.

**Mitigation**
1. **Use group Managed Service Accounts (gMSA)** where possible. Their passwords are 120+ characters, rotated automatically, and effectively uncrackable.
2. For accounts that must stay as regular users: **long random passwords (25+ characters)**, rotated regularly, stored in a vault.
3. **Eliminate RC4.** Keep DCs patched (the 2026 updates make AES the default), find accounts that explicitly allow RC4 and remove that setting, and make sure service accounts have AES keys. An account whose password hasn't been reset since AES was introduced may lack them, so reset its password. Microsoft's `Get-KerbEncryptionUsage.ps1` script and the KDCSVC audit events (System log, IDs 201–209) help find remaining RC4 dependencies. Removing RC4 slows cracking down but **doesn't replace strong passwords**.
4. **Least privilege**: service accounts shouldn't be in Domain Admins or other privileged groups. Review with tools like BloodHound or PingCastle.
5. **Remove unneeded SPNs** from user accounts, and inventory SPNs regularly (`setspn -Q */*` or LDAP queries).

**Related attack:** *AS-REP roasting* targets accounts with "Do not require Kerberos preauthentication" enabled. Find and fix those accounts (and watch Event ID 4768 with pre-authentication type 0).
"""], ["active-directory", "kerberos", "kerberoasting", "detection", "windows-events"])

add("net-003", "network_infrastructure", "password_spraying_detection", "intermediate", [r"""
How can we detect password spraying against Active Directory using Windows event logs?
""", r"""
**What password spraying looks like**

Instead of many passwords against one account (which triggers lockout), the attacker tries **one or a few common passwords against many accounts**, staying under the lockout threshold. The pattern to hunt for is **one source, many accounts, few attempts per account**.

**Key events**

| Event ID | Log / where | Meaning | What to look for |
|---|---|---|---|
| **4625** | Security, on the authenticating host | Account failed to log on | Status `0xC000006D` with SubStatus `0xC000006A` (wrong password) or `0xC0000064` (user doesn't exist), across many usernames from one source IP/workstation |
| **4771** | Security, on DCs | Kerberos pre-authentication failed | Failure code **0x18** (bad password) for many accounts from one client address |
| **4776** | Security, on DCs | NTLM credential validation | Error `0xC000006A` across many accounts |
| **4740** | Security, on DCs | Account locked out | A sudden cluster of lockouts suggests spraying that crossed the threshold |
| **4624** | Security | Successful logon | **Correlate:** a success for one of the targeted accounts right after the burst of failures may be a compromised account |

**Detection logic (pseudo-query)**
```
failed_logons (4625, 4771, 4776)
| where time in last 30m
| group by source_ip
| where distinct(target_account) >= 15 and count() / distinct(target_account) <= 3
```
Tune the thresholds to your environment.

**Also watch outside AD:** password spraying very commonly hits **cloud identity providers**, VPN portals, and OWA/Exchange. Review sign-in logs there too, for example Entra ID sign-in logs, where error code 50126 means invalid credentials, alongside risky sign-in alerts.

**Mitigation:** MFA everywhere (especially for externally exposed authentication), banned-password lists (block "Season+Year" patterns such as `Summer2026!`), smart lockout, and blocking legacy authentication protocols that bypass MFA.
"""], ["active-directory", "password-spraying", "detection", "windows-events", "siem"])

add("net-004", "network_infrastructure", "smb_signing", "intermediate", [r"""
A scan flagged "SMB signing not required" on many internal servers. Is this really important?
""", r"""
Yes. In an internal network this is one of the most commonly exploited findings, even though scanners often rate it "Medium."

**Why it matters**

SMB signing cryptographically signs each SMB message, so it can't be tampered with in transit. If signing **isn't required**, an attacker on the network who can trigger or intercept an NTLM authentication can **relay** it to that server and authenticate as the victim. Common sources of that authentication include LLMNR/NBT-NS poisoning, coerced authentication techniques that make a server authenticate to the attacker, and malicious links to file shares. If the victim is a local administrator on the target, relaying can lead to remote code execution, credential dumping, and lateral movement.

**"Enabled" vs "required"**: Many systems *support* signing but don't *require* it. Relay is only blocked when the target server **requires** it.

**Remediation**
- Group Policy: *Computer Configuration → Policies → Windows Settings → Security Settings → Local Policies → Security Options*:
  - "Microsoft network server: Digitally sign communications (always)" = **Enabled**
  - "Microsoft network client: Digitally sign communications (always)" = **Enabled**
- **Defaults by version:**
  - Domain controllers have required SMB signing for clients connecting to them for many years.
  - **Windows 11 24H2** (Pro, Enterprise, Education) requires signing on both inbound and outbound connections by default. Home edition doesn't require it.
  - **Windows Server 2025** requires signing on **outbound** connections only, so a Server 2025 file server still accepts unsigned inbound sessions unless you require signing.
  - Windows Server 2022 and earlier, and Windows 10, don't require signing by default except for DCs and connections to SYSVOL/NETLOGON shares.
  - Upgraded systems and existing GPOs can override these defaults. **Check the effective setting** rather than assuming.
- Test performance and compatibility first. Signing adds CPU overhead (rarely an issue on modern hardware), and very old NAS devices, printers, or scanners may not support it.
- Combine with LDAP signing and channel binding, disabling LLMNR/NBT-NS, and reducing NTLM use to close the related relay paths.

**Verify** with e.g. `nmap --script smb2-security-mode -p445 <hosts>`, which should report "Message signing enabled and required," or the equivalent check in your scanner.
"""], ["smb", "ntlm-relay", "active-directory", "hardening"])

add("net-005", "network_infrastructure", "lsass_protection", "advanced", [r"""
How do we protect LSASS from credential dumping and detect attempts?
""", r"""
**Why LSASS**

The Local Security Authority Subsystem Service (`lsass.exe`) holds credential material for logged-on users (NTLM hashes, Kerberos tickets, and on badly configured systems, even reversible or cleartext credentials). Dumping its memory is a standard post-exploitation step (MITRE ATT&CK **T1003.001**).

**Protections**
1. **Credential Guard**: uses virtualization-based security to isolate secrets in a protected process (LSAIso), so even SYSTEM-level code can't read NTLM hashes or Kerberos TGTs from LSASS memory. Enabled by default on many recent Windows 11 Enterprise/Education configurations on capable hardware. Verify with `msinfo32` or the `Win32_DeviceGuard` WMI class.
2. **LSA Protection (RunAsPPL)**: runs LSASS as a Protected Process Light, blocking non-protected processes from opening it with read access. Set `HKLM\SYSTEM\CurrentControlSet\Control\Lsa\RunAsPPL` (DWORD `1`, or `2` for the newer configuration without UEFI lock) or use the corresponding policy, and audit compatibility of security products and smart-card drivers first.
3. **Attack Surface Reduction rule**: "Block credential stealing from the Windows local security authority subsystem" (Microsoft Defender).
4. **Disable WDigest credential caching**: make sure `UseLogonCredential` is **0** or absent on modern systems. Attackers sometimes set it to 1 to get cleartext passwords at the next logon, so alert on changes to it.
5. **Reduce credential exposure**: tiered administration (don't log on to workstations with domain admin accounts), LAPS or Windows LAPS for unique local admin passwords, the Protected Users group for privileged accounts, and Restricted Admin / Remote Credential Guard for RDP.

**Detection**
- **Sysmon Event ID 10 (ProcessAccess)** where `TargetImage` is `lsass.exe`, from unexpected source processes, especially with access masks that include `0x10` (PROCESS_VM_READ), e.g. `0x1010` or `0x1FFFFF`. Expect to tune for legitimate security tools.
- **Process creation (4688 with command-line logging, or Sysmon Event ID 1)** for known patterns such as `rundll32` with `comsvcs.dll` and `MiniDump`, `procdump` targeting lsass, or creation of `.dmp` files in unusual locations (Sysmon Event ID 11).
- Alerts from EDR / Defender for credential-access behavior.
- Registry changes to `RunAsPPL` or `WDigest\UseLogonCredential` (Sysmon Event IDs 12/13).
"""], ["lsass", "credential-access", "windows-hardening", "sysmon", "mitre-attack"])

add("net-006", "network_infrastructure", "linux_privesc_audit", "intermediate", [r"""
On an authorized internal test I have a low-privileged shell on a Linux server. What should I check for privilege escalation, and what would the remediation be for each?
""", r"""
Here's a systematic enumeration checklist. Each item is paired with its fix, which you can put straight into your report.

| Check | Command (read-only) | What's risky | Remediation |
|---|---|---|---|
| **Sudo rights** | `sudo -l` | `NOPASSWD` entries, or entries for binaries that can spawn shells or write files (editors, `find`, `tar`, interpreters). GTFOBins documents these. | Least-privilege sudo rules, no shell-capable binaries, full paths, avoid wildcards |
| **SUID/SGID binaries** | `find / -perm -4000 -type f 2>/dev/null` (and `-2000`) | Non-standard SUID binaries, or standard ones that shouldn't be SUID | Remove the SUID bit (`chmod u-s`) where it isn't required, and baseline/monitor |
| **File capabilities** | `getcap -r / 2>/dev/null` | e.g. `cap_setuid` on an interpreter, `cap_dac_read_search` | Remove unnecessary capabilities (`setcap -r`) |
| **Writable cron jobs / scripts** | `cat /etc/crontab; ls -la /etc/cron.*` | Root-run scripts or directories writable by your user | Correct ownership (root:root) and permissions (no group/world write) |
| **Writable service files / PATH hijack** | `systemctl list-unit-files`; check permissions of unit files and the binaries they execute | Writable systemd units or executables run as root; relative paths in root scripts | Fix permissions; use absolute paths |
| **Kernel/OS version** | `uname -a; cat /etc/os-release` | Unpatched local privilege escalation CVEs | Patch the kernel and reboot. **Don't run kernel exploits during a test without explicit approval.** They can crash production systems. |
| **Credentials in files** | `grep -rIl "password" /etc /opt /var/www 2>/dev/null`; shell history; `.env` files; config backups | Database or service credentials reused for root or other accounts | Secrets management, no plaintext credentials, unique passwords |
| **Group memberships** | `id` | Membership in `docker`, `lxd`, `disk`, or `adm` (log access) | The `docker` and `lxd` groups are effectively root. Treat them as admin groups. |
| **Readable sensitive files** | `ls -la /etc/shadow /etc/sudoers` and backups (`/var/backups`) | World-readable shadow file or backups | Correct permissions (shadow must not be world-readable: e.g. `640 root:shadow` on Debian/Ubuntu, `000 root:root` on RHEL-family) |
| **NFS exports** | `cat /etc/exports` | `no_root_squash` on writable exports | Use `root_squash` (the default) and restrict clients |
| **Internal-only services** | `ss -tlnp` | Databases and admin services bound to localhost with weak authentication | Authentication on internal services, least-privilege service accounts |

Automated helpers such as **LinPEAS** or **lynis** (a hardening audit tool) speed this up. Confirm their findings manually, and check that the RoE allows uploading tools to the host. Record every command and timestamp, and clean up any files you create.
"""], ["linux", "privilege-escalation", "hardening", "post-exploitation"])

# ---------------------------------------------------------------- cloud
add("cloud-001", "cloud", "s3_exposure", "beginner", [r"""
Our pentester found an S3 bucket that allows public listing. How do we fix it and make sure it doesn't happen again?
""", r"""
**Immediate steps**
1. **Confirm what was exposed.** List the objects and their sensitivity. Check **S3 server access logs** or **CloudTrail data events** (if enabled) for anonymous `ListBucket`/`GetObject` requests, to decide whether this is an incident needing notification.
2. **Remove public access:**
   - Enable **S3 Block Public Access** on the bucket (all four settings), and ideally at the **account level**.
   - Remove bucket policy statements with `"Principal": "*"` (or `{"AWS": "*"}`) that lack restrictive conditions.
   - Remove ACL grants to `AllUsers` / `AuthenticatedUsers`. New buckets default to **Object Ownership = Bucket owner enforced**, which disables ACLs. Apply that to older buckets too.
3. **If the content must be public** (e.g. website assets), serve it through **CloudFront with Origin Access Control** instead of making the bucket public, and never mix public assets with private data in the same bucket.
4. **Rotate any secrets** found in the bucket (keys, credentials in config files or backups).

**Prevent recurrence**
- Enable Block Public Access at the account level, and enforce it across accounts with an **SCP** that denies `s3:PutAccountPublicAccessBlock` (and `s3:PutBucketPublicAccessBlock` if you also lock bucket-level settings) except for a break-glass role.
- Turn on **AWS Config** rules (e.g. `s3-bucket-public-read-prohibited`, `s3-bucket-public-write-prohibited`) and/or **Security Hub** controls, and route findings to an alerting channel.
- Use **IAM Access Analyzer** to find buckets shared outside your account or organization.
- Enable default encryption (SSE-S3 is now on by default for new objects; consider SSE-KMS for sensitive data), versioning, and access logging.
- Add policy-as-code checks (e.g. Checkov, tfsec, cfn-nag) in CI to block public-bucket infrastructure-as-code before deployment.
"""], ["aws", "s3", "cloud-misconfiguration"])

add("cloud-002", "cloud", "iam_least_privilege", "intermediate", [r"""
Review this IAM policy attached to our application's EC2 role:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": "s3:*", "Resource": "*"},
    {"Effect": "Allow", "Action": ["iam:PassRole", "ec2:RunInstances"], "Resource": "*"},
    {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": "*"}
  ]
}
```
The app only reads and writes objects under `app-uploads-prod/uploads/` and reads one database secret.
""", r"""
**Findings**

1. **`s3:*` on `*`**: The role can read, write, and **delete** every bucket in the account, change bucket policies (`s3:PutBucketPolicy`) to make data public, and disable logging. If the app is compromised (e.g. via SSRF reaching IMDS credentials), the blast radius is the whole account's S3 data.
2. **`iam:PassRole` + `ec2:RunInstances` on `*`**: This is a **privilege escalation path**. An attacker with these credentials can launch a new instance and attach **any** role in the account whose trust policy allows EC2 (potentially an administrator role), then use that role's credentials. Nothing you've described requires these permissions.
3. **`secretsmanager:GetSecretValue` on `*`**: The role can read every secret in the account (other databases, API keys, third-party credentials) instead of the one it needs.

**Least-privilege rewrite** (replace the placeholders):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AppUploadsObjectAccess",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject"],
      "Resource": "arn:aws:s3:::app-uploads-prod/uploads/*"
    },
    {
      "Sid": "ListUploadsPrefixOnly",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::app-uploads-prod",
      "Condition": {"StringLike": {"s3:prefix": ["uploads/*"]}}
    },
    {
      "Sid": "ReadDbSecret",
      "Effect": "Allow",
      "Action": "secretsmanager:GetSecretValue",
      "Resource": "arn:aws:secretsmanager:REGION:ACCOUNT_ID:secret:prod/app/db-*"
    }
  ]
}
```

Notes:
- Object actions use the **object ARN** (`bucket/prefix/*`). `ListBucket` uses the **bucket ARN**, with an `s3:prefix` condition.
- Only include `s3:ListBucket` if the app really lists objects. Add `s3:DeleteObject` only if it deletes.
- Secrets Manager appends a random 6-character suffix to secret ARNs, which is why the resource ends in `-*`. Match it as tightly as you can.
- If the secret is encrypted with a customer-managed KMS key, the role also needs `kms:Decrypt` on that key, ideally restricted with the `kms:ViaService` condition.
- Remove the `PassRole`/`RunInstances` statement entirely. If it's ever needed, restrict `iam:PassRole` to specific role ARNs and add the `iam:PassedToService` condition.

**Validate** with IAM Access Analyzer policy validation, review "last accessed" data to confirm nothing breaks, and require IMDSv2 on the instance.
"""], ["aws", "iam", "least-privilege", "privilege-escalation"])

# ---------------------------------------------------------------- crypto
add("crypto-001", "cryptography", "password_storage", "intermediate", [r"""
How should we store user passwords in 2026? We're currently using SHA-256 with a salt.
""", r"""
**Salted SHA-256 isn't good enough.** SHA-256 is designed to be *fast*. Modern GPUs can compute billions of SHA-256 hashes per second, so if your database leaks, attackers can test enormous password dictionaries against each salted hash. Salting stops precomputed (rainbow table) attacks, but it doesn't slow down guessing.

**Use a dedicated password hashing function** (deliberately slow, and preferably memory-hard). OWASP's Password Storage Cheat Sheet recommends, in order of preference:

1. **Argon2id**: minimum configuration of **19 MiB memory, 2 iterations, parallelism 1** (OWASP also lists equivalent trade-offs, e.g. more memory with fewer iterations).
2. **scrypt**: e.g. N=2^17, r=8, p=1, when Argon2id isn't available.
3. **bcrypt**: work factor **10 or more**. bcrypt only uses the first **72 bytes** of input, and some implementations stop at a null byte, so be careful if you pre-hash long passwords.
4. **PBKDF2**: only when FIPS-140 compliance requires it, e.g. **PBKDF2-HMAC-SHA256 with 600,000 iterations**.

Tune parameters so hashing takes a fraction of a second on your servers, and revisit them as hardware improves.

**Migrating without forcing a reset**
- **Option A (rehash on login):** when a user logs in successfully, verify against the old SHA-256 hash, then immediately rehash the plaintext with Argon2id and replace the stored value. Users who never log in keep the weak hash.
- **Option B (wrap existing hashes, recommended so everyone is protected right away):** compute `argon2id(old_sha256_hash)` for every user now, store it with a marker for the scheme, and verify with `argon2id(sha256(salt + password))`. On each user's next login, convert to plain `argon2id(password)`.

**Also**
- Use a well-maintained library (e.g. `argon2-cffi` in Python, `password_hash()` in PHP). Don't implement it yourself.
- Optionally add a **pepper** (a secret key kept outside the database, e.g. in an HSM or secrets manager), applied as an HMAC.
- Pair strong hashing with MFA, breached-password checks at sign-up (e.g. k-anonymity range queries against Have I Been Pwned's Pwned Passwords), and rate limiting on login.
"""], ["password-hashing", "argon2", "bcrypt", "owasp"])

# hash identification example (values verified below)
add("crypto-002", "cryptography", "hash_identification", "beginner", [r"""
During an authorized assessment I found these values in a database dump. What kinds of hashes are they likely to be?

```
1) 5f4dcc3b5aa765d61d8327deb882cf99
2) 5baa61e4c9b93f3f0682250b6cf8331b7ee68fd8
3) 5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8
4) $2b$12$Q9ZSt8bTnBb3lr1yH5dZ8uQKX6bXAmJzA3a0nQe8V7QzM5nY1rC2e
5) $6$rounds=5000$saltsalt$...
```
""", r"""
Hash identification is based on **format and length**, and it's often ambiguous. Use context (the application, its framework, the column name) to confirm.

1. **32 hex characters (128 bits)**: most likely **MD5**. The same length also fits **NTLM** (MD4 of the UTF-16LE password) and other 128-bit hashes, so context matters: a Windows/AD source suggests NTLM, a web app's `users` table suggests MD5. *This particular value is the well-known MD5 of `password`.*
2. **40 hex characters (160 bits)**: most likely **SHA-1** (could also be RIPEMD-160). *It's the SHA-1 of `password`.*
3. **64 hex characters (256 bits)**: most likely **SHA-256** (could also be SHA3-256 or BLAKE2s-256). *It's the SHA-256 of `password`.*
4. **`$2b$12$…`, 60 characters total**: **bcrypt**. `2b` is the algorithm version, `12` is the cost factor (2^12 iterations of the key schedule), then 22 characters of salt and 31 characters of hash in bcrypt's base64 alphabet. (This one is a synthetic, format-valid example.)
5. **`$6$…`**: **SHA-512 crypt**, the traditional Linux `/etc/shadow` format. `rounds=5000` is the default round count (when the default is used, the `rounds=` field is normally omitted, e.g. `$6$salt$hash`), followed by the salt and then the hash. Recent Debian and Ubuntu releases default to **yescrypt (`$y$`)** instead.

**What this means for the report**
- Items 1–3 are **unsalted fast hashes**: a high-severity finding. Identical passwords produce identical hashes, and common passwords can be found instantly (as shown above). Recommend migrating to Argon2id or bcrypt.
- Item 4 is an acceptable modern scheme. Report the cost factor and check it against current guidance.
- Tools such as `hashid` or `name-that-hash` can list candidate algorithms, but always confirm against the source system.
- Handle recovered credentials according to the RoE. Store them encrypted, put only redacted evidence in the report, and destroy them at the end of the engagement.
"""], ["hashing", "hash-identification", "password-cracking", "evidence-handling"])

add("crypto-003", "cryptography", "tls_configuration", "intermediate", [r"""
A TLS scan of our public site shows:

```
TLS 1.0     offered
TLS 1.1     offered
TLS 1.2     offered
TLS 1.3     not offered
Ciphers:    includes TLS_RSA_WITH_3DES_EDE_CBC_SHA, TLS_RSA_WITH_AES_128_CBC_SHA
Certificate: RSA 2048, SHA-256, valid
HSTS:       not set
```
What should we change?
""", r"""
**Findings and fixes**

1. **TLS 1.0 and 1.1 enabled**: both protocols were formally deprecated by **RFC 8996** (2021), all major browsers have dropped support, and PCI DSS doesn't consider either version "strong cryptography" (its definition of "early TLS" includes at least 1.0 and 1.1). **Disable them.**
2. **TLS 1.3 not offered**: **enable it**. It removes legacy algorithms, always gives forward secrecy, and has a faster handshake.
3. **3DES cipher suite (`TLS_RSA_WITH_3DES_EDE_CBC_SHA`)**: its 64-bit block size makes it vulnerable to **SWEET32** birthday attacks. **Remove it.**
4. **`TLS_RSA_*` key exchange** (static RSA): no **forward secrecy**, so a future compromise of the private key would allow decryption of recorded traffic. Prefer **ECDHE** key exchange with **AEAD** ciphers (AES-GCM, ChaCha20-Poly1305), and drop CBC-mode suites unless an old-client requirement forces you to keep them.
5. **No HSTS**: add `Strict-Transport-Security: max-age=31536000; includeSubDomains` once all subdomains support HTTPS.

**The certificate is fine:** RSA-2048 with a SHA-256 signature meets current baseline requirements. ECDSA P-256 is a lighter alternative.

**Example nginx configuration** (similar to Mozilla's "intermediate" profile):

```nginx
ssl_protocols TLSv1.2 TLSv1.3;
ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305;
ssl_prefer_server_ciphers off;
add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
```
(The TLS 1.3 cipher suites are secure by default and aren't controlled by `ssl_ciphers`.)

Use the **Mozilla SSL Configuration Generator** for your exact server version, then rescan with `testssl.sh` or Qualys SSL Labs to confirm. Before you disable TLS 1.0/1.1, check traffic logs for legitimate old clients (embedded devices, legacy integrations).
"""], ["tls", "cipher-suites", "hsts", "hardening"])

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

# ---------------------------------------------------------------- validation
def roundup(x):
    i = round(x * 100000)
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0

def cvss31(vec):
    m = dict(p.split(":") for p in vec.split("/")[1:])
    AV = {"N": .85, "A": .62, "L": .55, "P": .2}[m["AV"]]
    AC = {"L": .77, "H": .44}[m["AC"]]
    changed = m["S"] == "C"
    PR = {"N": .85, "L": .68 if changed else .62, "H": .5 if changed else .27}[m["PR"]]
    UI = {"N": .85, "R": .62}[m["UI"]]
    cia = {"H": .56, "L": .22, "N": 0}
    iss = 1 - (1 - cia[m["C"]]) * (1 - cia[m["I"]]) * (1 - cia[m["A"]])
    imp = 7.52 * (iss - .029) - 3.25 * (iss - .02) ** 15 if changed else 6.42 * iss
    expl = 8.22 * AV * AC * PR * UI
    if imp <= 0:
        return 0.0
    return roundup(min(1.08 * (imp + expl), 10)) if changed else roundup(min(imp + expl, 10))

def md4(msg):  # pure-python MD4 for NTLM verification
    def F(x, y, z): return (x & y) | (~x & z)
    def G(x, y, z): return (x & y) | (x & z) | (y & z)
    def H(x, y, z): return x ^ y ^ z
    rol = lambda v, s: ((v << s) | (v >> (32 - s))) & 0xffffffff
    ml = len(msg) * 8
    msg += b"\x80" + b"\x00" * ((55 - len(msg)) % 64) + struct.pack("<Q", ml)
    a, b, c, dd = 0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476
    for off in range(0, len(msg), 64):
        X = struct.unpack("<16I", msg[off:off + 64]); A, B, C, D = a, b, c, dd
        for i, s in zip(range(16), [3, 7, 11, 19] * 4):
            k = i
            A = rol((A + F(B, C, D) + X[k]) & 0xffffffff, s); A, B, C, D = D, A, B, C
        for i, s in zip(range(16), [3, 5, 9, 13] * 4):
            k = (i % 4) * 4 + i // 4
            A = rol((A + G(B, C, D) + X[k] + 0x5a827999) & 0xffffffff, s); A, B, C, D = D, A, B, C
        for i, s in zip(range(16), [3, 9, 11, 15] * 4):
            k = [0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15][i]
            A = rol((A + H(B, C, D) + X[k] + 0x6ed9eba1) & 0xffffffff, s); A, B, C, D = D, A, B, C
        a, b, c, dd = (a + A) & 0xffffffff, (b + B) & 0xffffffff, (c + C) & 0xffffffff, (dd + D) & 0xffffffff
    return struct.pack("<4I", a, b, c, dd).hex()

errors = []
# CVSS checks + make sure every vector in text has a verified score
for e in EX:
    text = "\n".join(m["content"] for m in e["messages"])
    for vec, score in e["_cvss"]:
        got = cvss31(vec)
        if got != score:
            errors.append(f"{e['id']}: {vec} expected {score} got {got}")
    for vec in set(re.findall(r"CVSS:3\.1/[A-Z:/]+[A-Z]", text)):
        if vec not in dict(e["_cvss"]):
            errors.append(f"{e['id']}: unverified vector {vec}")
# hashes
assert hashlib.md5(b"password").hexdigest() == "5f4dcc3b5aa765d61d8327deb882cf99"
assert hashlib.sha1(b"password").hexdigest() == "5baa61e4c9b93f3f0682250b6cf8331b7ee68fd8"
assert hashlib.sha256(b"password").hexdigest() == "5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8"
assert md4(b"abc") == "a448017aaf21d8525fc10ae87aa6729d"  # RFC 1320 test vector
assert md4("password".encode("utf-16le")) == "8846f7eaee8fb117ad06bdd830b7586c"
bc = "$2b$12$Q9ZSt8bTnBb3lr1yH5dZ8uQKX6bXAmJzA3a0nQe8V7QzM5nY1rC2e"
assert len(bc) == 60 and re.fullmatch(r"\$2b\$12\$[./A-Za-z0-9]{53}", bc), len(bc)

ALLOWED_IP = re.compile(r"^(192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|10\.|192\.168\.|127\.0\.0\.[01]$|169\.254\.0\.0$|169\.254\.169\.254$|0\.0\.0\.0$)")
ids = set()
for e in EX:
    if e["id"] in ids: errors.append("dup id " + e["id"])
    ids.add(e["id"])
    roles = [m["role"] for m in e["messages"]]
    if roles[0] != "system" or roles[-1] != "assistant": errors.append(e["id"] + " role order")
    for i, r in enumerate(roles[1:]):
        if r != ("user" if i % 2 == 0 else "assistant"): errors.append(e["id"] + " alternation")
    for m in e["messages"]:
        if not m["content"].strip(): errors.append(e["id"] + " empty")
        for ip in re.findall(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])", m["content"]):
            if not ALLOWED_IP.match(ip): errors.append(f"{e['id']}: non-documentation IP {ip}")
        if m["content"].count("```") % 2: errors.append(e["id"] + " unbalanced code fence")

if errors:
    print("\n".join(errors)); sys.exit(1)

with open("cybersec_synthetic_dataset.jsonl", "w") as f:
    for e in EX:
        out = {k: v for k, v in e.items() if not k.startswith("_")}
        f.write(json.dumps(out, ensure_ascii=False) + "\n")

from collections import Counter
print(len(EX), "examples OK")
print(Counter(e["category"] for e in EX))
print(Counter(e["difficulty"] for e in EX))
