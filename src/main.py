"""Synthèse des événements publics GitHub, sans dépendance externe."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

EVENT_LABELS = {
    "PushEvent": "Pushes",
    "PullRequestEvent": "Activité pull requests",
    "PullRequestReviewEvent": "Revues de pull requests",
    "PullRequestReviewCommentEvent": "Commentaires de revue",
    "IssuesEvent": "Activité issues",
    "IssueCommentEvent": "Commentaires",
    "CreateEvent": "Créations de référence ou de dépôt",
    "DeleteEvent": "Suppressions de référence",
    "WatchEvent": "Étoiles",
    "ForkEvent": "Forks",
    "ReleaseEvent": "Releases",
    "PublicEvent": "Dépôts rendus publics",
}


def fetch_events(user, token=None):
    """Récupère au maximum 300 événements publics avec pagination."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "manu-github-activity-digest",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    events = []
    for page in range(1, 4):
        url = (
            f"https://api.github.com/users/{quote(user, safe='')}/events/public"
            f"?per_page=100&page={page}"
        )
        with urlopen(Request(url, headers=headers), timeout=30) as response:
            batch = json.load(response)
            has_next = 'rel="next"' in response.headers.get("Link", "")
        if not isinstance(batch, list):
            raise ValueError("Format de réponse GitHub inattendu.")
        events.extend(batch)
        if not has_next:
            break
    return events


def select_events(events, days, now):
    """Déduplique et conserve les événements publics de la période."""
    since = now - timedelta(days=days)
    seen = set()
    result = []
    for event in events:
        if event.get("public") is not True:
            continue
        event_id = event["id"]
        timestamp = datetime.fromisoformat(event["created_at"].replace("Z", "+00:00"))
        if event_id in seen or not since <= timestamp <= now:
            continue
        seen.add(event_id)
        result.append((timestamp, event))
    return sorted(result, key=lambda item: item[0], reverse=True)


def event_label(event):
    return EVENT_LABELS.get(event["type"], "Autres événements")


def repo_name(event):
    name = event.get("repo", {}).get("name", "")
    return name if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) else "Dépôt non renseigné"


def render_digest(user, events, days, now):
    selected = select_events(events, days, now)
    counts = Counter(event_label(event) for _, event in selected)
    repos = Counter(repo_name(event) for _, event in selected)
    since = now - timedelta(days=days)
    lines = [
        f"# Activité GitHub publique — @{user}",
        "",
        f"Période : {since:%Y-%m-%d %H:%M} → {now:%Y-%m-%d %H:%M} UTC ({days} jours).",
        "",
        f"**{len(selected)} événement(s) public(s)** · **{len(repos)} dépôt(s)**",
        "",
    ]
    if len(events) >= 300:
        lines.extend(["⚠️ Limite de 300 événements atteinte : résultat potentiellement incomplet.", ""])
    if not selected:
        lines.append("Aucun événement public trouvé sur cette période.")
    else:
        lines.extend(["## Par type", "", "| Type | Événements |", "|---|---:|"])
        lines.extend(f"| {label} | {count} |" for label, count in counts.most_common())
        lines.extend(["", "## Par dépôt", "", "| Dépôt | Événements |", "|---|---:|"])
        lines.extend(f"| {name} | {count} |" for name, count in repos.most_common())
        lines.extend(["", "## Derniers événements (20 maximum)", ""])
        for timestamp, event in selected[:20]:
            lines.append(f"- {timestamp:%Y-%m-%d %H:%M} UTC — {event_label(event)} — {repo_name(event)}")
    lines.extend(["", "_Source : API REST GitHub, événements publics. Historique limité et non temps réel._", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", default="emmanuellaignelet")
    parser.add_argument("--days", type=int, default=7, choices=range(1, 31), metavar="1-30")
    parser.add_argument("--output", type=Path, default=Path("digest.md"))
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", args.user):
        parser.error("Nom d'utilisateur GitHub invalide.")
    try:
        now = datetime.now(timezone.utc)
        data = fetch_events(args.user, os.environ.get("GITHUB_TOKEN"))
        digest = render_digest(args.user, data, args.days, now)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(digest, encoding="utf-8")
    except HTTPError as exc:
        print(f"Erreur API GitHub (HTTP {exc.code}). Vérifier le compte, le jeton et le quota.", file=sys.stderr)
        return 1
    except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Impossible de générer le digest ({type(exc).__name__}).", file=sys.stderr)
        return 1
    print(f"Rapport généré : {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
