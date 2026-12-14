"""CLI: one patrol round over new Solana pools -> evidence cards.

Usage:
  python3 -m poolbirth.cli scan --source geckoterminal --max-cards 3 \
      --out examples/scan.json
  python3 -m poolbirth.cli scan --source coingecko   # needs Analyst key
"""
import argparse
import json
import math
import sys
import time

from . import clients
from .anchor import anchor_devnet
from .card import build_card, parse_pools, passes_filter

SOURCE_NAMES = {
    "geckoterminal": "geckoterminal_free",
    "coingecko": "coingecko_onchain_new_pools",
    "megafilter": "coingecko_onchain_megafilter",
}


def scan(source, max_cards, min_reserve, min_txns, min_age, check_anchor,
         page=1, pages=1):
    pools, seen_addr = [], set()
    for p in range(page, page + pages):
        if source == "megafilter":
            payload = clients.fetch_megafilter_coingecko(
                p, min_reserve_usd=min_reserve, min_age_minutes=min_age)
        elif source == "coingecko":
            payload = clients.fetch_new_pools_coingecko(p)
        else:
            payload = clients.fetch_new_pools_geckoterminal(p)
        for pool in parse_pools(payload):
            if pool["pool_address"] not in seen_addr:
                seen_addr.add(pool["pool_address"])
                pools.append(pool)
    kept = [p for p in pools
            if passes_filter(p, min_reserve, min_txns, min_age)]
    rpc = clients.SolanaRpc()
    cards, carded_mints, skipped = [], set(), 0
    for pool in kept:
        if len(cards) >= max_cards:
            break
        if not pool["mint"] or pool["mint"] in carded_mints:
            skipped += 1
            continue
        try:
            slot, info, program = rpc.mint_account(pool["mint"])
        except Exception:
            skipped += 1  # RPC failure on one mint must not kill the round
            continue
        if info is None:
            skipped += 1  # no on-chain mint proof -> no card (quality gate)
            continue
        carded_mints.add(pool["mint"])
        cards.append(build_card(pool, pools, info, program, slot,
                                SOURCE_NAMES[source]))
    out = {
        "source": SOURCE_NAMES[source],
        "pools_seen": len(pools),
        "pools_passing_filter": len(kept),
        "pools_skipped_no_mint_proof": skipped,
        "filter": {"min_reserve_usd": min_reserve, "min_txns_h1": min_txns,
                   "min_age_minutes": min_age},
        "cards": cards,
    }
    if check_anchor and cards:
        out["anchor_check"] = anchor_devnet(cards[0])
    return out


def watch(source, max_cards, min_reserve, min_txns, min_age, check_anchor,
          page=1, pages=1, rounds=1, interval=60.0, sleep=time.sleep):
    """Repeated autonomous patrol rounds; cards deduped by pool address
    so a pool carded in an earlier round is not re-issued."""
    if rounds < 1:
        raise ValueError("rounds must be >= 1")
    if source not in SOURCE_NAMES:
        raise ValueError(f"unknown source: {source}")
    seen_pools, cards, last = set(), [], None
    for r in range(rounds):
        if r:
            sleep(interval)
        last = scan(source, max_cards, min_reserve, min_txns, min_age,
                    check_anchor and r == 0, page, pages)
        for card in last["cards"]:
            addr = card["pool"]["address"]
            if addr not in seen_pools:
                seen_pools.add(addr)
                cards.append(card)
    out = dict(last)
    out["cards"] = cards
    out["rounds_run"] = rounds
    out["unique_pools_carded"] = len(cards)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="poolbirth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="one patrol round -> evidence cards")
    s.add_argument("--source", choices=sorted(SOURCE_NAMES),
                   default="geckoterminal")
    s.add_argument("--max-cards", type=int, default=3)
    s.add_argument("--min-reserve", type=float, default=1000.0)
    s.add_argument("--min-txns", type=int, default=20)
    s.add_argument("--min-age", type=float, default=10.0)
    s.add_argument("--page", type=int, default=1,
                   help="new_pools start page (higher = older pools)")
    s.add_argument("--pages", type=int, default=1,
                   help="pages to accumulate (free feed caps ~page 10)")
    s.add_argument("--rounds", type=int, default=1,
                   help="autonomous patrol rounds (cards deduped by pool)")
    s.add_argument("--interval", type=float, default=60.0,
                   help="seconds between patrol rounds")
    s.add_argument("--anchor-check", action="store_true",
                   help="verify devnet reachability + prepare memo payload")
    s.add_argument("--out", help="write JSON here (default stdout)")
    args = ap.parse_args(argv)
    for name in ("max_cards", "page", "pages", "rounds"):
        if getattr(args, name) < 1:
            ap.error(f"--{name.replace('_', '-')} must be >= 1")
    for name in ("min_txns", "min_reserve", "min_age", "interval"):
        v = getattr(args, name)
        if isinstance(v, float) and not math.isfinite(v):
            ap.error(f"--{name.replace('_', '-')} must be finite")
        if v < 0:
            ap.error(f"--{name.replace('_', '-')} must be >= 0")
    if args.page > 10000:
        ap.error("--page must be <= 10000")
    if args.interval > 86400:
        ap.error("--interval must be <= 86400")
    if args.pages > 50 or args.rounds > 1000 or args.max_cards > 50:
        ap.error("--pages/--max-cards must be <= 50, --rounds <= 1000")
    try:
        result = watch(args.source, args.max_cards, args.min_reserve,
                       args.min_txns, args.min_age, args.anchor_check,
                       args.page, args.pages, args.rounds, args.interval)
    except Exception as e:  # HTTP/RPC/key errors: one line, no traceback
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
    if args.out:
        try:
            with open(args.out, "w") as f:
                f.write(text + "\n")
        except OSError as e:
            print(f"error: OSError: {e}", file=sys.stderr)
            return 1
        print(f"seen={result['pools_seen']} "
              f"passing={result['pools_passing_filter']} "
              f"cards={len(result['cards'])} -> {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
