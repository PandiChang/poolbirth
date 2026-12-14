#!/usr/bin/env python3
"""Render README screenshots from examples/scan.json (real scan data).

These are rendered summary cards, labelled as such in the README --
not app screenshots (PoolBirth is a CLI/agent, there is no web UI).
Requires Pillow (dev-only; the product itself is stdlib-only).
"""
import json
import pathlib
import textwrap

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
W, H = 1280, 720
BG, PANEL = (13, 17, 23), (22, 27, 34)
GREEN, AMBER, RED = (63, 185, 80), (210, 153, 34), (248, 81, 73)
TEXT, MUTED = (230, 237, 243), (139, 148, 158)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_R = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def font(size, bold=True):
    return ImageFont.truetype(FONT if bold else FONT_R, size)


def canvas(title, footer):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 92], fill=PANEL)
    d.text((40, 26), title, font=font(36), fill=GREEN)
    d.text((40, H - 48), footer, font=font(20), fill=MUTED)
    return img, d


def lines(d, rows, x=40, y=130, gap=52):
    for text, size, color in rows:
        # wrap so nothing runs off the right edge (1280px canvas)
        width = max(20, int(1180 / (size * 0.62)))
        parts = textwrap.wrap(text, width=width) or [""]
        for j, part in enumerate(parts):
            d.text((x, y), part, font=font(size), fill=color)
            y += gap if j == len(parts) - 1 else int(gap * 0.82)
    return y


def main():
    scan = json.loads((ROOT / "examples/scan.json").read_text())
    cards, f = scan["cards"], scan["filter"]
    src = scan["source"]
    footer = f"PoolBirth - Long Tail - data: {src} - rendered from examples/scan.json"
    out = ROOT / "screenshots"
    out.mkdir(exist_ok=True)

    img, d = canvas("PoolBirth patrol: new-pool firehose, filtered", footer)
    lines(d, [
        (f"Pools seen: {scan['pools_seen']}    Passing filter: "
         f"{scan['pools_passing_filter']}    Cards issued: {len(cards)}", 32, TEXT),
        (f"Filter: reserve >= ${f['min_reserve_usd']:,.0f} USD, "
         f"txns/h1 >= {f['min_txns_h1']}, age >= {f['min_age_minutes']:.0f} min", 28, TEXT),
        ("", 28, TEXT),
        ("No source, no card. Every number carries source + fetch time.", 28, GREEN),
        ("Mint/freeze authorities verified on-chain via Solana RPC.", 28, GREEN),
        ("Holder concentration: unavailable (not fabricated).", 28, AMBER),
    ])
    img.save(out / "01-patrol-filter.png")

    for i, c in enumerate(cards[:2], start=2):
        m, r, imp, oc = c["market"], c["risk"], c["impersonation"], c["onchain"]
        color = {"green": GREEN, "yellow": AMBER, "red": RED}[r["level"]]
        img, d = canvas(
            f"Evidence card: {c['token']['symbol']} ({c['pool']['name']})", footer)
        tx = m["txns_h1"]
        lines(d, [
            (f"Reserve ${m['reserve_in_usd']['value']:,.0f} USD   "
             f"FDV ${m['fdv_usd']['value']:,.0f} USD   "
             f"Age {c['pool']['age_minutes']['value']:.1f} min", 30, TEXT),
            (f"Txns/h1 buys {tx['buys']} / sells {tx['sells']}   "
             f"DEX {c['pool']['dex_id']}", 28, TEXT),
            (f"Risk: {r['level'].upper()} (score {r['score']}) - "
             + ", ".join(x["rule_id"] for x in r["rules_fired"]), 26, color),
            (f"Impersonation: {imp['verdict']} "
             f"({'; '.join(imp['basis'])})", 26, TEXT),
            (f"On-chain: {oc['program']}, mint authority "
             f"{oc['mint_authority'] or 'renounced'}, freeze "
             f"{oc['freeze_authority'] or 'renounced'}", 26, TEXT),
            (f"Source: {m['reserve_in_usd']['source']} @ "
             f"{m['reserve_in_usd']['fetched_at']}", 24, MUTED),
            (f"card_id sha256 {c['card_id'][:24]}...  anchor: "
             f"{c['anchor']['status']} (devnet memo prepared)", 24, MUTED),
        ], gap=56)
        img.save(out / f"0{i}-card-{i-1}.png")

    img, d = canvas("How PoolBirth works", footer)
    lines(d, [
        ("1. Patrol   CoinGecko Megafilter (Analyst) / new_pools, GT fallback labelled", 27, TEXT),
        ("2. Filter   reserve / txns / age gate; the rest are counted, not carded", 27, TEXT),
        ("3. Verify   Solana RPC mint account: program + authorities decide risk", 27, TEXT),
        ("4. Grade    transparent rules, every fired rule listed on the card", 27, TEXT),
        ("5. Anchor   card sha256 as devnet Memo payload; mainnet refused in code", 27, TEXT),
        ("", 27, TEXT),
        ("Autonomous rounds: --rounds/--interval, cards deduped by pool.", 27, GREEN),
    ], gap=58)
    img.save(out / "04-how-it-works.png")
    print("rendered 4 screenshots from", scan["source"],
          scan["pools_seen"], scan["pools_passing_filter"], len(cards))


if __name__ == "__main__":
    main()
