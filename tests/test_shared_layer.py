"""Kiểm thử tầng đáy shared/ không có phụ thuộc ngược lên core/services/community/economy."""
from tests import _bootstrap  # noqa: F401  (PKG-01: cô lập LOG_DIR/BACKUP_DIR)

import ast
import unittest
from pathlib import Path


class TestSharedLayer(unittest.TestCase):
    def test_shared_has_no_upward_imports(self):
        shared_dir = Path("shared")
        self.assertTrue((shared_dir / "config.py").exists())
        self.assertTrue((shared_dir / "logger_setup.py").exists())
        forbidden = {"core", "services", "community", "economy"}
        for py in sorted(shared_dir.glob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(
                        node.module.split(".")[0],
                        forbidden,
                        f"{py} imports upward from {node.module}",
                    )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(
                            alias.name.split(".")[0],
                            forbidden,
                            f"{py} imports upward from {alias.name}",
                        )

    def test_core_config_facade_matches_shared(self):
        import shared.config as scfg
        import core.config as ccfg
        import shared.logger_setup as slog
        import core.logger_setup as clog
        self.assertTrue(hasattr(ccfg, "DB_PATH") and hasattr(scfg, "DB_PATH"))
        self.assertEqual(ccfg.MODEL_ID, scfg.MODEL_ID)
        self.assertEqual(ccfg.WATCH_CHANNEL_ID, scfg.WATCH_CHANNEL_ID)
        self.assertEqual(ccfg.AI_TEAM_CHANNEL_ID, scfg.AI_TEAM_CHANNEL_ID)
        self.assertIs(clog.get_logger, slog.get_logger)

    def test_zero_circular_package_edges(self):
        forbidden_edges = {
            ("services", "core"),
            ("community", "core"),
            ("economy", "community"),
            ("shared", "core"),
            ("shared", "services"),
            ("shared", "community"),
            ("shared", "economy"),
        }
        pkgs = {"shared", "core", "services", "community", "economy"}
        violations = []
        for pkg in sorted(pkgs):
            for py in sorted(Path(pkg).glob("*.py")):
                tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
                for node in ast.walk(tree):
                    target = None
                    if isinstance(node, ast.ImportFrom) and node.module:
                        target = node.module.split(".")[0]
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            top = alias.name.split(".")[0]
                            if (pkg, top) in forbidden_edges:
                                violations.append(f"{py}:{node.lineno} -> {alias.name}")
                    if target and (pkg, target) in forbidden_edges:
                        violations.append(f"{py}:{node.lineno} -> {node.module}")
        self.assertEqual(violations, [], f"Found forbidden circular edges: {violations}")

    def test_runtime_hooks_registered_on_bot_import(self):
        import core.bot  # noqa: F401
        import shared.runtime_hooks as hooks
        import shared.game_constants as gc
        import community.game_panels as gp
        import economy.economy_router as er
        import services.schedulers as sched
        import services.web_research as wr

        self.assertIs(gp.TRAFFIC_LIGHTS, gc.TRAFFIC_LIGHTS)
        self.assertIs(er.TRAFFIC_LIGHTS, gc.TRAFFIC_LIGHTS)
        self.assertIs(gp._roll_traffic_light, gc._roll_traffic_light)
        self.assertIs(er._roll_traffic_light, gc._roll_traffic_light)
        self.assertIsNotNone(hooks._PANEL_COMMAND_HANDLER)
        self.assertIs(hooks._PANEL_COMMAND_HANDLER, gp.handle_panel_command)
        for name in (
            "upsert_knowledge_item",
            "format_relevant_knowledge",
            "export_knowledge_snapshot",
            "upsert_member_profile",
            "upsert_member_ingame",
            "append_memory",
            "pick_topic",
            "search_historical_context",
            "pop_unshared_gossip",
            "cleanup_stale_unpinned_knowledge",
        ):
            self.assertIn(name, hooks._MEMORY_HOOKS)
        for name in ("generate_reply_sync", "get_last_spoken_char_key", "send_webhook", "speak_as"):
            self.assertIn(name, hooks._AI_HOOKS)
        self.assertIs(sched.state_lock, wr.state_lock)


if __name__ == "__main__":
    unittest.main()
