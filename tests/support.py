"""Shared helper for HTTP tests: register a student on first use, then return the session cookie header."""
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

EMAIL, PASSWORD = 'student@example.edu', 'keji-test-password'


def login(base, email=EMAIL, password=PASSWORD):
    """Return {'Cookie': 'keji_session=...'} for a registered student; 409 on register means already registered."""
    for endpoint in ('/api/auth/register', '/api/auth/login'):
        request = Request(base + endpoint, data=json.dumps({'email': email, 'password': password}).encode(),
                          headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urlopen(request, timeout=5) as response:
                if endpoint.endswith('/login'):
                    return {'Cookie': response.headers['Set-Cookie'].split(';', 1)[0]}
        except HTTPError as error:
            if error.code != 409:
                raise
    raise AssertionError('登录失败')


def current_user(base, session):
    """Return the id of the signed-in student behind a session cookie header."""
    with urlopen(Request(base + '/api/auth/me', headers=session), timeout=5) as response:
        return json.load(response)['user']['id']
