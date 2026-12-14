import unittest

from poolbirth.anchor import anchor_devnet
from poolbirth.card import build_card, parse_pools, passes_filter

# Synthetic fixture (test-only, never presented as live data).
PAYLOAD = {
    "data": [{
        "id": "solana_POOL1",
        "attributes": {
            "address": "POOL1", "name": "ABC / SOL",
            "pool_created_at": "2026-12-14T00:00:00Z",
            "reserve_in_usd": "2500.5", "fdv_usd": "100000",
            "market_cap_usd": None, "base_token_price_usd": "0.001",
            "price_change_percentage": {"h1": "5.5"},
            "volume_usd": {"h1": "800"},
            "transactions": {"h1": {"buys": 15, "sells": 10,
                                    "buyers": 12, "sellers": 8}},
        },
        "relationships": {
            "base_token": {"data": {"id": "solana_MINT1"}},
            "dex": {"data": {"id": "raydium"}},
        },
    }],
    "included": [{"type": "token", "id": "solana_MINT1",
                  "attributes": {"symbol": "ABC", "name": "Abc",
                                 "decimals": 6, "coingecko_coin_id": None}}],
}


class TestCard(unittest.TestCase):
    def setUp(self):
        self.pool = parse_pools(PAYLOAD)[0]
        self.pool["age_minutes"] = 30.0

    def test_parse_and_filter(self):
        self.assertEqual(self.pool["mint"], "MINT1")
        self.assertTrue(passes_filter(self.pool))
        self.pool["reserve_in_usd"] = 10.0
        self.assertFalse(passes_filter(self.pool))

    def test_card_sourced_and_hashed(self):
        self.pool["reserve_in_usd"] = 2500.5
        card = build_card(self.pool, [self.pool],
                          {"mintAuthority": None, "freezeAuthority": None,
                           "supply": "1000", "extensions": []},
                          "spl-token", 123, "geckoterminal_free")
        self.assertEqual(card["market"]["reserve_in_usd"]["source"],
                         "geckoterminal_free")
        self.assertEqual(card["onchain"]["top_holders"]["status"],
                         "unavailable")
        self.assertEqual(len(card["card_id"]), 64)
        self.assertEqual(card["anchor"]["status"], "not_anchored")

    def test_mainnet_anchor_refused(self):
        with self.assertRaises(ValueError):
            anchor_devnet({"card_id": "x" * 64},
                          rpc_url="https://api.mainnet-beta.solana.com")


if __name__ == "__main__":
    unittest.main()


class TestAdversarial(unittest.TestCase):
    def _pool(self, **kw):
        pool = {"pool_address": "P", "name": "ABC / SOL", "dex_id": "raydium",
                "created_at": "2026-01-01T00:00:00Z", "age_minutes": 120.0,
                "mint": "MINT1", "symbol": "ABC", "token_name": "Abc",
                "decimals": 6, "coingecko_coin_id": "abc",
                "reserve_in_usd": 9000.0, "fdv_usd": 1.0,
                "market_cap_usd": None, "price_usd": 1.0,
                "price_change_pct_h1": 1.0, "volume_usd_h1": 1.0,
                "txns_h1": {"buys": 30, "sells": 0, "buyers": 1, "sellers": 0}}
        pool.update(kw)
        return pool

    def test_red_effect_rule_means_red_level(self):
        from poolbirth.card import risk_grade
        for onchain in ({"mint_authority": "M", "freeze_authority": None},
                        {"mint_authority": None, "freeze_authority": "F"}):
            self.assertEqual(risk_grade(self._pool(), onchain)["level"], "red")

    def test_malformed_payload_does_not_crash(self):
        pools = parse_pools({"data": [{"attributes": {
            "transactions": [1], "price_change_percentage": "x",
            "volume_usd": 5, "reserve_in_usd": "nan", "fdv_usd": "inf"}}]})
        self.assertIsNone(pools[0]["reserve_in_usd"])
        self.assertIsNone(pools[0]["fdv_usd"])
        pools = parse_pools({"data": [{"attributes": {
            "transactions": {"h1": {"buys": "many"}}}}]})
        self.assertEqual(pools[0]["txns_h1"]["buys"], 0)

    def test_oldest_deepest_is_not_copycat(self):
        from poolbirth.card import impersonation_basis
        orig = self._pool(coingecko_coin_id=None, reserve_in_usd=99999.0)
        copy = self._pool(pool_address="Q", coingecko_coin_id=None,
                          reserve_in_usd=10.0,
                          created_at="2026-01-02T00:00:00Z")
        self.assertEqual(impersonation_basis(orig, [orig, copy])["verdict"],
                         "likely_original")
        self.assertEqual(impersonation_basis(copy, [orig, copy])["verdict"],
                         "likely_copycat")

    def test_anchor_send_refused_before_network(self):
        with self.assertRaises(NotImplementedError):
            anchor_devnet({"card_id": "a" * 64},
                          rpc_url="https://api.devnet.solana.com", send=True)
        with self.assertRaises(ValueError):
            anchor_devnet({"card_id": "a" * 64},
                          rpc_url="http://api.devnet.solana.com")

    def test_megafilter_request_shape_and_key_gate(self):
        from poolbirth import clients
        seen = {}
        orig_get, orig_key = clients._get_json, clients.load_coingecko_key
        clients._get_json = lambda url, headers=None: seen.update(
            url=url, headers=headers) or {"data": []}
        try:
            clients.load_coingecko_key = lambda: "test-key-not-real"
            clients.fetch_megafilter_coingecko(
                page=2, min_reserve_usd=1000.0, min_age_minutes=10.0)
            self.assertIn("/onchain/pools/megafilter?", seen["url"])
            self.assertIn("networks=solana", seen["url"])
            self.assertIn("reserve_in_usd_min=1000.0", seen["url"])
            self.assertIn("pool_created_hour_min=0.1667", seen["url"])
            self.assertEqual(seen["headers"]["x-cg-pro-api-key"],
                             "test-key-not-real")
            clients.load_coingecko_key = lambda: None
            with self.assertRaises(RuntimeError):
                clients.fetch_megafilter_coingecko()
        finally:
            clients._get_json, clients.load_coingecko_key = orig_get, orig_key

    def test_watch_dedupes_cards_across_rounds(self):
        from poolbirth import cli
        card = {"pool": {"address": "P1"}}
        orig = cli.scan
        cli.scan = lambda *a, **k: {"cards": [card], "pools_seen": 1}
        try:
            out = cli.watch("geckoterminal", 3, 1000, 20, 10, False,
                            rounds=3, interval=0, sleep=lambda s: None)
        finally:
            cli.scan = orig
        self.assertEqual(out["rounds_run"], 3)
        self.assertEqual(out["unique_pools_carded"], 1)

    def test_malformed_types_do_not_crash_or_fabricate(self):
        from poolbirth import anchor, card, cli
        pools = card.parse_pools({"data": [
            {"id": 123, "attributes": {"pool_created_at": "2999-01-01T00:00:00Z",
                                       "reserve_in_usd": True},
             "relationships": {"base_token": {"data": {"id": 456}}}}]})
        self.assertEqual(pools[0]["pool_address"], "")
        self.assertIsNone(pools[0]["age_minutes"])  # future-dated: no card
        self.assertIsNone(pools[0]["reserve_in_usd"])  # bool is not money
        pool = {"pool_address": "A", "symbol": "X", "created_at": 123,
                "reserve_in_usd": 100, "coingecko_coin_id": None}
        out = card.impersonation_basis(pool, [pool, {**pool, "pool_address": "B",
            "created_at": "2026-01-01", "reserve_in_usd": True}])
        self.assertIsNone(out["largest_reserve_usd"])
        with self.assertRaises(ValueError):
            anchor.anchor_devnet("not-a-card")
        with self.assertRaises(ValueError):
            cli.watch("geckoterminal", 1, 0, 0, 0, False, rounds=0)
        with self.assertRaises(ValueError):
            cli.watch("bogus", 1, 0, 0, 0, False, rounds=1)
        with self.assertRaises(SystemExit):  # NaN threshold must not emit NaN JSON
            cli.main(["scan", "--min-reserve", "nan"])


class TestSchemaTypeGuards(unittest.TestCase):
    def test_malformed_string_fields_become_null_not_schema_breakers(self):
        payload = {"data": [{"id": "solana_P", "attributes": {
            "address": "P", "name": {"x": 1}, "pool_created_at": 123,
            "reserve_in_usd": 9000,
            "transactions": {"h1": {"buys": -50, "sells": 100,
                                    "buyers": 1e30}}},
            "relationships": {"base_token": {"data": {"id": "solana_M"}}}}],
            "included": [{"type": "token", "id": "solana_M", "attributes": {
                "symbol": ["EVIL"], "name": 42, "decimals": "six",
                "coingecko_coin_id": {"a": 1}}}]}
        pool = parse_pools(payload)[0]
        self.assertIsNone(pool["name"]); self.assertIsNone(pool["created_at"])
        self.assertIsNone(pool["symbol"]); self.assertIsNone(pool["decimals"])
        self.assertIsNone(pool["coingecko_coin_id"])
        self.assertEqual(pool["txns_h1"]["buys"], 0)
        self.assertEqual(pool["txns_h1"]["buyers"], 0)
