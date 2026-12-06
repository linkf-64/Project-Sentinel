"""Methodology, recon, web, network, cloud and crypto examples."""
from records import add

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
