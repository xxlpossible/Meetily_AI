import unittest

from utils.webrtc_ice import IceServerConfigurationError, build_ice_servers


class WebRtcIceServerTests(unittest.TestCase):
    def test_builds_coturn_rest_credentials_with_a_fixed_expiry(self):
        ice_servers = build_ice_servers(
            subject="user-42",
            stun_urls="stun:turn.example.com:3478",
            turn_urls=(
                "turn:turn.example.com:3478?transport=udp,"
                "turn:turn.example.com:3478?transport=tcp"
            ),
            shared_secret="test-shared-secret",
            ttl_seconds=600,
            now=1_700_000_000,
        )

        self.assertEqual(
            ice_servers,
            [
                {"urls": ["stun:turn.example.com:3478"]},
                {
                    "urls": [
                        "turn:turn.example.com:3478?transport=udp",
                        "turn:turn.example.com:3478?transport=tcp",
                    ],
                    "username": "1700000600:user-42",
                    "credential": "RunqpOi7vx6T5X5spcs/6xGSq1U=",
                },
            ],
        )

    def test_returns_stun_only_when_turn_is_not_configured(self):
        self.assertEqual(
            build_ice_servers(
                subject="user-42",
                stun_urls="stun:stun.example.com:3478",
            ),
            [{"urls": ["stun:stun.example.com:3478"]}],
        )

    def test_rejects_a_partial_turn_configuration(self):
        with self.assertRaisesRegex(
            IceServerConfigurationError,
            "WEBRTC_TURN_URLS and COTURN_SHARED_SECRET",
        ):
            build_ice_servers(
                subject="user-42",
                stun_urls="stun:stun.example.com:3478",
                turn_urls="turn:turn.example.com:3478",
            )

    def test_rejects_stun_only_when_turn_is_required(self):
        with self.assertRaisesRegex(IceServerConfigurationError, "TURN is required"):
            build_ice_servers(
                subject="user-42",
                stun_urls="stun:stun.example.com:3478",
                require_turn=True,
            )

    def test_rejects_an_unexpected_url_scheme(self):
        with self.assertRaisesRegex(IceServerConfigurationError, "STUN URL"):
            build_ice_servers(
                subject="user-42",
                stun_urls="https://turn.example.com",
            )


if __name__ == "__main__":
    unittest.main()
