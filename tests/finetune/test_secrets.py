from finetune.secrets import find_secrets, scrub

AWS = "AKIAIOSFODNN7EXAMPLE"
KEY = "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\ndef\n-----END RSA PRIVATE KEY-----"


def test_aws_and_private_key_scrubbed():
    out, found = scrub(f"key {AWS}\n{KEY}\nend")
    assert AWS not in out and "MIIEabc" not in out
    assert "[REDACTED:aws-access-key]" in out and "[REDACTED:private-key]" in out
    assert {f.kind for f in found} == {"aws-access-key", "private-key"}


def test_assignments_tokens_and_urls():
    text = ('password = "hunter2hunter2"\napi_key: abcd1234efgh5678\n'
            'token=ghp_' + "a" * 36 + '\nhttp://admin:s3cretpw@10.0.0.5/x\n'
            'curl -H "Authorization: Bearer ' + "x1" * 15 + '"\nhydra -l root --password Sup3rS3cret ssh://h')
    out, found = scrub(text)
    for secret in ("hunter2hunter2", "abcd1234efgh5678", "s3cretpw", "Sup3rS3cret", "a" * 36, "x1" * 15):
        assert secret not in out
    assert len(found) >= 6


def test_placeholders_are_not_flagged():
    for ok in ("password: <your-password>", "token=$TOKEN", "api_key = changeme", "nmap -p 80 10.0.0.1",
               "the password field is vulnerable"):
        assert find_secrets(ok) == [], ok


def test_scrub_is_deterministic_and_idempotent():
    text = f"a {AWS} b password=hunter2hunter2"
    once, _ = scrub(text)
    assert once == scrub(text)[0]
    assert scrub(once)[1] == []


def test_finding_never_contains_value_and_has_line():
    (f,) = find_secrets(f"x\ny {AWS}")
    assert f.line == 2 and AWS not in f.describe()


def test_no_false_positive_on_hyphenated_words_and_arns():
    from finetune.secrets import find_secrets
    assert find_secrets("Use banned-password lists and breached-password checks at sign-up.") == []
    assert find_secrets('"Resource": "arn:aws:secretsmanager:REGION:ACCOUNT_ID:secret:prod/app/db-*"') == []
    # real cases still found
    assert find_secrets("mysql -u root --password=Hunter2024 db")
    assert find_secrets("secret: s3cr3tValue99")
