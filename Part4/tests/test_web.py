"""HTTP routes, role checks and output escaping."""
import io
import re

import pytest

import services
import web
from conftest import SEVERE


@pytest.fixture
def client():
    web.app.testing = True
    return web.app.test_client()


def as_role(client, role):
    assert client.post('/role', data={'role': role, 'next': '/worklist'}).status_code == 303


def test_full_workflow_over_http(client, form):
    r = client.post('/quotes', data={**form, 'first': '<b>Alex</b>', 'document': (io.BytesIO(SEVERE), 'q.txt')}, content_type='multipart/form-data')
    assert r.status_code == 303
    url = r.headers['Location']
    page = client.get(url).get_data(as_text=True)
    assert 'Quoted' in page and '&lt;b&gt;Alex' in page and '<b>Alex' not in page and '$1,000.00' in page
    assert client.post(url + '/approve', data={'ratingclass': 'Standard', 'reason': 'as customer'}).status_code == 403
    as_role(client, 'underwriter')
    number = re.search(r'<title>(\S+)</title>', page).group(1)
    assert number in client.get('/worklist').get_data(as_text=True)
    assert client.post(url + '/approve', data={'ratingclass': 'Standard', 'reason': 'Standard terms'}).status_code == 303
    assert client.post(url + '/pay').status_code == 403
    as_role(client, 'customer')
    assert client.post(url + '/pay').status_code == 303
    assert 'InForce' in client.get(url).get_data(as_text=True)
    as_role(client, 'steward')
    assert client.post(url + '/outcome', data={'claim': 'yes'}).status_code == 303
    assert client.post(url + '/outcome', data={'claim': 'yes'}).status_code == 400


def test_pages_and_errors(client):
    for path in ('/', '/worklist', '/catalog', '/models'):
        assert client.get(path).status_code == 200
    assert client.get('/contracts/99999999').status_code == 400
    assert client.get('/nothing').status_code == 404
    assert client.post('/quotes', data={}).status_code == 400
    assert client.post('/role', data={'role': 'customer', 'next': '//evil.example'}).headers['Location'] == '/'


def test_catalog_needs_actuary(client):
    pid = services.plans()[0].productid
    assert client.post(f'/catalog/{pid}/rate', data={'rate': '21', 'reason': 'not allowed'}).status_code == 403
    as_role(client, 'actuary')
    assert client.post(f'/catalog/{pid}/rate', data={'rate': 'abc', 'reason': 'not a number'}).status_code == 400
