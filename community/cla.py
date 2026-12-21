"""Check public confirmations for one PR. Run only from the trusted default branch.

Read account IDs via GitHub, never infer a signature from Git identity or a PR
checkbox. No Git object from the candidate branch is checked out or executed.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

REPO = "xingzihai/ICK-01"
CONTEXT = "ICK-01 CLA"
AGREEMENT = "d50fcb1ea998e3ac63f4982ff29f369766ac8a158555583996a8462217d2c986"
TEMPLATE = ("I accept the ICK-01 Contributor License Agreement v1.0 for my contributions "
            "in PR #{number} through commit {sha}. I have authority to grant these rights.")
BASE = f"https://github.com/{REPO}"
QUERY = """
query($number:Int!, $cursor:String) {
  repository(owner:"xingzihai", name:"ICK-01") {
    owner { id }
    pullRequest(number:$number) {
      state baseRefName headRefOid headRepository { nameWithOwner }
      author { __typename login ... on User { id } }
      COLLECTION
    }
  }
}
"""
COLLECTIONS = {
    "commits": """commits(first:50, after:$cursor) {
      totalCount pageInfo { hasNextPage endCursor }
      nodes { commit { oid message authors(first:20) { totalCount nodes { user { id login } } } } }
    }""",
    "comments": """comments(first:50, after:$cursor) {
      totalCount pageInfo { hasNextPage endCursor }
      nodes { author { __typename login ... on User { id } } body databaseId isMinimized }
    }""",
}


class Blocked(Exception):
    """Messages are fixed text safe to display on a public check."""


def api(path, **payload):
    proc = subprocess.run(["gh", "api", path, "--input", "-"], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=40)
    if proc.returncode:
        raise RuntimeError("GitHub API request failed")
    data = json.loads(proc.stdout)
    if "errors" in data:
        raise RuntimeError("Incomplete response from GitHub")
    return data


def snapshot(number, collection="", cursor=None):
    query = QUERY.replace("COLLECTION", COLLECTIONS.get(collection, ""))
    if not collection:
        query = query.replace(", $cursor:String", "")
    variables = {"number": number}
    if collection:
        variables["cursor"] = cursor
    obj = api("graphql", query=query, variables=variables)["data"]["repository"]
    pr = obj["pullRequest"]
    pr["owner"] = obj["owner"]["id"]
    return pr


def pages(number, expected, key):
    cursor, count = None, 0
    total = None
    while True:
        pr = snapshot(number, key, cursor)
        page = pr.pop(key)
        if pr != expected or total not in (None, page["totalCount"]):
            raise Blocked("The PR changed while checking. Recheck the latest revision.")
        total = page["totalCount"]
        if key == "commits" and not 1 <= total <= 250:
            raise Blocked("Please split this contribution into PRs of 1 to 250 commits.")
        if not page["nodes"] and count < total:
            raise Blocked("Incomplete GitHub page. Recheck before merging.")
        for node in page["nodes"]:
            count += 1
            yield node
        if not page["pageInfo"]["hasNextPage"]:
            if count != total:
                raise Blocked("Incomplete GitHub history. Recheck before merging.")
            return
        cursor = page["pageInfo"]["endCursor"]
        if not cursor or count >= total:
            raise Blocked("Inconsistent GitHub pagination. Recheck before merging.")


def account(user):
    if (not user or not user.get("id") or user.get("__typename", "User") != "User"
            or not re.fullmatch(r"[A-Za-z0-9-]+", user.get("login") or "")):
        raise Blocked("Link each author to a human GitHub account and recheck.")
    return user["id"], user["login"]


def contributors(pr, commits):
    people = dict([account(pr["author"])])
    seen = set()
    for node in commits:
        commit = node["commit"]
        authors = commit["authors"]
        # GitHub resolves both the primary author and Co-authored-by trailers.
        trailers = re.findall(r"(?im)^[ \t]*co-authored-by[ \t]*:", commit["message"])
        if (len(authors["nodes"]) != authors["totalCount"]
                or len(authors["nodes"]) < 1 + len(trailers)):
            raise Blocked("Resolve all co-author identities or split the contribution.")
        if commit["oid"] in seen:
            raise Blocked("Repeated commit in the API response. Recheck the PR.")
        seen.add(commit["oid"])
        for item in authors["nodes"]:
            uid, login = account(item["user"])
            people[uid] = login
    if pr["headRefOid"] not in seen:
        raise Blocked("The head commit is missing. Recheck the current PR.")
    # A maintainer does not grant rights to themselves. Never exempt a fork
    # or a mixed-author PR, even if the opener has administrator access.
    if (set(people) == {pr["owner"]}
            and (pr["headRepository"] or {}).get("nameWithOwner") == REPO):
        return {}
    return people


def confirmations(people, comments, statement):
    signed = {}
    for item in comments:
        actor = item["author"] or {}
        if (actor.get("__typename") == "User" and actor.get("id") in people
                and not item["isMinimized"] and item["body"].strip() == statement
                and type(item["databaseId"]) is int):
            signed[actor["id"]] = item["databaseId"]
    return signed


def evaluate(number, pr):
    statement = TEMPLATE.format(number=number, sha=pr["headRefOid"])
    how = (f"Read the [agreement]({BASE}/blob/main/CLA.md) and "
           f"[terms]({BASE}/blob/main/CONTRIBUTING.md#pull-requests). Only if you agree, "
           "post the following as a separate PR conversation comment from your account. "
           "请先阅读协议，同意后由本人在 PR 下单独回复。\n\n"
           f"```text\n{statement}\n```\n")
    try:
        if sha256(Path(__file__).resolve().parents[1].joinpath("CLA.md").read_bytes()).hexdigest() != AGREEMENT:
            raise Blocked("Agreement changed. A maintainer must review the version and workflow.")
        people = contributors(pr, pages(number, pr, "commits"))
        if not people:
            return True, "Maintainer-only change in the project repository.", "No external author detected."
        signed = confirmations(people, pages(number, pr, "comments"), statement)
    except Blocked as exc:
        return False, str(exc), "See the [contribution guide](" + BASE + "/blob/main/CONTRIBUTING.md)."
    rows = []
    for uid, login in sorted(people.items(), key=lambda p: p[1].lower()):
        result = (f"[confirmed]({BASE}/pull/{number}#issuecomment-{signed[uid]})"
                  if uid in signed else "awaiting confirmation")
        rows.append(f"- `{login}` · {result}")
    missing = len(people) - len(signed)
    if missing:
        return False, f"Waiting for {missing} CLA confirmation(s). Open Details for the exact text.", "\n".join(rows) + "\n\n" + how
    return True, "All detected contributors confirmed this revision. Review authority separately.", "\n".join(rows)


def open_heads():
    # Fork workflow_run payloads can omit the PR number. Resolve the head
    # against live PRs, not an artifact supplied by the preceding workflow.
    raw = subprocess.check_output(
        ["gh", "api", "--paginate", f"repos/{REPO}/pulls?state=open&base=main&per_page=100",
         "--jq", ".[] | [.number, .head.sha] | @tsv"], text=True, timeout=60)
    heads = {}
    for line in raw.splitlines():
        number, sha = line.split()
        if not re.fullmatch("[0-9a-f]{40}", sha):
            raise ValueError("Invalid head revision")
        heads.setdefault(sha, []).append(int(number))
    return heads


def main():
    if os.environ["GITHUB_REPOSITORY"] != REPO:
        raise ValueError("Unexpected repository")
    raw = os.environ["PR_NUMBER"]
    verified = os.environ.get("VERIFY_HEAD", "")
    heads = open_heads()
    if verified:
        if not re.fullmatch("[0-9a-f]{40}", verified) or raw:
            raise ValueError("Invalid workflow revision")
        if verified not in heads:
            return  # Already closed or superseded by a new push.
        number = heads[verified][0]
    else:
        if not re.fullmatch("[1-9][0-9]{0,8}", raw):
            raise ValueError("Expected an ICK-01 PR number")
        number = int(raw)
    pr = snapshot(number)
    if pr["state"] != "OPEN" or pr["baseRefName"] != "main":
        return
    head = pr["headRefOid"]
    if verified and verified != head:
        return
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("Invalid head revision")

    def status(state, description):
        url = f"{BASE}/actions/runs/{int(os.environ['GITHUB_RUN_ID'])}"
        api(f"repos/{REPO}/statuses/{head}", state=state, context=CONTEXT,
            description=description, target_url=url)

    status("pending", "Checking contributor confirmations for this revision.")
    try:
        if heads.get(head) != [number]:
            raise Blocked("Expected one open PR to main for this exact revision.")
        ok, message, details = evaluate(number, pr)
        if snapshot(number) != pr:
            raise Blocked("The PR changed. Recheck the latest revision.")
        report = (f"## [PR #{number}]({BASE}/pull/{number}) · CLA v1.0\n\n`{head}`\n\n"
                  f"{message}\n\n{details}\n\nA maintainer must still check provenance, "
                  "additional contributors and organizational authority.\n")
        Path(os.environ["GITHUB_STEP_SUMMARY"]).write_text(report, encoding="utf-8")
    except Exception:
        status("error", "Could not verify a complete snapshot. Run Contributor confirmations again.")
        raise
    status("success" if ok else "failure", message)


if __name__ == "__main__":
    main()
