#!/usr/bin/env python3
"""Group sigrok i2c annotations (sigrok-cli -A i2c) into transactions and print
them as AK4619-style register accesses: 'W 0x10 [reg]=val...' / 'R 0x10 [reg] -> val'."""
import re, sys, collections

def main(path):
    txs, cur = [], None
    for line in open(path, errors="replace"):
        m = re.match(r"\S+:\s*(.*)$", line.strip())
        if not m:
            continue
        a = m.group(1)
        if a.startswith("Start"):          # Start / Start repeat
            if cur is None or a == "Start":
                if cur: txs.append(cur)
                cur = {"seg": []}
            cur["seg"].append({"rw": None, "addr": None, "data": [], "nack": False})
        elif cur is None:
            continue
        elif a.startswith("Address write:") or a.startswith("Address read:"):
            s = cur["seg"][-1]
            s["rw"] = "W" if "write" in a else "R"
            s["addr"] = int(a.split(":")[1], 16)
        elif a.startswith("Data write:") or a.startswith("Data read:"):
            cur["seg"][-1]["data"].append(int(a.split(":")[1], 16))
        elif a == "NACK":
            cur["seg"][-1]["nack"] = True
        elif a == "Stop":
            txs.append(cur); cur = None
    if cur: txs.append(cur)

    addrs = collections.Counter()
    regs = {}
    for t in txs:
        segs = [s for s in t["seg"] if s["addr"] is not None]
        if not segs:
            continue
        s0 = segs[0]; addrs[s0["addr"]] += 1
        flag = " NACK" if any(s["nack"] and (s["rw"] == "W" or not s["data"]) for s in segs) else ""
        if len(segs) >= 2 and s0["rw"] == "W" and segs[1]["rw"] == "R" and s0["data"]:
            print("R 0x%02x [0x%02x] -> %s%s" % (s0["addr"], s0["data"][0],
                  " ".join("%02x" % b for b in segs[1]["data"]), flag))
        elif s0["rw"] == "W" and s0["data"]:
            reg, vals = s0["data"][0], s0["data"][1:]
            for i, v in enumerate(vals):
                regs[reg + i] = v          # AK4619 auto-increments the register address
            print("W 0x%02x [0x%02x] = %s%s" % (s0["addr"], reg,
                  " ".join("%02x" % b for b in vals) or "(addr only)", flag))
        else:
            print("%s 0x%02x %s%s" % (s0["rw"], s0["addr"],
                  " ".join("%02x" % b for b in s0["data"]), flag))
    print("\n# transactions: %d   devices: %s" % (len(txs),
          ", ".join("0x%02x(x%d)" % kv for kv in addrs.most_common()) or "none"))
    if regs:
        print("# final register image (reg=val):")
        print("  " + " ".join("%02x=%02x" % kv for kv in sorted(regs.items())))

if __name__ == "__main__":
    main(sys.argv[1])
