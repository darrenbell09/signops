#!/usr/bin/env bash
# SignOps: Google Workspace setup for Google Cloud Shell. Keyless by default.
#
# What it does (each step is skipped if already done, so it is safe to re-run):
#   1. Checks the Cloud project (optionally creates it with --create-project).
#   2. Enables four APIs: Admin SDK, Gmail, IAM, and IAM Service Account Credentials (plus the
#      Security Token Service when the workload identity pool is in this project).
#   3. Creates the service account (default: signops-sync) with NO project roles.
#   4. Grants roles/iam.serviceAccountTokenCreator ON THAT SERVICE ACCOUNT ONLY to the
#      principal your SignOps server runs as (--runtime-principal). Nothing else.
#   5. Creates or reuses the custom admin role "SignOps Directory Read" (Users Read, Groups Read,
#      Organizational Units Read) and assigns it to the service account - only if you pass
#      --admin-oauth-client; otherwise it prints the exact Admin console steps.
#   6. Prints the domain-wide delegation client ID, the one scope, a deep link, and your
#      Workspace customer ID (GOOGLE_CUSTOMER_ID) when it can read it.
#
# It never creates service account keys, never changes organization policies and never prints
# tokens or secrets. Use --dry-run to see every change before it is made.
#
# Guide: docs/google-setup.md

set -euo pipefail
# set -e does not reach into $(...) without this; every captured call below also fails
# explicitly (|| die / || return 1), because set -e is ignored inside || and if contexts.
shopt -s inherit_errexit
# Never let gcloud stop at an interactive prompt (for example "enable this API and retry?"):
# a hidden prompt looks like a hang, and answering it would change the project even under
# --dry-run. Only the one-time Admin SDK sign-in below re-enables prompts.
export CLOUDSDK_CORE_DISABLE_PROMPTS=1

readonly DWD_SCOPE="https://www.googleapis.com/auth/gmail.settings.basic"
readonly DWD_LINK="https://admin.google.com/ac/owl/domainwidedelegation"
readonly ROLES_LINK="https://admin.google.com/ac/roles"
readonly ADMIN_API="https://admin.googleapis.com/admin/directory/v1"
readonly ROLE_MGMT_SCOPE="https://www.googleapis.com/auth/admin.directory.rolemanagement"
readonly TOKEN_CREATOR="roles/iam.serviceAccountTokenCreator"
# Admin API privilege names for Users > Read, Groups > Read, Organizational Units > Read.
# The script looks them up with privileges.list and stops if any is missing.
readonly PRIVILEGES="USERS_RETRIEVE GROUPS_RETRIEVE ORGANIZATION_UNITS_RETRIEVE"

PROJECT=""
RUNTIME=""
SA_NAME="signops-sync"
ROLE_NAME="SignOps Directory Read"
# Admin SDK path alias for the signed-in admin's own account (user credentials only).
CUSTOMER="my_customer"
ORG_ID=""
CREATE_PROJECT=0
DRY_RUN=0
ALLOW_BROAD=0
ADMIN_CLIENT_FILE=""

WORK_DIR=""
ADC_LOGIN=0
PROJECT_EXISTS=0
SA_EXISTS=0
SA_EMAIL=""
CLIENT_ID=""
UNIQUE_ID=""
ROLE_DONE=0
CUSTOMER_ID=""
CUSTOMER_ID_ORG=""

usage() {
  cat <<'USAGE'
Usage: google-setup.sh --project PROJECT_ID --runtime-principal MEMBER [options]

Required:
  --project ID               Cloud project for SignOps (dedicated to SignOps; in your own organization).
  --runtime-principal M      The identity your SignOps server runs as. One of:
                               serviceAccount:NAME@PROJECT.iam.gserviceaccount.com   (SignOps on Google Cloud)
                               principal://iam.googleapis.com/projects/NUMBER/locations/global/workloadIdentityPools/POOL/subject/SUBJECT
                               principalSet://iam.googleapis.com/projects/NUMBER/locations/global/workloadIdentityPools/POOL/attribute.NAME/VALUE
                             (Workload Identity Federation: Azure, AWS or another OIDC provider.)

Options:
  --sa-name NAME             Service account name (default: signops-sync).
  --role-name NAME           Custom admin role name (default: "SignOps Directory Read").
  --create-project           Create the project if it does not exist.
  --organization ORG_ID      Organization for --create-project (numeric ID).
  --admin-oauth-client FILE  OAuth client JSON (Desktop app, created in this project) used once to
                             create/assign the admin role through the Admin SDK. Without it the
                             script prints the Admin console steps instead.
  --allow-broad-principal-set  Allow a principalSet that covers a whole workload identity pool.
  --dry-run                  Show what would change; change nothing.
  -h, --help                 Show this help.
USAGE
}

say() { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# Run a command that changes something, or print it under --dry-run.
run() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] would run:'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

cleanup() {
  if [[ "$ADC_LOGIN" -eq 1 ]]; then
    # Remove the one-time Admin SDK credential from this Cloud Shell.
    gcloud auth application-default revoke --quiet >/dev/null 2>&1 || true
  fi
  if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
    rm -rf -- "$WORK_DIR"
  fi
}
trap cleanup EXIT

# need_value OPTION "$@": the option must be followed by a value that is not another option.
need_value() {
  [[ $# -ge 3 && -n "$3" && "$3" != -* ]] || { usage >&2; die "$1 needs a value"; }
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --project) need_value "$1" "$@"; PROJECT="$2"; shift 2 ;;
      --runtime-principal) need_value "$1" "$@"; RUNTIME="$2"; shift 2 ;;
      --sa-name) need_value "$1" "$@"; SA_NAME="$2"; shift 2 ;;
      --role-name) need_value "$1" "$@"; ROLE_NAME="$2"; shift 2 ;;
      --create-project) CREATE_PROJECT=1; shift ;;
      --organization) need_value "$1" "$@"; ORG_ID="$2"; shift 2 ;;
      --admin-oauth-client) need_value "$1" "$@"; ADMIN_CLIENT_FILE="$2"; shift 2 ;;
      --allow-broad-principal-set) ALLOW_BROAD=1; shift ;;
      --dry-run) DRY_RUN=1; shift ;;
      -h|--help) usage; exit 0 ;;
      *) usage >&2; die "unknown argument: $1" ;;
    esac
  done
}

validate() {
  [[ -n "$PROJECT" ]] || { usage >&2; die "--project is required"; }
  [[ -n "$RUNTIME" ]] || { usage >&2; die "--runtime-principal is required"; }
  [[ "$PROJECT" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || die "invalid project ID: $PROJECT"
  [[ "$SA_NAME" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || die "invalid service account name: $SA_NAME"
  [[ -z "$ORG_ID" || "$ORG_ID" =~ ^[0-9]+$ ]] || die "--organization must be the numeric organization ID"
  [[ "$ROLE_NAME" =~ ^[A-Za-z0-9\ ._-]{3,64}$ ]] || die "invalid role name: $ROLE_NAME"
  SA_EMAIL="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"

  # Subjects and attribute values: no whitespace (including newlines) and no commas.
  local wif='^principal://iam\.googleapis\.com/projects/[0-9]+/locations/global/workloadIdentityPools/[a-z0-9-]+/subject/[^[:space:],]+$'
  local wif_set='^principalSet://iam\.googleapis\.com/projects/[0-9]+/locations/global/workloadIdentityPools/[a-z0-9-]+/(attribute\.[A-Za-z0-9_]+|group)/[^[:space:],]+$'
  local wif_pool='^principalSet://iam\.googleapis\.com/projects/[0-9]+/locations/global/workloadIdentityPools/[a-z0-9-]+/\*$'
  if [[ "$RUNTIME" =~ ^serviceAccount:[a-z0-9-]+@[a-z0-9.-]+\.gserviceaccount\.com$ ]]; then
    [[ "$RUNTIME" != "serviceAccount:$SA_EMAIL" ]] || die \
      "the runtime principal must be a different identity from $SA_EMAIL (no self-impersonation)"
    if [[ "$RUNTIME" =~ ^serviceAccount:[0-9]+-compute@developer\.gserviceaccount\.com$ \
       || "$RUNTIME" =~ ^serviceAccount:[a-z0-9-]+@appspot\.gserviceaccount\.com$ ]]; then
      warn "$RUNTIME is a default service account. Every VM or app that runs as it (often with the Editor role) could then sign as SignOps. Use a dedicated service account such as signops-runtime with no roles."
    fi
  elif [[ "$RUNTIME" =~ $wif || "$RUNTIME" =~ $wif_set ]]; then
    :
  elif [[ "$RUNTIME" =~ $wif_pool ]]; then
    [[ "$ALLOW_BROAD" -eq 1 ]] || die \
      "that principalSet covers every identity in the pool; narrow it to one subject or attribute, or pass --allow-broad-principal-set"
    warn "granting token creation to every identity in the workload identity pool"
  else
    die "runtime principal must be serviceAccount:..., principal://... or principalSet://... (users, groups, domains and allUsers are refused)"
  fi
  if [[ -n "$ADMIN_CLIENT_FILE" && ! -r "$ADMIN_CLIENT_FILE" ]]; then
    die "cannot read --admin-oauth-client file: $ADMIN_CLIENT_FILE"
  fi
}

preflight() {
  command -v gcloud >/dev/null 2>&1 || die "gcloud not found; run this in Google Cloud Shell"
  command -v python3 >/dev/null 2>&1 || die "python3 not found"
  if [[ -n "$ADMIN_CLIENT_FILE" ]]; then
    command -v curl >/dev/null 2>&1 || die "curl not found"
  fi
  local account
  account="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | sed -n 1p)" \
    || die "could not read the active gcloud account"
  [[ -n "$account" ]] || die "no active gcloud account; sign in to Cloud Shell as a Workspace super admin"
  say "Signed in as: $account"
  [[ "$DRY_RUN" -eq 0 ]] || say "DRY RUN: nothing will be changed."
}

ensure_project() {
  step "Cloud project $PROJECT"
  if gcloud projects describe "$PROJECT" --format='value(projectId)' >/dev/null 2>&1; then
    PROJECT_EXISTS=1
    say "Project exists."
    return
  fi
  [[ "$CREATE_PROJECT" -eq 1 ]] || die "project $PROJECT not found (or no access). Create it, or pass --create-project [--organization ORG_ID]"
  if [[ -n "$ORG_ID" ]]; then
    run gcloud projects create "$PROJECT" --organization="$ORG_ID" --name="SignOps"
  else
    run gcloud projects create "$PROJECT" --name="SignOps"
  fi
  [[ "$DRY_RUN" -eq 1 ]] || PROJECT_EXISTS=1
}

enable_apis() {
  step "Enable APIs"
  # iam: create and describe the service account, read and set its policy.
  # iamcredentials: signJwt / generateAccessToken (keyless signing).
  local apis=(admin.googleapis.com gmail.googleapis.com iam.googleapis.com iamcredentials.googleapis.com)
  if [[ "$RUNTIME" == principal* ]]; then
    local pool_number project_number
    pool_number="$(sed -E 's#^principal(Set)?://iam\.googleapis\.com/projects/([0-9]+)/.*#\2#' <<<"$RUNTIME")" \
      || die "could not read the project number from the runtime principal"
    project_number=""
    if [[ "$PROJECT_EXISTS" -eq 1 ]]; then
      project_number="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')" \
        || die "could not read the project number of $PROJECT"
    fi
    if [[ "$pool_number" == "$project_number" ]]; then
      apis+=(sts.googleapis.com)
    else
      say "Note: the workload identity pool is in project number $pool_number; make sure iam.googleapis.com and sts.googleapis.com are enabled there."
    fi
  fi
  run gcloud services enable "${apis[@]}" --project="$PROJECT"
}

# sa_exists: 0 if signops-sync exists, 1 if Google says it does not. Any other error stops the
# script instead of being mistaken for "not found". Under --dry-run on a project where the IAM
# API is still off, it counts as "not found" (the real run enables the API first).
# A just-enabled IAM API can take a little while to answer, so on a real run a reply saying the
# IAM API itself is not enabled yet is retried a few times with a doubling backoff, capped at
# SA_DESCRIBE_MAX_WAIT seconds of waiting in total, before the script gives up. Any other
# "disabled" error (another API, Service Usage, billing) stops at once.
# SIGNOPS_SETUP_RETRY_DELAY (whole seconds 0-99, default 2) sets the first wait.
readonly SA_DESCRIBE_ATTEMPTS=5
readonly SA_DESCRIBE_MAX_WAIT=120
retry_base_delay() {
  local raw="${SIGNOPS_SETUP_RETRY_DELAY-}"
  if [[ -z "$raw" ]]; then
    echo 2
  elif [[ "$raw" =~ ^[0-9]{1,2}$ ]]; then
    echo "$((10#$raw))"  # base 10, so 08 and 09 are not read as octal
  else
    warn "SIGNOPS_SETUP_RETRY_DELAY must be whole seconds from 0 to 99; using 2."
    echo 2
  fi
}
sa_exists() {
  local err attempt=1 delay waited=0 wait
  delay="$(retry_base_delay)"
  while :; do
    err="$(gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT" \
      --format='value(email)' 2>&1 >/dev/null)" && return 0
    if grep -Eqi 'NOT_FOUND|not found|does not exist' <<<"$err"; then
      return 1
    fi
    if grep -Eqi 'SERVICE_DISABLED|not enabled|has not been used|is disabled' <<<"$err" \
      && grep -Eqi 'iam\.googleapis\.com|Identity and Access Management' <<<"$err"; then
      if [[ "$DRY_RUN" -eq 1 ]]; then
        say "The IAM API is not enabled yet, so the service account cannot exist yet."
        return 1
      fi
      wait=$((SA_DESCRIBE_MAX_WAIT - waited))
      (( delay < wait )) && wait=$delay
      if (( attempt < SA_DESCRIBE_ATTEMPTS && (wait > 0 || delay == 0) )); then
        say "The IAM API is still turning on; checking again in ${wait}s (attempt $attempt of $SA_DESCRIBE_ATTEMPTS)."
        sleep "$wait"
        waited=$((waited + wait))
        attempt=$((attempt + 1))
        delay=$((delay * 2))
        continue
      fi
    fi
    die "could not check service account $SA_EMAIL: $(head -n1 <<<"$err")"
  done
}

ensure_service_account() {
  step "Service account $SA_EMAIL"
  if [[ "$PROJECT_EXISTS" -eq 1 ]] && sa_exists; then
    SA_EXISTS=1
    say "Service account exists."
  else
    run gcloud iam service-accounts create "$SA_NAME" --project="$PROJECT" \
      --display-name="SignOps sync" \
      --description="SignOps: Workspace directory read (custom admin role) and Gmail signature settings (DWD gmail.settings.basic). No Cloud roles."
    [[ "$DRY_RUN" -eq 1 ]] || SA_EXISTS=1
  fi
  if [[ "$SA_EXISTS" -eq 1 ]]; then
    # uniqueId identifies the service account in admin role assignments; the OAuth 2 client ID
    # (normally the same number) is what the domain-wide delegation entry needs.
    UNIQUE_ID="$(gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT" --format='value(uniqueId)')" \
      || die "could not read the service account's unique ID"
    CLIENT_ID="$(gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT" --format='value(oauth2ClientId)')" \
      || die "could not read the service account's OAuth 2 client ID"
    CLIENT_ID="${CLIENT_ID:-$UNIQUE_ID}"
    [[ "$UNIQUE_ID" =~ ^[0-9]+$ ]] || die "could not read the service account's unique ID"
    [[ "$CLIENT_ID" =~ ^[0-9]+$ ]] || die "unexpected OAuth 2 client ID for the service account"
    local roles
    roles="$(gcloud projects get-iam-policy "$PROJECT" --flatten='bindings[].members' \
      --filter="bindings.members:serviceAccount:$SA_EMAIL" --format='value(bindings.role)')" \
      || die "could not read the project IAM policy of $PROJECT"
    if [[ -n "$roles" ]]; then
      warn "the service account has project roles it does not need; remove them:"
      printf '  %s\n' "$roles" >&2
    else
      say "No project roles (correct)."
    fi
  fi
}

grant_token_creator() {
  step "Let the SignOps runtime sign for $SA_EMAIL (token creator on this service account only)"
  if [[ "$SA_EXISTS" -eq 1 ]]; then
    local members
    members="$(gcloud iam service-accounts get-iam-policy "$SA_EMAIL" --project="$PROJECT" \
      --flatten='bindings[].members' --format='csv[no-heading](bindings.role,bindings.members)')" \
      || die "could not read the IAM policy of $SA_EMAIL"
    if grep -Fxq "$TOKEN_CREATOR,$RUNTIME" <<<"$members"; then
      say "Already granted."
    else
      run gcloud iam service-accounts add-iam-policy-binding "$SA_EMAIL" --project="$PROJECT" \
        --member="$RUNTIME" --role="$TOKEN_CREATOR" --condition=None --format=none
    fi
    local others
    others="$(grep -Fvx "$TOKEN_CREATOR,$RUNTIME" <<<"$members" || true)"
    if [[ -n "$others" ]]; then
      warn "other principals also have roles on this service account; review them:"
      printf '  %s\n' "$others" >&2
    fi
    local project_level
    project_level="$(gcloud projects get-iam-policy "$PROJECT" --flatten='bindings[].members' \
      --filter="bindings.role:$TOKEN_CREATOR" --format='value(bindings.members)')" \
      || die "could not read the project IAM policy of $PROJECT"
    if [[ -n "$project_level" ]]; then
      warn "these principals hold $TOKEN_CREATOR on the whole project, so they can also sign as SignOps:"
      printf '  %s\n' "$project_level" >&2
    fi
  else
    run gcloud iam service-accounts add-iam-policy-binding "$SA_EMAIL" --project="$PROJECT" \
      --member="$RUNTIME" --role="$TOKEN_CREATOR" --condition=None --format=none
  fi
}

# ---- optional: Admin SDK role creation and assignment ---------------------------------

admin_api() {
  # admin_api METHOD URL OUT_FILE [JSON_BODY_FILE]: response body -> OUT_FILE. Exits the
  # script on a transport error or HTTP >= 300. Bodies travel as files, never as arguments.
  local method="$1" url="$2" out="$3" body="${4:-}" code msg
  local args=(-sS -o "$out" -w '%{http_code}' -X "$method" -H "@$WORK_DIR/auth-header"
    -H 'Content-Type: application/json' --proto '=https' --max-time 60)
  [[ -z "$body" ]] || args+=(--data-binary "@$body")
  code="$(curl "${args[@]}" "$url")" || die "Admin SDK request failed ($method ${url%%\?*})"
  [[ "$code" =~ ^[0-9]{3}$ ]] || die "Admin SDK request failed ($method ${url%%\?*}): no HTTP status"
  if [[ "$code" -ge 300 ]]; then
    msg="$(python3 -c 'import json,sys
try: print(str(json.load(open(sys.argv[1])).get("error",{}).get("message",""))[:300])
except Exception: print("")' "$out")" || msg=""
    die "Admin SDK returned HTTP $code for $method ${url%%\?*}: $msg"
  fi
}

admin_get_all() {
  # admin_get_all URL OUT_FILE: JSON array of all items across pages -> OUT_FILE.
  # Any failed page stops the script; it never returns a partial or empty list on error.
  local url="$1" acc="$2" token="" sep page="$WORK_DIR/page.json"
  printf '[]' >"$acc" || die "cannot write $acc"
  while :; do
    sep='?'; [[ "$url" == *\?* ]] && sep='&'
    if [[ -n "$token" ]]; then
      admin_api GET "${url}${sep}maxResults=100&pageToken=${token}" "$page" || exit 1
    else
      admin_api GET "${url}${sep}maxResults=100" "$page" || exit 1
    fi
    token="$(python3 -c 'import json,sys
d=json.load(open(sys.argv[1])); acc=json.load(open(sys.argv[2]))
acc.extend(d.get("items",[])); json.dump(acc,open(sys.argv[2],"w"))
print(d.get("nextPageToken",""))' "$page" "$acc")" || die "unexpected Admin SDK response for ${url%%\?*}"
    [[ -n "$token" ]] || break
    [[ "$token" =~ ^[A-Za-z0-9._~-]+$ ]] || die "unexpected page token from the Admin SDK"
  done
}

admin_role_via_api() {
  step "Custom admin role \"$ROLE_NAME\" (Admin SDK)"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    say "[dry-run] would sign in once with your OAuth client for $ROLE_MGMT_SCOPE, create or reuse the role with $PRIVILEGES, and assign it to $SA_EMAIL (scope: entire organization)."
    return
  fi
  [[ "$SA_EXISTS" -eq 1 && -n "$UNIQUE_ID" ]] || die "service account not available"
  WORK_DIR="$(mktemp -d)" || die "cannot create a temporary directory"
  chmod 700 "$WORK_DIR" || die "cannot protect $WORK_DIR"
  say "Sign in once as a super admin so the script can manage admin roles. The credential is revoked when the script ends."
  say "Note: this replaces any Application Default Credentials already saved in this Cloud Shell, and the revoke at the end removes them. Run 'gcloud auth application-default login' again afterwards if you used them for something else."
  ADC_LOGIN=1
  # The sign-in reads a code you paste, so prompts are allowed for this one command.
  env -u CLOUDSDK_CORE_DISABLE_PROMPTS gcloud auth application-default login \
    --client-id-file="$ADMIN_CLIENT_FILE" --scopes="$ROLE_MGMT_SCOPE" --no-launch-browser \
    || die "Admin SDK sign-in failed"
  (
    umask 077
    tok="$(gcloud auth application-default print-access-token)" || exit 1
    [[ -n "$tok" ]] || exit 1
    printf 'Authorization: Bearer %s\n' "$tok" >"$WORK_DIR/auth-header"
  ) || die "could not get an access token from the Admin SDK sign-in"

  local roles="$WORK_DIR/roles.json" role_id
  admin_get_all "$ADMIN_API/customer/$CUSTOMER/roles" "$roles" || exit 1
  role_id="$(python3 -c 'import json,sys
for r in json.load(open(sys.argv[1])):
    if r.get("roleName")==sys.argv[2]: print(r.get("roleId","")); break' "$roles" "$ROLE_NAME")" \
    || die "could not read the admin roles list"

  if [[ -n "$role_id" ]]; then
    local extra
    extra="$(python3 -c 'import json,sys
want=set(sys.argv[3].split())
for r in json.load(open(sys.argv[1])):
    if r.get("roleId")==sys.argv[2]:
        have={p.get("privilegeName") for p in r.get("rolePrivileges",[])}
        print(" ".join(sorted(have-want)) or "")
        if want-have: print("MISSING:"+" ".join(sorted(want-have)))
        break' "$roles" "$role_id" "$PRIVILEGES")" || die "could not check the existing role"
    if [[ -n "$extra" ]]; then
      die "existing role \"$ROLE_NAME\" does not match exactly ($extra). Fix it in the Admin console or choose another --role-name."
    fi
    say "Role exists with exactly the three read privileges (roleId $role_id)."
  else
    local privs="$WORK_DIR/privileges.json" body="$WORK_DIR/role.json" created="$WORK_DIR/created.json"
    admin_api GET "$ADMIN_API/customer/$CUSTOMER/roles/ALL/privileges" "$privs" || exit 1
    python3 -c 'import json,sys
items=json.load(open(sys.argv[1])).get("items",[]); want=sys.argv[2].split(); found={}
def walk(ps):
    for p in ps:
        n=p.get("privilegeName")
        if n in want and n not in found: found[n]=p.get("serviceId")
        walk(p.get("childPrivileges",[]))
walk(items)
missing=[n for n in want if not found.get(n)]
if missing: sys.exit("MISSING " + " ".join(missing))
json.dump({"roleName": sys.argv[3],
           "roleDescription": "SignOps: read users, groups and organizational units. No write access.",
           "rolePrivileges": [{"privilegeName": n, "serviceId": found[n]} for n in want]},
          open(sys.argv[4], "w"))' "$privs" "$PRIVILEGES" "$ROLE_NAME" "$body" \
      || die "could not find the read privileges via the Admin SDK; use the Admin console steps in docs/google-setup.md"
    admin_api POST "$ADMIN_API/customer/$CUSTOMER/roles" "$created" "$body" || exit 1
    role_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["roleId"])' "$created")" \
      || die "unexpected response when creating the role"
    say "Created role \"$ROLE_NAME\" (roleId $role_id)."
  fi
  [[ "$role_id" =~ ^[0-9]+$ ]] || die "unexpected roleId"

  local assignments="$WORK_DIR/assignments.json" assigned
  admin_get_all "$ADMIN_API/customer/$CUSTOMER/roleassignments?roleId=$role_id" "$assignments" || exit 1
  assigned="$(python3 -c 'import json,sys
print(any(a.get("assignedTo")==sys.argv[2] and a.get("scopeType")=="CUSTOMER" for a in json.load(open(sys.argv[1]))))' "$assignments" "$UNIQUE_ID")" \
    || die "could not read the role assignments"
  if [[ "$assigned" == "True" ]]; then
    say "Role already assigned to $SA_EMAIL (entire organization)."
  elif [[ "$assigned" == "False" ]]; then
    python3 -c 'import json,sys
json.dump({"roleId": sys.argv[1], "assignedTo": sys.argv[2], "scopeType": "CUSTOMER"}, open(sys.argv[3], "w"))' \
      "$role_id" "$UNIQUE_ID" "$WORK_DIR/assign.json" || die "cannot write the assignment request"
    admin_api POST "$ADMIN_API/customer/$CUSTOMER/roleassignments" "$WORK_DIR/assigned.json" "$WORK_DIR/assign.json" || exit 1
    say "Assigned role to $SA_EMAIL (entire organization)."
  else
    die "could not read the role assignments"
  fi
  ROLE_DONE=1
}

# ---- Workspace customer ID (read-only, informational) ---------------------------------

# find_customer_id: sets CUSTOMER_ID from the Cloud organization that owns the project
# (Resource Manager owner.directoryCustomerId), using the Cloud Shell sign-in. It changes
# nothing; if it cannot read the ID, the summary says where to find it in the Admin console.
# (The optional Admin SDK sign-in only has the role-management scope, which does not cover
# customers.get, so the script does not widen that sign-in just to read this value.)
find_customer_id() {
  local org="" cid=""
  if [[ "$PROJECT_EXISTS" -eq 1 ]]; then
    org="$(gcloud projects get-ancestors "$PROJECT" --format='csv[no-heading](type,id)' 2>/dev/null \
      | sed -n 's/^organization,\([0-9][0-9]*\)$/\1/p' | sed -n 1p)" || org=""
  fi
  [[ -n "$org" ]] || org="$ORG_ID"
  [[ "$org" =~ ^[0-9]+$ ]] || return 0
  cid="$(gcloud organizations describe "$org" --format='value(owner.directoryCustomerId)' 2>/dev/null)" || cid=""
  # Same format SignOps accepts (app/providers/directory_google.py CUSTOMER_ID_RE).
  if [[ "$cid" =~ ^C[0-9A-Za-z]{6,31}$ ]]; then
    CUSTOMER_ID="$cid"
    CUSTOMER_ID_ORG="$org"
  fi
}

print_role_steps() {
  cat <<STEPS

==> Admin console: custom admin role (super admin, about 2 minutes)
  1. Open $ROLES_LINK and click "Create new role".
  2. Name: $ROLE_NAME
  3. In the privileges list select ONLY:
       Users > Read
       Groups > Read
       Organizational Units > Read
     Nothing else (no Create, Update or Delete).
  4. Save. Then on the role: "Assign service accounts", paste
       $SA_EMAIL
     and assign it to the entire organization.
STEPS
}

summary() {
  local cid="${CLIENT_ID:-<shown after the service account exists>}"
  [[ "$ROLE_DONE" -eq 1 ]] || print_role_steps
  cat <<SUMMARY

==> Admin console: domain-wide delegation (super admin, the one paste)
  Open $DWD_LINK and click "Add new".
    Client ID:    $cid
    OAuth scopes: $DWD_SCOPE
  Click "Authorize". Add no other scope. Changes can take up to 24 hours.

==> SignOps
  Service account: $SA_EMAIL
  Runtime principal allowed to sign for it: $RUNTIME
SUMMARY
  if [[ -n "$CUSTOMER_ID" ]]; then
    say "  Workspace customer ID: GOOGLE_CUSTOMER_ID=$CUSTOMER_ID (from Cloud organization $CUSTOMER_ID_ORG)"
    say "    Confirm it matches Admin console > Account > Account settings > Customer ID before using it."
  else
    say "  Workspace customer ID: not readable here. Find it in the Admin console under"
    say "    Account > Account settings (Customer ID, starts with C) and set GOOGLE_CUSTOMER_ID to it."
  fi
  say "  (Use the real customer ID, not my_customer: SignOps reads the directory as the service account.)"
  say "  No key was created. See docs/google-setup.md for the SignOps settings."
}

main() {
  parse_args "$@"
  validate
  preflight
  ensure_project
  enable_apis
  ensure_service_account
  grant_token_creator
  if [[ -n "$ADMIN_CLIENT_FILE" ]]; then
    admin_role_via_api
  fi
  find_customer_id
  summary
}

main "$@"
