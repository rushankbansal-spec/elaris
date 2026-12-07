import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import app as site


class WebsiteRatingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_dir, self.old_path = site.DATA_DIR, site.DB_PATH
        site.DATA_DIR = Path(self.tmp.name)
        site.DB_PATH = site.DATA_DIR / 'test.sqlite3'
        self.client = TestClient(site.app, base_url='http://localhost')
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        site.DATA_DIR, site.DB_PATH = self.old_dir, self.old_path
        self.tmp.cleanup()

    def rate(self, stars):
        token = self.client.get('/website-rating/token').headers['x-elaris-csrf']
        return self.client.post('/website-rating', data={'csrf': token, 'rating': str(stars)}, follow_redirects=False)

    def test_anonymous_rating_can_be_updated_without_signing_in(self):
        self.assertEqual(self.rate(5).status_code, 303)
        self.assertEqual(self.rate(3).status_code, 303)
        self.assertEqual(self.rate(7).status_code, 400)
        with site.connect() as db:
            rows = db.execute('SELECT rating FROM website_ratings_guest').fetchall()
        self.assertEqual([row['rating'] for row in rows], [3])
        admin = {'csrf': 'test', 'role': 'admin', 'name': 'Admin', 'email': 'admin@example.com'}
        summary = site.dashboard_content(admin)
        self.assertIn('Website ratings', summary)
        self.assertIn('3.0 out of 5', summary)
        self.assertIn('3 stars: 1', summary)

    def test_new_guest_ratings_are_limited_but_revisions_still_work(self):
        self.assertEqual(self.rate(4).status_code, 303)
        first_cookie = self.client.cookies.get(site.COOKIE_NAME)
        for _ in range(19):
            self.client.cookies.clear()
            self.assertEqual(self.rate(4).status_code, 303)
        self.client.cookies.clear()
        self.assertEqual(self.rate(4).status_code, 429)
        self.client.cookies.set(site.COOKIE_NAME, first_cookie)
        self.assertEqual(self.rate(2).status_code, 303)
        with site.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM website_ratings_guest').fetchone()[0], 20)

    def test_ratings_are_not_exposed_on_customer_dashboard(self):
        self.rate(4)
        with site.connect() as db:
            user_id = db.execute(
                "INSERT INTO users(name,email,email_verified,role,created_at) VALUES('Buyer','buyer@example.com',1,'customer',0)"
            ).lastrowid
        response = site.Response()
        site.new_session(response, user_id)
        self.client.cookies.set(site.COOKIE_NAME, response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1])
        self.assertNotIn('Website ratings', self.client.get('/dashboard').text)

    def test_prompt_tracks_saved_ratings_and_is_disabled_for_admins(self):
        self.assertIn('data-rating-state="guest"', self.client.get('/').text)
        self.assertEqual(self.rate(5).status_code, 303)
        self.assertIn('data-rating-state="rated-guest"', self.client.get('/water').text)
        with site.connect() as db:
            user_id = db.execute(
                "INSERT INTO users(name,email,email_verified,role,created_at) VALUES('Buyer','buyer@example.com',1,'customer',0)"
            ).lastrowid
            admin_id = db.execute(
                "INSERT INTO users(name,email,email_verified,role,created_at) VALUES('Admin','admin@example.com',1,'admin',0)"
            ).lastrowid
        response = site.Response()
        site.new_session(response, user_id)
        self.client.cookies.set(site.COOKIE_NAME, response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1])
        self.assertIn('data-rating-state="user"', self.client.get('/').text)
        self.assertEqual(self.rate(4).status_code, 303)
        self.assertIn('data-rating-state="rated-user"', self.client.get('/').text)
        # A fresh session on another device sees the same account's saved rating.
        response = site.Response()
        site.new_session(response, user_id)
        self.client.cookies.set(site.COOKIE_NAME, response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1])
        self.assertIn('data-rating-state="rated-user"', self.client.get('/').text)
        response = site.Response()
        csrf = site.new_session(response, admin_id)
        self.client.cookies.set(site.COOKIE_NAME, response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1])
        self.assertIn('data-rating-state="admin"', self.client.get('/').text)
        self.assertEqual(self.client.get('/website-rating/token').status_code, 403)
        self.assertEqual(self.client.post('/website-rating', data={'csrf': csrf, 'rating': '5'}).status_code, 403)


if __name__ == '__main__':
    unittest.main()
