"""Follow the actual publication step, action, job and workflow output bindings."""
import json
from pathlib import Path

import yaml


GITHUB = Path(__file__).resolve().parents[1] / '.github'


def step_outputs(root):
    return dict(line.split('=', 1) for line in (root / 'output').read_text().splitlines())


def resolve(expression, context):
    # Only the output operations used by this workflow. Missing outputs evaluate to ''.
    if not expression.startswith('${{ ') or not expression.endswith(' }}'):
        raise ValueError(expression)
    body = expression[4:-3]
    if ' && ' in body:
        guard, branches = body.split(' && ')
        body, fallback = branches.split(' || ')
        if not context.get(guard):
            return fallback.strip("'")
    if body.startswith('format(') and body.endswith(')'):
        template, *args = body[7:-1].split(', ')
        return template.strip("'").format(*(context.get(arg, '') for arg in args))
    return context.get(body, '')


class PublicationOutputs:
    def __init__(self, root, *, repository, revision, masked):
        action = yaml.load((GITHUB / 'actions/publish-image/action.yml').read_text(), Loader=yaml.BaseLoader)
        workflow = yaml.load((GITHUB / 'workflows/publish-image.yml').read_text(), Loader=yaml.BaseLoader)
        job = workflow['jobs']['publish']
        step, = action['runs']['steps']
        script = {f"steps.{step['id']}.outputs.{key}": value for key, value in step_outputs(root).items()}
        call, = [item for item in job['steps'] if item.get('uses') == '$/.github/actions/publish-image']
        composite = {f"steps.{call['id']}.outputs.{key}": resolve(data['value'], script)
                     for key, data in action['outputs'].items()}
        # GitHub drops the entire job output when the secret masker would change its value.
        outputs = {key: resolve(value, composite) for key, value in job['outputs'].items()}
        self.dropped = {key for key, value in outputs.items() if any(secret in value for secret in masked)}
        context = {'inputs.image-repository': repository}
        context.update({f'jobs.publish.outputs.{key}': value for key, value in outputs.items()
                        if value and key not in self.dropped})
        self.caller = {key: resolve(data['value'], context)
                       for key, data in workflow['on']['workflow_call']['outputs'].items()}

        upload, = [item['with'] for item in job['steps'] if item.get('uses', '').startswith('actions/upload-artifact@')]
        name = upload['name'].replace('${{ inputs.source-revision }}', revision)
        self.artifacts = {name: {path: json.loads((root / path).read_text())
                                 for path in upload['path'].splitlines()}}
