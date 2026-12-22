import json
import tempfile
import unittest

from release_fixture import ReleaseFixture


class ReleaseValidationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.release = ReleaseFixture(directory.name)

    def test_shouldExportTaggedPackageVersionWhenPublishingNodeRelease(self):
        self.release.environment.update(GITHUB_REPOSITORY='streamarr/streamarr-web',
                                        GITHUB_EVENT_NAME='release', GITHUB_EVENT_ACTION='released',
                                        GITHUB_REF='refs/tags/v1.2.3')
        (self.release.root / 'mvnw').unlink()
        package = self.release.root / 'package.json'
        contents = json.dumps({'version': '1.2.3'})
        package.write_text(contents)

        result = self.release.run('validate-release', project_type='node')

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.release.outputs(), f'version=1.2.3\nrevision={self.release.revision}\n')
        self.assertEqual(package.read_text(), contents)

    def test_shouldRejectPrereleaseWhenRetryingPublishedTag(self):
        self.release.environment.update(GITHUB_EVENT_NAME='workflow_dispatch')
        (self.release.root / 'package.json').write_text('{"version":"1.2.3"}')
        self.release.state(releases=[self.release.published_release() | {'prerelease': True}])

        result = self.release.run('validate-release', project_type='node')

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.release.outputs(), '')

    def test_shouldWithholdVersionWhenTriggerIsNeitherMatchingReleaseNorRetry(self):
        event = dict(GITHUB_EVENT_NAME='release', GITHUB_EVENT_ACTION='released',
                     GITHUB_REF='refs/tags/v1.2.3', GITHUB_SHA=self.release.revision)
        for change in [{'GITHUB_EVENT_NAME': 'push'}, {'GITHUB_EVENT_ACTION': 'created'},
                       {'GITHUB_REF': 'refs/tags/v2.0.0'}, {'GITHUB_SHA': 'b' * 40}]:
            with self.subTest(change=change):
                self.release.environment.update(event | change)
                result = self.release.run('validate-release')

                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.release.outputs(), '')

    def test_shouldRejectNodeRetryWhenPackageDoesNotIdentifyTaggedVersion(self):
        self.release.environment.update(GITHUB_SHA='c' * 40)
        for package in ['{}', '{', '{"version":"1.2.4"}', '{"version":"1.2.3\\n"}',
                        '{"version":"1.2.4"}\n{"version":"1.2.3"}']:
            with self.subTest(package=package):
                (self.release.root / 'package.json').write_text(package)
                result = self.release.run('validate-release', project_type='node')

                self.assertNotEqual(result.returncode, 0)
                self.assertIn('package.json', result.stderr)
                self.assertEqual(self.release.outputs(), '')

    def test_shouldReturnTaggedRevisionWhenNodeRetryRunsFromLaterMain(self):
        self.release.environment.update(GITHUB_SHA='c' * 40)
        (self.release.root / 'package.json').write_text('{"version":"1.2.3"}')

        result = self.release.run('validate-release', project_type='node')

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.release.outputs(), f'version=1.2.3\nrevision={self.release.revision}\n')

    def test_shouldRejectUnknownStrategyWhenValidatingRelease(self):
        result = self.release.run('validate-release', project_type='noed')

        self.assertNotEqual(result.returncode, 0)
        self.assertIn('project-type', result.stderr)
        self.assertEqual(self.release.outputs(), '')

    def test_shouldPrepareJavaOnlyWhenValidatingMavenReleases(self):
        (self.release.root / 'package.json').write_text('{"version":"1.2.3"}')
        for project_type, expected in [(None, 'zulu-25'), ('maven', 'zulu-25'), ('node', None)]:
            with self.subTest(project_type=project_type):
                result = self.release.run('validate-release', project_type=project_type)

                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.release.java_home, expected)

    def test_shouldExportVersionAndRevisionWhenPublishedReleaseMatchesMaven(self):
        result = self.release.run('validate-release')

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.release.outputs(),
                         'version=1.2.3\nrevision=' + self.release.revision + '\n')

    def test_shouldRejectDifferentCheckoutWhenTagNamesAnotherRevision(self):
        self.release.git('commit', '--quiet', '--allow-empty', '-m', 'later revision')

        result = self.release.run('validate-release')

        self.assertEqual(result.returncode, 1)
        self.assertIn('Release tag does not match the checked-out revision', result.stderr)
        self.assertEqual(self.release.outputs(), '')

    def test_shouldRejectUnmergedReleaseWhenTaggedCommitIsOutsideMain(self):
        self.release.git('commit', '--quiet', '--allow-empty', '-m', 'unmerged revision')
        self.release.git('tag', '--force', 'v1.2.3')

        result = self.release.run('validate-release')

        self.assertEqual(result.returncode, 1)
        self.assertIn('Release revision is not an ancestor of main', result.stderr)
        self.assertEqual(self.release.outputs(), '')

    def test_shouldRejectReleaseWhenTagIsNotStableSemver(self):
        for version in ['01.2.3', '1.2', '1.2.3-SNAPSHOT', '1.2.3-rc.1', '1.2.3+build']:
            with self.subTest(version=version):
                self.release.git('tag', 'v' + version)
                self.release.version(version)
                self.release.environment['RELEASE_TAG'] = 'v' + version

                result = self.release.run('validate-release')

                self.assertEqual(result.returncode, 1)
                self.assertIn('Release tag must be stable SemVer', result.stderr)
                self.assertEqual(self.release.outputs(), '')

    def test_shouldRejectVersionDriftWhenMavenDiffersFromReleaseTag(self):
        self.release.version('1.2.4-SNAPSHOT')

        result = self.release.run('validate-release')

        self.assertEqual(result.returncode, 1)
        self.assertIn('Release tag and Maven version must agree', result.stderr)
        self.assertEqual(self.release.outputs(), '')

    def test_shouldWithholdOutputsWhenGitHubCannotConfirmPublishedRelease(self):
        published = self.release.published_release()
        for state in [
            {'releases': [published | {'draft': True}]},
            {'releases': [published | {'draft': None}]},
            {'releases': []},
            {'unavailable': True},
        ]:
            with self.subTest(state=state):
                self.release.state(**({'unavailable': False, 'releases': [published]} | state))

                result = self.release.run('validate-release')

                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.release.outputs(), '')
