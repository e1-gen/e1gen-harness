# Leak check for your own repository

Run this before publishing a fork of this template, before making a repository public, and before
giving anyone access. The template itself contains no owner data; your own memory repository will.

## 1. Secret scan

gitleaks, working tree:

```bash
docker run --rm -v "$PWD:/repo" zricethezav/gitleaks:latest \
  detect --source=/repo --no-git --no-banner --redact -v
```

gitleaks, full history:

```bash
docker run --rm -v "$PWD:/repo" zricethezav/gitleaks:latest \
  detect --source=/repo --no-banner --redact -v --log-opts="--all"
```

Or with trufflehog installed locally:

```bash
trufflehog git "file://$PWD" --only-verified --no-update
trufflehog filesystem "$PWD" --no-update
```

Expected: no findings (exit code 0).

## 2. Your own identifiers

Keep a **private pattern file outside the repository**, for example `~/.leak-patterns.txt`
(mode `600`). Put one extended regular expression per line:

- your public IP addresses and prefixes;
- internal domain names and product names;
- host names, including short names (use `\b...\b` for short ones);
- personal names of owners, customers and colleagues;
- chat, thread and task identifiers specific to your setup;
- token prefixes you use (`gh[p]_`, `s[k]-`, `xo[x]` in this document; write the real ones only in
  your private pattern file).

Then scan the repository:

```bash
grep -RInE -f "$HOME/.leak-patterns.txt" --exclude-dir=.git .
grep -RInE -f "$HOME/.leak-patterns.txt" .git 2>/dev/null || true
```

For short host names, add word boundaries to the pattern, otherwise ordinary words will match.

**Never commit the pattern file.** It is the list of things you are trying to keep private. The
repository is not the place for it.

## 3. Review the diff, not only the scans

Automated scans miss context. Before publishing:

- read the README as if you were a stranger: does it reveal an internal host, domain, person or
  workflow?
- look at examples: placeholder names should be obviously fake (`<your-org>`, `example.com`,
  `example-host`);
- check `.gitignore`: credentials, state files, logs and local caches must not be tracked;
- check the Git history, not only the current tree (`git log --stat --all`).

## 4. Record the result

Write the date, the tools and the result in your own task/thread comment. Do not put the list of
private patterns or a map of your infrastructure into this repository.
