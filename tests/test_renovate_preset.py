from collections import defaultdict
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
PRESET_REFERENCE = 'github>streamarr/streamarr-workflows:renovate-preset'


@dataclass(frozen=True)
class Update:
    package: str
    manager: str
    datasource: str
    type: str = 'patch'

    def of_type(self, update_type):
        return replace(self, type=update_type)


LIBRARY = Update('org.example:library', manager='maven', datasource='maven')
SHARED_WORKFLOWS = Update('streamarr/streamarr-workflows', manager='github-actions',
                          datasource='github-digest')
UPDATE_TYPES = ['digest', 'patch', 'minor', 'major']
MAVEN_CENTRAL_MIRROR = 'https://maven-central.storage-download.googleapis.com/maven2/'
BUF_MAVEN_REPOSITORY = 'https://buf.build/gen/maven'


def read(name):
    return json.loads((ROOT / name).read_text())


def preset():
    return read(PRESET_REFERENCE.split(':')[-1] + '.json')


# Renovate names a custom manager `custom.<name>` when a package rule matches managers.
def selects(rule, update):
    manager = 'custom.regex' if update.manager == 'regex' else update.manager
    values = {'matchPackageNames': update.package, 'matchDepNames': update.package,
              'matchUpdateTypes': update.type, 'matchManagers': manager,
              'matchDatasources': update.datasource}
    unmodelled = {setting for setting in rule if setting.startswith('match')} - values.keys()
    if unmodelled:
        raise ValueError(f'The tests do not model {sorted(unmodelled)}')
    return all(selector not in rule or any(fnmatchcase(value, pattern) for pattern in rule[selector])
               for selector, value in values.items())


# Renovate applies every package rule that selects an update in order, so a later rule wins.
def policy(rules, update):
    combined = {}
    for rule in rules:
        if selects(rule, update):
            combined.update({setting: value for setting, value in rule.items()
                             if setting != 'description' and not setting.startswith('match')})
    return combined


# Renovate names a group's branch after its slug and, when it separates minor from patch updates,
# prefixes only the patch updates; an update outside any group gets a branch of its own.
def branch(config, update):
    group = policy(config['packageRules'], update).get('groupName')
    if group is None:
        return f'{update.package}-{update.type}'
    slug = re.sub(r'\s+', '-', group.strip()).lower()
    prefix = 'patch-' if update.type == 'patch' and config.get('separateMinorPatch') else ''
    return prefix + slug


class RenovatePresetTests(unittest.TestCase):
    def test_shouldTrackEveryManagerAndAnnotatedMavenPropertyWhenARepositoryExtendsThePreset(self):
        self.assertNotIn('enabledManagers', preset())
        self.assertLessEqual(
            {'config:recommended', 'helpers:pinGitHubActionDigests', 'schedule:earlyMondays',
             'customManagers:mavenPropertyVersions'},
            set(preset()['extends']))

    # An annotation without versioning= leaves the dependency an empty versioning, which Renovate
    # does not replace with the Maven datasource's default.
    def test_shouldCompareAnnotatedMavenPropertiesAsMavenVersionsWhenTheAnnotationNamesNone(self):
        annotated = Update('com.fasterxml.jackson.core:jackson-databind', manager='regex',
                           datasource='maven')
        rules = preset()['packageRules']

        for update_type in UPDATE_TYPES:
            with self.subTest(update_type=update_type):
                self.assertEqual(policy(rules, annotated.of_type(update_type))['versioning'],
                                 'maven')
        for other in [LIBRARY, SHARED_WORKFLOWS, replace(annotated, datasource='docker')]:
            with self.subTest(other=other):
                self.assertNotIn('versioning', policy(rules, other))

    # Maven Central rate-limits the shared IPs that Mend's hosted Renovate runs from. Renovate's
    # Maven manager adds Maven Central to every dependency, and the Maven datasource merges the
    # results of every registry, so only a rule that replaces the registries keeps lookups off it.
    def test_shouldLookUpMavenPackagesOnGooglesMirrorWhenMavenCentralRateLimitsSharedRunners(self):
        rules = preset()['packageRules']
        annotated = Update('com.fasterxml.jackson.core:jackson-databind', manager='regex',
                           datasource='maven')
        wrapper = Update('org.apache.maven:apache-maven', manager='maven-wrapper',
                         datasource='maven')

        for dependency in [LIBRARY, annotated, wrapper]:
            for update_type in UPDATE_TYPES:
                with self.subTest(dependency=dependency.package, update_type=update_type):
                    self.assertEqual(
                        policy(rules, dependency.of_type(update_type))['registryUrls'],
                        [MAVEN_CENTRAL_MIRROR])
        for other in [SHARED_WORKFLOWS, Update('postgres', manager='docker-compose',
                                               datasource='docker')]:
            with self.subTest(other=other):
                self.assertNotIn('registryUrls', policy(rules, other))

    # Only the Buf Schema Registry serves the Java SDKs it generates, under the build.buf.gen group.
    def test_shouldLookUpBufGeneratedSdksOnBufWhenOtherMavenPackagesUseTheMirror(self):
        sdk = Update('build.buf.gen:streamarr-org_transcode_grpc_java', manager='maven',
                     datasource='maven')

        for update_type in UPDATE_TYPES:
            with self.subTest(update_type=update_type):
                self.assertEqual(
                    policy(preset()['packageRules'], sdk.of_type(update_type))['registryUrls'],
                    [BUF_MAVEN_REPOSITORY])

    def test_shouldLabelUpdatesAndRaiseSecurityFixesAtAnyTimeWhenDependenciesMove(self):
        config = preset()

        self.assertEqual(config['semanticCommits'], 'enabled')
        self.assertEqual(config['labels'], ['dependencies'])
        self.assertEqual(config['vulnerabilityAlerts'],
                         {'labels': ['dependencies', 'security'], 'schedule': ['at any time']})
        self.assertEqual(config['prConcurrentLimit'], 10)

    def test_shouldAutomergeGroupedPatchAndDigestUpdatesWhenTheirChecksPass(self):
        for update_type in ['patch', 'digest']:
            with self.subTest(update_type=update_type):
                adopted = policy(preset()['packageRules'], LIBRARY.of_type(update_type))

                self.assertIn('groupName', adopted)
                self.assertIs(adopted['automerge'], True)

    def test_shouldProposeAPatchUpdateOfItsOwnWhenAMinorUpdateIsAlsoAvailable(self):
        config = preset()

        self.assertIs(config['separateMinorPatch'], True)
        self.assertNotEqual(branch(config, LIBRARY.of_type('patch')),
                            branch(config, LIBRARY.of_type('minor')))
        self.assertIsNot(policy(config['packageRules'], LIBRARY.of_type('minor')).get('automerge'),
                         True)

    def test_shouldNameEachPullRequestAfterTheUpdatesItCarriesWhenUpdatesAreGrouped(self):
        config = preset()

        self.assertEqual(
            {update_type: branch(config, LIBRARY.of_type(update_type))
             for update_type in ['patch', 'minor', 'digest']},
            {'patch': 'patch-dependencies', 'minor': 'dependencies', 'digest': 'digests'})
        self.assertEqual(branch(config, SHARED_WORKFLOWS.of_type('digest')), 'shared-workflows')

    def test_shouldKeepAutomergedAndReviewedUpdatesOnSeparateBranchesWhenTheyArriveTogether(self):
        config = preset()
        automerge_by_branch = defaultdict(set)
        for dependency in [LIBRARY, SHARED_WORKFLOWS]:
            for update in [dependency.of_type(update_type) for update_type in UPDATE_TYPES]:
                adopted = policy(config['packageRules'], update)
                automerge_by_branch[branch(config, update)].add(adopted.get('automerge', False))

        for name, automerge in automerge_by_branch.items():
            with self.subTest(branch=name):
                self.assertEqual(len(automerge), 1, automerge)

    def test_shouldKeepSharedWorkflowUpdatesForHumanReviewWhenMainMoves(self):
        for update_type in UPDATE_TYPES:
            with self.subTest(update_type=update_type):
                adopted = policy(preset()['packageRules'], SHARED_WORKFLOWS.of_type(update_type))

                self.assertEqual(adopted['groupName'], 'shared workflows')
                self.assertIs(adopted['automerge'], False)

    # Renovate resolves extended presets first and applies a repository's own rules after them.
    def test_shouldLeaveEveryUpdateForHumanMergeWhenThisRepositoryAdoptsThePolicy(self):
        config = read('renovate.json')
        rules = preset()['packageRules'] + config['packageRules']

        self.assertEqual(config['extends'], [PRESET_REFERENCE])
        for dependency in [LIBRARY, SHARED_WORKFLOWS]:
            for update in [dependency.of_type(update_type) for update_type in UPDATE_TYPES]:
                with self.subTest(update=update):
                    self.assertIs(policy(rules, update)['automerge'], False)


if __name__ == '__main__':
    unittest.main()
