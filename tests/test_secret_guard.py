"""Tests for secret/PII detection, redaction, custom terms and CLI guard."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from agent_harness.cli import main
from agent_harness.guards.secret_guard import (
    find_secrets,
    hash12,
    load_terms_file,
    redact,
    scan_directory,
    scan_file,
)


def make_iban(country: str = "NL", bban: str = "ABNA0417164300") -> str:
    rearranged = bban + country + "00"
    remainder = 0
    for char in rearranged:
        digits = char if char.isdigit() else str(ord(char) - 55)
        for digit in digits:
            remainder = (remainder * 10 + int(digit)) % 97
    return f"{country}{98 - remainder:02d}{bban}"


def luhn_pan(prefix: str = "411111111111111") -> str:
    digits = [int(c) for c in prefix]
    total = 0
    parity = (len(digits) + 1) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit >= 10:
                digit -= 9
        total += digit
    check = (10 - total % 10) % 10
    return prefix + str(check)


def make_bsn(first8: str = "12345678") -> str:
    weighted = sum(int(first8[i]) * (9 - i) for i in range(8))
    last = weighted % 11
    if last == 10:
        last = 0
    return first8 + str(last)


def synthetic_ip() -> str:
    return ip(203, 0, 113, 42)


def ip(*parts: int) -> str:
    return ".".join(str(part) for part in parts)


class TestSecretGuard(unittest.TestCase):
    def test_detect_jwt(self):
        token = (
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            + "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
            + "dozjgN_pT_VvV4V5_test_signature_long_enough"
        )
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
        for text in harmless:
            self.assertEqual(find_secrets(text), [], f"False positive on: {text}")

    def test_detect_additional_token_formats(self):
        samples = [
            ("openrouter_key", "sk-or-v1-" + "a1b2c3d4" * 8),
            ("xai_key", "xai-" + "A1b2C3d4" * 5),
            ("github_pat", "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"),
            ("google_access_token", "ya29." + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW"),
            ("google_client_secret", "GOCSPX-" + "aB3dE5fG7hI9jK1lM3nO5pQ7"),
            ("telegram_bot_token", "8249459459:AAH" + "x7Kq2mNp9Rt4Vw6Yz8Bc1Df3Gh5Jq2mN"),
        ]
        for kind, value in samples:
            with self.subTest(kind):
                findings = find_secrets(f"token={value}")
                self.assertEqual([f.kind for f in findings], [kind])
                self.assertNotIn(value, redact(f"token={value}"))

    def test_public_ipv4_detected_and_private_ignored(self):
        public = synthetic_ip()
        findings = find_secrets(f"upstream host {public} reachable")
        self.assertEqual([f.kind for f in findings], ["public_ipv4"])
        redacted = redact(f"host {public}")
        self.assertNotIn(public, redacted)
        self.assertIn("[REDACTED:public_ipv4:", redacted)

        ignored = [
            ip(10, 1, 2, 3), ip(192, 168, 1, 10), ip(172, 16, 0, 1),
            ip(127, 0, 0, 1), ip(169, 254, 1, 1), ip(0, 0, 0, 0),
            ip(1, 1, 1, 1), ip(8, 8, 8, 8), ip(8, 8, 4, 4),
            ip(999, 1, 1, 1), ip(10, 1, 1, 1),
            f"version {public}", f"a + {public}", f"build >= {public}",
            "oid:" + ".".join(map(str, (1, 3, 6, 1, 4, 1, 12345, 1))),
        ]
        for text in ignored:
            with self.subTest(text):
                kinds = [f.kind for f in find_secrets(text)]
                self.assertNotIn("public_ipv4", kinds)

    def test_iban_mod97_checked(self):
        iban = make_iban()
        findings = find_secrets(f"account {iban}")
        self.assertEqual([f.kind for f in findings], ["iban"])
        self.assertNotIn(iban, redact(iban))
        bad = iban[:2] + "00" + iban[4:]
        self.assertNotIn("iban", [f.kind for f in find_secrets(f"account {bad}")])

    def test_card_pan_grouped_and_context(self):
        pan = luhn_pan()
        grouped = " ".join(pan[i:i + 4] for i in range(0, 16, 4))
        self.assertEqual([f.kind for f in find_secrets(f"pay {grouped}")], ["card_pan"])
        self.assertEqual([f.kind for f in find_secrets(f"card {pan}")], ["card_pan"])
        self.assertNotIn("card_pan", [f.kind for f in find_secrets(f"id {pan}")])
        bad = pan[:-1] + str((int(pan[-1]) + 1) % 10)
        self.assertNotIn("card_pan", [f.kind for f in find_secrets(f"pay {bad}")])

    def test_bsn_requires_marker_and_checksum(self):
        bsn = make_bsn()
        self.assertEqual([f.kind for f in find_secrets(f"BSN {bsn}")], ["bsn"])
        self.assertNotIn("bsn", [f.kind for f in find_secrets(f"id {bsn}")])
        bad = bsn[:-1] + str((int(bsn[-1]) + 1) % 10)
        self.assertNotIn("bsn", [f.kind for f in find_secrets(f"BSN {bad}")])

    def test_phone_intl_and_false_positives(self):
        phone = "+" + "31 6 1234 5678"
        self.assertEqual([f.kind for f in find_secrets(f"call {phone}")], ["phone_intl"])
        for text in ("+31 6", "2024-01-31", f"{phone} B", "1+31 6 1234 5678"):
            with self.subTest(text):
                self.assertNotIn("phone_intl", [f.kind for f in find_secrets(text)])

    def test_personal_email_allowlist_and_custom_domains(self):
        email = "alice@" + "synthetic-inbox" + ".com"
        findings = find_secrets(f"contact {email}")
        self.assertEqual([f.kind for f in findings], ["personal_email"])
        self.assertIn("[REDACTED:personal_email:", redact(email))
        allowed = [
            "info@any-company.org",
            "support@another-domain.net",
            "noreply@service-domain.io",
            "person@example.com",
            "person@sub.example.com",
            "person@example.org",
            "person@host.test",
            "person@host.local",
            "person@host.internal",
            "person@users.noreply.github.com",
        ]
        for text in allowed:
            with self.subTest(text):
                self.assertNotIn("personal_email", [f.kind for f in find_secrets(text)])
        self.assertEqual(find_secrets(email, allowed_email_domains=["synthetic-inbox.com"]), [])

    def test_custom_terms_file_and_case_insensitive_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terms.txt"
            path.write_text("# comment\nab\n\nProjectFalcon\nprojectfalcon\n", encoding="utf-8")
            self.assertEqual(load_terms_file(path), ("ProjectFalcon",))
            self.assertEqual(load_terms_file(Path(tmp) / "missing.txt"), ())
            self.assertEqual(load_terms_file(None), ())
            text = "Run PROJECTFALCON checks now"
            from_file = find_secrets(text, terms_file=path)
            self.assertEqual([f.kind for f in from_file], ["owner_pii"])
            self.assertEqual(find_secrets(text, terms=["ProjectFalcon"]), from_file)
            redacted = redact(text, terms_file=path)
            self.assertNotIn("PROJECTFALCON", redacted)
            self.assertIn("[REDACTED:owner_pii:", redacted)
            self.assertEqual(redact(redacted, terms_file=path), redacted)
            self.assertEqual(find_secrets("short ab ignored", terms=["ab"]), [])
            self.assertEqual(redact(text, terms_file=Path(tmp) / "missing.txt"), text)

    def test_all_redaction_is_idempotent(self):
        pan = luhn_pan()
        values = [
            synthetic_ip(),
            make_iban(),
            f"card {pan}",
            "+" + "31 6 1234 5678",
            "alice@" + "synthetic-inbox" + ".com",
            "BSN " + make_bsn(),
        ]
        text = " | ".join(values) + " | term SyntheticOwnerTerm"
        first = redact(text, terms=["SyntheticOwnerTerm"])
        self.assertEqual(redact(first, terms=["SyntheticOwnerTerm"]), first)
        for value in values:
            self.assertNotIn(value, first)
        self.assertNotIn(pan, first)
        self.assertNotIn("SyntheticOwnerTerm", first)

    def test_aws_secret_key_uppercase_and_lowercase(self):
        secret = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/aB"
        samples = [
            f"AWS_SECRET_ACCESS_KEY={secret}",
            f"aws_secret_access_key = {secret}",
            f"export AWS_SECRET_ACCESS_KEY='{secret}'",
        ]
        for text in samples:
            with self.subTest(text[:24]):
                findings = find_secrets(text)
                self.assertEqual([f.kind for f in findings], ["aws_secret_key"])
                self.assertNotIn(secret, redact(text))

    def test_scan_file_skips_binary_and_oversized_files(self):
        secret = "sk-proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "blob.bin"
            binary.write_bytes(b"\x00\x01\x02" + secret.encode() + b"\x00")
            self.assertEqual(scan_file(binary), [])
            oversized = root / "large.txt"
            oversized.write_text(("x" * 100) + "\n" + secret + "\n", encoding="utf-8")
            self.assertEqual(scan_file(oversized, max_bytes=64), [])
            self.assertEqual([f.kind for f in scan_file(oversized, max_bytes=1024)],
                             ["openai_key"])
            self.assertEqual(scan_file(oversized, max_bytes=None)[0].kind, "openai_key")
            data = root / "dir"
            data.mkdir()
            (data / "internal.bin").write_bytes(b"\x00" + secret.encode())
            (data / "visible.txt").write_text(secret + "\n", encoding="utf-8")
            report = scan_directory(data)
            self.assertEqual(list(report), [str(data / "visible.txt")])
            self.assertEqual(scan_directory(data, max_bytes=32), {})

    def test_scan_file_directory_and_cli_terms_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            terms = root / "terms.txt"
            terms.write_text("ProjectFalcon\n", encoding="utf-8")
            data = root / "data"
            data.mkdir()
            clean = data / "clean.txt"
            clean.write_text("hello world\n", encoding="utf-8")
            dirty = data / "dirty.txt"
            email = "alice@" + "synthetic-inbox" + ".com"
            dirty.write_text(f"mail {email}\nterm projectfalcon\n", encoding="utf-8")
            self.assertEqual([f.kind for f in scan_file(dirty, terms_file=terms)],
                             ["personal_email", "owner_pii"])
            report = scan_directory(data, terms_file=terms)
            self.assertEqual(list(report), [str(dirty)])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["guard", str(data), "--terms-file", str(terms)]), 2)
            self.assertIn("ALERT", out.getvalue())
            self.assertNotIn("synthetic-inbox", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["guard", str(clean)]), 0)
            self.assertIn("OK:", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["guard", str(dirty), "--terms-file", str(terms)]), 2)
            self.assertIn("owner_pii", out.getvalue())


if __name__ == "__main__":
    unittest.main()
