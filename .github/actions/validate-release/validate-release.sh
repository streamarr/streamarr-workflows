#!/usr/bin/env bash
set -euo pipefail

if [[ ! "${RELEASE_TAG}" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
  echo "::error::Release tag must be stable SemVer (vX.Y.Z)" >&2
  exit 1
fi
revision="$(git rev-parse HEAD)"
if [[ "$GITHUB_EVENT_NAME" != workflow_dispatch && ! (
  "$GITHUB_EVENT_NAME" == release && "${GITHUB_EVENT_ACTION:-}" == released &&
  "$GITHUB_REF" == "refs/tags/$RELEASE_TAG" && "$GITHUB_SHA" == "$revision"
) ]]; then
  echo "::error::Expected a matching released event or a manual retry" >&2
  exit 1
fi
tagged_revision="$(git rev-parse --verify "refs/tags/${RELEASE_TAG}^{commit}")"
if [[ "${revision}" != "${tagged_revision}" ]]; then
  echo "::error::Release tag does not match the checked-out revision" >&2
  exit 1
fi
if ! git merge-base --is-ancestor "${revision}" origin/main; then
  echo "::error::Release revision is not an ancestor of main" >&2
  exit 1
fi
version="${RELEASE_TAG#v}"
case "${PROJECT_TYPE-maven}" in
  maven)
    pom_version="$(./mvnw --batch-mode --quiet help:evaluate -Dexpression=project.version -DforceStdout)"
    if [[ "$version" != "$pom_version" ]]; then
      echo "::error::Release tag and Maven version must agree" >&2
      exit 1
    fi
    ;;
  node)
    if ! jq -se --arg version "$version" 'length == 1 and .[0].version == $version' package.json >/dev/null; then
      echo "::error::Release tag and package.json version must agree" >&2
      exit 1
    fi
    ;;
  *) echo "::error::Expected project-type maven or node" >&2; exit 1 ;;
esac
if ! gh api "repos/${GITHUB_REPOSITORY}/releases/tags/${RELEASE_TAG}" |
    jq -e --arg tag "$RELEASE_TAG" '.tag_name == $tag and .draft == false and .prerelease == false' >/dev/null; then
  echo "::error::Publish the stable GitHub release before publishing images" >&2
  exit 1
fi
echo "version=${version}" >> "${GITHUB_OUTPUT}"
echo "revision=${revision}" >> "${GITHUB_OUTPUT}"
