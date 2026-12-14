"""Account regressions use synthetic users, an in-memory DB and temporary files."""
import base64
from datetime import datetime, timedelta, timezone
from itertools import product
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import jwt
from flask import Flask
from flask_login import LoginManager

from __init__ import db
from api.user import user_api
from model.persona import Persona, UserPersona  # ORM relationship targets.
from model.user import User
from model import pfp


class AccountFixTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SECRET_KEY=secrets.token_urlsafe(48),
                               JWT_TOKEN_NAME='synthetic_jwt', SQLALCHEMY_DATABASE_URI='sqlite://')
        db.init_app(self.app)
        login = LoginManager(self.app)
        login.user_loader(lambda user_id: db.session.get(User, int(user_id)))
        self.app.register_blueprint(user_api)
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()
        self.password = secrets.token_urlsafe(24)
        self.user = User(name='Synthetic private name', uid='synthetic-owner', password=self.password)
        self.user.email = 'synthetic-private@example.invalid'
        db.session.add(self.user)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def test_duplicate_signup_returns_conflict_without_account_details(self):
        for route in ('/api/user', '/api/user/guest'):
            with self.subTest(route=route):
                response = self.app.test_client().post(route, json={
                    'uid': self.user.uid, 'name': 'Synthetic other name',
                    'password': secrets.token_urlsafe(24),
                })
                self.assertEqual(response.status_code, 409)
                self.assertEqual(set(response.json), {'message'})
                self.assertNotIn(self.user.email, response.get_data(as_text=True))
                self.assertNotIn(self.user.name, response.get_data(as_text=True))
                self.assertTrue(self.user.is_password(self.password))
                self.assertEqual(User.query.count(), 1)

    def test_new_signup_still_succeeds(self):
        for index, route in enumerate(('/api/user', '/api/user/guest')):
            response = self.app.test_client().post(route, json={
                'uid': f'synthetic-new-{index}', 'name': 'Synthetic new account',
                'password': secrets.token_urlsafe(24),
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['uid'], f'synthetic-new-{index}')
            self.assertNotIn('password', response.json)

    def test_logout_clears_absent_invalid_expired_and_valid_cookies(self):
        tokens = (None, 'invalid', *[
                jwt.encode({'_uid': self.user.uid, 'exp': datetime.now(timezone.utc) + timedelta(hours=hours)},
                           self.app.config['SECRET_KEY'], algorithm='HS256')
                for hours in (-1, 1)
            ])
        for production, authenticated_session, token in product((False, True), (False, True), tokens):
            with self.subTest(production=production, session=authenticated_session,
                              token_state='absent' if token is None else 'present'):
                self.app.config['IS_PRODUCTION'] = production
                client = self.app.test_client()
                if token:
                    client.set_cookie('synthetic_jwt', token)
                if authenticated_session:
                    with client.session_transaction() as session:
                        session['_user_id'] = str(self.user.id)
                        session['_fresh'] = True
                response = client.delete('/api/authenticate')
                self.assertEqual(response.status_code, 200)
                cookie = next(value for value in response.headers.getlist('Set-Cookie')
                              if value.startswith('synthetic_jwt='))
                for value in ('Max-Age=0', 'HttpOnly', 'Path=/'):
                    self.assertIn(value, cookie)
                if production:
                    for value in ('Secure', 'SameSite=None', 'Domain=opencodingsociety.com'):
                        self.assertIn(value, cookie)
                else:
                    self.assertIn('SameSite=Lax', cookie)
                    self.assertNotIn('Domain=', cookie)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                with client.session_transaction() as session:
                    self.assertNotIn('_user_id', session)

    def test_anonymous_logout_needs_no_database_lookup(self):
        with patch('api.user.User') as user:
            response = self.app.test_client().delete('/api/authenticate')
            self.assertEqual(response.status_code, 200)
            user.query.filter_by.assert_not_called()


class PicturePathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='sfi-picture-qa-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.uploads = self.root / 'uploads'
        (self.uploads / 'synthetic-owner').mkdir(parents=True)
        self.private = self.root / 'private.txt'
        self.private.write_bytes(b'Synthetic private marker')
        self.config = patch.dict(pfp.app.config, {'UPLOAD_FOLDER': str(self.uploads)})
        self.config.start()
        self.addCleanup(self.config.stop)

    def test_valid_upload_read_delete_and_missing_file(self):
        content = b'Synthetic picture bytes'
        filename = pfp.pfp_base64_upload(base64.b64encode(content), 'synthetic-owner')
        self.assertEqual(filename, 'synthetic-owner.png')
        self.assertEqual(base64.b64decode(pfp.pfp_base64_decode('synthetic-owner', filename)), content)
        self.assertTrue(pfp.pfp_file_delete('synthetic-owner', filename))
        self.assertIsNone(pfp.pfp_base64_decode('synthetic-owner', filename))
        self.assertTrue(pfp.pfp_file_delete('synthetic-owner', filename))

    def test_unsafe_uid_and_filename_never_read_write_or_delete_outside_owner(self):
        other = self.uploads / 'synthetic-other'
        other.mkdir()
        (other / 'picture.png').write_bytes(b'Synthetic other picture')
        cases = [
            ('synthetic-owner', '../../private.txt'),
            ('synthetic-owner', '../synthetic-other/picture.png'),
            ('synthetic-owner', '..\\synthetic-other\\picture.png'),
            ('synthetic-owner', str(self.private)),
            ('..', 'private.txt'), ('../synthetic-other', 'picture.png'),
            ('synthetic-owner', 'picture.png:stream'), (None, 'picture.png'),
        ]
        for uid, filename in cases:
            with self.subTest(uid=uid, filename=filename):
                self.assertIsNone(pfp.pfp_base64_decode(uid, filename))
                self.assertFalse(pfp.pfp_file_delete(uid, filename))
        for uid in ('..', '../synthetic-other', '..\\synthetic-other', str(self.root)):
            self.assertIsNone(pfp.pfp_base64_upload(base64.b64encode(b'Blocked'), uid))
        self.assertEqual(self.private.read_bytes(), b'Synthetic private marker')
        self.assertEqual((other / 'picture.png').read_bytes(), b'Synthetic other picture')

    def test_symlink_cannot_redirect_picture_access(self):
        link = self.uploads / 'synthetic-owner' / 'escape.png'
        try:
            link.symlink_to(self.private)
        except OSError:
            self.skipTest('Host does not permit creating symlinks')
        self.assertIsNone(pfp.pfp_base64_decode('synthetic-owner', link.name))
        self.assertFalse(pfp.pfp_file_delete('synthetic-owner', link.name))
        self.assertEqual(self.private.read_bytes(), b'Synthetic private marker')
