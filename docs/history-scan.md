# Security Scan and Public Release Record

**Repository:** darrenbell09/signops

## Public release

`darrenbell09/signops` was published on 2026-12-24 as a clean, single-commit public repository.
The snapshot was taken from the tested release state of the project, scrubbed of private and
personal references, and committed once with GitHub noreply commit metadata.

Because the public repository starts from that single commit, it carries no earlier git history.
A privacy review of the snapshot checked every file for personal, employer, customer, and test-tenant
identifiers, and the review found none.

## Earlier scan

**Date:** 2026-10-28
**Scanned by:** gitleaks v8.21.2

A gitleaks scan of the development history and working tree found **no actual secrets**. All
findings were benign test fixtures or documentation examples:

### 1. Test JWT Token (BENIGN)
- **Location:** `tests/test_keyless_live_check.py:37`
- **Type:** JWT pattern match
- **Value:** Test JWT fixture; value omitted (contains explicit "DO-NOT-LEAK" marker)
- **Assessment:** Test fixture with explicit "DO-NOT-LEAK" marker. Not a real credential.
- **Action:** None required. This is intentional test data.

### 2. Documentation Filename (BENIGN)
- **Location:** `docs/self-hosted-setup.md:122`
- **Type:** Generic API key pattern match (low confidence)
- **Value:** `signops-m365.pem` (filename only)
- **Assessment:** Documentation example showing how to concatenate certificate files. No actual keys present.
- **Action:** None required. This is documentation only.

## Test Data

Test data in code uses deliberately fictitious values:
- Example domains: `example.test`, `example.org`, `example.com`
- Test people: `ada.secret@example.test`, `grace.secret@example.test`
- Test groups: "Secret Group Name", "Secret OU"

**Assessment:** All test data is clearly marked as test/example data.

## Sensitive Patterns Checked

- AWS keys, Azure credentials, GCP service account keys
- JWT tokens, OAuth secrets, API keys
- Private keys (RSA, EC, SSH)
- Passwords, connection strings
- Tenant IDs, subscription IDs, application IDs

**Result:** No real credentials found.

## Configuration Files

- `.env.example`: Contains only placeholder comments and safe defaults. No secrets.
- `data/`: Contains only empty asset directory. Database and runtime files are gitignored.
- No `.env`, `.key`, `.pem`, or `.json` credential files committed.

## Test Environments

Live tests used separate test tenants and a test Google Cloud project with Workload Identity
Federation. Their identifiers are not included in this repository; setup docs use a dummy project number
such as `123456`.

## Conclusion

The public repository `darrenbell09/signops` is a clean single-commit snapshot with GitHub noreply
commit metadata and no personal or employer data.
