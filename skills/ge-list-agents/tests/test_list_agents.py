"""Offline unit tests for ge-list-agents."""

from __future__ import annotations

import datetime as dt
import pathlib
import sys
import unittest
from typing import Any

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import list_agents  # noqa: E402


class ListAgentsTests(unittest.TestCase):
    def test_extract_creator_cloud_identity_and_wif(self) -> None:
        self.assertEqual(
            list_agents.extract_creator_identity({"principalEmail": "alice@example.com"}),
            "alice@example.com",
        )
        self.assertEqual(
            list_agents.extract_creator_identity(
                {
                    "principalSubject": "principal://iam.googleapis.com/locations/global/workforcePools/p1/subject/00000000-0000-0000-0000-000000000001"
                }
            ),
            "00000000-0000-0000-0000-000000000001",
        )

    def test_build_windows_clusters_close_timestamps(self) -> None:
        t0 = dt.datetime(2026, 11, 1, 10, 0, tzinfo=dt.timezone.utc)
        targets = [
            {"id": "a1", "created": t0},
            {"id": "a2", "created": t0 + dt.timedelta(hours=2)},
            {"id": "a3", "created": t0 + dt.timedelta(days=5)},
        ]
        windows = list_agents.build_windows(targets)
        self.assertEqual(len(windows), 2)
        self.assertEqual(windows[0]["ids"], {"a1", "a2"})
        self.assertEqual(windows[1]["ids"], {"a3"})

    def test_list_project_agents_resolves_definition_and_audit_log(self) -> None:
        def fake_transport(
            method: str,
            url: str,
            headers: dict[str, str],
            *,
            params: dict[str, str] | None = None,
            json_body: dict[str, Any] | None = None,
            form_body: dict[str, str] | None = None,
            timeout: int = 60,
        ) -> tuple[int, dict[str, Any]]:
            if url.endswith("/engines"):
                return 200, {"engines": [{"name": "projects/p1/locations/global/collections/default_collection/engines/eng-1", "displayName": "App One"}]}
            if url.endswith("/agents"):
                return 200, {
                    "agents": [
                        {
                            "name": ".../agents/ag-1",
                            "displayName": "Inline Owner Agent",
                            "createTime": "2026-11-10T01:00:00Z",
                            "lowCodeAgentDefinition": {"ownerName": "owner@example.com"},
                        },
                        {
                            "name": ".../agents/ag-2",
                            "displayName": "WIF Audit Agent",
                            "createTime": "2026-11-10T02:00:00Z",
                            "noCodeAgentDefinition": {},
                        },
                    ]
                }
            if url == list_agents.LOGGING_URL:
                return 200, {
                    "entries": [
                        {
                            "protoPayload": {
                                "response": {"name": "projects/p1/locations/global/agents/ag-2"},
                                "authenticationInfo": {
                                    "principalSubject": "principal://iam.googleapis.com/locations/global/workforcePools/pool/subject/uuid-1234"
                                },
                            }
                        }
                    ]
                }
            return 404, {}

        rows = list_agents.list_project_agents(
            "p1", ["global"], token="tok", transport=fake_transport
        )
        self.assertEqual(len(rows), 2)
        by_id = {r["agent_id"]: r for r in rows}
        self.assertEqual(by_id["ag-1"]["creator"], "owner@example.com")
        self.assertEqual(by_id["ag-1"]["creator_source"], "definition")
        self.assertEqual(by_id["ag-2"]["creator"], "uuid-1234")
        self.assertEqual(by_id["ag-2"]["creator_source"], "audit_log")

    def test_resolve_entra_uuids(self) -> None:
        def fake_transport(method: str, url: str, headers: dict[str, str], **kwargs: Any) -> tuple[int, dict[str, Any]]:
            if "oauth2/v2.0/token" in url:
                return 200, {"access_token": "graph-tok"}
            if url.endswith("/users/u1"):
                return 200, {"mail": "bob@example.com", "displayName": "Bob"}
            return 404, {}

        out = list_agents.resolve_entra_uuids(
            ["u1", "u2"],
            tenant_id="t",
            client_id="c",
            client_secret="s",
            transport=fake_transport,
        )
        self.assertEqual(out[0]["email"], "bob@example.com")
        self.assertEqual(out[1]["status"], "HTTP 404")


if __name__ == "__main__":
    unittest.main()
