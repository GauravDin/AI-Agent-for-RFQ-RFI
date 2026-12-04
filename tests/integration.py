"""Exercise the running launcher instance using a disposable RFP_DATA_DIR."""
import io
import os
import subprocess
import uuid
import zipfile

import httpx


def expect(response, status=200):
    assert response.status_code == status, (response.request.url.path, response.status_code, response.text[:500])
    return response


def main():
    token = os.getenv('RFP_TEST_API_TOKEN') or subprocess.check_output(
        ['cmd.exe', '/d', '/c', 'start.bat', '-ShowApiToken'], text=True
    ).strip()
    direct_url = os.getenv('RFP_TEST_API_URL', 'http://127.0.0.1:8000')
    frontend_url = os.getenv('RFP_TEST_URL', 'http://127.0.0.1:5173')
    browser_headers = {'X-RFP-Client': 'local-workspace'}
    with (
        httpx.Client(base_url=direct_url, trust_env=False, timeout=20) as direct,
        httpx.Client(base_url=frontend_url, trust_env=False, timeout=20, headers=browser_headers) as proxy,
    ):
        expect(direct.get('/docs'))
        assert expect(direct.get('/api')).json()['documentation'] == '/docs'
        assert expect(direct.get('/api/workspaces'), 401).headers['www-authenticate'] == 'Bearer'
        expect(direct.get('/api/workspaces', headers={'Authorization': 'Bearer wrong-token'}), 401)
        schema = expect(direct.get('/openapi.json')).json()
        assert schema['components']['securitySchemes']['LocalApiToken']['scheme'] == 'bearer'
        assert expect(proxy.get('/health')).json() == expect(direct.get('/health')).json()
        expect(direct.get(frontend_url + '/api/workspaces'), 403)
        expect(proxy.get('/api/workspaces', headers={'Origin': 'https://unrelated.example'}), 403)
        expect(proxy.get('/api/workspaces', headers={'Sec-Fetch-Site': 'same-site'}), 403)
        expect(proxy.get('/api/workspaces', headers={'Host': 'unrelated.example:5173'}), 403)
        expect(proxy.post('/api/workspaces', headers={'Origin': 'https://unrelated.example'}, json={'title': 'Blocked'}), 403)
        direct.headers['Authorization'] = f'Bearer {token}'
        assert expect(proxy.get('/api/workspaces', headers={'Authorization': 'Bearer ignored'})).json() == expect(direct.get('/api/workspaces')).json()

        title = f'API integration {uuid.uuid4().hex[:8]}'
        workspace = expect(proxy.post('/api/workspaces', json={'title': title, 'event_type': 'RFI'}), 201).json()
        base = f"/api/workspaces/{workspace['id']}"
        assert expect(direct.get(base)).json() == workspace
        for method, path in [('PATCH', base), ('DELETE', base), ('POST', base + '/restore')]:
            expect(proxy.request(method, path, headers={'Origin': 'https://unrelated.example'}), 403)
        workspace = expect(proxy.patch(base, json={'owner': 'Integration reviewer', 'expected_revision': workspace['revision']})).json()
        assert workspace['title'] == title and expect(direct.get(base)).json()['owner'] == 'Integration reviewer'
        other = expect(proxy.post('/api/workspaces', json={'title': 'Isolation test'}), 201).json()
        statement = 'Include the current service continuity plan.'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as output:
            output.writestr('sources/request.md', statement)
            output.writestr('unreadable.bin', b'unsupported')
        results = expect(proxy.post(base + '/documents', files={'files': ('bundle.zip', archive.getvalue())})).json()['results']
        assert [item['status'] for item in results] == ['parsed', 'unsupported']
        file_id = results[0]['document_id']
        duplicate = expect(proxy.post(base + '/documents', files={'files': ('duplicate.md', statement)})).json()['results'][0]
        assert duplicate['status'] == 'duplicate' and duplicate['document_id'] == file_id
        original = f'/documents/{file_id}/original'
        assert expect(proxy.get(base + original)).text == statement
        expect(direct.get(f"/api/workspaces/{other['id']}{original}"), 404)
        blocks = expect(proxy.get(f'{base}/documents/{file_id}/blocks?limit=1')).json()
        assert blocks['total'] == 1
        block_id = blocks['items'][0]['id']
        assert expect(proxy.get(f'{base}/evidence/{block_id}')).json()['text'] == statement
        requirement = {
            'type': 'requirement', 'category': 'service', 'statement': statement,
            'mandatory': 'yes', 'rationale': 'Verified on the original request.',
            'evidence': [{'block_id': block_id, 'quote': 'Unmatched quotation'}],
        }
        expect(proxy.post(base + '/requirements', json=requirement), 422)
        requirement['evidence'][0]['quote'] = statement
        record = expect(proxy.post(base + '/requirements', json=requirement)).json()
        review = {'expected_revision': 1, 'review': 'accepted', 'rationale': 'Reviewed source.'}
        requirement_path = f"{base}/requirements/{record['id']}"
        expect(proxy.patch(requirement_path, json=review))
        expect(proxy.patch(requirement_path, json=review), 409)
        assert expect(proxy.get(base + '/validation')).json()['blocking_count'] > 0
        for fmt, magic in {'xlsx': b'PK', 'docx': b'PK', 'pdf': b'%PDF', 'json': b'{', 'zip': b'PK'}.items():
            result = expect(proxy.get(f'{base}/export/{fmt}'))
            assert result.content.startswith(magic) and result.headers['x-content-type-options'] == 'nosniff'
            if fmt == 'json':
                assert result.json()['requirements'][0]['evidence'][0]['quote'] == statement
            if fmt == 'zip':
                with zipfile.ZipFile(io.BytesIO(result.content)) as package:
                    assert set(package.namelist()) == {'compliance.xlsx', 'responses.docx', 'metadata.json', 'compliance.pdf'}
        audit = expect(proxy.get(base + '/audit')).json()
        assert sum(event['action'] == 'pilot_export' for event in audit) == 5
        removed = expect(proxy.delete(base, params={'expected_revision': workspace['revision']})).json()
        expect(direct.get(base), 404)
        expect(proxy.get(base + original), 404)
        assert workspace['id'] not in {row['id'] for row in expect(proxy.get('/api/workspaces')).json()}
        assert workspace['id'] in {row['id'] for row in expect(proxy.get('/api/workspaces', params={'deleted': 'true'})).json()}
        restored = expect(proxy.post(base + '/restore', params={'expected_revision': removed['revision']})).json()
        assert restored['id'] == workspace['id'] and restored['deleted_at'] is None
        assert expect(proxy.get(base + original)).text == statement
        assert expect(proxy.get(base + '/requirements')).json()[0]['review'] == 'accepted'
        print('Live HTTP integration passed: workspace create, read, edit, trash and restore, authentication, origin guard, isolation, ZIP ingestion, exact evidence, revision checks, five export formats and audit.')


if __name__ == '__main__':
    main()
