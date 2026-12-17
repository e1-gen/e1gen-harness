---
name: feedback_verify_before_claim
description: Verify a result before reporting it as done
type: feedback
updated: 2026-01-01
---

# Verify before claiming

**Rule:** before saying that a command, deployment or fix worked, read the actual result.

**Why:** “the command exited 0” is not proof. A push can be rejected, a service can fail to start,
a config can be ignored.

**How to apply:**
- Read the actual hash from `git log -1 --format='%H %s'`; compare it with the remote.
- Query the live endpoint or process, do not assume it is up.
- For data jobs, check counts, hashes or a sample, not only the exit code.
- If verification is impossible, say exactly what is unverified.

**Anti-pattern:** reporting “done” based on the intention or on a command's exit status alone.
