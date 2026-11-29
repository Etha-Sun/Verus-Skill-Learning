#!/usr/bin/env python3
"""Function-level diff of two oss-verify builds of the same fuzz target.

Reads the layout trees (`map`, `sections.tsv`) and the plain binaries of a
base and a new build and reports how much machine code a source change moved.

  code_changed : function whose pre-relocation bytes differ, or added/removed
  moved        : same pre-relocation bytes, different address
                 (moved_same_bytes counts those whose linked bytes are equal)
  bytes_differ : same pre-relocation bytes, but linked bytes differ
                 (relocated call targets or relaxation)
  stable       : same address and same linked bytes

Usage: bindiff.py BASE_DIR NEW_DIR TARGET   (each DIR holds layout/ and work/)
"""
import json
import re
import subprocess
import sys

MAP_RE = re.compile(r"^\s*([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)\s+\d+\s+(\S.*):\((\.text[^)]*)\)\s*$")


def load(d, target):
    lay = f"{d}/layout/plain/{target}"
    binp = f"{d}/work/out/{target}/{target}.plain"
    hashes = {}
    for line in open(f"{lay}/sections.tsv"):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 7 and p[3].startswith(".text"):
            member = "" if p[2] == "-" else p[2]
            hashes.setdefault((p[0], member, p[3]), []).append(p[4])
    sec = subprocess.run(["readelf", "-SW", binp], capture_output=True, text=True).stdout
    m = re.search(r"\.text\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)", sec)
    taddr, toff, tsize = (int(x, 16) for x in m.groups())
    data = open(binp, "rb").read()
    fns, seen = {}, {}
    for line in open(f"{lay}/map"):
        m = MAP_RE.match(line)
        if not m:
            continue
        addr, size = int(m.group(1), 16), int(m.group(3), 16)
        src, name = m.group(4), m.group(5)
        mm = re.match(r"^(.*)\(([^()]*)\)$", src)
        f, member = (mm.group(1), mm.group(2)) if mm else (src, "")
        key3 = (f, member, name)
        k = seen.get(key3, 0); seen[key3] = k + 1
        hs = hashes.get(key3, [])
        h = hs[k] if k < len(hs) else None
        if size == 0:
            continue
        raw = data[toff + addr - taddr: toff + addr - taddr + size]
        fns[key3 + (k,)] = {"addr": addr, "size": size, "hash": h, "bytes": raw}
    return fns, tsize


def main():
    base, new, target = sys.argv[1:4]
    A, asz = load(base, target)
    B, bsz = load(new, target)
    out = {"functions_base": len(A), "functions_new": len(B), "text_base": asz, "text_new": bsz,
           "code_changed": 0, "moved": 0, "moved_same_bytes": 0, "bytes_differ": 0, "stable": 0,
           "bytes_code_changed": 0, "bytes_moved": 0, "bytes_bytes_differ": 0, "bytes_stable": 0,
           "changed_names": []}
    for k in set(A) | set(B):
        a, b = A.get(k), B.get(k)
        size = (b or a)["size"]
        if a is None or b is None or a["hash"] is None or a["hash"] != b["hash"]:
            c = "code_changed"; out["changed_names"].append(k[2].replace(".text.", ""))
        elif a["addr"] != b["addr"]:
            c = "moved"
            out["moved_same_bytes"] += a["bytes"] == b["bytes"]
        elif a["bytes"] != b["bytes"]:
            c = "bytes_differ"
        else:
            c = "stable"
        out[c] += 1; out["bytes_" + c] += size
    out["changed_names"] = sorted(out["changed_names"])[:12]
    print(json.dumps(out))


if __name__ == "__main__":
    main()
