"""Workflow OBO : digest d'activité GitHub publié dans la conversation Slack avec soi-même."""

from datetime import timedelta
from typing import Any, Optional

import mistralai.workflows as workflows
from mistralai.workflows import Depends
from mistralai.workflows.plugins.mistralai import (
    ChatCompletionRequest,
    UserMessage,
    mistralai_chat_complete,
)
from mistralai.workflows.plugins.mistralai.connectors import (
    ConnectorClient,
    connector,
    uses_connectors,
)
from pydantic import BaseModel

from workflows.digest_logic import (
    MAX_MERGED_PRS,
    MAX_OPEN_PRS,
    MODEL,
    SUMMARY_BATCH_SIZE,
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

github_connector = connector("github_app")
slack_connector = connector("slack")


class DigestInput(BaseModel):
    repo: str
    since: str
    slack_user_id: Optional[str] = None


@workflows.activity(name="fetch-merged-prs", start_to_close_timeout=timedelta(minutes=5))
async def fetch_merged_prs(
    owner: str,
    repo: str,
    since: str,
    github: ConnectorClient = Depends(github_connector),
) -> dict:
    query = f"repo:{owner}/{repo} is:pr is:merged merged:>={since}"
    prs: list[dict] = []
    for page in range(1, 4):
        result = await github.call_tool(
            tool_name="search_pull_requests",
            arguments={
                "query": query,
                "owner": owner,
                "repo": repo,
                "perPage": 100,
                "page": page,
                "fields": [
                    "number",
                    "title",
                    "body",
                    "html_url",
                    "user",
                    "closed_at",
                    "pull_request",
                ],
            },
        )
        batch = as_list(result)
        if not batch:
            break
        prs.extend(normalize_pr(item) for item in batch)
        if len(batch) < 100 or len(prs) > MAX_MERGED_PRS:
            break
    prs.sort(key=lambda pr: pr["merged_at"], reverse=True)
    truncated = len(prs) > MAX_MERGED_PRS
    return {"prs": prs[:MAX_MERGED_PRS], "truncated": truncated}


@workflows.activity(name="fetch-open-prs", start_to_close_timeout=timedelta(minutes=10))
async def fetch_open_prs(
    owner: str,
    repo: str,
    github: ConnectorClient = Depends(github_connector),
) -> dict:
    prs: list[dict] = []
    for page in range(1, 4):
        result = await github.call_tool(
            tool_name="list_pull_requests",
            arguments={
                "owner": owner,
                "repo": repo,
                "state": "open",
                "perPage": 100,
                "page": page,
                "fields": [
                    "number",
                    "title",
                    "body",
                    "draft",
                    "html_url",
                    "user",
                    "requested_reviewers",
                    "created_at",
                    "updated_at",
                ],
            },
        )
        batch = as_list(result)
        if not batch:
            break
        prs.extend(normalize_pr(item) for item in batch)
        if len(batch) < 100 or len(prs) > MAX_OPEN_PRS:
            break
    open_prs = [pr for pr in prs if not pr["draft"]]
    truncated = len(open_prs) > MAX_OPEN_PRS
    open_prs = open_prs[:MAX_OPEN_PRS]
    open_prs.sort(key=lambda pr: pr["updated_at"], reverse=True)
    for pr in open_prs:
        reviews_result = await github.call_tool(
            tool_name="pull_request_read",
            arguments={
                "method": "get_reviews",
                "owner": owner,
                "repo": repo,
                "pullNumber": pr["number"],
                "perPage": 100,
            },
        )
        pr["review_status"] = review_status(as_list(reviews_result))
    return {"prs": open_prs, "truncated": truncated}


@workflows.activity(name="resolve-slack-user", start_to_close_timeout=timedelta(seconds=60))
async def resolve_slack_user(
    slack: ConnectorClient = Depends(slack_connector),
) -> str:
    result = await slack.call_tool(tool_name="slack_read_user_profile", arguments={})
    user_id = find_slack_user_id(result)
    if not user_id:
        raise ValueError(
            "Impossible de déterminer votre identifiant Slack. "
            "Relancez le workflow en passant slack_user_id en entrée."
        )
    return user_id


@workflows.activity(name="post-digest-slack", start_to_close_timeout=timedelta(seconds=60))
async def post_digest_slack(
    channel_id: str,
    message: str,
    slack: ConnectorClient = Depends(slack_connector),
) -> Any:
    return await slack.call_tool(
        tool_name="slack_send_message",
        arguments={"channel_id": channel_id, "message": message},
    )


@workflows.workflow.define(name="github-activity-digest", on_behalf_of=True)
@uses_connectors(github_connector, slack_connector)
class GitHubActivityDigestWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, input: DigestInput) -> dict:
        owner, repo = parse_repo(input.repo)
        since = parse_since(input.since)

        merged_result = await fetch_merged_prs(owner, repo, since)
        open_result = await fetch_open_prs(owner, repo)

        merged = merged_result["prs"]
        open_prs = open_result["prs"]
        all_prs = merged + open_prs

        summaries: dict[int, str] = {}
        for chunk in chunked(all_prs, SUMMARY_BATCH_SIZE):
            try:
                request = ChatCompletionRequest(
                    model=MODEL,
                    messages=[UserMessage(content=build_summary_prompt(chunk))],
                )
                result = await mistralai_chat_complete(request)
                content = result.choices[0].message.content or ""
                summaries.update(parse_summaries(content, chunk))
            except Exception:
                pass
        for pr in all_prs:
            summaries.setdefault(pr["number"], pr["title"])

        digest = render_digest(
            repo_full=f"{owner}/{repo}",
            since=since,
            merged=merged,
            open_prs=open_prs,
            summaries=summaries,
            merged_truncated=merged_result["truncated"],
            open_truncated=open_result["truncated"],
        )

        channel_id = input.slack_user_id or await resolve_slack_user()
        slack_result = await post_digest_slack(channel_id, digest)

        return {
            "digest": digest,
            "merged_count": len(merged),
            "open_count": len(open_prs),
            "slack_result": slack_result,
        }
