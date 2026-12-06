from finetune import leakage as L


def ex(user, answer="ok", **extra):
    return {"messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": user},
                         {"role": "assistant", "content": answer}], "_source": "src/a", **extra}


def synthetic(n_families=12, per_family=4):
    rows = []
    for f in range(n_families):
        for k in range(per_family):
            rows.append(
                ex(
                    f"Family{'x' * f} tool number {f} run on host{k}.acme-corp.example now please, step {chr(97 + f)}.",
                    answer=f"answer {f}-{k}",
                )
            )
    return rows


def test_skeleton_masks_hosts_ips_numbers_and_quotes():
    a = L.skeleton('Run nmap on shop.acme-corp.example port 443 with "-sV"')
    b = L.skeleton("run NMAP on 10.0.0.5 port 8080 with '-A'")
    assert "<host>" in a and "<ip>" in b
    assert L.skeleton("Scan 203.0.113.50 for me.") == L.skeleton("Scan 192.168.1.1 for me.")
    assert L.skeleton("What is XSS?") != L.skeleton("What is SQLi?")


def test_group_split_keeps_families_together():
    rows = synthetic()
    train, held = L.group_split(rows, lambda r: "s", 0.25, seed=1)
    assert held and train and len(train) + len(held) == len(rows)
    fam = lambda r: L.group_key(r)
    assert not {fam(r) for r in train} & {fam(r) for r in held}
    assert not L.find_leaks(train, held)


def test_family_field_overrides_skeleton():
    rows = [ex("Totally different words alpha", _family="f1"), ex("Another unrelated sentence beta", _family="f1"),
            ex("Something else gamma delta", _family="f2")]
    assert sorted(len(g) for g in L.build_groups(rows)) == [1, 2]


def test_leak_check_finds_skeleton_and_near_duplicate():
    train = [ex("Run a quick port scan on api.acme-corp.example."),
             ex("Explain in detail how kerberoasting works against service accounts in a Windows domain, "
                "including the ticket request, offline cracking and the mitigations for each stage.")]
    held = [ex("Run a quick port scan on shop.acme-corp.example."),
            ex("Explain in detail how kerberoasting works against service accounts in a Windows domain, "
               "including the ticket request, offline cracking and the mitigations for each stage!"),
            ex("What is a reverse proxy?")]
    leaks = L.find_leaks(train, held)
    assert {lk["eval_index"] for lk in leaks} == {0, 1}
    assert {lk["reason"] for lk in leaks} >= {"skeleton"}
    assert all(lk["jaccard"] <= 1.0 for lk in leaks)
    assert "eval :" in L.format_leaks(leaks, train, held)


def test_leak_check_clean_data_passes():
    assert L.find_leaks([ex("What is an attack surface?")], [ex("How do I read an nmap report?")]) == []


def test_near_duplicates_land_in_same_group():
    long = ("Explain in detail how kerberoasting works against service accounts in a Windows domain, "
            "including the ticket request, offline cracking and mitigations")
    rows = [ex(long), ex(long + " today"), ex("What is a reverse proxy?")]
    assert sorted(len(g) for g in L.build_groups(rows)) == [1, 2]


def test_split_is_deterministic_and_order_independent():
    rows = synthetic()
    a = L.group_split(rows, lambda r: "s", 0.25, seed=7)
    b = L.group_split(list(rows), lambda r: "s", 0.25, seed=7)
    c = L.group_split(list(reversed(rows)), lambda r: "s", 0.25, seed=7)
    d = L.group_split(rows, lambda r: "s", 0.25, seed=8)
    assert a == b
    key = lambda part: sorted(L.user_text(r) for r in part)
    assert key(a[1]) == key(c[1])
    assert key(a[1]) != key(d[1])


def test_eval_size_follows_share_per_stratum():
    rows = synthetic(20, 5)
    for i, r in enumerate(rows):
        r["_source"] = "x/one" if i < 50 else "y/two"
    _, held = L.group_split(rows, L.source_label, {"x": 0.2, "y": 0.1}.get, seed=0)
    n = {k: sum(1 for r in held if L.source_label(r) == k) for k in ("x", "y")}
    assert 5 <= n["x"] <= 20 and n["y"] <= 10
