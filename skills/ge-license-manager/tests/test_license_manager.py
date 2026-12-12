"""Offline unit tests for ge-license-manager."""

from __future__ import annotations

import pathlib
import sys
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import license_manager  # noqa: E402


class LicenseManagerTests(unittest.TestCase):
    def test_build_assign_and_remove_requests(self) -> None:
        url, payload = license_manager.build_assign_users_request(
            project="proj-a",
            project_number="12345",
            license_config_id="cfg-1",
            users=["a@example.com", "b@example.com"],
            location="global",
            endpoint_location="us",
        )
        self.assertTrue(url.startswith("https://us-discoveryengine.googleapis.com/v1/projects/proj-a/"))
        self.assertFalse(payload["deleteUnassignedUserLicenses"])
        self.assertEqual(len(payload["inlineSource"]["userLicenses"]), 2)
        self.assertEqual(
            payload["inlineSource"]["userLicenses"][0]["licenseConfig"],
            "projects/12345/locations/global/licenseConfigs/cfg-1",
        )

        r_url, r_payload = license_manager.build_remove_users_request(
            project="proj-a",
            users=["a@example.com"],
        )
        self.assertIn(":batchUpdateUserLicenses", r_url)
        self.assertTrue(r_payload["deleteUnassignedUserLicenses"])
        self.assertEqual(r_payload["inlineSource"]["userLicenses"], [{"userPrincipal": "a@example.com"}])

    def test_build_distribute_and_reclaim_requests(self) -> None:
        d_url, d_payload = license_manager.build_distribute_request(
            billing_account="01ABCD-123456-ABCDEF",
            billing_license_config="balc-1",
            target_project_number="99999",
            count=5,
            location="global",
            license_config_id="existing-cfg",
        )
        self.assertIn(":distributeLicenseConfig", d_url)
        self.assertEqual(d_payload["licenseCount"], 5)
        self.assertEqual(d_payload["licenseConfigId"], "existing-cfg")

        rec_url, rec_payload = license_manager.build_reclaim_request(
            billing_account="01ABCD-123456-ABCDEF",
            billing_license_config="balc-1",
            target_project_number="99999",
            license_config_id="existing-cfg",
            count=2,
            location="global",
        )
        self.assertIn(":retractLicenseConfig", rec_url)
        self.assertEqual(
            rec_payload["licenseConfig"],
            "projects/99999/locations/global/licenseConfigs/existing-cfg",
        )

    def test_dry_run_makes_zero_http_calls(self) -> None:
        called = False

        def fail_transport(*args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("transport must not be called during dry-run")

        out = license_manager.execute_api(
            "POST",
            "https://global-discoveryengine.googleapis.com/v1/test",
            "proj-a",
            {"k": "v"},
            dry_run=True,
            transport=fail_transport,
        )
        self.assertTrue(out["dry_run"])
        self.assertFalse(called)


if __name__ == "__main__":
    unittest.main()
