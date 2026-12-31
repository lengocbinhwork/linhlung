from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)
import unittest
import economy.economy_router as economy_router
import community.community_features as community_features


class TestEconomyRouterLinks(unittest.TestCase):
    def test_router_imports_and_symbols(self):
        required = [
            "add_currency",
            "apply_job",
            "atomic_spend_currency",
            "claim_red_envelope",
            "convert_ticket_to_xu",
            "create_red_envelope",
            "do_work_shift",
            "format_multi_wallet",
            "get_extended_leaderboard",
            "get_portfolio_text",
            "handle_title_command",
            "parse_amount_token",
            "play_baucua",
            "play_coinflip",
            "play_dice",
            "play_guess_number",
            "play_hilo",
            "play_lucky_wheel",
            "set_province",
            "transfer_currency",
            "handle_economy_plus_command",
        ]
        for sym in required:
            self.assertTrue(hasattr(economy_router, sym), f"Missing symbol in economy_router: {sym}")

    def test_community_features_exports_handler(self):
        self.assertTrue(callable(community_features.handle_economy_command))


if __name__ == "__main__":
    unittest.main()
