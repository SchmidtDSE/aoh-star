"""Command line: aoh-star aoh | totals | start."""

import argparse

from . import build
from .sources import Sources


def h0_int(s: str) -> int:
    """An h0 cell as decimal or hex (e.g. 8029fffffffffff)."""
    return int(s) if s.isdigit() and len(s) > 15 else int(s, 16)


def main(argv=None):
    p = argparse.ArgumentParser(prog="aoh-star", description=__doc__)
    p.add_argument("--threads", type=int)
    p.add_argument("--memory-limit")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("aoh", help="AOH per (species, res-8 cell) for one h0 partition")
    a.add_argument("h0", type=h0_int, help="h0 cell, decimal or hex")
    a.add_argument("out", help="output root; writes <out>/h0=<h0>/data_0.parquet")
    a.add_argument("--block-res", type=int, default=3)
    a.add_argument("--all-categories", action="store_true",
                   help="AOH for every assessed species, not only NT-CR (those START weighs)")
    a.add_argument("--overwrite", action="store_true", help="recompute a partition already present at <out>")

    t = sub.add_parser("totals", help="global AOH per species")
    t.add_argument("aoh", help="AOH root written by `aoh`")
    t.add_argument("out", help="output parquet")

    s = sub.add_parser("start", help="START per res-8 cell and class")
    s.add_argument("aoh")
    s.add_argument("totals")
    s.add_argument("out", help="output root, partitioned by h0")
    s.add_argument("--cells", help="parquet with an h8 column limiting the cells scored")

    args = p.parse_args(argv)
    con = build.connect(args.threads, args.memory_limit)
    if args.cmd == "aoh":
        cats = ("LC", "NT", "VU", "EN", "CR", "DD") if args.all_categories else tuple(build.sql.STAR_WEIGHTS)
        build.aoh_partition(args.h0, args.out, Sources(), args.block_res, cats, con, args.overwrite)
    elif args.cmd == "totals":
        build.totals(args.aoh, args.out, con)
    else:
        build.start(args.aoh, args.totals, args.out, Sources(), args.cells, con)


if __name__ == "__main__":
    main()
