from collections import defaultdict
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
PRESET_REFERENCE = 'github>streamarr/streamarr-workflows:renovate-preset'
SHARED_WORKFLOWS = 'streamarr/streamarr-workflows'
LIBRARY = 'org.example:library'


def read(name):
    return json.loads((ROOT / name).read_text())


def preset():
    return read(PRESET_REFERENCE.split(':')[-1] + '.json')


def selects(rule, selector, value):
    return selector not in rule or any(fnmatchcase(value, pattern) for pattern in rule[selector])


# Renovate applies every package rule that selects an update in order, so a later rule wins.
def policy(rules, package, update_type):
    combined = {}
    for rule in rules:
        if (selects(rule, 'matchPackageNames', package)
                and selects(rule, 'matchDepNames', package)
                and selects(rule, 'matchUpdateTypes', update_type)):
            combined.update({setting: value for setting, value in rule.items()
                             if setting != 'description' and not setting.startswith('match')})
    return combined


# Renovate names a group's branch after its slug and, when it separates minor from patch updates,
# prefixes only the patch updates; an update outside any group gets a branch of its own.
def branch(config, package, update_type):
    group = policy(config['packageRules'], package, update_type).get('groupName')
    if group is None:
        return f'{package}-{update_type}'
    slug = re.sub(r'\s+', '-', group.strip()).lower()
    prefix = 'patch-' if update_type == 'patch' and config.get('separateMinorPatch') else ''
    return prefix + slug


class RenovatePresetTests(unittest.TestCase):
    def test_shouldTrackEveryManagerAndAnnotatedMavenPropertyWhenARepositoryExtendsThePreset(self):
        self.assertNotIn('enabledManagers', preset())
        self.assertLessEqual(
            {'config:recommended', 'helpers:pinGitHubActionDigests', 'schedule:earlyMondays',
             'customManagers:mavenPropertyVersions'},
            set(preset()['extends']))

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
                adopted = policy(preset()['packageRules'], LIBRARY, update_type)

                self.assertIn('groupName', adopted)
                self.assertIs(adopted['automerge'], True)

    def test_shouldProposeAPatchUpdateOfItsOwnWhenAMinorUpdateIsAlsoAvailable(self):
        config = preset()

        self.assertIs(config['separateMinorPatch'], True)
        self.assertNotEqual(branch(config, LIBRARY, 'patch'), branch(config, LIBRARY, 'minor'))
        self.assertIsNot(policy(config['packageRules'], LIBRARY, 'minor').get('automerge'), True)

    def test_shouldNameEachPullRequestAfterTheUpdatesItCarriesWhenUpdatesAreGrouped(self):
        config = preset()

        self.assertEqual(
            {update_type: branch(config, LIBRARY, update_type)
             for update_type in ['patch', 'minor', 'digest']},
            {'patch': 'patch-dependencies', 'minor': 'dependencies', 'digest': 'digests'})
        self.assertEqual(branch(config, SHARED_WORKFLOWS, 'digest'), 'shared-workflows')

    def test_shouldKeepAutomergedAndReviewedUpdatesOnSeparateBranchesWhenTheyArriveTogether(self):
        config = preset()
        automerge_by_branch = defaultdict(set)
        for package in [LIBRARY, SHARED_WORKFLOWS]:
            for update_type in ['digest', 'patch', 'minor', 'major']:
                adopted = policy(config['packageRules'], package, update_type)
                automerge_by_branch[branch(config, package, update_type)].add(
                    adopted.get('automerge', False))

        for name, automerge in automerge_by_branch.items():
            with self.subTest(branch=name):
                self.assertEqual(len(automerge), 1, automerge)

    def test_shouldKeepSharedWorkflowUpdatesForHumanReviewWhenMainMoves(self):
        for update_type in ['digest', 'patch', 'minor', 'major']:
            with self.subTest(update_type=update_type):
                adopted = policy(preset()['packageRules'], SHARED_WORKFLOWS, update_type)

                self.assertEqual(adopted['groupName'], 'shared workflows')
                self.assertIs(adopted['automerge'], False)

    # Renovate resolves extended presets first and applies a repository's own rules after them.
    def test_shouldLeaveEveryUpdateForHumanMergeWhenThisRepositoryAdoptsThePolicy(self):
        config = read('renovate.json')
        rules = preset()['packageRules'] + config['packageRules']

        self.assertEqual(config['extends'], [PRESET_REFERENCE])
        for package in [LIBRARY, SHARED_WORKFLOWS]:
            for update_type in ['digest', 'patch', 'minor', 'major']:
                with self.subTest(package=package, update_type=update_type):
                    self.assertIs(policy(rules, package, update_type)['automerge'], False)


if __name__ == '__main__':
    unittest.main()
