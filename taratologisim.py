#!/usr/bin/env python3
"""
tara2logisim.py - turn a TARA16 emulator memory dump (CSV) into Logisim RAM image files.


Usage  : python3 tara2logisim.py memory_dump_first20primes.csv -o prime20
              -> prime20_RAM1.hex  prime20_RAM2.hex
         then in Logisim: right-click each RAM component -> "Load Image..." -> pick the file.

Options: --swap             name the odd bank RAM1 and the even bank RAM2 instead
         --layout word16    ONE 16-bit-wide RAM:  <prefix>_RAM.hex, word j = {mem[2j], mem[2j+1]}
         --layout byte      ONE byte-wide RAM:    <prefix>_RAM.hex, entry j = mem[j]
         --format addressed write "v3.0 hex words addressed" instead of "v2.0 raw"
         --depth N          pad each file to N entries (e.g. 32768 for a full 32K x 8 bank)
         --outdir DIR       where to write the files (default: current directory)

Every run re-reads the files it wrote, rebuilds the memory and compares it with the CSV.
Addresses missing from the dump (and everything past its end) are zero.
"""
import argparse
import csv
import os
import sys


def parse_int(text):
    t = text.strip().lower()
    return int(t, 16) if t.startswith("0x") else int(t, 10)


def read_dump(path):
    mem, first = {}, True
    with open(path, newline="") as f:
        for ln, row in enumerate(csv.reader(f), 1):
            row = [c.strip() for c in row]
            if not row or not any(row) or row[0].startswith("#"):
                continue
            try:
                addr = parse_int(row[0])
            except ValueError:
                if first:                      # header line (address,hex,decimal)
                    first = False
                    continue
                raise SystemExit(f"{path}:{ln}: bad address '{row[0]}'")
            first = False
            if len(row) < 2 or not row[1]:
                raise SystemExit(f"{path}:{ln}: expected  address,hex[,decimal]")
            try:
                val = int(row[1], 16)
            except ValueError:
                raise SystemExit(f"{path}:{ln}: bad hex byte '{row[1]}'")
            if not 0 <= addr <= 0xFFFF:
                raise SystemExit(f"{path}:{ln}: address {addr:#x} outside 16-bit space")
            if not 0 <= val <= 0xFF:
                raise SystemExit(f"{path}:{ln}: value {val:#x} is not a byte")
            if len(row) >= 3 and row[2] != "" and int(row[2]) != val:
                raise SystemExit(f"{path}:{ln}: hex column ({val}) and decimal column ({row[2]}) disagree")
            if addr in mem and mem[addr] != val:
                raise SystemExit(f"{path}:{ln}: address {addr:#06x} appears twice with different values")
            mem[addr] = val
    if not mem:
        raise SystemExit(f"{path}: no data rows found")
    return mem


def to_bytes(mem):
    size = max(mem) + 1
    size += size & 1                           # whole words
    data = bytearray(size)
    for a, v in mem.items():
        data[a] = v
    return data


def write_image(path, words, digits, fmt, depth):
    words = list(words)
    if depth:
        if depth < len(words):
            raise SystemExit(f"--depth {depth} is smaller than the {len(words)} entries needed")
        words += [0] * (depth - len(words))
    with open(path, "w") as f:
        if fmt == "raw":
            f.write("v2.0 raw\n")
            for i in range(0, len(words), 8):
                f.write(" ".join(f"{w:0{digits}x}" for w in words[i:i + 8]) + "\n")
        else:
            f.write("v3.0 hex words addressed\n")
            adig = max(3, len(f"{len(words) - 1:x}"))
            for i in range(0, len(words), 8):
                f.write(f"{i:0{adig}x}: " + " ".join(f"{w:0{digits}x}" for w in words[i:i + 8]) + "\n")


def read_image(path):
    with open(path) as f:
        header = f.readline().strip()
        out = []
        for line in f:
            if header.startswith("v3.0"):
                line = line.split(":", 1)[1]
            for tok in line.split():
                if "*" in tok:
                    n, v = tok.split("*")
                    out += [int(v, 16)] * int(n)
                else:
                    out.append(int(tok, 16))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", help="TARA16 memory dump (address,hex,decimal)")
    ap.add_argument("-o", "--prefix", help="output prefix (default: CSV file name without extension)")
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--layout", choices=["split", "word16", "byte"], default="split")
    ap.add_argument("--format", choices=["raw", "addressed"], default="raw")
    ap.add_argument("--depth", type=int, default=0)
    ap.add_argument("--swap", action="store_true", help="odd bank = RAM1, even bank = RAM2")
    args = ap.parse_args()

    mem = read_dump(args.csv)
    data = to_bytes(mem)
    prefix = args.prefix or os.path.splitext(os.path.basename(args.csv))[0]
    os.makedirs(args.outdir, exist_ok=True)
    path = lambda tag: os.path.join(args.outdir, f"{prefix}_{tag}.hex")

    even, odd = list(data[0::2]), list(data[1::2])
    if args.layout == "split":
        (b1, n1), (b2, n2) = ((odd, "odd"), (even, "even")) if args.swap else ((even, "even"), (odd, "odd"))
        jobs = [(path("RAM1"), b1, 2, f"RAM1 = {n1} addresses"), (path("RAM2"), b2, 2, f"RAM2 = {n2} addresses")]
    elif args.layout == "word16":
        words = [(data[i] << 8) | data[i + 1] for i in range(0, len(data), 2)]
        jobs = [(path("RAM"), words, 4, "16-bit words {mem[2j], mem[2j+1]}")]
    else:
        jobs = [(path("RAM"), list(data), 2, "one byte per entry")]

    for p, words, digits, what in jobs:
        write_image(p, words, digits, args.format, args.depth)

    # ---- verify by reading the files back --------------------------------------------------
    back = [read_image(p) for p, *_ in jobs]
    if args.layout == "split":
        e, o = (back[1], back[0]) if args.swap else (back[0], back[1])
        rebuilt = bytearray()
        for j in range(max(len(e), len(o))):
            rebuilt += bytes([e[j] if j < len(e) else 0, o[j] if j < len(o) else 0])
    elif args.layout == "word16":
        rebuilt = bytearray()
        for w in back[0]:
            rebuilt += bytes([w >> 8, w & 0xFF])
    else:
        rebuilt = bytearray(back[0])
    ok = (all((rebuilt[a] if a < len(rebuilt) else 0) == v for a, v in mem.items())
          and not any(b for a, b in enumerate(rebuilt) if a not in mem))   # everything else is zero

    gaps = (max(mem) + 1) - len(mem)
    print(f"read {len(mem)} bytes from {args.csv}  (0x{min(mem):04X}..0x{max(mem):04X}, "
          f"{sum(1 for v in mem.values() if v)} non-zero, {gaps} missing addresses filled with 00)")
    for p, words, digits, what in jobs:
        print(f"wrote {p}: {len(words) if not args.depth else args.depth} entries, {what}")
    print("verify:", "OK - files rebuild the CSV exactly" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())