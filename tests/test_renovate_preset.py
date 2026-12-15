from fnmatch import fnmatchcase
import json
from pathlib import Path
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
                self.assertEqual(policy(preset()['packageRules'], LIBRARY, update_type),
                                 {'groupName': 'patch dependencies', 'automerge': True})

    def test_shouldProposeAPatchUpdateOfItsOwnWhenAMinorUpdateIsAlsoAvailable(self):
        self.assertIs(preset()['separateMinorPatch'], True)
        self.assertEqual(policy(preset()['packageRules'], LIBRARY, 'minor'),
                         {'groupName': 'minor dependencies'})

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
