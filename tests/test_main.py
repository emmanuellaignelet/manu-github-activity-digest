import unittest
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock

from src.main import fetch_events, render_digest, select_events


NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)


def event(identifier, date="2026-12-29T10:00:00Z", public=True):
    return {
        "id": identifier,
        "public": public,
        "created_at": date,
        "type": "PushEvent",
        "repo": {"name": "example/project"},
    }


class DigestTests(unittest.TestCase):
    def test_filter_and_deduplicate(self):
        data = [event("1"), event("1"), event("2", "2026-12-01T10:00:00Z"),
                event("3", public=False), event("4", "2026-12-31T10:00:00Z")]
        self.assertEqual(len(select_events(data, 7, NOW)), 1)

    def test_summary(self):
        output = render_digest("example", [event("1"), event("2")], 7, NOW)
        self.assertIn("**2 événement(s) public(s)**", output)
        self.assertIn("| Pushes | 2 |", output)
        self.assertIn("| example/project | 2 |", output)

    def test_empty(self):
        self.assertIn("Aucun événement public", render_digest("example", [], 7, NOW))

    def test_limit_warning(self):
        self.assertIn("Limite de 300", render_digest("example", [event(str(i)) for i in range(300)], 7, NOW))

    @patch("src.main.urlopen")
    def test_pagination(self, urlopen):
        first, second = MagicMock(), MagicMock()
        first.__enter__.return_value = first
        first.headers = {"Link": '<https://api.github.com/example?page=2>; rel="next"'}
        first.read.return_value = b'[{"id": "1"}]'
        second.__enter__.return_value = second
        second.headers = {}
        second.read.return_value = b'[{"id": "2"}]'
        urlopen.side_effect = [first, second]
        result = fetch_events("example")
        self.assertEqual(result, [{"id": "1"}, {"id": "2"}])
        self.assertEqual(urlopen.call_count, 2)
        self.assertIn("/events/public?", urlopen.call_args_list[0].args[0].full_url)


if __name__ == "__main__":
    unittest.main()
