#!/usr/bin/env python3
"""Offline UBoE evidence checks. Python 3.8+, standard library only."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
from ipaddress import IPv4Address, IPv4Network, IPv6Address
import json
from pathlib import Path
import re
from statistics import median
import sys


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(path):
    return Path(path).read_text(encoding="utf-8-sig")


def subnet(ip, mask, gw=None):
    addr = IPv4Address(ip)
    network = IPv4Network(f"{addr}/{mask}", strict=False)
    require(str(network.netmask) == mask, f"expected dotted netmask, got {mask}")
    for value in [addr] + ([IPv4Address(gw)] if gw else []):
        require(value in network and value not in (network.network_address,
                network.broadcast_address) and not (value.is_multicast or value.is_loopback
                or value.is_unspecified), f"{value} is not a usable host in {network}")
    require(ip != gw, f"IP and gateway are identical: {ip}")


def plan(a):
    cfg, topo = {}, {}
    for line in read(a.conf).splitlines():
        m = re.fullmatch(r"\s*(address|netmask|gateway)_(\d+)\s*=\s*([^#\s]+)\s*(?:#.*)?", line)
        if m:
            key, num, value = m.groups()
            row = cfg.setdefault(int(num), {})
            require(key not in row, f"duplicate {key}_{num}")
            row[key] = value
    obj = json.loads(read(a.topology))
    for rank in obj["rank_list"]:
        num = int(rank["device_id"])
        require(num not in topo, f"duplicate device {num} in topology")
        topo[num] = [entry["addr"] for level in rank["level_list"]
                     for entry in level["rank_addr_list"]
                     if entry.get("plane_id") == "plane_uboe"
                     and entry.get("addr_type") == "IPV4"]
    cards = [int(i) for i in a.cards.split(",")]
    require(len(set(cards)) == len(cards) and min(cards) >= 0, "invalid card list")
    addresses = [row["address"] for row in cfg.values() if "address" in row]
    require(len(addresses) == len(set(addresses)), "duplicate IP in hccn.conf")
    all_ips = [ip for group in topo.values() for ip in group]
    require(len(all_ips) == len(set(all_ips)), "duplicate plane_uboe IPv4 in topology")
    rows = []
    for i in cards:
        row = cfg.get(i, {})
        require(set(row) == {"address", "netmask", "gateway"}, f"card {i}: incomplete IP/mask/gateway")
        ip, mask, gw = row["address"], row["netmask"], row["gateway"]
        subnet(ip, mask, gw)
        require(gw not in addresses, f"card {i}: gateway is another device address")
        require(topo.get(i) == [ip], f"card {i}: expected exactly one matching plane_uboe IPv4")
        rows.append(f"card={i} ip={ip} netmask={mask} gateway={gw}")
    print("Historical candidates only. Confirm ownership, VLAN and allocation before use.")
    print(*rows, sep="\n")


def field(pattern, data):
    matches = re.findall(pattern, data, flags=re.I | re.M)
    require(len(matches) == 1, f"expected one match for {pattern!r}, got {len(matches)}")
    return matches[0]


def link(a):
    dev, bond = read(a.dev), read(a.bond_log)
    table = [[c.strip() for c in line.strip().strip("|").split("|")]
             for line in dev.splitlines() if line.strip().startswith("|")]
    ports = a.ports.split(",")
    require(len(set(ports)) == len(ports) and all(p.isdigit() for p in ports)
            and a.member_mbps > 0, "invalid member profile")
    errors = []

    def check(ok, label):
        print(("OK   " if ok else "CHECK") + " " + label)
        if not ok:
            errors.append(label)

    for port in ports:
        phy = [r for r in table if len(r) >= 5 and r[:2] == [a.udie, port] and r[3] == "ETH"]
        check(len(phy) == 1 and phy[0][4] == "UP" and phy[0][2].isdigit()
              and int(phy[0][2]) * 1000 == a.member_mbps,
              f"UDie {a.udie} ETH {port} capability and link: {[r[2:5] for r in phy]}")
    rows = [r for r in table if len(r) >= 5 and r[0] == a.bond]
    check(len(rows) == 1 and rows[0][3] == "802.3ad", f"{a.bond} 802.3ad")
    try:
        ip = field(r"^ipaddr:\s*([0-9.]+)\s*$", bond)
        mask = field(r"^netmask:\s*([0-9.]+)\s*$", bond)
        subnet(ip, mask)
        check(len(rows) == 1 and rows[0][1:3] == [ip, mask]
              and (not a.expected_ip or a.expected_ip == ip), f"bond IP {ip} {mask} vs dev_info and optional plan")
        if a.gateway:
            subnet(ip, mask, a.gateway)
            check(field(r"^default gateway:\s*([0-9.]+)\s*$", bond) == a.gateway
                  and re.search(r"^default via " + re.escape(a.gateway) + r" dev "
                                + re.escape(a.bond) + r"(?:\s|$)", bond, re.M),
                  f"default route via {a.gateway}")
    except ValueError as exc:
        check(False, f"IP/route: {exc}")
    eids = [r[2] for r in table if len(r) == 3 and r[0] == a.eid_device and r[1].isdigit()]
    try:
        check(bool(eids) and all(int(IPv6Address(e)) != 0 for e in eids),
              f"{a.eid_device} nonzero EID present (confirm UBoE mapping separately)")
    except ValueError as exc:
        check(False, f"EID: {exc}")
    try:
        def verify_status(interface, expected):
            status = field(r"(?s)^Settings for " + re.escape(interface) +
                           r":\s*(.*?)(?=^Settings for |^=== |\Z)", bond)
            speed = int(field(r"^\s*Speed:\s*(\d+)\s*Mb/s", status))
            check(speed == expected and field(r"^\s*Duplex:\s*(\w+)", status).lower() == "full"
                  and field(r"^\s*Link detected:\s*(\w+)", status).lower() == "yes",
                  f"{interface} full duplex, link and speed {speed} Mb/s")

        verify_status(a.bond, len(ports) * a.member_mbps)
        master, *slaves = re.split(r"^Slave Interface:\s*", bond.split("=== status ===")[0], flags=re.M)
        agg = field(r"^\s*Aggregator ID:\s*(\d+)", master)
        partner = field(r"^\s*Partner Mac Address:\s*([0-9a-f:]+)", master)
        check(int(field(r"^\s*Number of ports:\s*(\d+)", master)) == len(ports) == len(slaves)
              and len(set(s.splitlines()[0] for s in slaves)) == len(slaves)
              and field(r"^\s*MII Status:\s*(\w+)", master).lower() == "up"
              and re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", partner)
              and partner != "00:00:00:00:00:00", f"LACP partner {partner}, {len(slaves)} slaves")
        check(not re.search(r"Churn State:\s*churned", bond, re.I), "no active LACP churn")
        for slave in slaves:
            verify_status(slave.splitlines()[0].strip(), a.member_mbps)
            check(field(r"^MII Status:\s*(\w+)", slave).lower() == "up"
                  and field(r"^Aggregator ID:\s*(\d+)", slave) == agg
                  and int(field(r"^Speed:\s*(\d+)\s*Mbps", slave)) == a.member_mbps,
                  f"{slave.splitlines()[0]} up in aggregator {agg} at {a.member_mbps} Mb/s")
    except (ValueError, IndexError) as exc:
        check(False, f"bond status: {exc}")
    require(not errors, f"{len(errors)} check(s) need review")
    print("Snapshot only. Check LLDP, VLAN, counters, TLS and real traffic separately.")


def bench(a):
    tags = dict(benchmark="hixl_comm_bench", pattern="dual", transport="uboe",
                direction="D2rH", initiator_memory="device", target_memory="host",
                threads="1", batch_size="1", error_count="0", consistency="not_checked")
    for path in a.csv:
        reader = csv.DictReader(read(path).splitlines())
        names = reader.fieldnames or []
        require(len(names) == len(set(names)), f"{path}: duplicate column")
        rows = list(reader)
        require(len(rows) == 6, f"{path}: expected 6 rounds, got {len(rows)}")
        size = int(rows[0]["block_size"])
        require(size in (65536, 1048576) and (not a.block or size == a.block),
                f"{path}: unexpected block size {size}")
        values = []
        for i, row in enumerate(rows, 1):
            for key, expected in {**tags, "block_size": str(size)}.items():
                require(row.get(key) == expected, f"{path} round {i}: {key}={row.get(key)!r}, expected {expected}")
            v = Decimal(row["bandwidth_gbps"])
            require(v.is_finite() and v > 0, f"{path} round {i}: invalid bandwidth {v}")
            values.append(v)
        steady = values[1:]
        print(f"{Path(path).name} block={size} bytes/round={8388608 // size * size} "
              f"first={values[0]} median={median(steady)} range={min(steady)}..{max(steady)} "
              "GB/s errors=0/6 consistency=not_checked")


def samples(path, name, model, source=None):
    vals = {}
    for line in read(path).splitlines():
        if not line.startswith(name + "{"):
            continue
        m = re.fullmatch(r'[^{}]+\{(.*)\}\s+(\S+)(?:\s+\d+)?', line)
        require(m, f"{path}: unsupported metric format")
        labels = dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', m[1]))
        if labels.get("model_name") != model or source and labels.get("source") != source:
            continue
        key = tuple(sorted(labels.items()))
        value = Decimal(m[2])
        require(key not in vals and value.is_finite() and value >= 0, f"{path}: duplicate or invalid series")
        vals[key] = value
    require(vals, f"{path}: missing {name} for model={model}, source={source}")
    return vals


def kv(a):
    checks = [("P.prefill", a.p, "vllm:request_prefill_kv_computed_tokens_sum", None),
              ("D.external_kv", a.d, "vllm:prompt_tokens_by_source_total", "external_kv_transfer"),
              ("D.generation", a.d, "vllm:generation_tokens_total", None)]
    deltas = {}
    for label, paths, name, source in checks:
        before, after = [samples(path, name, a.model, source) for path in paths]
        require(before.keys() == after.keys(), f"{label}: changed label set, repeat with stable workers")
        changes = [after[k] - v for k, v in before.items()]
        require(min(changes) >= 0, f"{label}: counter reset")
        deltas[label] = sum(changes)
        print(f"{label} delta={deltas[label]}")
    require(min(deltas.values()) > 0, "insufficient cross-node KV evidence")
    print("Check request IDs, no concurrent traffic, transport logs and HTTP response.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    p = sub.add_parser("plan", help="match historical hccn.conf against same-machine topology")
    p.add_argument("conf")
    p.add_argument("topology")
    p.add_argument("--cards", required=True, help="comma-separated device IDs")
    p.set_defaults(run=plan)
    p = sub.add_parser("link", help="check a dev_info and combined bond snapshot")
    p.add_argument("dev")
    p.add_argument("bond_log")
    p.add_argument("--bond", required=True)
    p.add_argument("--eid-device", required=True, help="verified UBoE device name")
    p.add_argument("--udie", default="1")
    p.add_argument("--ports", default="8,9")
    p.add_argument("--member-mbps", type=int, default=200000)
    p.add_argument("--expected-ip")
    p.add_argument("--gateway")
    p.set_defaults(run=link)
    p = sub.add_parser("bench", help="check six-round UBoE D2rH initiator CSV(s)")
    p.add_argument("csv", nargs="+")
    p.add_argument("--block", type=int, choices=[65536, 1048576])
    p.set_defaults(run=bench)
    p = sub.add_parser("kv", help="compare isolated P/D vLLM Prometheus counters")
    p.add_argument("--model", required=True)
    for side in ("p", "d"):
        p.add_argument("--" + side, required=True, nargs=2, metavar=("BEFORE", "AFTER"))
    p.set_defaults(run=kv)
    a = parser.parse_args()
    try:
        a.run(a)
    except (ValueError, InvalidOperation, OSError, KeyError, TypeError, AttributeError, csv.Error) as exc:
        print(f"REVIEW: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
