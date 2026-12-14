"""Data clients: CoinGecko onchain (Analyst key), GeckoTerminal fallback,
Solana JSON-RPC (read-only mainnet checks; devnet for memo anchoring).

The CoinGecko key is read from a restricted file (default
~/.local/longtail/coingecko.key, mode 0600) or COINGECKO_API_KEY env.
It is never logged, printed, or written into any output.
"""
import json
import os
import pathlib
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

GT_BASE = "https://api.geckoterminal.com/api/v2"
CG_PRO_BASE = "https://pro-api.coingecko.com/api/v3"
SOLANA_MAINNET_RPC = "https://api.mainnet-beta.solana.com"
SOLANA_DEVNET_RPC = "https://api.devnet.solana.com"
KEY_FILE = pathlib.Path.home() / ".local/longtail/coingecko.key"


def load_coingecko_key():
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if key:
        return key
    try:
        return KEY_FILE.read_text().strip() or None
    except OSError:
        return None


def _get_json(url, headers=None, timeout=20):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "poolbirth/0.1", "Accept": "application/json",
                 **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(4_194_305)
            if len(raw) > 4_194_304:
                raise RuntimeError("data feed response too large")
            return json.loads(raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} from data feed") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"data feed unreachable: {type(e).__name__}") from None
    except (ValueError, UnicodeDecodeError):
        raise RuntimeError("data feed returned malformed JSON") from None


def fetch_new_pools_geckoterminal(page=1):
    """Free fallback feed (CoinGecko's GeckoTerminal). Provenance must
    label this source as geckoterminal_free, never as Analyst data."""
    url = (f"{GT_BASE}/networks/solana/new_pools?page={page}"
           "&include=base_token,quote_token,dex")
    return _get_json(url)


def fetch_new_pools_coingecko(page=1):
    """Primary feed: CoinGecko onchain new_pools (Analyst key required).
    Raises RuntimeError if no key is configured; never falls back
    silently -- the caller decides and labels provenance accordingly."""
    key = load_coingecko_key()
    if not key:
        raise RuntimeError(
            "CoinGecko Analyst key not configured "
            f"(expected {KEY_FILE} or COINGECKO_API_KEY)")
    url = (f"{CG_PRO_BASE}/onchain/networks/solana/new_pools?page={page}"
           "&include=base_token,quote_token,dex")
    return _get_json(url, headers={"x-cg-pro-api-key": key})


def fetch_megafilter_coingecko(page=1, min_reserve_usd=1000.0,
                               min_age_minutes=10.0, max_age_hours=24.0):
    """Analyst-tier Megafilter: server-side pre-filter so the patrol does
    not have to page through hundreds of minutes-old zero-reserve pools
    to reach pools old/deep enough to card. The local filter is still
    re-applied to every returned pool; the server filter is an
    efficiency/quality gate, never trusted blindly. Raises if no key."""
    key = load_coingecko_key()
    if not key:
        raise RuntimeError(
            "CoinGecko Analyst key not configured "
            f"(expected {KEY_FILE} or COINGECKO_API_KEY)")
    params = {
        "page": page,
        "networks": "solana",
        "include": "base_token,quote_token,dex",
        "reserve_in_usd_min": min_reserve_usd,
        "pool_created_hour_min": round(min_age_minutes / 60.0, 4),
        "pool_created_hour_max": max_age_hours,
        "sort": "pool_created_at_desc",
    }
    url = (f"{CG_PRO_BASE}/onchain/pools/megafilter?"
           + urllib.parse.urlencode(params))
    return _get_json(url, headers={"x-cg-pro-api-key": key})


class SolanaRpc:
    """Throttled JSON-RPC client: single-flight, >=1s spacing, backoff
    on 429 (public endpoint rate-limits hard under bursts)."""

    def __init__(self, url=SOLANA_MAINNET_RPC, min_interval=1.0):
        self.url = url
        self.min_interval = min_interval
        self._last = 0.0
        self._lock = threading.Lock()

    def call(self, method, params, retries=3):
        with self._lock:
            return self._call_locked(method, params, retries)

    def _call_locked(self, method, params, retries=3):
        wait = self.min_interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        ).encode()
        delay = 1.0
        for attempt in range(retries):
            req = urllib.request.Request(
                self.url, data=payload,
                headers={"Content-Type": "application/json",
                         "User-Agent": "poolbirth/0.1"})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    raw = r.read(1_048_577)
                    if len(raw) > 1_048_576:
                        raise RuntimeError(f"RPC {method}: response too large")
                    body = json.loads(raw.decode("utf-8", "replace"))
                self._last = time.time()
                if not isinstance(body, dict):
                    raise RuntimeError(f"RPC {method}: malformed response")
                if body.get("id") != 1:
                    raise RuntimeError(f"RPC {method}: response id mismatch")
                if "error" in body:
                    err = body["error"] if isinstance(body["error"], dict) else {}
                    code = err.get("code")
                    if code == 429 and attempt < retries - 1:
                        time.sleep(delay); delay *= 2; continue
                    raise RuntimeError(f"RPC {method} error: {body['error']}")
                if "result" not in body:
                    raise RuntimeError(f"RPC {method}: malformed response")
                return body["result"], body.get("result", {}), body
            except urllib.error.HTTPError as e:
                self._last = time.time()
                if e.code == 429 and attempt < retries - 1:
                    time.sleep(delay); delay *= 2; continue
                raise
        raise RuntimeError(f"RPC {method}: retries exhausted")

    def mint_account(self, mint):
        """Return (slot, parsed_info, program) for a mint account, or
        (slot, None, None) if the account does not exist / is not a mint.
        Handles both spl-token and spl-token-2022."""
        result, _, _ = self.call(
            "getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        result = result if isinstance(result, dict) else {}
        slot = (result.get("context") or {}).get("slot")
        value = result.get("value")
        if not isinstance(value, dict) or not value:
            return slot, None, None
        data = value.get("data") if isinstance(value.get("data"), dict) else {}
        parsed = data.get("parsed") if isinstance(data.get("parsed"), dict) else {}
        if parsed.get("type") != "mint":
            return slot, None, data.get("program")
        info = parsed.get("info") if isinstance(parsed.get("info"), dict) else {}
        return slot, info, data.get("program")

    def devnet_health(self):
        result, _, _ = self.call("getHealth", [])
        return result
