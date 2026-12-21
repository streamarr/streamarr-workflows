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


def comment(*, repository=WEB, association='MEMBER', body='/deploy-preview'):
    return {'action': 'created', 'repository': {'full_name': repository},
            'issue': {'number': 42, 'pull_request': {'url': f'https://api.github.com/repos/{repository}/pulls/42'}},
            'comment': {'id': 84, 'body': body, 'author_association': association}}


class PreviewFixture:
    """Run the Bash steps with local service fakes, simulating download and login actions."""
    def __init__(self, directory, *, repository=WEB):
        self.root = Path(directory)
        self.repository = repository
        self.artifact = self.root / 'preview-image.tar'
        self.services = self.root / 'services.json'
        self.services.write_text(json.dumps({
            'pulls': {f'repos/{repository}/pulls/42': 'open'},
            'local': {}, 'tags': {}, 'reactions': {}, 'comments': {}
        }))
        for command in ['gh', 'docker', 'curl']:
            (self.root / command).symlink_to(ROOT / 'tests/fixtures/preview-service')

    def state(self, **changes):
        state = json.loads(self.services.read_text())
        if changes:
            state.update(changes)
            self.services.write_text(json.dumps(state))
        return state

    def archive(self, *, tag=None, platform='linux/amd64'):
        tag = tag or f'index.docker.io/{self.repository}:build-123-2-x86_64'
        system, architecture = platform.split('/')
        with tarfile.open(self.artifact, 'w') as archive:
            files = {'manifest.json': [{'RepoTags': [tag], 'Config': 'config.json', 'Layers': []}],
                     'config.json': {'architecture': architecture, 'os': system}}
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
        assert set(call['secrets']) == {'dockerhub-username', 'dockerhub-token'}
        job, = workflow_data['jobs'].values()
        expected = {'pull-requests': 'write'} if workflow == 'publish-preview' else {}
        assert job.get('permissions', workflow_data['permissions']) == expected
        assert 'env' not in job and 'env' not in workflow_data
        context = 'issue' if workflow == 'publish-preview' else 'pull_request'
        group = job['concurrency']['group'].replace('${{ github.event.' + context + '.number }}', '42')
        assert group == 'preview-42' and job['concurrency']['queue'] == 'max'
        payload = self.root / 'event.json'
        payload.write_text(json.dumps(event))
        environment = dict(PATH=str(self.root) + os.pathsep + os.environ['PATH'],
                           LD_LIBRARY_PATH=os.environ.get('LD_LIBRARY_PATH', ''),
                           GITHUB_EVENT_PATH=str(payload), GITHUB_EVENT_NAME=event_name,
                           GITHUB_REPOSITORY=self.repository, RUNNER_TEMP=str(self.root),
                           GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='2')
        values = {'${{ secrets.dockerhub-username }}': 'fixture-user',
                  '${{ secrets.dockerhub-token }}': 'fixture-password',
                  '${{ github.token }}': 'fixture-github'}
        log = ''
        for step in job['steps']:
            if 'uses' in step:
                self.action(step, values)
                continue
            assert step['shell'] == 'bash' and '${{' not in step['run']
            env = {key: values[value] for key, value in step.get('env', {}).items()}
            result = subprocess.run(['bash', '-eo', 'pipefail', '-c', step['run']],
                                    cwd=self.root, env=environment | env, capture_output=True,
                                    text=True, timeout=10)
            log += result.stdout
            result.stdout = log
            if result.returncode:
                break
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
                shutil.copy(self.artifact, path)
        elif name == 'docker/login-action':
            assert values[inputs['username']] == 'fixture-user'
            assert values[inputs['password']] == 'fixture-password'
            (self.root / 'authenticated').touch()
        else:
            raise AssertionError(f'Unexpected action in trusted preview job: {name}')
