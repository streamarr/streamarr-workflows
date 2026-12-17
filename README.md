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
| `release-please.yml` | Release App client ID and PEM private key | Processes merged releases, maintains release PRs, queues snapshot-version PR auto-merge |
| `validate-release.yml` | Optional published `vX.Y.Z` tag for a manual retry | Validated Maven `version` and source `revision` |
| `publish-image.yml` | Image repository, version, source revision, publication kind, and native receipt artifact pattern | Immutable `image` output and publication receipts |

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
- `version`: the Maven version. For a release, use the validator's `version` output.
- `artifact-pattern`: artifact names containing this run's native receipts.
- `publication-kind`: `snapshot` for main builds or `release` for stable releases.

Pass `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` explicitly as `dockerhub-username` and
`dockerhub-token`. Grant `contents: read`. The publisher validates the native receipts,
builds the index from their digests, and verifies exactly `linux/amd64` and `linux/arm64`.

Main pushes publish `sha-<source-revision>`. A Maven `X.Y.Z-SNAPSHOT` also advances that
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

Run `python3 -m unittest discover -s tests -v`. The tests execute the shell entry points with
real temporary Git repositories and stateful GitHub and registry fakes. They exercise publication
and release guards without writing to GitHub or Docker Hub.
