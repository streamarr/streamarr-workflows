import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

import yaml


ROOT = Path(__file__).resolve().parents[1]
SERVER = 'streamarr/streamarr-server'
WEB = 'streamarr/streamarr-web'
WORKER = 'streamarr/streamarr-transcode-worker'
WATCHER = 'streamarr/streamarr-library-watcher'
CALLERS = [SERVER, WEB, WORKER, WATCHER]
REVISION = 'a' * 40


def comment(*, repository=WEB, association='MEMBER', body='/deploy-preview', number=42):
    return {'action': 'created', 'repository': {'full_name': repository},
            'issue': {'number': number,
                      'pull_request': {'url': f'https://api.github.com/repos/{repository}/pulls/{number}'}},
            'comment': {'id': 1000 + number, 'body': body, 'author_association': association,
                        'user': {'login': 'preview-writer'}}}


class PreviewFixture:
    """Run the Bash steps with local service fakes, simulating download and login actions."""
    def __init__(self, directory, *, repository=WEB, number=42):
        self.root = Path(directory)
        self.repository = repository
        self.outputs = {}
        self.artifact = self.root / 'preview-image.tar'
        self.services = self.root / 'services.json'
        self.services.write_text(json.dumps({
            'pulls': {f'repos/{repository}/pulls/{number}': self.pull()},
            'permissions': {f'repos/{repository}/collaborators/preview-writer/permission': 'write'},
            'local': {}, 'tags': {}, 'reactions': {}, 'comments': {}
        }))
        for command in ['gh', 'docker', 'curl']:
            (self.root / command).symlink_to(ROOT / 'tests/fixtures/preview-service')

    def pull(self, *, state='open', revision=REVISION, origin=None):
        return {'state': state, 'head': {'sha': revision, 'repo': {'full_name': origin or self.repository}}}

    def permission(self, permission):
        self.state(permissions={f'repos/{self.repository}/collaborators/preview-writer/permission': permission})

    def state(self, **changes):
        state = json.loads(self.services.read_text())
        if changes:
            state.update(changes)
            self.services.write_text(json.dumps(state))
        return state

    def archive(self, *, tag=None, platform='linux/amd64', revision=REVISION, additional_tags=()):
        tag = tag or f'index.docker.io/{self.repository}:build-123-2-x86_64'
        system, architecture = platform.split('/')
        with tarfile.open(self.artifact, 'w') as archive:
            labels = {} if revision is None else {'org.opencontainers.image.revision': revision}
            files = {'manifest.json': [{'RepoTags': [tag, *additional_tags], 'Config': 'config.json', 'Layers': []}],
                     'config.json': {'architecture': architecture, 'os': system, 'config': {'Labels': labels}}}
            for name, contents in files.items():
                data = json.dumps(contents).encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))

    def run(self, *, workflow='publish-preview', event_name='issue_comment', event):
        path = ROOT / '.github/workflows' / (workflow + '.yml')
        workflow_data = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        call = workflow_data['on']['workflow_call']
        assert not call.get('inputs')
        authorize = workflow == 'authorize-preview'
        assert set(call.get('secrets', {})) == (set() if authorize else {'dockerhub-username', 'dockerhub-token'})
        (job_id, job), = workflow_data['jobs'].items()
        expected = {'authorize-preview': {'pull-requests': 'read'}, 'publish-preview': {'pull-requests': 'write'},
                    'preview-cleanup': {}}[workflow]
        assert job.get('permissions', workflow_data['permissions']) == expected
        assert 'env' not in job and 'env' not in workflow_data
        if 'if' in job:
            assert job['if'] == 'github.event.pull_request.head.repo.full_name == github.repository'
            if event['pull_request']['head']['repo']['full_name'].casefold() != self.repository.casefold():
                return subprocess.CompletedProcess([], 0, '', '')
        if not authorize:
            context = 'issue' if workflow == 'publish-preview' else 'pull_request'
            assert job['concurrency'] == {'group': 'preview-${{ github.event.' + context + '.number }}', 'queue': 'max'}
        payload = self.root / 'event.json'
        payload.write_text(json.dumps(event))
        environment = dict(PATH=str(self.root) + os.pathsep + os.environ['PATH'],
                           LD_LIBRARY_PATH=os.environ.get('LD_LIBRARY_PATH', ''),
                           GITHUB_EVENT_PATH=str(payload), GITHUB_EVENT_NAME=event_name,
                           GITHUB_REPOSITORY=self.repository, RUNNER_TEMP=str(self.root),
                           GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='2')
        values = {'${{ github.token }}': 'fixture-github'}
        if not authorize:
            values.update({'${{ secrets.dockerhub-username }}': 'fixture-user',
                           '${{ secrets.dockerhub-token }}': 'fixture-password'})
        result = self.run_steps(job['steps'], environment, values)
        if authorize and result.returncode == 0:
            outputs = {'${{ jobs.' + job_id + '.outputs.' + name + ' }}': values[source]
                       for name, source in job['outputs'].items()}
            self.outputs = {key: outputs[data['value']] for key, data in call['outputs'].items()}
        return result

    def run_authorization(self, step, environment, values):
        directory = ROOT / step['uses'][2:]
        action = yaml.load((directory / 'action.yml').read_text(), Loader=yaml.BaseLoader)
        inner = values.copy()
        result = self.run_steps(action['runs']['steps'], environment | {'GITHUB_ACTION_PATH': str(directory)}, inner)
        if result.returncode == 0 and 'id' in step:
            for name, data in action['outputs'].items():
                values['${{ steps.' + step['id'] + '.outputs.' + name + ' }}'] = inner[data['value']]
        return result

    def run_steps(self, steps, environment, values):
        log = ''
        for step in steps:
            if step.get('uses') == '$/.github/actions/authorize-preview':
                result = self.run_authorization(step, environment, values)
                if result.returncode:
                    return result
                continue
            if 'uses' in step:
                self.action(step, values)
                continue
            assert step['shell'] == 'bash' and '${{' not in step['run']
            env = {key: values[value] for key, value in step.get('env', {}).items()}
            output = self.root / 'output'
            output.write_text('')
            env['GITHUB_OUTPUT'] = str(output)
            result = subprocess.run(['bash', '-eo', 'pipefail', '-c', step['run']],
                                    cwd=self.root, env=environment | env, capture_output=True,
                                    text=True, timeout=10)
            log += result.stdout
            result.stdout = log
            if result.returncode:
                break
            for line in output.read_text().splitlines():
                key, value = line.split('=', 1)
                values['${{ steps.' + step['id'] + '.outputs.' + key + ' }}'] = value
        return result

    def action(self, step, values):
        name, pin = step['uses'].split('@')
        assert len(pin) == 40 and int(pin, 16)
        inputs = step['with']
        if name == 'actions/download-artifact':
            assert inputs['name'] == 'preview-image' and set(inputs) == {'name', 'path'}
            path = Path(inputs['path'].replace('${{ runner.temp }}', str(self.root)))
            assert path.resolve().is_relative_to(self.root.resolve())
            path.mkdir(exist_ok=True)
            if self.artifact.exists():
                shutil.copy(self.artifact, path, follow_symlinks=False)
        elif name == 'docker/login-action':
            assert values[inputs['username']] == 'fixture-user'
            assert values[inputs['password']] == 'fixture-password'
            (self.root / 'authenticated').touch()
        else:
            raise AssertionError(f'Unexpected action in trusted preview job: {name}')
