import time
import unittest
from sdk.webhook_verifier import (
    WebhookVerifier,
    WebhookVerificationError,
    WebhookTimestampExpiredError,
    WebhookSignatureMismatchError
)

class TestWebhookVerifier(unittest.TestCase):
    def setUp(self):
        self.secret = "whsec_test_secret_key_123"
        self.verifier = WebhookVerifier(self.secret, default_tolerance_seconds=300)
        self.payload = b'{"event":"agent.state_handoff","node":"01"}'

    def test_valid_signature_verification(self):
        ts = int(time.time())
        sig = self.verifier.compute_signature(self.payload, ts)
        self.assertTrue(self.verifier.verify(self.payload, sig))


    def test_uppercase_signature_verification(self):
        # Amazon Q review on PR #34: the digest format check accepted uppercase hex, but
        # hmac.compare_digest against the lowercase hexdigest rejected valid uppercase senders.
        ts = int(time.time())
        header = self.verifier.compute_signature(self.payload, ts)
        t_part, v1_part = header.split(",", 1)
        upper_header = f"{t_part},v1={v1_part.split('=', 1)[1].upper()}"
        self.assertTrue(self.verifier.verify(self.payload, upper_header))
    def test_expired_timestamp_rejected(self):
        old_ts = int(time.time()) - 400
        sig = self.verifier.compute_signature(self.payload, old_ts)
        with self.assertRaises(WebhookTimestampExpiredError):
            self.verifier.verify(self.payload, sig, tolerance_seconds=300)

    def test_tampered_payload_rejected(self):
        ts = int(time.time())
        sig = self.verifier.compute_signature(self.payload, ts)
        tampered = b'{"event":"agent.state_handoff","node":"02"}'
        with self.assertRaises(WebhookSignatureMismatchError):
            self.verifier.verify(tampered, sig)

    def test_malformed_header_rejected(self):
        with self.assertRaises(WebhookVerificationError):
            self.verifier.verify(self.payload, "invalid_header")

    def test_dual_key_secret_rotation(self):
        primary_secret = "whsec_new_pr" + "imary_key_456"
        fallback_secret = "whsec_old_rol" + "lover_key_123"
        rotation_verifier = WebhookVerifier([primary_secret, fallback_secret])

        # Test signature created with old rollover key (secret_idx=1)
        ts = int(time.time())
        old_sig = rotation_verifier.compute_signature(self.payload, ts, secret_idx=1)
        self.assertTrue(rotation_verifier.verify(self.payload, old_sig))

        # Test signature created with new primary key (secret_idx=0)
        new_sig = rotation_verifier.compute_signature(self.payload, ts, secret_idx=0)
        self.assertTrue(rotation_verifier.verify(self.payload, new_sig))

        # Test invalid signature rejected by both
        invalid_sig = f"t={ts},v1=0000000000000000000000000000000000000000000000000000000000000000"
        with self.assertRaises(WebhookSignatureMismatchError):
            rotation_verifier.verify(self.payload, invalid_sig)


    def test_non_hex_digest_rejected(self):
        ts = int(time.time())
        with self.assertRaises(WebhookVerificationError):
            self.verifier.verify(self.payload, f"t={ts},v1=not-a-digest")
        for digest in ("a" * 63, "a" * 65, "g" * 64):
            with self.subTest(digest=digest):
                with self.assertRaisesRegex(
                    WebhookVerificationError,
                    "Signature digest must be 64 hex characters",
                ):
                    self.verifier.verify(self.payload, f"t={ts},v1={digest}")

    def test_negative_tolerance_rejected(self):
        ts = int(time.time())
        sig = self.verifier.compute_signature(self.payload, ts)
        with self.assertRaises(ValueError):
            self.verifier.verify(self.payload, sig, tolerance_seconds=-1)

if __name__ == "__main__":
    unittest.main()
