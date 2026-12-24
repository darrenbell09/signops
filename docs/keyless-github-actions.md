# Live keyless directory-sync test from GitHub Actions (no billing account)

The Cloud Run plan needed a billing account, so this test runs on a GitHub-hosted runner instead.
The workflow is `.github/workflows/keyless-live-test.yml`, and the script it runs is `scripts/keyless_live_check.py`.

```
GitHub OIDC token (this workflow, this branch, workflow_dispatch only)
  -> Google STS via Workload Identity Federation (pool signops-github, provider signops-gha)
  -> IAM Credentials generateAccessToken for signops-sync@signops-test.iam.gserviceaccount.com
     with the four admin.directory.*.readonly scopes
  -> SignOps' real directory sync (run_sync) into a throwaway SQLite DB on the runner
  -> 2c rules check in that DB: seed a throwaway rule set (one rule per synced group and OU),
     preview it, apply it locally, sync again (read-only), then run the drift check
  -> prints counts and PASS/FAIL only
```

There is no service account key and no domain-wide delegation or `signJwt`. No credential is committed to the repo; the Workspace customer ID comes from the repository secret `SIGNOPS_TEST_GOOGLE_CUSTOMER_ID`.

**Status (2026-10-22):**
- Passed: run 39807055931, with `created=4 updated=0 unchanged=0 deactivated=0 skipped=0 conflicts=0 groups=5` and `stored: people=4 groups=1 orgunits=4`.
- The `signops-sync` JSON key has been deleted (Google rejects it), so `signops-sync` has no user-managed key.
- That doesn't make this path the only way to act as `signops-sync`. Project Owners can (they can grant themselves the roles), and so can any principal holding `roles/iam.serviceAccountTokenCreator` or `roles/iam.workloadIdentityUser` on it. For example, `scripts/google-setup.sh` grants Token Creator to a SignOps runtime identity. To see who can, run:
  `gcloud iam service-accounts get-iam-policy signops-sync@signops-test.iam.gserviceaccount.com`
- The trust below stays in place as the reusable keyless live-test path. Its provider stays **disabled** between test batches (see below).

signops-sync reads the directory as itself, through the custom Workspace admin role it already holds.

## Cost

- Workload Identity Federation, STS and IAM Credentials are free. Their service configs require only
  the Cloud terms of service, not `billing-enabled`.
- The Admin SDK Directory API is free for reading.
- On a private repo, GitHub Actions uses the owner's included minutes (2,000 a month on GitHub Free).
  Without a payment method on file, GitHub blocks usage at the quota instead of charging.
  One run takes about 1 to 2 Linux minutes.

## One-time Google setup (Cloud Shell, as an Owner of signops-test)

Cloud Shell is free. These commands create nothing that bills.
If any of them reports that billing is required, stop: the test is not possible on this project without billing.

```bash
PROJECT=signops-test            # example project number (replace with yours)
gcloud config set project "$PROJECT"

# 1. APIs: IAM (pools), Security Token Service, IAM Service Account Credentials.
gcloud services enable iam.googleapis.com sts.googleapis.com iamcredentials.googleapis.com

# 2. Pool and GitHub provider. The condition only admits this repo (by numeric id), this branch,
#    this workflow file and manual runs.
gcloud iam workload-identity-pools create signops-github \
  --location=global --display-name="SignOps GitHub Actions"

gcloud iam workload-identity-pools providers create-oidc signops-gha \
  --location=global --workload-identity-pool=signops-github \
  --display-name="signops keyless live test" \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
  --attribute-condition="assertion.repository_id=='1427733243' && assertion.repository_owner_id=='217968908' && assertion.ref=='refs/heads/feature/keyless-wif-test' && assertion.event_name=='workflow_dispatch' && assertion.workflow_ref=='darrenbell09/signops/.github/workflows/keyless-live-test.yml@refs/heads/feature/keyless-wif-test'"

# 3. Let only that repo's federated identity mint access tokens for signops-sync.
gcloud iam service-accounts add-iam-policy-binding \
  signops-sync@signops-test.iam.gserviceaccount.com \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/123456/locations/global/workloadIdentityPools/signops-github/attribute.repository_id/1427733243"
```

`roles/iam.workloadIdentityUser` includes `iam.serviceAccounts.getAccessToken`, which is all the read-only directory path needs.
`roles/iam.serviceAccountTokenCreator` is not needed for this test.

A later keyless Gmail push test (domain-wide delegation through `signJwt`) would need that role, granted to the same principalSet.
It would not be signops-sync granting the role to itself: SignOps refuses self-impersonation, so the runtime identity is the federated principal.

## One-time GitHub setup

Add the Workspace customer ID (Admin console > Account > Account settings) as a repository secret, so it is never committed:

```bash
gh secret set SIGNOPS_TEST_GOOGLE_CUSTOMER_ID --repo darrenbell09/signops
```

## Run

Go to Actions > keyless-live-test > Run workflow on branch `feature/keyless-wif-test`, or run:

```bash
gh workflow run keyless-live-test.yml --repo darrenbell09/signops --ref feature/keyless-wif-test
```

The output is limited to lines like these:

```
oidc: ok (GitHub OIDC token written to a private temp file, not printed)
preflight: ok (keyless, WIF credential file, 4 read-only directory scopes, no DWD)
sync: success in 2.1s
counts: created=N updated=0 unchanged=0 deactivated=0 skipped=N conflicts=0 groups=N
stored: people=N groups=N orgunits=N
rules: seeded throwaway set (group_rules=N ou_rules=N, runner DB only)
preview: evaluated=N changes=N reassignments=0 conflicts=N orphaned=0 warnings=N (codes)
applied: rules=N (runner DB only) assigned_by_rule=N default=N other=0
matched per group rule: N N ...
matched per OU rule: N N ...
resync: success created=0 updated=0 unchanged=N deactivated=0 skipped=0 conflicts=0 groups=N
drift: changes=0 reassignments=0 orphaned=0 sync_drift_audit=match
result: PASS
```

The rules check runs only against the runner's throwaway database. It never changes anything in Google: no Gmail call, no `signJwt` and no new scope.
- Per-rule counts are printed in seeded order (group rules by priority, then OU rules), with no group or OU names, emails or IDs.
- PASS requires all of these:
  - **Not vacuous:** at least one active person, at least one seeded rule (so at least one synced group or OU), and at least one person assigned by a rule. An empty directory, or groups and OUs with no members, prints `rules: FAIL (vacuous: ...)`.
  - The preview evaluates every active person, and no rule is orphaned.
  - After apply, every active person is assigned by a rule or the default (`other=0`), and all seeded rules are stored.
  - Zero drift after the read-only resync.
  - `sync_drift_audit=match`: the resync's own post-sync drift hook recorded exactly one `rule_drift_detected` event for *that* sync run (`sync_run=<id>`), with the same counts, and no `rule_drift_failed` event for it. Otherwise it prints `failed`, `missing`, `duplicate` or `mismatch`, and the result is FAIL.
- The audit and the drift line use the same computation (`compute_rows`). The audit shows that the sync hook ran for this run and agrees; it is not an independent recount.
- Drift that isn't zero means a bug, or a directory edit during the run. Re-run to tell them apart.
- Errors print only the type, plus the error code for the app's own `RuleError` (never the message).

## What the trust covers

The provider's condition pins:
- the repository ID and owner ID;
- the branch `feature/keyless-wif-test`;
- the workflow file *path* `.github/workflows/keyless-live-test.yml`;
- the `workflow_dispatch` event.

It does not pin the file's contents. Anyone who can push to `feature/keyless-wif-test` could change what that workflow does and still get a token for signops-sync.

The same applies to merges: merging a PR into `feature/keyless-wif-test` deploys its code (the workflow, `scripts/keyless_live_check.py` and the app code it imports) into the path the trust covers. The next dispatch runs that code with a signops-sync token, so review of PRs into that branch is the control.

The repo principalSet holds only `roles/iam.workloadIdentityUser`. That role allows `getAccessToken` but not `signJwt`, so the token can read the directory (signops-sync's read-only admin role) but can't use signops-sync's Gmail domain-wide delegation.

The trust also doesn't pin OAuth scopes: whoever gets the token chooses the scopes in the `generateAccessToken` request. The bound is what signops-sync itself is allowed to do. That is its read-only Workspace admin role; it has no Google Cloud roles from the setup, and its Gmail domain-wide delegation needs `signJwt`, which this role doesn't grant.

### Between test batches: keep the provider disabled (Google-side control)

GitHub-side controls can't close the gap.
- Anyone with write access can push to the branch, and so can an app or token with `workflow` scope. Checking the branch before dispatching doesn't stop them.
- A deleted branch can be recreated with the same name.
- Branch protection and rulesets aren't available for private repositories on GitHub Free ([GitHub](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)).
- GitHub Pro allows branch protection on private repositories, but not "restrict who can push", which is for organization repositories only. Admins also bypass protection by default.

So the control between runs is on Google's side. The provider stays **disabled** except during a test batch, and Darren toggles it in Cloud Shell. A disabled provider can't exchange GitHub tokens, so a run fails at the STS step and gets no signops-sync token.

Disabling the provider stops new exchanges. It doesn't revoke tokens already issued, which stay valid until they expire (up to about an hour). So disable it right after the batch's last run.

```bash
# Before a test batch:
gcloud iam workload-identity-pools providers update-oidc signops-gha \
  --project=signops-test --location=global --workload-identity-pool=signops-github --no-disabled

# After the batch (the default state):
gcloud iam workload-identity-pools providers update-oidc signops-gha \
  --project=signops-test --location=global --workload-identity-pool=signops-github --disabled

# Check the state. Between batches expect ACTIVE (it exists) and True (disabled):
gcloud iam workload-identity-pools providers describe signops-gha \
  --project=signops-test --location=global --workload-identity-pool=signops-github \
  --format='value(state,disabled)'
```

**Alternative:** remove the `roles/iam.workloadIdentityUser` binding between batches (the `remove-iam-policy-binding` command in the teardown below), and add it back with the step 3 command before the next batch. With the binding gone, STS still succeeds but `generateAccessToken` is refused. Use one control or the other, and leave it in the "off" state between batches.

If the live check fails, it prints a `hint:` line for this setup.
- If Google refuses `generateAccessToken`, the hint names `roles/iam.workloadIdentityUser` on signops-sync for the repo principalSet (step 3).
- If the STS exchange fails, the hint says the provider may be disabled (`--no-disabled` above) and points at the pool, the provider and the attribute condition (steps 1-2).

## Teardown (when the live-test path is no longer wanted)

Run these in Cloud Shell, as an Owner of signops-test. They undo steps 3, 2 and 1 in that order.

```bash
gcloud config set project signops-test

# Remove the role binding (exactly matches the add command in step 3).
gcloud iam service-accounts remove-iam-policy-binding \
  signops-sync@signops-test.iam.gserviceaccount.com \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/123456/locations/global/workloadIdentityPools/signops-github/attribute.repository_id/1427733243"

# Delete the provider, then the pool. Deleted pools and providers stay restorable for 30 days and
# their IDs can't be reused in that time. They can't issue tokens while deleted.
gcloud iam workload-identity-pools providers delete signops-gha \
  --location=global --workload-identity-pool=signops-github --quiet
gcloud iam workload-identity-pools delete signops-github --location=global --quiet
```

Then delete the repository secret and the test branch:

```bash
gh secret delete SIGNOPS_TEST_GOOGLE_CUSTOMER_ID --repo darrenbell09/signops
gh api -X DELETE repos/darrenbell09/signops/git/refs/heads/feature/keyless-wif-test
```

Leaving the three APIs enabled costs nothing. To disable them as well:
`gcloud services disable iamcredentials.googleapis.com sts.googleapis.com`. Leave iam.googleapis.com
enabled if anything else in the project uses IAM.
