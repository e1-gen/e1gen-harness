"""Tests for secret detection and redaction."""

import unittest
from agent_harness.guards.secret_guard import find_secrets, hash12, redact


class TestSecretGuard(unittest.TestCase):
    def test_detect_jwt(self):
        token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "dozjgN_pT_VvV4V5_test_signature_long_enough"
        findings = find_secrets(f"Authorization: Bearer {token}")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, "jwt")
        self.assertEqual(findings[0].digest, hash12(token))

    def test_detect_openai_key(self):
        key = "sk-proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
        findings = find_secrets(f"export OPENAI_API_KEY={key}")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, "openai_key")

    def test_detect_anthropic_key(self):
        key = "sk-ant-" + "api03-abcdefghijklmnopqrstuvwxyz12345"
        findings = find_secrets(f"ANTHROPIC_KEY = '{key}'")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, "anthropic_key")

    def test_redact_secrets(self):
        key = "sk-proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
        text = f"API key is {key}."
        redacted = redact(text)
        self.assertNotIn(key, redacted)
        self.assertIn("[REDACTED:openai_key:", redacted)

    def test_ignore_harmless_strings(self):
        harmless = [
            "commit 4b825dc642cb6eb9a060e54bf8d69288fbee4904",
            "uuid 123e4567-e89b-12d3-a456-426614174000",
            "sha256 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            "normal variable = 'hello world'",
        ]
        for s in harmless:
            self.assertEqual(find_secrets(s), [], f"False positive on: {s}")


if __name__ == "__main__":
    unittest.main()
