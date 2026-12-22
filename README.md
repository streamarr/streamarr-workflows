# Streamarr Workflows

Shared GitHub Actions workflows and actions for Streamarr CI, releases and image publication.

Each application owns its build, tests, native image verification, and required `build` check.
This repository owns Release Please orchestration, stable release validation, and publication
of the verified multi-architecture image. It also holds the actions that every repository's CI
shares and the Renovate preset that every repository extends. Workflows require human review and
merge.

## Workflows

| Workflow | Caller supplies | Result |
| --- | --- | --- |
| `release-please.yml` | Release App client ID and PEM private key, optional `project-type` | Processes merged releases, maintains release PRs and queues Maven snapshot-version PR auto-merge |
| `validate-release.yml` | Optional `project-type`, published `vX.Y.Z` tag for a manual retry | Validated stable `version` and source `revision` |
| `publish-image.yml` | Image repository, version, source revision, publication kind, and native receipt artifact pattern | Verified index `digest`, compatibility `image` reference and publication receipts |
| `authorize-preview.yml` | PR comment event, `pull-requests: read` | Authorized same-repository PR head as `revision` |
| `publish-preview.yml` | Trusted PR comment event, verified `preview-image` artifact and Docker Hub secrets | One Linux amd64 `pr-<number>` image, rocket reaction and pull instructions |
| `preview-cleanup.yml` | Closed PR event and Docker Hub secrets | Deletes just that PR's preview tag, if it exists |

Keep Release Please configuration in the application repository. Pass the organization
secrets `ORG_STREAMARR_RELEASE_CLIENT_ID` and `ORG_STREAMARR_RELEASE_PRIVATE_KEY` as
`app-client-id` and `app-private-key`. Stable release PRs require human merge. The existing
snapshot-version PR auto-merge exception still respects repository review and check rules.

Release Please creates a merged PR's release, then comments on the PR, then swaps its
`autorelease: pending` label for `autorelease: tagged`. If the comment or the label swap fails,
the PR stays pending. Before releases are created, `release-please.yml` therefore looks at each
merged `chore(main): release X.Y.Z` PR that is still pending. When exactly one release, draft or
published, has the tag `vX.Y.Z` at the PR's merge commit, the workflow swaps the labels and
Release Please skips the PR. A rerun therefore leaves one release, not a second draft. The tag's
commit counts, because GitHub ignores a release's target once its tag exists. A release whose tag
does not exist yet counts by its target. When no release has the tag, nothing changes. A release
with the tag at another commit, or more than one release with the tag, fails the run.

Pin each cross-repository workflow call to its reviewed full commit SHA, followed by the comment
`# main`. Renovate then proposes each new commit on `main`. The [Renovate preset](#renovate-preset)
groups those updates into one PR that never automerges, so a person adopts each one. Bundled actions use GitHub.com's `$/` references so they run from
the same repository revision as the reusable workflow, while checkout obtains application code.

### Adopt Node releases

Existing Maven callers can update the pin alone. For Node, pass `project-type: node`
to **both** release workflows. Keep the native Release Please manifest and
`release-please-config.json` in the application. Configure the root package with
`release-type: node`, `draft: true`, `force-tag-creation: true`,
`include-component-in-tag: false` and `include-v-in-tag: true`. Keep the PR title
`chore(main): release X.Y.Z` so reruns can adopt an existing draft. The release App
still prepares the draft. A maintainer edits and publishes it. Node skips the Maven
auto-merge requirement and never queues snapshot PRs.

To start at `v0.1.0`, set `"initial-version": "0.1.0"` in the root package
under `packages["."]`. A starting manifest entry of `0.0.0` alone does not
select the first release version.

For a repository with a long untagged history, set the top-level `bootstrap-sha`
in `release-please-config.json` to the full commit on `main` immediately before
adoption. Release Please then starts the first changelog after that commit.
Keep that boundary fixed as new commits land. Once a release exists, its tag
provides the next changelog boundary.

In a serialized workflow for pushes to `main` and manual reruns, use this job.
Replace each `<sha>` below with the same reviewed 40-character commit.

```yaml
jobs:
  release:
    permissions:
      contents: read
    uses: streamarr/streamarr-workflows/.github/workflows/release-please.yml@<sha> # main
    with:
      project-type: node
    secrets:
      app-client-id: ${{ secrets.ORG_STREAMARR_RELEASE_CLIENT_ID }}
      app-private-key: ${{ secrets.ORG_STREAMARR_RELEASE_PRIVATE_KEY }}
```

Validate before building stable images. The validator checks the released event's tag
and commit, or the explicitly requested retry tag. In both paths the tag must point to a
commit on `main` with a matching `package.json` version and a published, stable GitHub release.

```yaml
on:
  release:
    types: [released]
  workflow_dispatch:
    inputs:
      tag:
        required: true
        type: string
jobs:
  validate:
    permissions:
      contents: read
    uses: streamarr/streamarr-workflows/.github/workflows/validate-release.yml@<sha> # main
    with:
      project-type: node
      tag: ${{ inputs.tag || '' }}
```

Have both native release builds depend on `validate`, check out `needs.validate.outputs.revision`
and build with the exact `needs.validate.outputs.version`. Use those same outputs in the publisher.

For a push to `main`, the Node caller computes its development version without changing
`package.json` or opening a snapshot PR. Web uses `0.1.0-SNAPSHOT` while its manifest
records `0.0.0`. After recording `X.Y.Z`, it uses the next patch, `X.Y.(Z+1)-SNAPSHOT`.
For example, `0.1.0` advances the development version to `0.1.1-SNAPSHOT`. Pass the
same development version to the native builds and `publish-image.yml` with
`publication-kind: snapshot`. A stable release of `v0.1.0` still publishes `0.1.0`.

### Adopt previews

Only `streamarr-server`, `streamarr-web`, `streamarr-transcode-worker` and
`streamarr-library-watcher` can call the preview workflows. The authorization and cleanup
gates each hold that list and reject every other repository.

Put this adapter on the application's default branch. Replace `<sha>` with the same
reviewed workflows commit in all three calls. The initial Actions filter compares
strings case-insensitively. Before any PR code runs, `authorize-preview.yml` checks
the literal, case-sensitive `/deploy-preview` comment, its author association and
the commenter's current write, maintain or admin permission. Only an open PR from a
branch of the calling repository can yield a `revision`. The gate takes no inputs or
secrets. Never fall back to a branch or the default checkout when its output is empty.

This example uses the server's Pack build. For web, replace the checkout through the
Pack step with the web steps below. The worker and the library watcher replace the Pack
step with their own image build, which must tag the image `$BUILD_IMAGE` and set its
`org.opencontainers.image.revision` label to `$REVISION`.

```yaml
on:
  issue_comment:
    types: [created]
permissions: {}
jobs:
  authorize_preview:
    if: >-
      github.event.issue.pull_request
      && github.event.comment.body == '/deploy-preview'
      && contains(fromJSON('["OWNER","MEMBER","COLLABORATOR"]'), github.event.comment.author_association)
    permissions:
      pull-requests: read
    uses: streamarr/streamarr-workflows/.github/workflows/authorize-preview.yml@<sha> # main

  build_preview:
    needs: authorize_preview
    runs-on: ubuntu-26.04
    permissions:
      contents: read
    env:
      REVISION: ${{ needs.authorize_preview.outputs.revision }}
      BUILD_IMAGE: index.docker.io/${{ github.repository }}:build-${{ github.run_id }}-${{ github.run_attempt }}-x86_64
    steps:
      - name: Require a full commit before checkout
        run: '[[ "$REVISION" =~ ^[0-9a-f]{40}$ ]]'
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7
        with:
          ref: ${{ needs.authorize_preview.outputs.revision }}
          persist-credentials: false
      - run: test "$(git rev-parse HEAD)" = "$REVISION"
      - uses: $/.github/actions/pack-build
        with:
          image-version: ${{ env.REVISION }}
      - name: Archive the verified image
        run: |
          format='{{.Os}}/{{.Architecture}}:{{index .Config.Labels "org.opencontainers.image.revision"}}'
          test "$(docker image inspect --format "$format" "$BUILD_IMAGE")" = "linux/amd64:$REVISION"
          docker image save --output "$RUNNER_TEMP/preview-image.tar" "$BUILD_IMAGE"
      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
        with:
          name: preview-image
          path: ${{ runner.temp }}/preview-image.tar
          if-no-files-found: error
          compression-level: 0
          retention-days: 1

  publish_preview:
    needs: build_preview
    permissions:
      pull-requests: write
    uses: streamarr/streamarr-workflows/.github/workflows/publish-preview.yml@<sha> # main
    secrets:
      dockerhub-username: ${{ secrets.DOCKERHUB_USERNAME }}
      dockerhub-token: ${{ secrets.DOCKERHUB_TOKEN }}
```

For web, use a separate trusted checkout of the default-branch workflow revision.
Keep the application's Caddy, browser and pinned server checks in that action.

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7
  with:
    ref: ${{ github.sha }}
    path: trusted
    sparse-checkout: .github/actions/check-image
    persist-credentials: false
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7
  with:
    ref: ${{ needs.authorize_preview.outputs.revision }}
    path: web
    persist-credentials: false
- run: test "$(git -C web rev-parse HEAD)" = "$REVISION"
- uses: ./trusted/.github/actions/check-image
  with:
    directory: web
    image: ${{ env.BUILD_IMAGE }}
    version: pr-${{ github.event.issue.number }}
```

**Build isolation.** Use a fresh hosted runner with no publishing secrets. Do not restore
or save Actions caches anywhere in the preview build, including implicit setup caches.
Disable Node's `package-manager-cache` and omit Maven and Rust caching. Keep trusted main
and release jobs separate. Audit every nested action. A `$/` action can itself use a
`./` action from the PR workspace. Load no composite action from the PR checkout.

The build still runs application code under the default branch's `issue_comment`
context. Repository writers and the runner remain trusted, including the runner's
artifact and cache capabilities. The revision label detects stale builds, but cannot
prove who built the image. Never promote preview artifacts to stable tags.

**Publication.** Stamp the Linux amd64 image's `org.opencontainers.image.revision`
with the full checked-out SHA. The serialized publisher reauthorizes the request,
loads this attempt's archive without executing the image, verifies the platform and
label, then checks permissions and the open PR head again immediately before login.
It only pushes `pr-<number>` and comments with the checked SHA and pull command.
GitHub and Docker Hub do not share a transaction, so a push to the branch after that
check needs a fresh command. Retry the whole run since the local image name includes
the attempt.

Use a separate close workflow. Publication and cleanup share the `preview-<number>`
concurrency group, so a close can queue behind a running push. Keep that group free
in the caller. Skip fork closures in the caller and the shared job. Neither needs a
checkout.

Cleanup signs in and looks up the exact `pr-<number>` tag before deleting it. When the
lookup returns 404, the job succeeds without attempting a deletion, so closing a PR that
never had a preview needs no delete permission. Any other lookup failure fails the job
and leaves the tag in place. Removing an existing tag needs a Docker Hub user token with
deletion rights. A 403 during deletion leaves the tag in place. Check the token's delete
permission for the image repository before retrying. A tag that disappears after the
lookup also succeeds. Cleanup trusts a 404 from Docker Hub, so a passing run for a PR
without a preview does not show that the token can read or delete tags.

Both requests use Docker Hub's legacy path `/v2/repositories/<owner>/<name>/tags/<tag>`.
Docker's [API reference](https://docs.docker.com/reference/api/hub/latest/) documents the
tag lookup only under `/v2/namespaces/`, documents no tag deletion, and says that legacy
repository paths reject organization access tokens with a 403. Supply a user token.

```yaml
on:
  pull_request:
    types: [closed]
permissions: {}
jobs:
  cleanup:
    if: github.event.pull_request.head.repo.full_name == github.repository
    uses: streamarr/streamarr-workflows/.github/workflows/preview-cleanup.yml@<sha> # main
    secrets:
      dockerhub-username: ${{ secrets.DOCKERHUB_USERNAME }}
      dockerhub-token: ${{ secrets.DOCKERHUB_TOKEN }}
```

## Actions

| Action | Caller supplies | Result |
| --- | --- | --- |
| `require-jobs` | The calling job's `needs` context and the jobs that may be skipped | Fails unless every needed job succeeded |
| `setup-ffmpeg` | A streamarr-ffmpeg release tag and the SHA-256 checksum of its archive | `ffmpeg` and `ffprobe` on the `PATH` |
| `setup-maven` | A checked-out Maven project with `./mvnw`; `seed: 'true'` on the cache writer | Zulu JDK 25 and cached Maven dependencies |

Pin each action to a full commit SHA, as for a workflow call.

### Maven

Have one job per runner architecture call `setup-maven` with `seed: 'true'` before the
jobs that share its cache. On a miss it runs `dependency:go-offline` and compiles the
project's test sources with the Maven Wrapper. With `seed-test` set to a fast unit test,
the seed runs through `verify` to fetch the test provider, formatter and packaging tools
selected at runtime. It skips integration tests and aggregate coverage during that warm-up.
The cache is saved when
the job succeeds. Other jobs call the action with its defaults to restore the cache
read-only. Java setup keys the cache by OS, architecture, Maven inputs and the caller's
CI workflow, so changing the pinned cache action in that workflow also rotates the key.

The `cache-hit` output identifies an exact dependency cache hit. A consumer can use it
to run a verified goal offline and keep ordinary online resolution available on a miss.
Plugins that download tools at runtime and dependencies activated by other profiles may
still need network access.

### Required `build` check

Each repository requires one check, `build`. Make it the last job of the CI workflow:

```yaml
build:
  name: build
  needs: [static, unit, browser]
  if: ${{ always() }}
  runs-on: ubuntu-latest
  timeout-minutes: 5
  steps:
    - uses: streamarr/streamarr-workflows/.github/actions/require-jobs@<full commit SHA>
      with:
        jobs: ${{ toJSON(needs) }}
```

- List every other job in `needs`.
- Keep `if: always()`. GitHub skips a job when a job it needs did not succeed, and a skipped
  required check counts as passing. With `always()` the job also runs after a needed job timed
  out or the run was cancelled, and the check then fails.
- Check out nothing and keep the time limit short. GitHub warns that an `always()` job that
  fetches sources can hang.
- `allowed-skips` lists the needed jobs that may be skipped, separated by commas or spaces. A
  listed job passes when it succeeded or was skipped. Every other result fails the check.

### FFmpeg

`setup-ffmpeg` installs the FFmpeg build that the transcode worker ships, from a
[streamarr-ffmpeg](https://github.com/streamarr/streamarr-ffmpeg/releases) release:

```yaml
- uses: streamarr/streamarr-workflows/.github/actions/setup-ffmpeg@<full commit SHA>
  with:
    release: v8.1.3-2-streamarr.1
    sha256: <SHA-256 checksum of the archive for the runner's architecture>
```

Each release publishes a `.sha256` file beside its archive. The action keeps the archive in the
Actions cache and verifies the checksum on every run, whether the archive came from the cache or
from the release. It supports Linux runners on x64 and arm64.

## Image publication contract

Build and test images in the application repository. Push each verified native image under
`sha-<source-revision>-<architecture>` and upload one JSON file per architecture:

```json
{
  "sourceRevision": "<full Git commit SHA>",
  "architecture": "amd64",
  "image": "streamarr/streamarr-server@sha256:<64 hexadecimal characters>"
}
```

Name the files `amd64-image.json` and `arm64-image.json`. Upload them as separate artifacts
from the current run. Their names must match the caller's `artifact-pattern`.

Call `publish-image.yml` after all required tests and both native image jobs succeed. Inputs:

- `image-repository`: Docker Hub name matching the calling Streamarr repository.
- `source-revision`: the full tested Git SHA. For a release, use the validator's `revision` output.
- `version`: the Maven version or derived Node snapshot version. For a release, use the validator's `version` output.
- `artifact-pattern`: artifact names containing this run's native receipts.
- `publication-kind`: `snapshot` for main builds or `release` for stable releases.

Pass `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` explicitly as `dockerhub-username` and
`dockerhub-token`. Grant `contents: read`. The publisher validates the native receipts,
builds the index from their digests, and checks that each of `linux/amd64` and `linux/arm64`
names exactly its verified manifest digest. Each receipt must contain one JSON object
and a native manifest reference, without a registry prefix. Stable publication also checks
the proposed index with Buildx `--dry-run` before writing the version tag.

Main pushes publish `sha-<source-revision>`. An `X.Y.Z-SNAPSHOT` input also advances that
snapshot tag if the source is still current main. Main builds with a stable Maven version
leave version tags to the release workflow. PR and manual main CI runs do not publish.

Stable releases publish `X.Y.Z`. They advance `latest` only when GitHub identifies that
version as the latest release. Release retries use the validated tagged revision, which
can differ from the revision running the workflow. Aliases reference the inspected index
digest. SHA and version tags identify builds but can be republished. Consume `@sha256`
references when immutable contents are required.

Publication is serialized per repository and publication kind. Keep caller concurrency groups
distinct from the shared `publish-image-*` group. Callers retain their existing Release Please
and release-build serialization.

The `published-image-<source-revision>` artifact contains `image.json`, the native receipts,
and Docker's index and metadata. `image.json` records version, source revision, immutable image
reference, and both native references. Worker-specific contract metadata remains in its OCI label.

Use the reusable workflow's `digest` output for the verified multi-platform index.
It contains only `sha256:` and 64 lowercase hexadecimal characters. A repository
namespace may match a masked Docker Hub username, so the job sends only the digest.
For compatibility, the workflow constructs `image` from the public `image-repository`
input and the digest. Both outputs are empty if the digest does not reach the workflow.

The [web application](https://github.com/streamarr/streamarr-web) owns its compatibility
record. To select a deployment pin, require a successful stable publication and download
`published-image-<source-revision>` from the same run. Check that `image.json` matches
the validated revision and version and that its `image` equals the expected repository
plus `@` and the verified `digest`. Fail on a missing or invalid digest or any mismatch.
Never fall back to a mutable tag.

## Renovate preset

`renovate-preset.json` is the dependency policy that every Streamarr repository extends:

```json
{
  "extends": ["github>streamarr/streamarr-workflows:renovate-preset"]
}
```

Renovate tracks every package manager, pins GitHub Actions to commit digests and runs early on
Monday mornings. Security updates arrive at any time. Each kind of update shares one PR:

| Updates | Branch | Merged |
| --- | --- | --- |
| Patch releases | `renovate/patch-dependencies` | Automatically, once the repository's required checks pass |
| Digest changes | `renovate/digests` | Automatically, once the repository's required checks pass |
| Minor releases | `renovate/dependencies` | By a person |
| This repository's workflows and actions | `renovate/shared-workflows` | By a person |

A patch release gets its own update even when a newer minor release exists. Major updates join
none of these groups. Renovate proposes the newest major release of a dependency in its own PR,
unless `config:recommended` groups packages that must move together, such as GitHub's artifact
upload and download actions.

Annotate a `pom.xml` version property that no dependency in the file references, such as an
override of a version that the parent POM manages, or a property that a profile declares. Name
its artifact so that Renovate can track it:

```xml
<!-- renovate: depName=com.google.protobuf:protobuf-java -->
<protobuf-java.version>4.36.1</protobuf-java.version>
```

The preset compares these properties as Maven versions, so releases such as `2.13.4.2` and
`8.0.2.Final` count as updates.

Renovate looks up Maven packages on Google's mirror of Maven Central, not on Maven Central itself.
Maven Central rate-limits the shared IP addresses that Mend's hosted Renovate runs from, and its
`429 Too Many Requests` responses fail lookups. The mirror can trail Maven Central by some hours.
Java SDKs that the Buf Schema Registry generates, in the `build.buf.gen` group, are looked up on
Buf. The preset replaces the repositories that Renovate reads from `pom.xml`, so a repository
that resolves other packages from another Maven repository names it in its own rule.

Keep rules that only one repository needs in that repository's `renovate.json`. Renovate applies
them after the preset's rules, so they take precedence. Renovate reads the preset from `main`, so
a merged change reaches every repository on its next run. This repository extends the preset too
and leaves every update for a person to merge.

## Validation

Use Python 3.10–3.15, Bash, Git and jq on Linux. PyYAML is the only test dependency from
PyPI. It lets fixtures execute the Bash steps in the callable preview workflows.

```sh
env_dir=$(mktemp -d)
python3 -m venv "$env_dir"
"$env_dir/bin/python" -m pip install --only-binary :all: --require-hashes -r tests/requirements.txt
"$env_dir/bin/python" -m unittest discover -s tests -v
```

The tests use temporary Git repositories, Docker archive fixtures and stateful GitHub
and registry fakes. They exercise publication and release guards without writing to GitHub
or Docker Hub. They do not require a running Docker daemon.
