"""Synthetic PRs only. No network, private materials or real signatures."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from community import cla

HEAD = "c" * 40
OLD = "a" * 40
A = dict(id="id-1", login="one", __typename="User")
B = dict(id="id-2", login="two", __typename="User")
C = dict(id="id-3", login="three", __typename="User")
PR = dict(owner="id-3", author=A, headRefOid=HEAD, state="OPEN", baseRefName="main",
          headRepository=dict(nameWithOwner="one/ICK-01"))
TEXT = cla.TEMPLATE.format(number=7, sha=HEAD)


def commit(*authors, oid=HEAD, message="docs"):
    return {"commit": dict(oid=oid, message=message,
                           authors=dict(totalCount=len(authors), nodes=[dict(user=u) for u in authors]))}


def comment(actor=A, body=TEXT, hidden=False):
    return dict(author=actor, databaseId=52, body=body, isMinimized=hidden)


class Confirmations(TestCase):
    def test_agreement_and_public_instructions_match(self):
        root = Path(__file__).resolve().parents[1]
        template = cla.TEMPLATE.format(number="NUMBER", sha="FULL_SHA")
        self.assertIn("> " + template, (root / "CONTRIBUTING.md").read_text())
        self.assertEqual(cla.sha256((root / "CLA.md").read_bytes()).hexdigest(), cla.AGREEMENT)

    def test_collect_opener_main_and_coauthor_across_commits(self):
        items = [commit(B, oid=OLD), commit(B, C, message="Work\n\nCo-authored-by: three")]
        self.assertEqual(set(cla.contributors(PR, items)), {"id-1", "id-2", "id-3"})

    def test_owner_scope_is_narrow(self):
        own = dict(PR, author=C, headRepository={"nameWithOwner": cla.REPO})
        self.assertEqual(cla.contributors(own, [commit(C)]), {})
        self.assertTrue(cla.contributors(own, [commit(C, B)]))
        self.assertTrue(cla.contributors(dict(PR, author=C), [commit(C)]))
        self.assertTrue(cla.contributors(dict(own, author=A), [commit(C)]))

    def test_unknown_authors_and_partial_results_block(self):
        truncated = commit(A)
        truncated["commit"]["authors"]["totalCount"] += 1
        for items in ([commit(None)], [commit(dict(A, login="test[bot]"))], [truncated],
                      [commit(A, message="foo\nCo-Authored-By: Unlinked")], [],
                      [commit(A), commit(A)], [commit(A, oid=OLD)]):
            with self.subTest(items=items), self.assertRaises(cla.Blocked):
                cla.contributors(PR, items)

    def test_only_exact_current_personal_comments_count(self):
        self.assertEqual(cla.confirmations({"id-1": "one"}, [comment(body=TEXT + "\n")], TEXT), {"id-1": 52})
        for item in (comment(None), comment(B), comment(dict(A, __typename="Bot")),
                     comment(dict(B, login="one")), comment(body=TEXT.replace("#7", "#8")),
                     comment(body=TEXT.replace(HEAD, OLD)), comment(body="> " + TEXT),
                     comment(body=TEXT + " except clause 3"), comment(hidden=True)):
            self.assertFalse(cla.confirmations({"id-1": "one"}, [item], TEXT))

    def test_edit_delete_and_new_revision_revoke_the_check(self):
        for comments, success in (([comment(), comment(B)], True), ([comment(B)], False),
                                  ([comment(), comment(B, "changed")], False),
                                  ([comment(), comment(B, TEXT.replace(HEAD, OLD))], False)):
            with patch.object(cla, "pages", side_effect=[[commit(B)], comments]):
                ok, _, details = cla.evaluate(7, PR)
                self.assertEqual(ok, success)
                self.assertIn("#issuecomment-52" if success else TEXT, details)
                self.assertNotIn("changed", details)

    def test_changed_agreement_never_uses_old_receipts(self):
        with patch.object(cla, "AGREEMENT", "x"):
            self.assertFalse(cla.evaluate(7, PR)[0])

    def test_more_than_one_page_and_snapshot_drift(self):
        a = dict(nodes=[1], totalCount=2, pageInfo=dict(hasNextPage=True, endCursor="more"))
        b = dict(nodes=[2], totalCount=2, pageInfo=dict(hasNextPage=False))
        with patch.object(cla, "snapshot", side_effect=[dict(PR, comments=a), dict(PR, comments=b)]):
            self.assertEqual(list(cla.pages(7, PR, "comments")), [1, 2])
        for incomplete in (dict(PR, comments=b), dict(PR, headRefOid=OLD, comments=a),
                           dict(PR, comments=dict(a, nodes=[]))):
            with patch.object(cla, "snapshot", return_value=incomplete), self.assertRaises(cla.Blocked):
                list(cla.pages(7, PR, "comments"))

    def run_status(self, folder, snapshot, result, verified="", matches=None):
        env = dict(PR_NUMBER="" if verified else "7", VERIFY_HEAD=verified, GITHUB_STEP_SUMMARY=folder + "/summary", GITHUB_RUN_ID="13",
                   GITHUB_REPOSITORY=cla.REPO)
        with patch.dict(os.environ, env), patch.object(cla, "api") as api, \
                patch.object(cla, "open_heads", return_value={HEAD: matches or [7]}), \
                patch.object(cla, "snapshot", side_effect=snapshot), patch.object(cla, "evaluate", side_effect=result):
            try:
                cla.main()
            except (cla.Blocked, RuntimeError):
                self.assertEqual(api.call_args.kwargs["state"], "error")
                raise
        for call in api.call_args_list:
            self.assertEqual(call.args, (f"repos/{cla.REPO}/statuses/{HEAD}",))
            self.assertEqual(call.kwargs["context"], "ICK-01 CLA")
        return [call.kwargs["state"] for call in api.call_args_list]

    def test_status_publication_and_base_filter(self):
        with TemporaryDirectory() as folder:
            for ok, final in [(True, "success"), (False, "failure")]:
                self.assertEqual(self.run_status(folder, [PR, PR], [(ok, "msg", "ok")]), ["pending", final])
            for skipped in [dict(PR, state="CLOSED"), dict(PR, baseRefName="dev")]:
                self.assertEqual(self.run_status(folder, [skipped], []), [])

    def test_errors_and_unstable_head_never_pass(self):
        with TemporaryDirectory() as folder:
            with self.assertRaises(cla.Blocked):
                self.run_status(folder, [PR, dict(PR, headRefOid=OLD)], [(True, "msg", "ok")])
            with self.assertRaises(RuntimeError):
                self.run_status(folder, [PR], [RuntimeError("API error")])

    def test_verify_event_resolves_forks_and_skips_stale_heads(self):
        with TemporaryDirectory() as folder:
            self.assertEqual(self.run_status(folder, [PR, PR], [(True, "msg", "")], HEAD),
                             ["pending", "success"])
            self.assertEqual(self.run_status(folder, [], [], OLD), [])
            self.assertEqual(self.run_status(folder, [dict(PR, headRefOid=OLD)], [], HEAD), [])
            with self.assertRaises(cla.Blocked):
                self.run_status(folder, [PR], [], HEAD, [7, 8])

    def test_head_map_uses_all_pages_and_does_not_conflate_prs(self):
        with patch.object(cla.subprocess, "check_output",
                          return_value=f"7\t{HEAD}\n8\t{HEAD}\n9\t{OLD}\n") as runner:
            self.assertEqual(cla.open_heads(), {HEAD: [7, 8], OLD: [9]})
            self.assertIn("--paginate", runner.call_args.args[0])

    def test_verify_and_protection_names_stay_in_sync(self):
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        verify = (workflows / "verify.yml").read_text()
        confirm = (workflows / "cla.yml").read_text()
        self.assertIn("name: Verify\n", verify)
        self.assertIn("workflows: [Verify]", confirm)
        self.assertIn("  push:\n    branches: [main]\n  pull_request:", verify)
        self.assertIn("  offline:\n", verify)
        self.assertIn("permissions:\n  contents: read", verify)
        self.assertNotIn(": write", verify)
        self.assertEqual(cla.CONTEXT, "ICK-01 CLA")

    def test_privileged_job_reads_the_default_branch_only(self):
        yml = (Path(__file__).resolve().parents[1] / ".github/workflows/cla.yml").read_text()
        for value in ("ref: refs/heads/main", "statuses: write", "persist-credentials: false",
                      "python3 -I community/cla.py", "created, edited, deleted"):
            self.assertIn(value, yml)
        for value in ("pull_request_target", "download-artifact", "head.sha", "head.ref", "comment.body", "contents: write", "pull-requests: write"):
            self.assertNotIn(value, yml)
