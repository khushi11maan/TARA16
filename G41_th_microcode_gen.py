#!/usr/bin/env python3
"""
======================  CONTROL WORD (same 24 bits as TH5, no wire moves)  ======================
  bit  2:0  BUS_SOURCE   0 none | 1 PC | 2 ALU | 3 TARGET (was ACC) | 4 RF(QA) | 5 IMM | 6 MDR
  bit  3    PC_SEL       1 = PC+2, 0 = bus
  bit  4    PC_LOAD
  bit  5    RF_WRITE
  bit  6    IR_LOAD
  bit  7    RF_IDX_SEL[0]   (was ACC_LOAD)
  bit  8    B_SEL        0 = QB, 1 = imm_ext.OUT16
  bit  9    MDR_LOAD
  bit 10    MAR_LOAD
  bit 11    RF_IDX_SEL[1]   (was MDR_SEL)
  bit 12    MEM_READ     also selects the MDR input: 1 = RAM, 0 = bus
  bit 17:13 ALU_SELECT   ISA opcode of the ALU function (ADD=9 ... SLT=19)
  bit 18    MEM_WRITE
  bit 19    STATUS_WE
  bit 20    IMM_SIGN  \\  imm_ext mode (1,0)=FORMAT value sign-extended (0,0)=zext imm8
  bit 23    IMM_ALT   /   (0,1)={imm8,00} (1,1)=00FF.   IMM_ALT doubles as BYTE for MDR loads.
  bit 21    STEP_RESET
  bit 22    HALT

  RF_IDX_SEL: 0 normal | 1 RD,RA forced to R6 | 2 RD,RA forced to R7 | 3 RA <- decoder RD (store data)
  
  MDR input (select = {BYTE, MEM_READ}): 0 bus | 1 RAM word | 2 {bus[7:0], MDR[7:0]} | 3 {00, DOUT[15:8]}

  TARGET = PC + (imm_ext.OUT16 << 1).  PC is already PC+2 at execute time, so jumps are relative to the
  
  NEXT instruction.  Memory is big-endian, byte addressable: word at A = { mem[A], mem[A+1] }.
  
  Extra FORMAT-driven hardware (no control bits): F3 -> RA=RD ; F5 -> RB=RA ; imm_ext F7 -> 0002.
=================================================================================================
"""
import argparse
import sys

FIELD_SPEC = [
    ("BUS_SOURCE", 3),                                       # [2:0]
    ("PC_SEL", 1), ("PC_LOAD", 1), ("RF_WRITE", 1),          # 3,4,5
    ("IR_LOAD", 1), ("RF_IDX_LO", 1), ("B_SEL", 1),          # 6,7,8
    ("MDR_LOAD", 1), ("MAR_LOAD", 1), ("RF_IDX_HI", 1),      # 9,10,11
    ("MEM_READ", 1),                                         # 12
    ("ALU_SELECT", 5),                                       # 17:13
    ("MEM_WRITE", 1), ("STATUS_WE", 1),                      # 18,19
    ("IMM_SIGN", 1), ("STEP_RESET", 1), ("HALT", 1),         # 20,21,22
    ("IMM_ALT", 1),                                          # 23
]
FIELDS = {}
_shift = 0
for _n, _w in FIELD_SPEC:
    FIELDS[_n] = (_shift, _w)
    _shift += _w
WIDTH = _shift
ROM_WORDS = 2048

SPLIT = {"RF_IDX_SEL": ("RF_IDX_LO", "RF_IDX_HI")}          # logical 2-bit field = {HI, LO}
ALIAS = {"BYTE": "IMM_ALT"}                                  # BYTE shares the IMM_ALT wire
_pieces = {p for pair in SPLIT.values() for p in pair}
LOGICAL = [n for n, _ in FIELD_SPEC if n not in _pieces] + list(SPLIT)
MULTI = {"BUS_SOURCE", "ALU_SELECT", "RF_IDX_SEL"}

BUS = dict(NONE=0, PC=1, ALU=2, TARGET=3, RF=4, IMM=5, MDR=6)

IMM = dict(SEXT=dict(IMM_SIGN=1, IMM_ALT=0), ZEXT8=dict(IMM_SIGN=0, IMM_ALT=0),
           HIGH8=dict(IMM_SIGN=0, IMM_ALT=1), MASK_LO=dict(IMM_SIGN=1, IMM_ALT=1))

IDX = dict(NORMAL=0, R6=1, R7=2, DATA=3)

ALU = dict(ADD=9, SUB=10, AND=13, OR=14, XOR=15, NOT=16, SHL=17, SHR=18, SLT=19)

OP = dict(NOP=0, HLT=1, MOV=2, LIL=3, LIH=4, LDW=5, STW=6, LDB=7, STB=8,
          ADD=9, SUB=10, ADDI=11, MUL=12, AND=13, OR=14, XOR=15, NOT=16,
          SHL=17, SHR=18, SLT=19, BZ=20, BN=21, JMP=22, CALL=23, RET=24,
          PUSH=25, POP=26)

STATUS_ON_ALU = True

CONDITION_VAR = {OP["BZ"]: "Z", OP["BN"]: "N"}


def W(**kw):
    w = {n: 0 for n in LOGICAL}
    for k, v in kw.items():
        k = ALIAS.get(k, k)
        if k not in w:
            raise KeyError("unknown control field " + k)
        w[k] = int(v)
    return w


def pack(w):
    v = 0
    for n in LOGICAL:
        x = w[n]
        if n in SPLIT:
            lo, hi = SPLIT[n]
            if not 0 <= x < 4:
                raise ValueError(f"field {n}={x} does not fit in 2 bits")
            v |= (x & 1) << FIELDS[lo][0]
            v |= (x >> 1) << FIELDS[hi][0]
        else:
            s, wd = FIELDS[n]
            if not 0 <= x < (1 << wd):
                raise ValueError(f"field {n}={x} does not fit in {wd} bits")
            v |= x << s
    return v


def unpack(v):
    w = {}
    for n in LOGICAL:
        if n in SPLIT:
            lo, hi = SPLIT[n]
            w[n] = ((v >> FIELDS[lo][0]) & 1) | (((v >> FIELDS[hi][0]) & 1) << 1)
        else:
            s, wd = FIELDS[n]
            w[n] = (v >> s) & ((1 << wd) - 1)
    return w


# ----------------------------------------------------------------------------
BLANK = W()
SAFE = W(STEP_RESET=1)
RESET = W(STEP_RESET=1)

FETCH = [
    W(BUS_SOURCE=BUS["PC"], MAR_LOAD=1),                                  # MAR <- PC
    W(MEM_READ=1, MDR_LOAD=1, PC_SEL=1, PC_LOAD=1),                       # MDR <- M[MAR]; PC <- PC+2
    W(BUS_SOURCE=BUS["MDR"], IR_LOAD=1),                                  # IR <- MDR
]


def alu_step(fn, b_imm=False, imm=None, last=True):
    kw = dict(BUS_SOURCE=BUS["ALU"], ALU_SELECT=ALU[fn], RF_WRITE=1,
              B_SEL=int(b_imm), STATUS_WE=int(last and STATUS_ON_ALU))
    if b_imm:
        kw.update(imm or IMM["SEXT"])
    return W(**kw)


def ea_step():            # MAR <- QA(base) + ext(off5), MAR loaded from the ALU result on the bus
    return W(BUS_SOURCE=BUS["ALU"], ALU_SELECT=ALU["ADD"], B_SEL=1, MAR_LOAD=1, **IMM["SEXT"])


def read_step(byte=False):   # MDR <- RAM[MAR]  (byte: {00, mem[A]})
    return W(MEM_READ=1, MDR_LOAD=1, BYTE=int(byte))


def rs_to_mdr(merge=False):  # data register -> bus -> MDR  (merge: only the high byte is replaced)
    return W(BUS_SOURCE=BUS["RF"], RF_IDX_SEL=IDX["DATA"], MDR_LOAD=1, BYTE=int(merge))


def write_step():
    return W(MEM_WRITE=1, BUS_SOURCE=BUS["MDR"])


def mdr_to_rd():
    return W(BUS_SOURCE=BUS["MDR"], RF_WRITE=1)


def jump_step():
    return W(BUS_SOURCE=BUS["TARGET"], PC_SEL=0, PC_LOAD=1, **IMM["SEXT"])


def branch(var):
    def prog(z, n):
        cond = z if var == "Z" else n
        t4 = W(ALU_SELECT=ALU["AND"], STATUS_WE=1)
        pre = [BLANK, t4, BLANK]
        return pre + [jump_step(), RESET] if cond else pre + [RESET]
    return prog


PROGRAM = {
    # ---------------- TH5 ----------------
    
    OP["NOP"]: [BLANK,RESET],
    OP["HLT"]: [W(HALT=1)] * 13,   
    OP["MOV"]: [BLANK,W(BUS_SOURCE=BUS["RF"], RF_WRITE=1), RESET],
    
    OP["LIL"]: [BLANK,W(BUS_SOURCE=BUS["IMM"], RF_WRITE=1, **IMM["ZEXT8"]), RESET],
    OP["LIH"]: [BLANK,alu_step("AND", True, IMM["MASK_LO"], last=False),
                alu_step("OR", True, IMM["HIGH8"]), RESET],
   
    OP["ADD"]: [BLANK,alu_step("ADD"), RESET],
    OP["SUB"]: [BLANK,alu_step("SUB"), RESET],
    OP["ADDI"]: [BLANK,alu_step("ADD", True), RESET],
    
    OP["AND"]: [BLANK,alu_step("AND"), RESET],
    OP["OR"]: [BLANK,alu_step("OR"), RESET],
    OP["XOR"]: [BLANK,alu_step("XOR"), RESET],
    OP["NOT"]: [BLANK,alu_step("NOT"), RESET],
   
    OP["SHL"]: [BLANK,alu_step("SHL", True), RESET],
    OP["SHR"]: [BLANK,alu_step("SHR", True), RESET],
    OP["SLT"]: [BLANK,alu_step("SLT"), RESET],
    
    # ---------------- TH6: memory ----------------
    OP["LDW"]: [BLANK,ea_step(), read_step(), mdr_to_rd(), RESET],
    OP["STW"]: [BLANK,ea_step(), rs_to_mdr(), write_step(), RESET],
   
    OP["LDB"]: [BLANK,ea_step(), read_step(byte=True), mdr_to_rd(), RESET],
    OP["STB"]: [BLANK,ea_step(), read_step(), rs_to_mdr(merge=True), write_step(), RESET],
   
    # ---------------- TH6: control transfer ----------------
    OP["JMP"]: [BLANK,jump_step(), RESET],
   
    OP["BZ"]: branch("Z"),
    OP["BN"]: branch("N"),
    
    OP["CALL"]: [BLANK,W(BUS_SOURCE=BUS["PC"], RF_WRITE=1, RF_IDX_SEL=IDX["R6"]), jump_step(), RESET],
    OP["RET"]: [BLANK,W(BUS_SOURCE=BUS["RF"], RF_IDX_SEL=IDX["R6"], PC_SEL=0, PC_LOAD=1), RESET],
    
    # ---------------- TH6: stack  ----------------
    
    OP["PUSH"]: [BLANK,W(BUS_SOURCE=BUS["ALU"], ALU_SELECT=ALU["SUB"], B_SEL=1, **IMM["SEXT"],
                   RF_IDX_SEL=IDX["R7"], RF_WRITE=1, MAR_LOAD=1),
                 W(BUS_SOURCE=BUS["RF"], MDR_LOAD=1),
                 write_step(), RESET],
    
    OP["POP"]: [BLANK,W(BUS_SOURCE=BUS["RF"], RF_IDX_SEL=IDX["R7"], MAR_LOAD=1),
                read_step(),
                mdr_to_rd(),
                W(BUS_SOURCE=BUS["ALU"], ALU_SELECT=ALU["ADD"], B_SEL=1, **IMM["SEXT"],
                  RF_IDX_SEL=IDX["R7"], RF_WRITE=1),
                RESET],
}


def addr(z, n, op, t):
    return (z << 10) | (n << 9) | (op << 4) | t


def all_addrs():
    for z in (0, 1):
        for n in (0, 1):
            for op in range(32):
                for t in range(16):
                    yield z, n, op, t, addr(z, n, op, t)


def build():
    rom = [pack(SAFE)] * ROM_WORDS
    explicit = set()
    for z in (0, 1):
        for n in (0, 1):
            for op in range(32):
                prog = PROGRAM.get(op, [])
                if callable(prog):
                    prog = prog(z, n)
                words = FETCH + list(prog)
                if op == OP["HLT"]:
                    # HALT gates only the datapath clock; the T-state counter keeps running.
                    # So HLT asserts HALT in ALL 16 states: once IR holds HLT nothing can ever change.
                    words = [W(HALT=1)] * 16
                assert len(words) <= 16, f"opcode {op} needs more than 16 T-states"
                for t, w in enumerate(words):
                    a = addr(z, n, op, t)
                    rom[a] = pack(w)
                    explicit.add(a)
    return rom, explicit


def states(rom, op, z, n):
    out = []
    for t in range(3, 16):
        w = unpack(rom[addr(z, n, op, t)])
        out.append(w)
        if w["STEP_RESET"] or w["HALT"]:
            break
    return out


# ----------------------------------------------------------------------------
# Consistency checks
# ----------------------------------------------------------------------------
def chk_one_bus_source(rom, explicit):
    return [f"addr {a:03x}: BUS_SOURCE={unpack(rom[a])['BUS_SOURCE']} is not a valid selector"
            for *_, a in all_addrs() if unpack(rom[a])["BUS_SOURCE"] not in BUS.values()]


def chk_termination(rom, explicit):
    errs = []
    for z in (0, 1):
        for n in (0, 1):
            for op in range(32):
                for t in range(3, 16):
                    a = addr(z, n, op, t)
                    w = unpack(rom[a])
                    if op in PROGRAM and a not in explicit:
                        errs.append(f"op {op} z{z} n{n}: T{t} undefined before termination")
                        break
                    if w["STEP_RESET"] or w["HALT"]:
                        break
                else:
                    errs.append(f"op {op} z{z} n{n}: never asserts STEP_RESET or HALT")
    return errs


def chk_mem(rom, explicit):
    errs = []
    for z, n, op, t, a in all_addrs():
        w = unpack(rom[a])
        if w["MEM_READ"] and w["MEM_WRITE"]:
            errs.append(f"op {op} T{t}: MEM_READ and MEM_WRITE both asserted")
        if w["MEM_WRITE"] and w["BUS_SOURCE"] != BUS["MDR"]:
            errs.append(f"op {op} T{t}: MEM_WRITE without MDR driving the bus")
    return errs[:20]


def chk_write_enables(rom, explicit):
    errs = []
    for z, n, op, t, a in all_addrs():
        w = unpack(rom[a])
        src = w["BUS_SOURCE"] != 0
        tag = f"op {op} T{t} z{z} n{n}"
        if (w["RF_WRITE"] or w["IR_LOAD"] or w["MAR_LOAD"]) and not src:
            errs.append(f"{tag}: bus-fed load/write with BUS_SOURCE=NONE")
        if w["PC_LOAD"] and not w["PC_SEL"] and not src:
            errs.append(f"{tag}: PC_LOAD from bus with BUS_SOURCE=NONE")
        if w["MDR_LOAD"] and not w["MEM_READ"] and not src:       # MEM_READ=0 -> MDR takes the bus
            errs.append(f"{tag}: MDR_LOAD from bus with BUS_SOURCE=NONE")
        if w["STATUS_WE"] and w["ALU_SELECT"] == 0:
            errs.append(f"{tag}: STATUS_WE with no ALU function selected")
        if w["BUS_SOURCE"] == BUS["ALU"] and w["ALU_SELECT"] not in ALU.values():
            errs.append(f"{tag}: ALU drives bus with invalid ALU_SELECT={w['ALU_SELECT']}")
    return errs[:20]


def chk_conditions(rom, explicit):
    errs = []
    for z, n, op, t, a in all_addrs():
        rel = CONDITION_VAR.get(op)
        if rel != "Z" and rom[a] != rom[addr(1 - z, n, op, t)]:
            errs.append(f"op {op} T{t}: depends on Z but is not Z-conditional")
        if rel != "N" and rom[a] != rom[addr(z, 1 - n, op, t)]:
            errs.append(f"op {op} T{t}: depends on N but is not N-conditional")
        if t < 3 and op != OP["HLT"] and rom[a] != pack(FETCH[t]):
            errs.append(f"op {op} T{t}: fetch word differs from the common sequence")
    for op in CONDITION_VAR:
        w = states(rom, op, 0, 0)[1]      # [0] is the BLANK at T3, [1] is the first real execute word
        if not w["STATUS_WE"] or w["PC_LOAD"]:
         errs.append(f"op {op}: first execute state must assert STATUS_WE and not touch PC")
    return errs[:20]


def chk_undefined(rom, explicit):
    errs = []
    for z, n, op, t, a in all_addrs():
        if op in PROGRAM or t < 3:
            continue
        w = unpack(rom[a])
        for f in ("RF_WRITE", "MEM_WRITE", "PC_LOAD", "STATUS_WE"):
            if w[f]:
                errs.append(f"undefined op {op} T{t}: {f} asserted")
    return errs


def chk_target(rom, explicit):
    ok_ops = {OP["JMP"], OP["BZ"], OP["BN"], OP["CALL"]}
    return [f"op {op} T{t}: TARGET bus source used outside JMP/BZ/BN/CALL"
            for z, n, op, t, a in all_addrs()
            if unpack(rom[a])["BUS_SOURCE"] == BUS["TARGET"] and op not in ok_ops]


def chk_alias(rom, explicit):
    """IMM_ALT is also the BYTE flag: harmless only if imm_ext is not consumed when MDR_LOAD=1."""
    errs = []
    for z, n, op, t, a in all_addrs():
        w = unpack(rom[a])
        if w["MDR_LOAD"] and w["IMM_ALT"] and (w["B_SEL"] or w["BUS_SOURCE"] in (BUS["IMM"], BUS["TARGET"])):
            errs.append(f"op {op} T{t}: BYTE (IMM_ALT) set while imm_ext is in use")
        if w["MDR_LOAD"] and w["IMM_SIGN"]:
            errs.append(f"op {op} T{t}: IMM_SIGN set during an MDR load")
    return errs[:20]


def chk_ordering(rom, explicit):
    errs = []

    def first(seq, pred):
        for i, w in enumerate(seq):
            if pred(w):
                return i
        return None

    r7w = lambda w: w["RF_WRITE"] and w["RF_IDX_SEL"] == IDX["R7"]
    for z in (0, 1):
        for n in (0, 1):
            s = states(rom, OP["PUSH"], z, n)
            a, b = first(s, r7w), first(s, lambda w: w["MEM_WRITE"])
            if a is None or b is None or a >= b or sum(map(bool, map(r7w, s))) != 1:
                errs.append("PUSH: must decrement R7 exactly once, before the store")
            s = states(rom, OP["POP"], z, n)
            a, b = first(s, lambda w: w["MEM_READ"]), first(s, r7w)
            if a is None or b is None or a >= b or sum(map(bool, map(r7w, s))) != 1:
                errs.append("POP: must load, then increment R7 exactly once (mirror of PUSH)")
            s = states(rom, OP["STB"], z, n)
            a = first(s, lambda w: w["MDR_LOAD"] and w["MEM_READ"] and not w["IMM_ALT"])
            b = first(s, lambda w: w["MDR_LOAD"] and not w["MEM_READ"] and w["IMM_ALT"])
            c = first(s, lambda w: w["MEM_WRITE"])
            if None in (a, b, c) or not a < b < c:
                errs.append("STB: must read the word, merge the byte, then write (no adjacent-byte damage)")
            s = states(rom, OP["CALL"], z, n)
            a = first(s, lambda w: w["RF_WRITE"] and w["RF_IDX_SEL"] == IDX["R6"])
            b = first(s, lambda w: w["PC_LOAD"])
            if None in (a, b) or a >= b:
                errs.append("CALL: R6 must be written before PC is updated")
            for name in ("LDW", "LDB", "STW", "STB", "PUSH", "POP"):
                s = states(rom, OP[name], z, n)
                if not any(w["MAR_LOAD"] and w["BUS_SOURCE"] in (BUS["ALU"], BUS["RF"]) for w in s):
                    errs.append(f"{name}: MAR is not loaded from the ALU/RF path")
    return sorted(set(errs))


CHECKS = [
    ("no control word selects more than one bus source (single encoded field, valid codes)", chk_one_bus_source),
    ("every implemented instruction reaches STEP_RESET or HALT", chk_termination),
    ("MEM_READ and MEM_WRITE never together; writes only with MDR on the bus", chk_mem),
    ("write enables always have valid source data", chk_write_enables),
    ("conditional words differ only in their own condition; BZ/BN latch status first; fetch is common", chk_conditions),
    ("undefined opcodes cannot modify RF, memory, PC or status after fetch", chk_undefined),
    ("TARGET bus source used only by JMP, BZ, BN, CALL", chk_target),
    ("shared wires: IMM_ALT as BYTE never collides with imm_ext use; MDR source follows MEM_READ", chk_alias),
    ("ordering: PUSH/POP mirrored, STB read-merge-write, CALL links before jumping, MAR from ALU/RF", chk_ordering),
]


def run_checks(rom, explicit, log):
    ok = True
    for title, fn in CHECKS:
        errs = fn(rom, explicit)
        log(f"[{'FAIL' if errs else 'PASS'}] {title}")
        for e in errs[:10]:
            log("        " + e)
        ok &= not errs
    return ok


# ----------------------------------------------------------------------------
def write_hex(path, rom):
    digits = (WIDTH + 3) // 4
    with open(path, "w") as f:
        f.write("v3.0 hex words addressed\n")
        for i in range(0, ROM_WORDS, 8):
            f.write(f"{i:03x}: " + " ".join(f"{v:0{digits}x}" for v in rom[i:i + 8]) + "\n")


def listing(rom, log):
    names = {v: k for k, v in OP.items()}
    digits = (WIDTH + 3) // 4
    for op in sorted(PROGRAM):
        log(f"-- {names.get(op, op)} (opcode {op})" + ("   [shown for Z=1,N=1]" if op in CONDITION_VAR else ""))
        for t in range(3, 16):
            a = addr(1, 1, op, t) if op in CONDITION_VAR else addr(0, 0, op, t)
            w = unpack(rom[a])
            on = [f"{k}={v}" if k in MULTI else k for k, v in w.items() if v]
            log(f"   T{t:<2} {rom[a]:0{digits}x}  " + " ".join(on))
            if w["STEP_RESET"] or w["HALT"]:
                break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="G41_control_rom.hex")
    ap.add_argument("--log", default="G41_control_rom.log")
    ap.add_argument("--listing", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    lines = []

    def log(s):
        print(s)
        lines.append(s)

    log(f"Control word: {WIDTH} bits, ROM {ROM_WORDS} x {WIDTH}, address = {{Z,N,OPCODE[4:0],TSTATE[3:0]}}")
    for n, (s, wd) in FIELDS.items():
        b = f"[{s}]" if wd == 1 else f"[{s + wd - 1}:{s}]"
        log(f"  bits {b:<7} {n}")
    rom, explicit = build()
    ok = run_checks(rom, explicit, log)
    if args.listing:
        listing(rom, log)
    if ok or args.force:
        write_hex(args.out, rom)
        log(f"wrote {args.out}")
    else:
        log("checks failed - hex not written (use --force to override)")
    with open(args.log, "w") as f:
        f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())