"""Offline unit tests for ge-wif-scim-check."""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import wif_scim_check  # noqa: E402


class WifScimCheckTests(unittest.TestCase):
    def test_evaluate_ok_when_both_use_lower_ascii(self) -> None:
        provider = {
            "name": "locations/global/workforcePools/pool-a/providers/entra-oidc",
            "state": "ACTIVE",
            "attributeMapping": {"google.subject": "assertion.sub.lowerAscii()"},
        }
        tenants = [
            {
                "name": "locations/global/workforcePools/pool-a/providers/entra-oidc/scimTenants/t1",
                "state": "ACTIVE",
                "claimMapping": {"google.subject": "user.userName.lowerAscii()"},
            }
        ]
        res = wif_scim_check.evaluate_provider_audit(provider, tenants)
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["active_scim_tenant_count"], 1)
        self.assertEqual(res["warnings"], [])

    def test_evaluate_warns_on_missing_scim_and_case_sensitivity(self) -> None:
        provider = {
            "name": "locations/global/workforcePools/pool-a/providers/entra-oidc",
            "state": "ACTIVE",
            "attributeMapping": {"google.subject": "assertion.email"},
        }
        res = wif_scim_check.evaluate_provider_audit(provider, [])
        self.assertEqual(res["status"], "WARN")
        self.assertEqual(res["active_scim_tenant_count"], 0)
        self.assertEqual(len(res["warnings"]), 2)

    def test_evaluate_warns_on_provider_vs_scim_case_mismatch(self) -> None:
        provider = {
            "name": "locations/global/workforcePools/pool-a/providers/entra-oidc",
            "state": "ACTIVE",
            "attributeMapping": {"google.subject": "assertion.email.lowerAscii()"},
        }
        tenants = [
            {
                "name": "locations/global/workforcePools/pool-a/providers/entra-oidc/scimTenants/t1",
                "state": "ACTIVE",
                "claimMapping": {"google.subject": "user.userName"},
            }
        ]
        res = wif_scim_check.evaluate_provider_audit(provider, tenants)
        self.assertEqual(res["status"], "WARN")
        self.assertTrue(any("Case mismatch" in w for w in res["warnings"]))

    def test_check_pool_with_fake_runner(self) -> None:
        def fake_runner(args: list[str]) -> tuple[int, str, str]:
            cmd = " ".join(args)
            if "workforce-pools describe" in cmd:
                return 0, json.dumps({"name": "locations/global/workforcePools/p1", "parent": "organizations/123", "state": "ACTIVE"}), ""
            if "providers list" in cmd:
                return 0, json.dumps([{"name": "locations/global/workforcePools/p1/providers/prov1", "state": "ACTIVE", "oidc": {"issuerUri": "https://issuer.example"}}]), ""
            if "providers describe" in cmd:
                return 0, json.dumps({"name": "locations/global/workforcePools/p1/providers/prov1", "state": "ACTIVE", "attributeMapping": {"google.subject": "assertion.sub.lowerAscii()"}}), ""
            if "scim-tenants list" in cmd:
                return 0, json.dumps([]), ""
            return 1, "", f"unexpected: {cmd}"

        res = wif_scim_check.check_pool("p1", runner=fake_runner)
        self.assertEqual(res["pool"]["parent"], "organizations/123")
        self.assertEqual(len(res["providers"]), 1)
        self.assertEqual(res["providers"][0]["status"], "WARN")


if __name__ == "__main__":
    unittest.main()
