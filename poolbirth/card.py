"""Evidence-card construction: filtering, sourced values, transparent
risk rules, same-symbol impersonation basis, canonical hash.

Quality gate: no source -> no card. Holder concentration is emitted as
status=unavailable until a verified source exists (public RPC
getTokenLargestAccounts is 429-prone and includes pool vaults);
we never fabricate it.
"""
import hashlib
import json
import math
from datetime import datetime, timezone

# Firehose filter (probe-verified 2026-12-12): page 1 of new_pools is
# minutes-old pools, many with ~$0 reserve. Only filtered pools get cards.
MIN_RESERVE_USD = 1000.0
MIN_TXNS_H1 = 20
MIN_AGE_MINUTES = 10.0


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _f(v):
    if isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _i(v):
    if isinstance(v, bool):
        return 0
    try:
        out = int(float(v))
    except (TypeError, ValueError, OverflowError):
        return 0
    # Counts cannot be negative or astronomical; clamp garbage to 0 so a
    # malformed feed cannot inflate txns past the filter or break schema.
    return out if 0 <= out <= 10**12 else 0


def _s(v):
    return v if isinstance(v, str) else None


def _decimals(v):
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v if 0 <= v <= 18 else None


def _dict(v):
    return v if isinstance(v, dict) else {}


def sourced(value, source, fetched_at):
    return {"value": value, "source": source, "fetched_at": fetched_at}


def parse_pools(payload):
    """Normalize a CoinGecko/GeckoTerminal onchain new_pools payload
    (JSON:API shape, include=base_token,quote_token,dex)."""
    payload = payload if isinstance(payload, dict) else {}
    included = {(i.get("type"), i.get("id")): i
                for i in payload.get("included") or []
                if isinstance(i, dict)}
    pools = []
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        a = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
        rel = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}

        def _rel_id(name):
            node = rel.get(name) if isinstance(rel.get(name), dict) else {}
            data = node.get("data") if isinstance(node.get("data"), dict) else {}
            rid = data.get("id")
            return rid if isinstance(rid, str) else ""

        base_id = _rel_id("base_token")
        dex_id = _rel_id("dex")
        base_node = included.get(("token", base_id), {})
        base = base_node.get("attributes") if isinstance(base_node.get("attributes"), dict) else {}
        mint = base_id.split("_", 1)[1] if "_" in base_id else base_id
        txns = _dict(_dict(a.get("transactions")).get("h1"))
        created = a.get("pool_created_at")
        age_min = None
        if created:
            try:
                dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_min = (datetime.now(timezone.utc) - dt).total_seconds() / 60
                if age_min < 0:
                    age_min = None
            except ValueError:
                pass
        pools.append({
            "pool_address": (a.get("address") if isinstance(a.get("address"), str) and a.get("address")
                             else str(item.get("id")).split("_", 1)[-1]
                             if isinstance(item.get("id"), str) else ""),
            "name": _s(a.get("name")),
            "dex_id": dex_id,
            "created_at": _s(created),
            "age_minutes": age_min,
            "mint": mint,
            "symbol": _s(base.get("symbol")),
            "token_name": _s(base.get("name")),
            "decimals": _decimals(base.get("decimals")),
            "coingecko_coin_id": _s(base.get("coingecko_coin_id")),
            "reserve_in_usd": _f(a.get("reserve_in_usd")),
            "fdv_usd": _f(a.get("fdv_usd")),
            "market_cap_usd": _f(a.get("market_cap_usd")),
            "price_usd": _f(a.get("base_token_price_usd")),
            "price_change_pct_h1": _f(
                _dict(a.get("price_change_percentage")).get("h1")),
            "volume_usd_h1": _f(_dict(a.get("volume_usd")).get("h1")),
            "txns_h1": {k: _i(txns.get(k))
                        for k in ("buys", "sells", "buyers", "sellers")},
        })
    return pools


def passes_filter(pool, min_reserve=MIN_RESERVE_USD, min_txns=MIN_TXNS_H1,
                  min_age=MIN_AGE_MINUTES):
    txns = pool["txns_h1"]["buys"] + pool["txns_h1"]["sells"]
    return (
        pool["reserve_in_usd"] is not None
        and pool["reserve_in_usd"] >= min_reserve
        and txns >= min_txns
        and pool["age_minutes"] is not None
        and pool["age_minutes"] >= min_age
    )


def risk_grade(pool, onchain):
    """Transparent rules; every fired rule is listed on the card."""
    rules, score = [], 0

    def fire(rule_id, effect, evidence, points):
        nonlocal score
        rules.append({"rule_id": rule_id, "effect": effect,
                      "evidence": evidence})
        score += points

    if onchain.get("mint_authority"):
        fire("mint_authority_active", "red",
             f"mint_authority={onchain['mint_authority']}", 40)
    if onchain.get("freeze_authority"):
        fire("freeze_authority_active", "red",
             f"freeze_authority={onchain['freeze_authority']}", 30)
    if (pool["reserve_in_usd"] or 0) < 5000:
        fire("reserve_under_5k_usd", "yellow",
             f"reserve_in_usd={pool['reserve_in_usd']}", 15)
    if pool["age_minutes"] is not None and pool["age_minutes"] < 60:
        fire("age_under_1h", "yellow",
             f"age_minutes={pool['age_minutes']:.1f}", 10)
    if not pool.get("coingecko_coin_id"):
        fire("no_coingecko_coin_id", "yellow",
             "coingecko_coin_id=null", 5)
    level = ("red" if score >= 50 or any(r["effect"] == "red" for r in rules)
             else "yellow" if score >= 20 else "green")
    return {"level": level, "score": score, "rules_fired": rules}


def impersonation_basis(pool, all_pools):
    sym = pool.get("symbol")
    same = [p for p in all_pools
            if isinstance(p.get("symbol"), str) and isinstance(sym, str)
            and sym and p["symbol"].lower() == sym.lower()
            and p["pool_address"] != pool["pool_address"]]
    basis = [f"same_symbol_pools_on_page={len(same)}"]
    if pool.get("coingecko_coin_id"):
        basis.append("has_coingecko_coin_id")
    # The oldest and deepest same-symbol pool is the likely original,
    # never a copycat, even without a CoinGecko coin id.
    created = [p["created_at"] for p in same
               if isinstance(p.get("created_at"), str) and p["created_at"]]
    reserves = [p["reserve_in_usd"] for p in same
                if isinstance(p.get("reserve_in_usd"), (int, float))
                and not isinstance(p.get("reserve_in_usd"), bool)]
    is_oldest = isinstance(pool.get("created_at"), str) and bool(pool["created_at"]) and (
        not created or pool["created_at"] <= min(created))
    is_deepest = isinstance(pool.get("reserve_in_usd"), (int, float)) and not isinstance(pool.get("reserve_in_usd"), bool) and (
        not reserves or pool["reserve_in_usd"] >= max(reserves))
    if same and is_oldest:
        basis.append("oldest_same_symbol_pool_on_page")
    if same and is_deepest:
        basis.append("deepest_same_symbol_pool_on_page")
    if not same:
        verdict = "insufficient_evidence"
    elif is_oldest and is_deepest:
        verdict = "likely_original"
    elif not pool.get("coingecko_coin_id") and not is_oldest:
        verdict = "likely_copycat"
    else:
        verdict = "insufficient_evidence"
    return {
        "verdict": verdict,
        "basis": basis,
        "same_symbol_pool_count": len(same),
        "largest_reserve_usd": max(reserves, default=None),
        "oldest_pool_created_at": min(created, default=None),
    }


def build_card(pool, all_pools, mint_info, program, slot, source_name):
    fetched = _now_iso()
    extensions = (mint_info or {}).get("extensions")
    extensions = extensions if isinstance(extensions, list) else []
    ext = [e.get("extension") for e in extensions if isinstance(e, dict)]
    metadata_uri = None
    for e in extensions:
        if isinstance(e, dict) and e.get("extension") == "tokenMetadata":
            uri = _dict(e.get("state")).get("uri")
            metadata_uri = uri if isinstance(uri, str) else None
    onchain = {
        "program": program,
        "mint_authority": (mint_info or {}).get("mintAuthority"),
        "freeze_authority": (mint_info or {}).get("freezeAuthority"),
        "supply_raw": str((mint_info or {}).get("supply", "")),
        "slot": slot,
        "extensions": [x for x in ext if x],
        "metadata_uri": metadata_uri,
        "top_holders": {"status": "unavailable", "top10_share_pct": None,
                        "excludes_pool_vault": False},
    }
    card = {
        "generated_at": fetched,
        "pool": {
            "address": pool["pool_address"],
            "name": pool["name"],
            "dex_id": pool["dex_id"],
            "created_at": pool["created_at"],
            "age_minutes": sourced(round(pool["age_minutes"], 2)
                                   if pool["age_minutes"] is not None else None,
                                   source_name, fetched),
        },
        "token": {
            "mint": pool["mint"],
            "symbol": pool["symbol"],
            "name": pool["token_name"],
            "decimals": pool["decimals"],
            "coingecko_coin_id": pool["coingecko_coin_id"],
        },
        "market": {
            "price_usd": sourced(pool["price_usd"], source_name, fetched),
            "reserve_in_usd": sourced(pool["reserve_in_usd"], source_name, fetched),
            "fdv_usd": sourced(pool["fdv_usd"], source_name, fetched),
            "market_cap_usd": sourced(pool["market_cap_usd"], source_name, fetched),
            "price_change_pct_h1": sourced(pool["price_change_pct_h1"],
                                           source_name, fetched),
            "volume_usd_h1": sourced(pool["volume_usd_h1"], source_name, fetched),
            "txns_h1": {**pool["txns_h1"], "source": source_name,
                         "fetched_at": fetched},
        },
        "onchain": onchain,
        "risk": risk_grade(pool, onchain),
        "impersonation": impersonation_basis(pool, all_pools),
        "alerts": [],
        "anchor": {"status": "not_anchored", "hash": None,
                   "memo_tx_signature": None},
        "provenance": {
            "attribution": "Data by CoinGecko",
            "sources": [
                {"name": source_name, "fetched_at": fetched},
                {"name": "solana_rpc", "fetched_at": fetched},
            ],
        },
    }
    canonical = json.dumps(card, sort_keys=True, separators=(",", ":"))
    card["card_id"] = hashlib.sha256(canonical.encode()).hexdigest()
    card["anchor"]["hash"] = card["card_id"]
    return card
