# Secret and PII guard

`agent_harness.guards.secret_guard` detects credentials and personal data without ever
returning raw values. Each finding carries a `kind`, a `start`/`end` span, and a 12-char
SHA-256 digest. `redact()` replaces every finding with `[REDACTED:<kind>:<digest>]`.

## Detected types

- Credentials and tokens: private-key PEM blocks, JWT, Telegram bot tokens, Google OAuth
  client/access/refresh tokens and API keys, OpenRouter/OpenAI/Anthropic/xAI/GitHub/AWS
  keys, fal keys, Slack tokens, URL query keys, URL userinfo, and bearer tokens.
- `public_ipv4`: public IPv4 addresses. Loopback, RFC1918 private ranges, link-local,
  wildcard, common public DNS resolvers, invalid octets, version/oid strings, and
  arithmetic/comparison contexts are ignored.
- `iban`: IBAN values that pass length/shape and mod-97 validation.
- `card_pan`: grouped card numbers (valid Luhn) and contiguous 13-19 digit numbers when a
  card-related word appears nearby.
- `bsn`: 8-9 digit identifiers passing the 11-proof only when a `bsn` /
  `burgerservicenummer` marker is nearby.
- `phone_intl`: international `+` numbers with 9-15 digits; dates, byte sizes, and
  malformed parentheses are ignored.
- `personal_email`: personal email addresses. Service mailboxes (`info`, `support`,
  `noreply`, etc.), reserved example/test/local domains, `example.com/org/net`,
  `users.noreply.github.com`, and domains passed in `allowed_email_domains` are ignored.
- `owner_pii`: custom case-insensitive terms (at least 4 characters) supplied via
  `terms=[...]` or a newline-separated `terms_file`.

## Usage

```python
from agent_harness.guards.secret_guard import find_secrets, load_terms_file, redact

findings = find_secrets(text)
clean = redact(text)
clean = redact(text, terms_file="/path/to/terms.txt")
terms = load_terms_file("/path/to/terms.txt")
findings = find_secrets(text, terms=terms, allowed_email_domains=["my-company.example"])
```

The terms file is optional and should be kept outside version control (mode `600`):

- one term per line; blank lines and lines starting with `#` are ignored;
- duplicates are collapsed case-insensitively; longest terms are matched first.

CLI integration:

```bash
agent-harness guard . --terms-file /path/to/terms.txt
```

`scan_file(path, ..., max_bytes=4*1024*1024)` returns findings for one text file and skips files
larger than `max_bytes` as well as binary files containing a NUL byte in the first 8 KB (it never
reads a whole oversized file into memory). `scan_directory(root, ...)` returns a mapping of file
path to findings while skipping `.git`, virtualenvs, caches, and build directories. All functions
accept `terms`, `terms_file`, and `allowed_email_domains`; both scan functions also accept
`max_bytes` (pass `None` to disable the size limit). `redact()` is idempotent: already-redacted
placeholders are not matched again.

## Limits

The guard is a pattern-and-validation layer for text. It cannot inspect images or binary
payloads, does not replace least-privilege filesystem/network isolation, and should be
combined with secret scanning before publishing and with a custom terms file for local
project names that must never leave the machine.
