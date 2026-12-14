# PoolBirth — new-pool evidence cards for Solana

PoolBirth watches brand-new Solana DEX pools in their first hours and
issues a **birth-certificate evidence card** for each pool that passes a
transparent quality filter. Every number on a card carries its source
and fetch time; the mint's authorities are verified on-chain via Solana
RPC. No source, no card.

Built for the Long Tail hackathon (CoinGecko API × Superteam, AI Agents
track). Data by CoinGecko.

## How it works

1. **Patrol** — fetch new Solana pools via the CoinGecko Analyst-tier
   **Megafilter** (`onchain/pools/megafilter`, server-side reserve/age
   pre-filter; local filter still re-applied) or onchain `new_pools`;
   GeckoTerminal free feed is a clearly-labelled fallback, never
   passed off as Analyst data.
2. **Filter** — the raw new-pool feed is a firehose of minutes-old,
   near-zero-reserve pools. Only pools with reserve ≥ $1,000 USD,
   ≥ 20 transactions in the last hour, and age ≥ 10 minutes get cards;
   the rest are counted, not carded.
3. **Verify on-chain** — Solana RPC `getAccountInfo` (jsonParsed) on the
   mint: program (spl-token / spl-token-2022), mint/freeze authorities,
   supply, Token-2022 extensions and metadata URI. No mint proof, no card.
4. **Grade** — transparent risk rules (unrenounced authorities, thin
   reserve, very young pool, no CoinGecko coin id); every fired rule is
   listed on the card. Same-symbol pools on the page feed an
   impersonation verdict that always lists its basis.
5. **Anchor (devnet only)** — the card's sha256 is prepared as a Memo
   payload for Solana **devnet**. Mainnet anchoring is refused in code.

Holder concentration is reported as `status: unavailable` until a
verified source exists — public RPC `getTokenLargestAccounts` is
rate-limited and includes pool vaults, so we do not fabricate it.

## Screenshots

Rendered from the bundled live sample scan (`examples/scan.json`,
CoinGecko Megafilter with an Analyst key, default filter:
60 pools seen, 31 passing, 3 cards issued). Regenerate with
`python3 tools/render_screenshots.py` (Pillow, dev-only).

![Patrol and filter counts](screenshots/01-patrol-filter.png)

![Evidence card 1](screenshots/02-card-1.png)

![Evidence card 2](screenshots/03-card-2.png)

![How PoolBirth works](screenshots/04-how-it-works.png)

## CoinGecko API usage

The primary client is the Analyst-tier **Megafilter**
(`pro-api.coingecko.com/api/v3/onchain/pools/megafilter?networks=solana`,
key via `x-cg-pro-api-key`) with server-side `reserve_in_usd_min` and
`pool_created_hour_min/max` pre-filters, sorted newest-first; the
onchain `new_pools` client is also implemented. Both feed discovery,
reserve, FDV, price, volume and transaction counts, and both error out
with no key configured instead of silently downgrading. The bundled
sample scan and screenshots were produced live with Megafilter and are
labelled `coingecko_onchain_megafilter` in every card's provenance.
Why Megafilter matters: paging raw `new_pools` 20 pages deep (367 pools)
still contained zero pools aged >= 10 minutes — the firehose is that
fast — while one Megafilter page returned 8/20 pools passing the full
default filter.

## Solana usage

Solana RPC is the verification core, not decoration: mint/freeze
authority checks decide the risk grade. The client is throttled
(single-flight, ≥1s spacing, exponential backoff on 429) because the
public endpoint rate-limits bursts. Memo anchoring runs on devnet only.

## Run it

Python 3.10+, standard library only.

```bash
# No .env file is loaded. For CoinGecko, export COINGECKO_API_KEY or
# place the key at ~/.local/longtail/coingecko.key (mode 0600); see below.
# Reproduce the bundled sample scan (live counts will differ; write to
# /tmp so the bundled sample and screenshots stay consistent):
python3 -m poolbirth.cli scan --source megafilter --pages 3 \
    --max-cards 3 --anchor-check --out /tmp/scan.json
# Autonomous patrol: repeated rounds, cards deduped by pool address:
python3 -m poolbirth.cli scan --source megafilter --rounds 12 --interval 300
python3 -m poolbirth.cli scan --source coingecko   # new_pools, Analyst key
python3 -m poolbirth.cli scan --source geckoterminal  # free fallback, labelled
python3 -m unittest discover -s tests
```

The bundled sample uses the **default filter unchanged**
(`--min-age 10` minutes, `--min-reserve 1000` USD, `--min-txns 20`
last hour) over 3 Megafilter pages; the exact filter is recorded inside
`examples/scan.json`. On the free GeckoTerminal fallback the same
defaults rarely yield cards in one round (feed caps ~page 10, pools
only minutes old) — that is what repeated patrol rounds are for.

The CoinGecko key is read from `~/.local/longtail/coingecko.key`
(mode 0600) or the `COINGECKO_API_KEY` environment variable. It is never
logged or written into output. Never commit a key.

## Status

Working prototype (2026-12-15): patrol → filter → on-chain verify →
card → devnet memo payload, with unit tests, a live sample scan in
`examples/`, screenshots in `screenshots/` (rendered from that sample),
and a 76-second silent demo slideshow (live Megafilter sample)
prepared alongside the submission
materials. The bundled sample and screenshots are live CoinGecko
Megafilter data (`coingecko_onchain_megafilter` in provenance); the
Analyst-key clients error out when no key is configured rather than
silently downgrading to the free fallback. Repeated patrol rounds (`--rounds`/`--interval`, deduped by pool)
are implemented; not yet: push alerts, web UI. Submission to Superteam Earn is HUMAN_ONLY
(account holder submits personally).
