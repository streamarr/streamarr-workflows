#!/usr/bin/env bash
set -euo pipefail

jq -e '
  def positive_id: type == "number" and . > 0 and . == floor;
  env.GITHUB_EVENT_NAME == "issue_comment" and .action == "created" and
  .repository.full_name == env.GITHUB_REPOSITORY and
  (.repository.full_name | IN("streamarr/streamarr-server", "streamarr/streamarr-web",
    "streamarr/streamarr-transcode-worker", "streamarr/streamarr-library-watcher")) and
  (.issue.pull_request | type == "object") and (.issue.number | positive_id) and
  (.comment.id | positive_id) and .comment.body == "/deploy-preview" and
  (.comment.author_association | IN("OWNER", "MEMBER", "COLLABORATOR"))
' "$GITHUB_EVENT_PATH" >/dev/null || { echo 'Invalid preview request' >&2; exit 1; }
login=$(jq -er '.comment.user.login | strings | select(length > 0) | @uri' "$GITHUB_EVENT_PATH")
if ! gh api "repos/$GITHUB_REPOSITORY/collaborators/$login/permission" |
    jq -e '.permission | IN("write", "maintain", "admin")' >/dev/null; then
  echo 'Preview commands require repository write access' >&2
  exit 1
fi
number=$(jq -er '.issue.number' "$GITHUB_EVENT_PATH")
if ! revision=$(gh api "repos/$GITHUB_REPOSITORY/pulls/$number" | jq -er '
    select(.state == "open" and .head.repo.full_name == env.GITHUB_REPOSITORY) |
    .head.sha | strings | select(test("\\A[a-f0-9]{40}\\z"))'); then
  echo 'Expected the full head commit of an open pull request from this repository' >&2
  exit 1
fi
echo "revision=$revision" >> "$GITHUB_OUTPUT"
