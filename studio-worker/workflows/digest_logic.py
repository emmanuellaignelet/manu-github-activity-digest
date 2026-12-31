"""Logique pure du digest d'activité GitHub, sans dépendance au SDK Workflows."""

import json
import re
from datetime import date
from typing import Any, Optional

MAX_MERGED_PRS = 50
MAX_OPEN_PRS = 30
MAX_BODY_CHARS = 600
SUMMARY_BATCH_SIZE = 20
MODEL = "mistral-small-latest"

REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SLACK_USER_PATTERN = re.compile(r"^U[A-Z0-9]{8,}$")
SLACK_USER_SEARCH = re.compile(r"\bU[A-Z0-9]{8,}\b")

LIST_KEYS = ("items", "pull_requests", "results", "reviews")

SUMMARY_INSTRUCTIONS = (
    "Résume chaque pull request ci-dessous en UNE phrase courte en français "
    "(20 mots maximum), fidèle au titre et à la description, sans rien inventer. "
    'Réponds UNIQUEMENT avec un tableau JSON d\'objets '
    '{"number": <numéro de PR>, "summary": "<résumé>"}, sans aucun texte autour.\n\n'
)


def parse_repo(value: str) -> tuple[str, str]:
    """Valide et découpe une référence de dépôt "owner/nom"."""
    if not REPO_PATTERN.match(value or ""):
        raise ValueError(f"Dépôt invalide : {value!r}. Format attendu : owner/nom.")
    owner, repo = value.split("/", 1)
    return owner, repo


def parse_since(value: str) -> str:
    """Valide une date ISO YYYY-MM-DD."""
    if not DATE_PATTERN.match(value or ""):
        raise ValueError(f"Date invalide : {value!r}. Format attendu : AAAA-MM-JJ.")
    date.fromisoformat(value)
    return value


def _unpack(value: Any) -> Any:
    """Déballe les enveloppes JSON texte fréquentes dans les réponses d'outils."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    if isinstance(value, dict) and "text" in value and set(value) <= {"type", "text"}:
        return _unpack(value["text"])
    return value


def as_list(result: Any) -> list[dict]:
    """Normalise une réponse d'outil connecteur en liste de dictionnaires."""
    if isinstance(result, list):
        dicts = [item for item in result if isinstance(item, dict)]
        if len(dicts) == len(result) and dicts and all(
            "text" in item and set(item) <= {"type", "text"} for item in dicts
        ):
            for item in dicts:
                found = as_list(_unpack(item["text"]))
                if found:
                    return found
            return []
        return dicts
    if isinstance(result, dict):
        for key in LIST_KEYS:
            value = result.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        for value in result.values():
            found = as_list(_unpack(value))
            if found:
                return found
    return []


def find_slack_user_id(result: Any) -> Optional[str]:
    """Trouve un identifiant utilisateur Slack (U...) dans une réponse d'outil."""
    if isinstance(result, str):
        unpacked = _unpack(result)
        if unpacked is not None and unpacked is not result:
            return find_slack_user_id(unpacked)
        match = SLACK_USER_SEARCH.search(result)
        return match.group(0) if match else None
    if isinstance(result, dict):
        for key in ("user_id", "id", "user"):
            value = result.get(key)
            if isinstance(value, str) and SLACK_USER_PATTERN.match(value):
                return value
        for value in result.values():
            found = find_slack_user_id(value)
            if found:
                return found
    if isinstance(result, list):
        for item in result:
            found = find_slack_user_id(item)
            if found:
                return found
    return None


def normalize_pr(raw: dict) -> dict:
    """Réduit une PR brute aux champs utiles au digest."""
    user = raw.get("user")
    author = user.get("login") if isinstance(user, dict) else None
    pull_request = raw.get("pull_request")
    merged_at = raw.get("merged_at")
    if not merged_at and isinstance(pull_request, dict):
        merged_at = pull_request.get("merged_at")
    reviewers = raw.get("requested_reviewers")
    requested = []
    if isinstance(reviewers, list):
        requested = [
            item.get("login")
            for item in reviewers
            if isinstance(item, dict) and item.get("login")
        ]
    body = raw.get("body")
    return {
        "number": raw.get("number"),
        "title": raw.get("title") or "",
        "body": (body or "")[:MAX_BODY_CHARS] if isinstance(body, str) else "",
        "url": raw.get("html_url") or "",
        "author": author,
        "draft": bool(raw.get("draft")),
        "merged_at": merged_at or raw.get("closed_at") or "",
        "updated_at": raw.get("updated_at") or raw.get("created_at") or "",
        "requested_reviewers": requested,
    }


def review_status(reviews: list[dict]) -> str:
    """Déduit le statut de revue à partir du dernier avis de chaque relecteur."""
    latest: dict[str, tuple[str, str]] = {}
    for review in reviews:
        if not isinstance(review, dict):
            continue
        user = review.get("user")
        login = user.get("login") if isinstance(user, dict) else None
        state = review.get("state")
        if not login or not isinstance(state, str):
            continue
        submitted = review.get("submitted_at")
        submitted = submitted if isinstance(submitted, str) else ""
        previous = latest.get(login)
        if previous is None or submitted >= previous[0]:
            latest[login] = (submitted, state)
    states = {state for _, state in latest.values()}
    if "CHANGES_REQUESTED" in states:
        return "changements demandés"
    if "APPROVED" in states:
        return "approuvée"
    return "en attente"


def chunked(items: list, size: int) -> list[list]:
    """Découpe une liste en morceaux de taille au plus `size`."""
    return [items[index:index + size] for index in range(0, len(items), size)]


def build_summary_prompt(prs: list[dict]) -> str:
    """Construit le prompt de résumé pour un lot de PRs."""
    sections = []
    for pr in prs:
        body = (pr.get("body") or "").strip() or "(aucune description)"
        sections.append(f"PR #{pr['number']} — {pr['title']}\n{body}")
    return SUMMARY_INSTRUCTIONS + "\n\n".join(sections)


SUMMARY_PAIR_PATTERN = re.compile(
    r'\{\s*"number"\s*:\s*(\d+)\s*,\s*"summary"\s*:\s*"((?:[^"\\]|\\.)*)"',
    re.DOTALL,
)


def parse_summaries(content: str, prs: list[dict]) -> dict[int, str]:
    """Extrait les résumés du JSON renvoyé par le modèle ; {} si inexploitable."""
    summaries: dict[int, str] = {}
    valid = {pr["number"] for pr in prs}
    start = content.find("[")
    end = content.rfind("]")
    data = None
    if start != -1 and end > start:
        try:
            data = json.loads(content[start:end + 1])
        except ValueError:
            data = None
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            number = item.get("number")
            summary = item.get("summary")
            if (
                isinstance(number, int)
                and number in valid
                and isinstance(summary, str)
                and summary.strip()
            ):
                summaries[number] = " ".join(summary.split())[:300]
    if not summaries:
        for match in SUMMARY_PAIR_PATTERN.finditer(content):
            number = int(match.group(1))
            if number not in valid:
                continue
            try:
                summary = json.loads(f'"{match.group(2)}"')
            except ValueError:
                summary = match.group(2)
            if summary.strip():
                summaries[number] = " ".join(summary.split())[:300]
    return summaries


def render_digest(
    repo_full: str,
    since: str,
    merged: list[dict],
    open_prs: list[dict],
    summaries: dict[int, str],
    merged_truncated: bool,
    open_truncated: bool,
) -> str:
    """Compose le message Slack du digest en markdown."""
    lines = [
        f"**Activité GitHub — {repo_full}** (depuis le {since})",
        "",
        f"**Fusionnés ({len(merged)})**",
    ]
    if not merged:
        lines.append("_Aucune PR fusionnée sur cette période._")
    for pr in merged:
        summary = summaries.get(pr["number"], pr["title"])
        lines.append(f"• #{pr['number']} [{pr['title']}]({pr['url']}) — {summary}")
    if merged_truncated:
        lines.append(f"_… au-delà de {MAX_MERGED_PRS} PRs fusionnées, liste tronquée._")
    lines.extend(["", f"**En attente de revue ({len(open_prs)})**"])
    if not open_prs:
        lines.append("_Aucune PR ouverte hors brouillon._")
    for pr in open_prs:
        summary = summaries.get(pr["number"], pr["title"])
        status = pr.get("review_status", "en attente")
        lines.append(
            f"• #{pr['number']} [{pr['title']}]({pr['url']}) — {summary} _({status})_"
        )
    if open_truncated:
        lines.append(f"_… au-delà de {MAX_OPEN_PRS} PRs ouvertes, liste tronquée._")
    return "\n".join(lines)
