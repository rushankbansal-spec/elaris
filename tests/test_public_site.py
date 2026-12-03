import os
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from fastapi.testclient import TestClient
import app as site


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.ids, self.images = [], [], []
    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if 'id' in d:
            self.ids.append(d['id'])
        if tag == 'a' and 'href' in d:
            self.links.append(d['href'])
        if tag == 'img':
            self.images.append(d)


class PublicSiteTests(unittest.TestCase):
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
    def test_public_pages_links_images_and_ids(self):
        paths = ['/', '/water', '/quality', '/company', '/owner', '/business', '/dealership', '/contact', '/faq', '/privacy', '/terms', '/login', '/signup']
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                markup = Markup(); markup.feed(response.text)
                self.assertEqual(len(markup.ids), len(set(markup.ids)))
                for image in markup.images:
                    self.assertIn('alt', image)
                    self.assertEqual(self.client.get(image['src']).status_code, 200)
                for link in markup.links:
                    parsed = urlsplit(link)
                    if not parsed.scheme and parsed.path.startswith('/'):
                        self.assertEqual(self.client.get(link, follow_redirects=False).status_code, 200, link)
    def test_products_and_no_javascript_fallback(self):
        body = self.client.get('/').text
        for size in ['200', '500', 'litre']:
            self.assertIn(size, body)
        self.assertIn('Premium water', self.client.get('/water').text)
        response = self.client.post('/contact', data={'name': 'Example'})
        self.assertEqual(response.status_code, 503)
        self.assertIn('No message was sent', response.text)
    def test_seo_waits_for_configured_origin(self):
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL': ''}):
            self.assertIn('noindex', self.client.get('/').text)
            self.assertIn('Disallow: /', self.client.get('/robots.txt').text)
            self.assertEqual(self.client.get('/sitemap.xml').status_code, 503)
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL': 'https://example.com'}):
            self.assertIn('href="https://example.com/water"', self.client.get('/water').text)
            self.assertIn('https://example.com/water', self.client.get('/sitemap.xml').text)
            self.assertIn('noindex', self.client.get('/login').text)
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL': 'https://example.com/path'}):
            self.assertEqual(self.client.get('/sitemap.xml').status_code, 503)

if __name__ == '__main__':
    unittest.main()
