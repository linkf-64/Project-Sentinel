from tools.digest import clean_raw, digest, with_digest

FREE = """               total        used        free      shared  buff/cache   available
Mem:        16053324    11303572     2456672     6098920     8695868     4749752
Swap:       16053244     5714156    10339088
"""
FREE_H = """               total        used        free      shared  buff/cache   available
Mem:            15Gi        10Gi       2.3Gi       5.8Gi       8.3Gi       4.5Gi
Swap:           15Gi       5.4Gi       9.9Gi
"""
IP_BR = """lo               UNKNOWN        127.0.0.1/8 ::1/128
wlan0            UP             192.168.0.108/24 fe80::1/64
br-sentinel      UP             172.30.0.1/24
docker0          DOWN           172.17.0.1/16
virbr0           UP             192.168.122.1/24
"""
IP_ADDR = """1: lo: <LOOPBACK,UP> mtu 65536
    inet 127.0.0.1/8 scope host lo
2: enp3s0: <BROADCAST,MULTICAST,UP> mtu 1500
    inet 10.0.0.5/24 brd 10.0.0.255 scope global enp3s0
3: veth1@if2: <BROADCAST> mtu 1500
    inet 172.18.0.1/16 scope global veth1
"""
DF = """Filesystem     1K-blocks      Used Available Use% Mounted on
/dev/nvme0n1p2 495893504 137000000 358000000  28% /home
/dev/nvme0n1p2 495893504 137000000 358000000  28% /
tmpfs            8000000         0   8000000   0% /tmp
/dev/nvme0n1p1   4192256    500000   3692256  12% /boot
"""
SS = """State  Recv-Q Send-Q Local Address:Port  Peer Address:Port
LISTEN 0      512        127.0.0.1:11434      0.0.0.0:*
LISTEN 0      4096       0.0.0.0:22           0.0.0.0:*
LISTEN 0      4096       127.0.0.53%lo:53     0.0.0.0:*
"""


def test_free_uses_available_not_used():
    d = digest("free", FREE)
    assert d.startswith("RAM: 4.5 GiB available of 15.3 GiB total (10.8 GiB used).") and "Swap: 5.4 GiB used" in d
    assert digest("free -h", FREE_H).startswith("RAM: 4.5Gi available of 15Gi total")


def test_ip_separates_lan_from_virtual():
    d = digest("ip -br addr", IP_BR)
    assert d.startswith("Main IPv4: 192.168.0.108 (wlan0).")
    assert "172.30.0.1 (br-sentinel)" in d and "192.168.122.1 (virbr0)" in d and "127.0.0.1" not in d
    d = digest("ip addr", IP_ADDR)
    assert d.startswith("Main IPv4: 10.0.0.5 (enp3s0).") and "172.18.0.1 (veth1)" in d


def test_df_one_line_per_disk():
    d = digest("df", DF)
    assert d.count("/dev") == 0 and d.startswith("Disk: /: 341.4 GiB free") and "/boot" in d and "/tmp" not in d
    assert d.count("free of") == 2


def test_ss_local_vs_network():
    d = digest("ss -ltn", SS)
    assert "Reachable from the network: 0.0.0.0:22." in d
    assert "127.0.0.1:11434" in d.split("Local only:")[1] and "127.0.0.53%lo:53" in d.split("Local only:")[1]


def test_no_digest_for_pipes_unknown_or_bad_output():
    assert digest("free | grep Mem", FREE) is None
    assert digest("uname -a", "Linux x 6.1") is None
    assert digest("free", "garbage") is None
    assert digest("ss -tn", SS) is None            # not a listening query


def test_with_digest_and_clean_raw():
    d, text = with_digest("free", FREE)
    assert text.startswith(d + "\n--- raw output ---\n") and "Mem:" in text
    assert clean_raw("\x1b[31mred\x1b[0m\n\n\n\nx  \n") == "red\n\nx"
    d, text = with_digest("uname -a", "Linux\n")
    assert d is None and text == "Linux"
