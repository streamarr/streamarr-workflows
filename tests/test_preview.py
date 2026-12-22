import tempfile
import unittest

from preview_fixture import CALLERS, PreviewFixture, REVISION, SERVER, WEB, comment


# streamarr-transcode is the start of an allowed name. The rest extend each allowed name on either side.
OUTSIDERS = ['streamarr/unrelated', 'streamarr/streamarr-ffmpeg', 'streamarr/streamarr-transcode',
             *(f'fork-{caller}' for caller in CALLERS), *(f'{caller}-fork' for caller in CALLERS)]
# A fixed pull request number can match at most one caller.
PULL_REQUESTS = dict(zip(CALLERS, [7, 42, 108, 1315]))


def closed(*, repository=WEB, origin=None, number=42, state='closed'):
    return {'action': 'closed', 'repository': {'full_name': repository},
            'number': number, 'pull_request': {'number': number, 'state': state,
                'head': {'repo': {'full_name': origin or repository}}}}


class PreviewWorkflowTests(unittest.TestCase):
    def preview(self, *, repository=WEB, number=42):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return PreviewFixture(directory.name, repository=repository, number=number)

    def test_shouldRemoveOnlyMatchingPreviewWhenPullRequestCloses(self):
        for repository, number in PULL_REQUESTS.items():
            with self.subTest(repository=repository):
                preview = self.preview(repository=repository)
                keep = {f'index.docker.io/{repo}:{tag}': 'linux/amd64' for repo in CALLERS
                        for tag in ['latest', '1.2.3', *(f'pr-{other}' for other in PULL_REQUESTS.values())]}
                deleted = f'index.docker.io/{repository}:pr-{number}'
                preview.state(tags=keep)
                del keep[deleted]

                result = preview.run(workflow='preview-cleanup', event_name='pull_request',
                                     event=closed(repository=repository, number=number))

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(preview.state()['tags'], keep)
                self.assertNotIn('fixture-bearer', result.stdout + result.stderr)
                self.assertNotIn('fixture-password', result.stdout + result.stderr)

    def test_shouldLeaveServicesUntouchedWhenPreviewRequestIsUnauthorized(self):
        for event in [comment(association='CONTRIBUTOR'), comment(association='NONE'),
                      comment(body='/DEPLOY-PREVIEW'), comment(body='/deploy-preview\n'),
                      comment(body='/deploy-preview extra'), comment() | {'action': 'edited'},
                      comment() | {'issue': {'number': 42}}, comment(repository=SERVER),
                      comment() | {'issue': {'pull_request': {}, 'number': '../latest'}},
                      comment() | {'issue': {'pull_request': {}, 'number': 0}},
                      comment() | {'comment': comment()['comment'] | {'id': -1}}]:
            with self.subTest(event=event):
                preview = self.preview()
                preview.archive()
                before = preview.state()
                result = preview.run(event=event)

                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(preview.state(), before)
                self.assertFalse((preview.root / 'authenticated').exists())

    def test_shouldRejectBuildWhenEventOrCallerIsOutsidePreviewContract(self):
        for repository, event in [(WEB, 'push'), ('fork/streamarr-web', 'issue_comment'),
                                  ('streamarr/unrelated', 'issue_comment')]:
            with self.subTest(repository=repository, event=event):
                preview = self.preview(repository=repository)
                preview.archive()
                before = preview.state()
                result = preview.run(event_name=event, event=comment(repository=repository))

                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(preview.state(), before)
                self.assertFalse((preview.root / 'authenticated').exists())

    def test_shouldLeaveServicesUntouchedWhenCallerIsNotAPreviewRepository(self):
        for repository in OUTSIDERS:
            for workflow, name, event in [('authorize-preview', 'issue_comment', comment(repository=repository)),
                                          ('preview-cleanup', 'pull_request', closed(repository=repository))]:
                with self.subTest(repository=repository, workflow=workflow):
                    preview = self.preview(repository=repository)
                    before = preview.state(tags={f'index.docker.io/{repository}:pr-42': 'linux/amd64'})

                    result = preview.run(workflow=workflow, event_name=name, event=event)

                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(preview.outputs, {})
                    self.assertEqual(preview.state(), before)

    def test_shouldLeaveTagDeletedWhenPullRequestClosesDuringBuild(self):
        preview = self.preview()
        preview.archive()
        preview.state(pulls={f'repos/{WEB}/pulls/42': preview.pull(state='closed')})

        result = preview.run(event=comment())

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(preview.state()['tags'], {})
        self.assertEqual(preview.state()['comments'], {})
        self.assertFalse((preview.root / 'authenticated').exists())

    def test_shouldWithholdLoginWhenArchiveCannotSupplyCurrentLinuxAmd64Image(self):
        for image in [None, {'platform': 'linux/arm64'}, {'platform': 'windows/amd64'},
                      {'tag': f'index.docker.io/{SERVER}:build-123-2-x86_64'},
                      {'tag': f'index.docker.io/{WEB}:build-123-1-x86_64'},
                      {'tag': f'index.docker.io/{WEB}:latest'}]:
            with self.subTest(image=image):
                preview = self.preview()
                if image:
                    preview.archive(**image)
                result = preview.run(event=comment())

                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((preview.root / 'authenticated').exists())
                self.assertEqual(preview.state()['tags'], {})
                self.assertEqual(preview.state()['comments'], {})

    def test_shouldWithholdPullInstructionsWhenPushFails(self):
        preview = self.preview()
        preview.archive()
        preview.state(push_failure=True)

        result = preview.run(event=comment())

        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Registry unavailable', result.stderr)
        self.assertEqual(preview.state()['comments'], {})
        self.assertEqual(preview.state()['tags'], {})

    def test_shouldSkipRegistryAuthenticationWhenEventIsNotCallerPullRequestClose(self):
        for name, repo, event in [
            ('push', WEB, closed()), ('pull_request', WEB, closed() | {'action': 'opened'}),
            ('pull_request', WEB, closed(repository=SERVER, origin=WEB)),
            ('pull_request', 'fork/streamarr-web', closed(repository='fork/streamarr-web')),
            ('pull_request', WEB, closed(number=0)),
            ('pull_request', WEB, closed() | {'number': 43}),
            ('pull_request', WEB, closed(state='open')),
        ]:
            with self.subTest(name=name, repo=repo, event=event):
                preview = self.preview(repository=repo)
                before = preview.state(tags={f'index.docker.io/{repo}:pr-42': 'linux/amd64'})

                result = preview.run(workflow='preview-cleanup', event_name=name, event=event)

                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(preview.state(), before)

    def test_shouldSucceedWithoutDeletePermissionWhenPreviewTagIsAbsent(self):
        for repository, number in PULL_REQUESTS.items():
            with self.subTest(repository=repository):
                preview = self.preview(repository=repository)
                others = {f'index.docker.io/{repo}:{tag}': 'linux/amd64' for repo in CALLERS
                          for tag in ['latest', *(f'pr-{other}' for other in PULL_REQUESTS.values())]}
                del others[f'index.docker.io/{repository}:pr-{number}']
                preview.state(tags=others, delete_error=403)

                result = preview.run(workflow='preview-cleanup', event_name='pull_request',
                                     event=closed(repository=repository, number=number))

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('delete_attempted', preview.state())
                self.assertEqual(preview.state()['tags'], others)

    def test_shouldSucceedWhenPreviewDisappearsBetweenLookupAndDeletion(self):
        preview = self.preview()
        preview.state(tags={f'index.docker.io/{WEB}:pr-42': 'linux/amd64'}, removed_after_lookup=True)

        result = preview.run(workflow='preview-cleanup', event_name='pull_request', event=closed())

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(preview.state()['tags'], {})

    def test_shouldKeepPreviewAndExplainWithoutCredentialsWhenTagLookupFails(self):
        for error, number in [(204, 7), (302, 42), (401, 108), (403, 1315), (429, 7), (500, 42)]:
            with self.subTest(status=error):
                preview = self.preview()
                tags = {f'index.docker.io/{WEB}:pr-{other}': 'linux/amd64' for other in PULL_REQUESTS.values()}
                preview.state(tags=tags, lookup_error=error)

                result = preview.run(workflow='preview-cleanup', event_name='pull_request',
                                     event=closed(number=number))

                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('delete_attempted', preview.state())
                self.assertEqual(preview.state()['tags'], tags)
                self.assertIn(f'::error::Looking up {WEB}:pr-{number} failed (HTTP {error})', result.stderr)
                self.assertNotIn('fixture-', result.stdout + result.stderr)

    def test_shouldKeepPreviewWhenConnectionBreaksDuringTagLookup(self):
        for status, curl_exit, number in [(0, 28, 7), (200, 18, 42), (404, 18, 1315)]:
            with self.subTest(status=status):
                preview = self.preview()
                tags = {f'index.docker.io/{WEB}:pr-{number}': 'linux/amd64'}
                preview.state(tags=tags, lookup_error=status, lookup_exit=curl_exit)

                result = preview.run(workflow='preview-cleanup', event_name='pull_request',
                                     event=closed(number=number))

                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('delete_attempted', preview.state())
                self.assertEqual(preview.state()['tags'], tags)
                self.assertIn(f'::error::Looking up {WEB}:pr-{number} failed (HTTP 000)', result.stderr)
                self.assertNotIn('fixture-', result.stdout + result.stderr)

    def test_shouldReportFailureWithoutCredentialsWhenConnectionBreaksDuringDeletion(self):
        for status, curl_exit in [(0, 28), (404, 18)]:
            with self.subTest(status=status):
                preview = self.preview()
                preview.state(tags={f'index.docker.io/{WEB}:pr-42': 'linux/amd64'},
                              delete_error=status, delete_exit=curl_exit)

                result = preview.run(workflow='preview-cleanup', event_name='pull_request', event=closed())

                self.assertNotEqual(result.returncode, 0)
                self.assertNotEqual(result.stderr.strip(), '')
                self.assertNotIn('fixture-', result.stdout + result.stderr)

    def test_shouldStopBeforeDeletionWhenHubReturnsNoAccessToken(self):
        preview = self.preview()
        tags = {f'index.docker.io/{WEB}:pr-42': 'linux/amd64'}
        preview.state(tags=tags, token='')

        result = preview.run(workflow='preview-cleanup', event_name='pull_request', event=closed())

        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('delete_attempted', preview.state())
        self.assertEqual(preview.state()['tags'], tags)

    def test_shouldFailCleanupWhenHubRefusesDeletion(self):
        for error, number in [(401, 7), (403, 42), (429, 108), (500, 1315)]:
            with self.subTest(status=error):
                preview = self.preview()
                tags = {f'index.docker.io/{WEB}:pr-{number}': 'linux/amd64'}
                preview.state(tags=tags, delete_error=error)

                result = preview.run(workflow='preview-cleanup', event_name='pull_request',
                                     event=closed(number=number))

                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f'pr-{number}', result.stderr)
                self.assertIn(f'HTTP {error}', result.stderr)
                self.assertNotIn('fixture-', result.stdout + result.stderr)
                self.assertEqual(preview.state()['tags'], tags)

    def test_shouldRejectPublicationWhenCommenterCannotWrite(self):
        for repository in CALLERS:
            for permission in ['read', 'triage', 'none', None]:
                with self.subTest(repository=repository, permission=permission):
                    preview = self.preview(repository=repository)
                    preview.permission(permission)
                    preview.archive()
                    before = preview.state()

                    result = preview.run(event=comment(repository=repository))

                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(preview.state(), before)
                    self.assertFalse((preview.root / 'authenticated').exists())

    def test_shouldReturnExactHeadWhenWriterAuthorizesSameRepositoryPreview(self):
        for repository, number in PULL_REQUESTS.items():
            for permission in ['write', 'maintain', 'admin']:
                with self.subTest(repository=repository, permission=permission):
                    preview = self.preview(repository=repository, number=number)
                    preview.permission(permission)
                    before = preview.state()

                    result = preview.run(workflow='authorize-preview',
                                         event=comment(repository=repository, number=number))

                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(preview.outputs, {'revision': REVISION})
                    self.assertEqual(preview.state(), before)

    def test_shouldWithholdBuildAndPublicationWhenHeadIsNotAnImmutableLocalCommit(self):
        for repository in CALLERS:
            for change in [{'origin': 'fork/example'}, {'state': 'closed'}, {'revision': ''},
                           {'revision': 'abc123'}, {'revision': 'A' * 40}, {'revision': None},
                           {'revision': REVISION + '\n'}]:
                for workflow in ['authorize-preview', 'publish-preview']:
                    with self.subTest(repository=repository, change=change, workflow=workflow):
                        preview = self.preview(repository=repository)
                        preview.archive()
                        before = preview.state(pulls={f'repos/{repository}/pulls/42': preview.pull(**change)})

                        result = preview.run(workflow=workflow, event=comment(repository=repository))

                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(preview.outputs, {})
                        self.assertEqual(preview.state(), before)
                        self.assertFalse((preview.root / 'authenticated').exists())

    def test_shouldReturnNoRevisionWhenCommandOrAuthorCannotTriggerABuild(self):
        for event, permission in [(comment(body='/DEPLOY-PREVIEW'), 'write'),
                                  (comment(body='/deploy-preview\n'), 'write'),
                                  (comment(association='CONTRIBUTOR'), 'admin'),
                                  (comment(association='OWNER'), 'read'),
                                  (comment(association='COLLABORATOR'), 'triage')]:
            with self.subTest(event=event, permission=permission):
                preview = self.preview()
                preview.permission(permission)

                result = preview.run(workflow='authorize-preview', event=event)

                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(preview.outputs, {})

    def test_shouldWithholdLoginWhenImageRevisionIsMissingOrStale(self):
        for repository in CALLERS:
            for revision in [None, 'b' * 40, REVISION + '\n']:
                with self.subTest(repository=repository, revision=revision):
                    preview = self.preview(repository=repository)
                    preview.archive(revision=revision)
                    current = {f'index.docker.io/{repository}:pr-42': 'newer preview'}
                    preview.state(tags=current)

                    result = preview.run(event=comment(repository=repository))

                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('comment /deploy-preview again', result.stderr)
                    self.assertFalse((preview.root / 'authenticated').exists())
                    self.assertEqual(preview.state()['tags'], current)
                    self.assertEqual(preview.state()['comments'], {})

    def test_shouldPushOnlyPreviewTagWhenMatchingImageCarriesStableTags(self):
        for repository in CALLERS:
            with self.subTest(repository=repository):
                preview = self.preview(repository=repository)
                prefix = f'index.docker.io/{repository}'
                protected = {f'{prefix}:latest': 'release', f'{prefix}:1.2.3': 'release'}
                preview.state(tags=protected)
                preview.archive(revision=REVISION, additional_tags=protected)

                result = preview.run(event=comment(repository=repository))

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(preview.state()['tags'], protected | {f'{prefix}:pr-42': 'linux/amd64'})

    def test_shouldKeepNewerPreviewWhenPullRequestMovesOrClosesDuringLoad(self):
        for repository in CALLERS:
            for change in [{'revision': 'b' * 40}, {'state': 'closed'}]:
                with self.subTest(repository=repository, change=change):
                    preview = self.preview(repository=repository)
                    preview.archive(revision=REVISION)
                    current = {f'index.docker.io/{repository}:pr-42': 'newer preview'}
                    preview.state(tags=current, pull_after_load=preview.pull(**change))

                    result = preview.run(event=comment(repository=repository))

                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((preview.root / 'authenticated').exists())
                    self.assertEqual(preview.state()['tags'], current)
                    self.assertEqual(preview.state()['comments'], {})

    def test_shouldSkipCleanupWithoutHubSessionWhenForkPullRequestCloses(self):
        for repository in CALLERS:
            with self.subTest(repository=repository):
                preview = self.preview(repository=repository)
                before = preview.state(tags={f'index.docker.io/{repository}:pr-42': 'untouched'})

                result = preview.run(workflow='preview-cleanup', event_name='pull_request',
                                     event=closed(repository=repository, origin='fork/example'))

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(preview.state(), before)

    def test_shouldRefuseArchiveWhenArtifactContainsASymlink(self):
        preview = self.preview()
        preview.archive()
        target = preview.artifact.rename(preview.root / 'other.tar')
        preview.artifact.symlink_to(target)

        result = preview.run(event=comment())

        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing preview image archive', result.stderr)
        self.assertFalse((preview.root / 'authenticated').exists())
        self.assertEqual(preview.state()['tags'], {})

    def test_shouldExplainRequiredPermissionWithoutCredentialsWhenHubForbidsCleanup(self):
        preview = self.preview()
        tags = {f'index.docker.io/{WEB}:{tag}': 'linux/amd64' for tag in ['pr-42', 'pr-1315']}
        preview.state(tags=tags, delete_error=403)

        result = preview.run(workflow='preview-cleanup', event_name='pull_request', event=closed(number=1315))

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(preview.state()['tags'], tags)
        self.assertIn('::error::', result.stderr)
        self.assertIn('HTTP 403', result.stderr)
        self.assertIn('delete permission', result.stderr)
        self.assertIn(f'{WEB}:pr-1315', result.stderr)
        for secret in ['fixture-user', 'fixture-password', 'fixture-bearer']:
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_shouldExplainAuthenticationFailureWhenHubRefusesTokenExchange(self):
        preview = self.preview()
        before = preview.state(auth_denied=True)

        result = preview.run(workflow='preview-cleanup', event_name='pull_request', event=closed())

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(preview.state(), before)
        self.assertIn('403', result.stderr)
        self.assertIn('::error::Docker Hub authentication failed', result.stderr)
        self.assertIn('repository access', result.stderr)
        self.assertNotIn('fixture-', result.stdout + result.stderr)

    def test_shouldPublishOnlyCallerPreviewWhenTrustedCommentRequestsIt(self):
        for repository, number in PULL_REQUESTS.items():
            for association in ['OWNER', 'MEMBER', 'COLLABORATOR']:
                with self.subTest(repository=repository, association=association):
                    preview = self.preview(repository=repository, number=number)
                    preview.archive()
                    event = comment(repository=repository, association=association, number=number)
                    result = preview.run(event=event)

                    self.assertEqual(result.returncode, 0, result.stderr)
                    state = preview.state()
                    self.assertEqual(state['tags'], {f'index.docker.io/{repository}:pr-{number}': 'linux/amd64'})
                    self.assertEqual(state['reactions'], {
                        f'repos/{repository}/issues/comments/{1000 + number}/reactions': 'content=rocket'})
                    self.assertEqual(state['comments'], {f'repos/{repository}/issues/{number}/comments':
                        f'body=Preview image published from {REVISION}:\n\n```\ndocker pull {repository}:pr-{number}\n```'})
