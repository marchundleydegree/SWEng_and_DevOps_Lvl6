import json
import os
from pathlib import Path

import pytest


def test_render_blueprint():
    yaml = pytest.importorskip('yaml')
    jsonschema = pytest.importorskip('jsonschema')
    blueprint = yaml.safe_load((Path(__file__).resolve().parents[1] / 'render.yaml').read_text())
    schema_path = os.getenv('RENDER_BLUEPRINT_SCHEMA')
    if schema_path:
        jsonschema.validate(blueprint, json.loads(Path(schema_path).read_text()))

    service, = blueprint['services']
    database, = blueprint['databases']
    assert service['region'] == database['region']
    assert service['branch'] == 'main'
    assert service['autoDeployTrigger'] == 'checksPass'
    assert database['ipAllowList'] == [], 'Hosted PostgreSQL must reject external connections.'

    env = {item['key']: item for item in service['envVars']}
    assert env['PORTAL_HOSTED'].get('value') == 'true'
    assert env['DATABASE_URL'] == {
        'key': 'DATABASE_URL',
        'fromDatabase': {'name': database['name'], 'property': 'connectionString'},
    }
    assert env['SECRET_KEY'] == {'key': 'SECRET_KEY', 'generateValue': True}
    for key in ('BOOTSTRAP_ADMIN_EMAIL', 'BOOTSTRAP_ADMIN_PASSWORD'):
        assert env[key] == {'key': key, 'sync': False}