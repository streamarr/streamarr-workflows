import json
import os
from pathlib import Path
import subprocess

import yaml


ROOT = Path(__file__).resolve().parents[1]


class ReleaseFixture:
    def __init__(self, directory):
        self.root = Path(directory)
        self.java_home = None
        self.state_path = self.root / 'github.json'
        self.environment = dict(os.environ, GITHUB_REPOSITORY='streamarr/example',
            GITHUB_OUTPUT=str(self.root / 'outputs'), RELEASE_TAG='v1.2.3',
            GH_TOKEN='fixture-token', RELEASE_PR='{}',
            RELEASE_FIXTURE=str(self.state_path),
            GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null',
            GIT_AUTHOR_NAME='Release fixture', GIT_COMMITTER_NAME='Release fixture',
            GIT_AUTHOR_EMAIL='fixture@example.test', GIT_COMMITTER_EMAIL='fixture@example.test')
        tools = self.root / 'tools'
        tools.mkdir()
        (tools / 'gh').symlink_to(ROOT / 'tests/fixtures/release-gh')
        self.environment['PATH'] = str(tools) + os.pathsep + os.environ['PATH']
        self.git('init', '--quiet', '--initial-branch=main')
        self.git('commit', '--quiet', '--allow-empty', '-m', 'fixture')
        self.git('tag', 'v1.2.3')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.revision = self.git('rev-parse', 'HEAD')
        self.environment.update(GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_SHA=self.revision,
                                GITHUB_REF='refs/heads/main')
        self.state(allow_auto_merge=True, pulls=[], releases=[self.published_release()],
                   tags={'v1.2.3': {'type': 'commit', 'sha': self.revision}}, tag_objects={},
                   head={'sha': self.revision})
        (self.root / 'mvnw').write_text(
            '#!/bin/sh\nset -eu\ntest "$JAVA_HOME" = zulu-25\ncase "$*" in *-Dexpression=project.version*) '
            'cat maven-version;; *) exit 81;; esac\n')
        (self.root / 'mvnw').chmod(0o755)
        self.version('1.2.3')

    def state(self, **changes):
        state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        state.update(changes)
        self.state_path.write_text(json.dumps(state))
        return state

    def published_release(self):
        return {'tag_name': 'v1.2.3', 'target_commitish': self.revision,
                'draft': False, 'prerelease': False}

    def version(self, value):
        (self.root / 'maven-version').write_text(value)

    def git(self, *arguments):
        return subprocess.check_output(
            ['git', '-c', 'commit.gpgsign=false', *arguments], cwd=self.root,
            env=self.environment, text=True).strip()

    def setup_java(self, steps, *, project_type):
        self.java_home = None
        for step in steps:
            if not step.get('uses', '').startswith('actions/setup-java@'):
                continue
            if 'if' in step:
                field, operator, value = step['if'].split()
                assert field == 'inputs.project-type' and operator == '=='
                if project_type.casefold() != value.strip("'").casefold():
                    continue
            options = step['with']
            self.java_home = options['distribution'] + '-' + options['java-version']

    def run(self, action, *arguments, project_type=None):
        # Follow the project-type binding through workflow_call and the bundled action.
        workflow = yaml.load((ROOT / '.github/workflows' / (action + '.yml')).read_text(),
                             Loader=yaml.BaseLoader)
        project = workflow['on']['workflow_call']['inputs']['project-type']
        job, = workflow['jobs'].values()
        directory = ROOT / '.github/actions' / action
        call, = [step for step in job['steps'] if step.get('uses') == '$/.github/actions/' + action]
        supplied = project['default'] if project_type is None else project_type
        metadata = yaml.load((directory / 'action.yml').read_text(), Loader=yaml.BaseLoader)
        default = metadata['inputs']['project-type']['default']
        forwarded = call['with'].get('project-type', default).replace('${{ inputs.project-type }}', supplied)
        command, = [step for step in metadata['runs']['steps'] if 'run' in step and
                    (not arguments or step['run'].endswith(' ' + arguments[0]))]
        env = dict(self.environment, GITHUB_ACTION_PATH=str(directory))
        self.setup_java(job['steps'][:job['steps'].index(call)], project_type=supplied)
        env['JAVA_HOME'] = self.java_home or ''
        env.pop('PROJECT_TYPE', None)
        if 'PROJECT_TYPE' in command['env']:
            env['PROJECT_TYPE'] = command['env']['PROJECT_TYPE'].replace('${{ inputs.project-type }}', forwarded)
        return subprocess.run(['bash', '-eo', 'pipefail', '-c', command['run']], cwd=self.root, env=env,
                              capture_output=True, text=True, timeout=10)

    def outputs(self):
        path = self.root / 'outputs'
        return path.read_text() if path.exists() else ''
