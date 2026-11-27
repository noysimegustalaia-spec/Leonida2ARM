#!/usr/bin/env python3
"""
rtti_scan.py - extract and classify MSVC RTTI class names from the game binary.

RTTI is the cheapest map of a stripped MSVC binary that exists. Every class
that takes part in polymorphism leaves a type descriptor string in .rdata, and
those strings are the real names: `.?AVsysJobScheduler@@` is not a guess.

The classification below is the one that matters for the 10-week plan: it tells
you immediately whether the scheduler, the spinlock and the streaming systems
are even reachable by name, which decides whether Ghidra scripts can find them
by symbol instead of by byte pattern.

Usage:
    python tools/rtti_scan.py game.exe
    python tools/rtti_scan.py game.exe --all --out rtti.txt
"""

import argparse
import os
import re
import sys
from collections import OrderedDict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pe_inspect import PE

# Keyword sets are matched against CamelCase tokens, not raw substrings.
# Substring matching is a trap here: "exception" contains "io", "available"
# contains "ai", so a naive `in` test puts std::exception in streaming/io.
BUCKETS = OrderedDict([
    ("scheduler/jobs", {
        "job", "jobs", "scheduler", "task", "tasks", "worker", "workers",
        "thread", "threads", "threadpool", "fiber", "coroutine", "dispatch",
        "parallel", "pool", "sync",
    }),
    ("locks/atomics", {
        "spinlock", "spin", "critical", "mutex", "semaphore", "atomic",
        "lockfree", "lockless", "rwlock", "guard", "scopedlock", "lock",
        "barrier", "condition", "wait",
    }),
    ("streaming/io", {
        "stream", "streaming", "asset", "assets", "package", "archive", "rpf",
        "reader", "writer", "read", "write", "decompress", "zlib", "async",
        "file", "files", "disk", "prefetch", "load", "loader",
    }),
    ("memory", {
        "alloc", "allocator", "heap", "arena", "buddy", "page", "pages",
        "virtual", "physical", "budget", "defrag", "memory", "mem",
    }),
    ("physics", {
        "physics", "rigid", "collision", "collider", "shape", "contact",
        "constraint", "solver", "buoyancy", "cloth", "rope", "ragdoll",
        "euphoria", "behavior", "behaviour",
    }),
    ("vehicles", {
        "vehicle", "car", "cars", "wheel", "wheels", "tyre", "tire",
        "suspension", "engine", "gearbox", "handling", "drivetrain",
        "trailer", "bike", "boat", "plane", "heli",
    }),
    ("peds/ai", {
        "ped", "peds", "pedestrian", "agent", "npc", "brain", "perception",
        "navmesh", "navigation", "cover", "combat", "crowd", "population",
        "traffic", "spawn",
    }),
    ("animation", {
        "anim", "animation", "skeleton", "bone", "bones", "rig", "blend",
        "clip", "mocap", "ik", "facial", "morph", "skin",
    }),
    ("audio", {
        "audio", "sound", "mixer", "bank", "awc", "opus", "xma", "reverb",
        "voice", "radio", "music",
    }),
    ("script/vm", {
        "script", "scripts", "bytecode", "opcode", "program", "mission",
        "missions", "objective", "vm",
    }),
    ("render/rhi", {
        "render", "renderer", "draw", "mesh", "shader", "pipeline", "texture",
        "material", "light", "shadow", "post", "blit", "swapchain", "d3d",
        "gfx", "gpu", "commandlist", "descriptor", "resource", "rhi",
    }),
    ("ui", {
        "hud", "widget", "menu", "scaleform", "font", "layout", "screen",
        "gui",
    }),
    ("network", {
        "net", "socket", "session", "peer", "replication", "rpc", "cloud",
        "matchmaking", "social",
    }),
])

_TOKEN_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z0-9]*|[a-z0-9]+")


def clean(name):
    """'.?AVsysJobScheduler@@' -> 'sysJobScheduler'."""
    if name.startswith(".?A"):
        name = name[4:]
    if name.endswith("@@"):
        name = name[:-2]
    return name


def tokens(name):
    out = []
    for part in re.split(r"[^A-Za-z0-9]+", name):
        out.extend(_TOKEN_RE.findall(part))
    return [t.lower() for t in out]


def classify(name):
    toks = set(tokens(name))
    for bucket, keys in BUCKETS.items():
        if toks & keys:
            return bucket
    return "other"


def main(argv=None):
    ap = argparse.ArgumentParser(description="RTTI scan and classification")
    ap.add_argument("path")
    ap.add_argument("--all", action="store_true", help="print every name, not just counts")
    ap.add_argument("--out", metavar="FILE", help="write the full name list")
    ap.add_argument("--top", type=int, default=12, help="examples per bucket")
    args = ap.parse_args(argv)

    pe = PE(args.path)
    names = [clean(n) for n in pe.scan_rtti()]

    if not names:
        print("no RTTI type descriptors found.")
        print("This usually means one of:")
        print("  - the binary was built with /GR- (RTTI disabled)")
        print("  - the binary is packed, so .rdata is compressed")
        print("  - it is a GDK build that strips type names")
        print("Either way, class names cannot be used to locate systems;")
        print("fall back to byte-pattern and string scanning.")
        return 1

    buckets = OrderedDict((b, []) for b in BUCKETS)
    buckets["other"] = []
    for n in names:
        buckets[classify(n)].append(n)

    print("=" * 72)
    print(" RTTI SCAN  %s" % args.path)
    print("=" * 72)
    print("total type names: %d" % len(names))
    print("")
    print("%-18s %6s" % ("bucket", "count"))
    print("-" * 26)
    for b, items in buckets.items():
        if items:
            print("%-18s %6d" % (b, len(items)))
    print("")

    for b, items in buckets.items():
        if not items:
            continue
        print("-- %s (%d) " % (b, len(items)) + "-" * max(0, 50 - len(b)))
        for n in items[:args.top]:
            print("   %s" % n)
        if len(items) > args.top:
            print("   ... +%d more" % (len(items) - args.top))
        print("")

    if args.all:
        print("-- all names " + "-" * 58)
        for n in sorted(names):
            print(n)

    if args.out:
        with open(args.out, "w") as f:
            for n in sorted(names):
                f.write(n + "\n")
        print("wrote %s (%d names)" % (args.out, len(names)))

    # The three questions the 10-week plan actually needs answered.
    print("-- plan gates " + "-" * 58)
    sched = buckets["scheduler/jobs"]
    locks = buckets["locks/atomics"]
    stream = buckets["streaming/io"]
    print("  week 1  scheduler reachable by name : %s (%d)" %
          ("YES" if sched else "NO", len(sched)))
    print("  week 2  spinlock reachable by name  : %s (%d)" %
          ("YES" if locks else "NO", len(locks)))
    print("  week 7  streaming reachable by name : %s (%d)" %
          ("YES" if stream else "NO", len(stream)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
