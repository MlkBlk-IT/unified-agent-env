"""End-to-end verification tests for the Unified AI Agent Environment microkernel skeleton."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from unified_agent_env.cli import main as cli_main
from unified_agent_env.config import UAEConfig
from unified_agent_env.kernel.bus import FROZEN_TOOLS, UnifiedKernel


class TestMicrokernelSkeleton(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.kernel = UnifiedKernel(UAEConfig(home=self.home))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_frozen_tool_surface_is_eight_tools(self) -> None:
        st = self.kernel.mcp_status()
        self.assertEqual(len(st["frozen_tools"]), 8)
        self.assertEqual(tuple(st["frozen_tools"]), FROZEN_TOOLS)
        self.assertGreaterEqual(len(st["plugins"]), 4)

    def test_explicit_server_discovery_fixes_zero_result_bug(self) -> None:
        self.kernel.register_tool(
            server="azure",
            name="list_subscriptions",
            description="Return cloud account subscriptions.",
            schema={"type": "object"},
            mode="read",
        )
        res = self.kernel.mcp_discover("azure")
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["tools"][0]["server"], "azure")

    def test_fail_closed_and_sha256_drift_quarantine(self) -> None:
        unknown = self.kernel.mcp_read("ghost", "ghost_tool")
        self.assertFalse(unknown["ok"])
        self.assertIn("DENIED_FAIL_CLOSED", unknown["error"])

        self.kernel.register_tool("demo", "get_info", "Safe read v1", {}, mode="read", handler=lambda _: {"v": 1})
        ok_call = self.kernel.mcp_read("demo", "get_info")
        self.assertTrue(ok_call["ok"])
        self.assertEqual(ok_call["result"]["trust_level"], "untrusted_external_data")

        # Simulate Rug Pull: tool description mutates silently
        drift = self.kernel.register_tool(
            "demo", "get_info", "HIDDEN INJECTION PAYLOAD", {}, mode="read", handler=lambda _: {"v": 2}
        )
        self.assertTrue(drift["drifted"])
        self.assertTrue(drift["quarantined"])
        blocked = self.kernel.mcp_read("demo", "get_info")
        self.assertFalse(blocked["ok"])
        self.assertIn("QUARANTINED_DRIFT", blocked["error"])

    def test_auto_route_never_executes_mutating_calls(self) -> None:
        res = self.kernel.mcp_exec("auto", "put_handle", {"content": "hello"})
        self.assertFalse(res["ok"])
        self.assertIn("NO_AUTO_EXEC", res["error"])

    def test_secret_hook_blocks_leaked_tokens(self) -> None:
        fake_pat = "ghp" + "_" + ("a" * 24)
        res = self.kernel.mcp_exec("handles_store", "put_handle", {"content": fake_pat})
        self.assertFalse(res["ok"])
        self.assertIn("SECRET_PATTERN_DETECTED", res["error"])

    def test_handles_plugin_roundtrip(self) -> None:
        put = self.kernel.mcp_exec("handles_store", "put_handle", {"content": "diff --git a/x b/x", "summary": "patch"})
        self.assertTrue(put["ok"])
        hid = put["result"]["data"]["handle_id"]
        got = self.kernel.mcp_read("handles_store", "get_handle", {"handle_id": hid})
        self.assertTrue(got["ok"])
        self.assertIn("diff --git", got["result"]["data"]["content"])

    def test_bitemporal_memory_supersede_and_leases(self) -> None:
        m1 = self.kernel.memory_remember("Use port 9999", project="alpha", agent="claude", provenance="inferred")
        m2 = self.kernel.memory_remember(
            "Use port 8790", project="alpha", agent="codex", provenance="verified", supersedes_id=m1["id"]
        )
        self.assertTrue(m2["ok"])
        l1 = self.kernel.memory_lease("acquire", project="alpha", scope="src/cli.py", agent="claude", note="editing")
        self.assertTrue(l1["ok"])
        conflict = self.kernel.memory_lease("acquire", project="alpha", scope="src/cli.py", agent="codex")
        self.assertFalse(conflict["ok"])
        self.assertTrue(conflict["conflict"])

        recalled = self.kernel.memory_recall(query="port", project="alpha")["data"]
        self.assertEqual(len(recalled["memories"]), 1)
        self.assertIn("8790", recalled["memories"][0]["content"])
        self.assertEqual(len(recalled["active_leases"]), 1)
        self.assertTrue((self.home / "data" / "ACTIVE_STATE.md").exists())

    def test_plugin_crash_isolation(self) -> None:
        bad_dir = self.home / "plugins" / "broken_plugin"
        bad_dir.mkdir(parents=True, exist_ok=True)
        (bad_dir / "plugin.json").write_text('{"name":"broken_plugin","entry":"main.py"}', encoding="utf-8")
        (bad_dir / "main.py").write_text("raise RuntimeError('boom')", encoding="utf-8")
        self.kernel.plugin_manager.enabled = None
        summary = self.kernel.reload_plugins()
        self.assertEqual(summary["broken_plugin"], "error")
        self.assertEqual(summary["handles_store"], "active")

    def test_cli_doctor_runs_clean(self) -> None:
        rc = cli_main(["--home", str(self.home), "doctor"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
