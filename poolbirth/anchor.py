"""Memo anchoring of card hashes -- DEVNET ONLY.

Mainnet anchoring spends real SOL and is refused here by construction;
it would require explicit owner approval under the project's fee rules.
This skeleton prepares the memo payload and verifies devnet reachability;
signing/sending needs a devnet keypair supplied by the operator and is
intentionally not wired to any stored key.
"""
from urllib.parse import urlparse

from .clients import SOLANA_DEVNET_RPC, SolanaRpc

MEMO_PROGRAM = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"


def memo_payload(card):
    return f"poolbirth:v1:{card['card_id']}"


def anchor_devnet(card, rpc_url=SOLANA_DEVNET_RPC, send=False):
    if send:
        raise NotImplementedError(
            "devnet send requires an operator-supplied devnet keypair; "
            "nothing was sent")
    if not isinstance(card, dict):
        raise ValueError("card must be an object")
    if not isinstance(rpc_url, str):
        raise ValueError("anchoring is devnet-only; mainnet refused")
    parsed = urlparse(rpc_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or (
            host != "api.devnet.solana.com"
            and not host.endswith(".devnet.solana.com")):
        raise ValueError("anchoring is devnet-only; mainnet refused")
    cid = card.get("card_id")
    cid = cid if isinstance(cid, str) else ""
    if len(cid) != 64 or any(c not in "0123456789abcdef" for c in cid):
        raise ValueError("card_id must be a sha256 hex digest")
    health = SolanaRpc(rpc_url).devnet_health()
    result = {
        "status": "not_anchored",
        "hash": card["card_id"],
        "memo": memo_payload(card),
        "memo_program": MEMO_PROGRAM,
        "devnet_health": health,
        "memo_tx_signature": None,
    }
    return result
