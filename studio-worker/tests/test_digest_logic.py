import unittest

from workflows.digest_logic import (
    as_list,
    build_summary_prompt,
    chunked,
    find_slack_user_id,
    normalize_pr,
    parse_repo,
    parse_since,
    parse_summaries,
    render_digest,
    review_status,
)


class ParseInputTests(unittest.TestCase):
    def test_parse_repo_valid(self):
        self.assertEqual(parse_repo("octocat/hello-world"), ("octocat", "hello-world"))

    def test_parse_repo_invalid(self):
        for value in ("octocat", "a/b/c", "", "owner/re po"):
            with self.assertRaises(ValueError):
                parse_repo(value)

    def test_parse_since_valid(self):
        self.assertEqual(parse_since("2026-01-31"), "2026-01-31")

    def test_parse_since_invalid(self):
        for value in ("31/01/2026", "2026-02-30", "", "2026-1-1"):
            with self.assertRaises(ValueError):
                parse_since(value)


class AsListTests(unittest.TestCase):
    def test_direct_list(self):
        self.assertEqual(as_list([{"a": 1}, "x"]), [{"a": 1}])

    def test_items_key(self):
        self.assertEqual(as_list({"total_count": 1, "items": [{"a": 1}]}), [{"a": 1}])

    def test_wrapped_json_text(self):
        result = {"content": [{"type": "text", "text": '[{"a": 1}]'}]}
        self.assertEqual(as_list(result), [{"a": 1}])

    def test_nested_search_response(self):
        result = {"result": '{"items": [{"number": 3}]}'}
        self.assertEqual(as_list(result), [{"number": 3}])

    def test_empty(self):
        self.assertEqual(as_list(None), [])
        self.assertEqual(as_list({"foo": "bar"}), [])
        self.assertEqual(as_list("not json"), [])


class FindSlackUserIdTests(unittest.TestCase):
    def test_user_object(self):
        self.assertEqual(find_slack_user_id({"user": {"id": "U09RAFXLSKT"}}), "U09RAFXLSKT")

    def test_wrapped_text(self):
        result = {"content": [{"type": "text", "text": '{"ok": true, "user": {"id": "U09RAFXLSKT"}}'}]}
        self.assertEqual(find_slack_user_id(result), "U09RAFXLSKT")

    def test_plain_text(self):
        self.assertEqual(find_slack_user_id("votre user_id : U09RAFXLSKT."), "U09RAFXLSKT")

    def test_not_found(self):
        self.assertIsNone(find_slack_user_id({"ok": True}))
        self.assertIsNone(find_slack_user_id("aucun identifiant"))


class NormalizePrTests(unittest.TestCase):
    def test_basic(self):
        pr = normalize_pr({
            "number": 42,
            "title": "Ajouter le digest",
            "body": "x" * 1000,
            "html_url": "https://github.com/o/r/pull/42",
            "user": {"login": "manu"},
            "draft": False,
            "pull_request": {"merged_at": "2026-01-02T03:04:05Z"},
            "requested_reviewers": [{"login": "rev1"}, "noise"],
        })
        self.assertEqual(pr["number"], 42)
        self.assertEqual(pr["author"], "manu")
        self.assertEqual(pr["merged_at"], "2026-01-02T03:04:05Z")
        self.assertEqual(len(pr["body"]), 600)
        self.assertEqual(pr["requested_reviewers"], ["rev1"])

    def test_missing_fields(self):
        pr = normalize_pr({"number": 1})
        self.assertEqual(pr["title"], "")
        self.assertEqual(pr["url"], "")
        self.assertFalse(pr["draft"])
        self.assertEqual(pr["requested_reviewers"], [])


class ReviewStatusTests(unittest.TestCase):
    def test_no_reviews(self):
        self.assertEqual(review_status([]), "en attente")

    def test_approved(self):
        reviews = [{"user": {"login": "a"}, "state": "APPROVED", "submitted_at": "2026-01-01T00:00:00Z"}]
        self.assertEqual(review_status(reviews), "approuvée")

    def test_changes_requested_wins(self):
        reviews = [
            {"user": {"login": "a"}, "state": "APPROVED", "submitted_at": "2026-01-01T00:00:00Z"},
            {"user": {"login": "b"}, "state": "CHANGES_REQUESTED", "submitted_at": "2026-01-02T00:00:00Z"},
        ]
        self.assertEqual(review_status(reviews), "changements demandés")

    def test_latest_review_per_reviewer(self):
        reviews = [
            {"user": {"login": "a"}, "state": "CHANGES_REQUESTED", "submitted_at": "2026-01-01T00:00:00Z"},
            {"user": {"login": "a"}, "state": "APPROVED", "submitted_at": "2026-01-03T00:00:00Z"},
        ]
        self.assertEqual(review_status(reviews), "approuvée")

    def test_commented_only(self):
        reviews = [{"user": {"login": "a"}, "state": "COMMENTED", "submitted_at": "2026-01-01T00:00:00Z"}]
        self.assertEqual(review_status(reviews), "en attente")

    def test_ignores_malformed(self):
        self.assertEqual(review_status([{"state": "APPROVED"}, "noise"]), "en attente")


class SummariesTests(unittest.TestCase):
    def test_chunked(self):
        self.assertEqual(chunked([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]])
        self.assertEqual(chunked([], 2), [])

    def test_prompt_contains_prs(self):
        prompt = build_summary_prompt([
            {"number": 1, "title": "Titre", "body": "Corps"},
            {"number": 2, "title": "Autre", "body": ""},
        ])
        self.assertIn("PR #1", prompt)
        self.assertIn("(aucune description)", prompt)
        self.assertIn("JSON", prompt)

    def test_parse_summaries(self):
        prs = [{"number": 1, "title": "T1"}, {"number": 2, "title": "T2"}]
        content = 'Voici : [{"number": 1, "summary": "Resume\\nune ligne"}, {"number": 9, "summary": "inconnu"}] fin'
        summaries = parse_summaries(content, prs)
        self.assertEqual(summaries, {1: "Resume une ligne"})

    def test_parse_summaries_malformed_json_fallback(self):
        prs = [{"number": 1, "title": "T1"}]
        content = '[{"number": 1, "summary": "Resume avec\nretour ligne"}]'
        summaries = parse_summaries(content, prs)
        self.assertEqual(summaries, {1: "Resume avec retour ligne"})

    def test_parse_summaries_invalid(self):
        prs = [{"number": 1, "title": "T1"}]
        self.assertEqual(parse_summaries("pas de json", prs), {})
        self.assertEqual(parse_summaries('{"number": 1}', prs), {})
        self.assertEqual(parse_summaries("[1, 2]", prs), {})


class RenderDigestTests(unittest.TestCase):
    def test_full_digest(self):
        merged = [{"number": 1, "title": "Fusionnée", "url": "https://x/1"}]
        open_prs = [{"number": 2, "title": "Ouverte", "url": "https://x/2", "review_status": "approuvée"}]
        digest = render_digest(
            repo_full="o/r",
            since="2026-01-01",
            merged=merged,
            open_prs=open_prs,
            summaries={1: "Resume fusion", 2: "Resume ouvert"},
            merged_truncated=False,
            open_truncated=False,
        )
        self.assertIn("**Activité GitHub — o/r** (depuis le 2026-01-01)", digest)
        self.assertIn("**Fusionnés (1)**", digest)
        self.assertIn("• #1 [Fusionnée](https://x/1) — Resume fusion", digest)
        self.assertIn("**En attente de revue (1)**", digest)
        self.assertIn("• #2 [Ouverte](https://x/2) — Resume ouvert _(approuvée)_", digest)

    def test_empty_digest(self):
        digest = render_digest("o/r", "2026-01-01", [], [], {}, False, False)
        self.assertIn("_Aucune PR fusionnée sur cette période._", digest)
        self.assertIn("_Aucune PR ouverte hors brouillon._", digest)

    def test_truncation_notices(self):
        digest = render_digest("o/r", "2026-01-01", [], [], {}, True, True)
        self.assertIn("liste tronquée", digest)

    def test_fallback_to_title(self):
        merged = [{"number": 1, "title": "Titre secours", "url": "https://x/1"}]
        digest = render_digest("o/r", "2026-01-01", merged, [], {}, False, False)
        self.assertIn("— Titre secours", digest)


if __name__ == "__main__":
    unittest.main()
