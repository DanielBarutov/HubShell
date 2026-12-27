"""Compatibility metadata derivation and live-pair checks."""

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

from server_compatibility import compute_compatibility, validate_compatibility, validate_live_pair

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_SOURCE = "CREATE TABLE guest_accounts (id text);\n"
COMPAT = {
    "backendProtocol": 1,
    "databaseRevision": "20260102_0002",
    "v2Topics": ["v2.client-events", "v2.server-events"],
    "ciVerified": True,
    "steamGuestSchema": hashlib.sha256(SCHEMA_SOURCE.encode()).hexdigest(),
}
LEGACY_COMPAT = {
    key: value for key, value in COMPAT.items() if key not in ("ciVerified", "steamGuestSchema")
}
TOPICS = "--topic v2.server-events --topic v2.client-events\n"


class ServerCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="hubshell-compat-")
        self.root = Path(self.temp.name)
        self.versions = self.root / "backend/alembic/versions"
        self.versions.mkdir(parents=True)
        self.compose = self.root / "compose.deploy.yml"
        self.service = (
            self.root / "backend/src/gameclub_backend/modules/client_updates/application/service.py"
        )
        self.service.parent.mkdir(parents=True)
        self.migration("20260101_0001", "None")
        self.migration("20260102_0002", '"20260101_0001"')
        self.compose.write_text(TOPICS)
        self.service.write_text('return {"backend_protocol": 1}\n')
        self.schema = (
            self.root / "steam-guest/src/HubShell.SteamGuest.Server/PostgresGuestAccountStore.cs"
        )
        self.schema.parent.mkdir(parents=True)
        self.schema.write_text(SCHEMA_SOURCE)

    def tearDown(self):
        self.temp.cleanup()

    def migration(self, revision, down_revision):
        (self.versions / f"{revision}.py").write_text(
            f'revision = "{revision}"\ndown_revision = {down_revision}\n'
        )

    def bundle(self, protocol, bounds=(1, 2)):
        return {
            "client": {"minBackendProtocol": bounds[0], "maxBackendProtocol": bounds[1]},
            "server": {
                "schemaVersion": 2,
                "images": {"HUBSHELL_STEAM_GUEST_IMAGE": "steam-guest@sha256:" + "a" * 64},
                "compatibility": {**COMPAT, "backendProtocol": protocol},
            },
        }

    def assert_fixed_error(self, function, message, *forbidden):
        with self.assertRaises(ValueError) as error:
            function()
        self.assertEqual(str(error.exception), message)
        for value in forbidden:
            self.assertNotIn(str(value), str(error.exception))

    def test_compute_compatibility_from_chain_topics_and_protocol(self):
        self.assertEqual(compute_compatibility(self.root), COMPAT)
        real = compute_compatibility(ROOT)
        validate_compatibility(real)
        self.assertEqual(
            real["v2Topics"],
            ["v2.client-events", "v2.confirmed-domain-events", "v2.failed-events", "v2.server-events"],
        )
        self.assertEqual(
            real["steamGuestSchema"],
            hashlib.sha256(
                (ROOT / "steam-guest/src/HubShell.SteamGuest.Server/PostgresGuestAccountStore.cs").read_bytes()
            ).hexdigest(),
        )

    def test_compute_compatibility_rejects_missing_or_empty_steam_schema(self):
        self.schema.unlink()
        self.assert_fixed_error(
            lambda: compute_compatibility(self.root),
            "Steam guest schema is missing or empty",
            "PostgresGuestAccountStore",
        )
        self.schema.write_text("")
        self.assert_fixed_error(
            lambda: compute_compatibility(self.root), "Steam guest schema is missing or empty"
        )

    def test_compute_compatibility_accepts_merges_and_rejects_two_heads(self):
        (self.versions / "20260102_0002.py").unlink()
        self.migration("20260102_0002", '("20260101_0001",)')
        self.migration("20260103_0003", 'union("20260101_0001", "20260102_0002")')
        self.assertEqual(compute_compatibility(self.root)["databaseRevision"], "20260103_0003")
        self.migration("20260103_0004", '"20260101_0001"')
        self.assert_fixed_error(
            lambda: compute_compatibility(self.root),
            "Repository has no unique Alembic head",
            "20260103_0003",
            "20260103_0004",
        )

    def test_compute_compatibility_rejects_missing_topics_and_invalid_protocol(self):
        self.compose.write_text("no topics here\n")
        self.assert_fixed_error(lambda: compute_compatibility(self.root), "Deployment compose has no V2 topics")
        self.compose.write_text(TOPICS)
        for source in (
            'a = {"backend_protocol": 1}\nb = {"backend_protocol": 2}\n',
            '{"backend_protocol": 0}\n',
            '{"backend_protocol": 1001}\n',
            "",
        ):
            with self.subTest(source=source):
                self.service.write_text(source)
                self.assert_fixed_error(lambda: compute_compatibility(self.root), "Backend protocol is invalid")

    def test_validate_compatibility_accepts_valid_and_rejects_invalid(self):
        validate_compatibility(COMPAT)
        validate_compatibility(LEGACY_COMPAT)
        cases = (
            {**COMPAT, "extra": 1},
            {**COMPAT, "ciVerified": False},
            {**COMPAT, "ciVerified": 1},
            {**COMPAT, "steamGuestSchema": "E" * 64},
            {**COMPAT, "steamGuestSchema": "e" * 63},
            {**COMPAT, "steamGuestSchema": "g" * 64},
            {**COMPAT, "steamGuestSchema": 64},
            {key: value for key, value in COMPAT.items() if key != "v2Topics"},
            {**COMPAT, "backendProtocol": True},
            {**COMPAT, "backendProtocol": 0},
            {**COMPAT, "backendProtocol": 1001},
            {**COMPAT, "v2Topics": list(reversed(COMPAT["v2Topics"]))},
            {**COMPAT, "v2Topics": ["v2.server-events", "v2.server-events"]},
            {**COMPAT, "v2Topics": ["v2.bad_topic"]},
            {**COMPAT, "v2Topics": [f"v2.topic-{index}" for index in range(65)]},
            {**COMPAT, "databaseRevision": "bad/revision"},
            {**COMPAT, "databaseRevision": ""},
        )
        for case in cases:
            with self.subTest(case=case):
                self.assert_fixed_error(
                    lambda case=case: validate_compatibility(case),
                    "Invalid compatibility metadata",
                    "bad/revision",
                    "v2.bad_topic",
                    "topic-64",
                )

    def test_validate_compatibility_require_live_needs_ci_and_steam_schema(self):
        cases = (
            (LEGACY_COMPAT, "Live deployment requires signed CI verification"),
            ({**COMPAT, "ciVerified": False}, "Live deployment requires signed CI verification"),
            ({**COMPAT, "ciVerified": 1}, "Live deployment requires signed CI verification"),
            (
                {key: value for key, value in COMPAT.items() if key != "steamGuestSchema"},
                "Live deployment requires steam guest schema",
            ),
            ({**COMPAT, "steamGuestSchema": "e" * 63}, "Live deployment requires steam guest schema"),
        )
        for case, message in cases:
            with self.subTest(case=case):
                self.assert_fixed_error(
                    lambda case=case: validate_compatibility(case, require_live=True), message
                )
        validate_compatibility(COMPAT, require_live=True)

    def test_validate_live_pair_accepts_compatible_bundles_without_mutation(self):
        previous, next = self.bundle(1), self.bundle(2)
        next["server"]["images"]["HUBSHELL_STEAM_GUEST_IMAGE"] = "steam-guest@sha256:" + "b" * 64
        snapshot = copy.deepcopy((previous, next))
        validate_live_pair(previous, next)
        self.assertEqual((previous, next), snapshot)

    def test_validate_live_pair_rejects_schema1_and_invalid_compatibility(self):
        for side in (0, 1):
            previous, next = self.bundle(1), self.bundle(2)
            (previous, next)[side]["server"] = {
                "schemaVersion": 1, "releaseId": "v2.4.0", "commit": "a" * 40, "images": {}
            }
            with self.subTest(side=side, reason="schema1"):
                self.assert_fixed_error(
                    lambda: validate_live_pair(previous, next),
                    "Live deployment requires signed compatibility metadata",
                    "v2.4.0",
                )
            (previous, next)[side]["server"]["schemaVersion"] = 2
            (previous, next)[side]["server"]["compatibility"] = {**COMPAT, "backendProtocol": 0}
            with self.subTest(side=side, reason="invalid_compatibility"):
                self.assert_fixed_error(
                    lambda: validate_live_pair(previous, next), "Invalid compatibility metadata", 0
                )

    def test_validate_live_pair_rejects_revision_topic_and_protocol_changes(self):
        cases = (
            (
                lambda pair: pair[1]["server"]["compatibility"].update(databaseRevision="20260103_0003"),
                "Live deployment requires unchanged database revision",
                "20260103_0003",
            ),
            (
                lambda pair: pair[1]["server"]["compatibility"].update(v2Topics=["v2.client-events"]),
                "Live deployment requires unchanged V2 topics",
                "v2.client-events",
            ),
            (
                lambda pair: pair[0]["client"].update(maxBackendProtocol=1),
                "Live deployment requires compatible backend protocol",
            ),
            (
                lambda pair: pair[1]["client"].update(minBackendProtocol=2),
                "Live deployment requires compatible backend protocol",
            ),
        )
        for mutate, message, *forbidden in cases:
            with self.subTest(message=message):
                previous, next = self.bundle(1), self.bundle(2)
                mutate((previous, next))
                snapshot = copy.deepcopy((previous, next))
                self.assert_fixed_error(lambda: validate_live_pair(previous, next), message, *forbidden)
                self.assertEqual((previous, next), snapshot)

    def test_validate_live_pair_rejects_legacy_compatibility(self):
        for side in (0, 1):
            previous, next = self.bundle(1), self.bundle(2)
            (previous, next)[side]["server"]["compatibility"] = {
                **LEGACY_COMPAT,
                "backendProtocol": (previous, next)[side]["server"]["compatibility"]["backendProtocol"],
            }
            with self.subTest(side=side, reason="no_ci"):
                self.assert_fixed_error(
                    lambda: validate_live_pair(previous, next),
                    "Live deployment requires signed CI verification",
                )
            (previous, next)[side]["server"]["compatibility"]["ciVerified"] = True
            with self.subTest(side=side, reason="no_steam_schema"):
                self.assert_fixed_error(
                    lambda: validate_live_pair(previous, next),
                    "Live deployment requires steam guest schema",
                )

    def test_validate_live_pair_rejects_steam_guest_schema_change(self):
        previous, next = self.bundle(1), self.bundle(2)
        schema = "f" * 64
        next["server"]["compatibility"]["steamGuestSchema"] = schema
        next["server"]["images"]["HUBSHELL_STEAM_GUEST_IMAGE"] = "steam-guest@sha256:" + "b" * 64
        self.assert_fixed_error(
            lambda: validate_live_pair(previous, next),
            "Live deployment requires compatible steam guest schema",
            schema,
        )


if __name__ == "__main__":
    unittest.main()
