import os
import re
import sqlite3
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
    def sign_in(self):
        with site.connect() as db:
            user = db.execute(
                "INSERT INTO users(name,email,email_verified,role,created_at) VALUES(?,?,1,'customer',0)",
                ('Buyer', 'buyer@example.com'),
            ).lastrowid
        response = site.Response()
        site.new_session(response, user)
        session_cookie = response.headers['set-cookie'].split(';', 1)[0]
        self.client.cookies.set(site.COOKIE_NAME, session_cookie.split('=', 1)[1])

    def test_all_enquiry_forms_require_an_authenticated_session(self):
        auth_page = self.client.get('/login')
        csrf = re.search(r'name="csrf" value="([^"]+)"', auth_page.text).group(1)
        for path in ('/contact', '/contact?product=500+ml', '/partner', '/bulk-supply'):
            with self.subTest(path=path):
                page = self.client.get(path)
                self.assertIn('Sign in to make an enquiry.', page.text)
                self.assertNotIn('name="submission_id"', page.text)
                response = self.client.post(path, data={'csrf': csrf, 'submission_id': 'x' * 24})
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get('/account/enquiry-access').status_code, 401)
        with site.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM public_enquiries').fetchone()[0], 0)
        self.sign_in()
        self.assertEqual(self.client.get('/account/enquiry-access').status_code, 204)

    def test_whatsapp_icon_opens_the_sign_in_page_directly(self):
        self.assertIn('class="floating-whatsapp" href="/login"', self.client.get('/').text)
        self.sign_in()
        self.assertIn('class="floating-whatsapp" href="/login"', self.client.get('/').text)
        response = self.client.get('/whatsapp-enquiry', follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers['location'], '/login')

    def test_public_pages_links_images_and_ids(self):
        paths = ['/', '/water', '/quality', '/company', '/owner', '/business', '/industries', '/partner', '/bulk-supply', '/contact', '/faq', '/privacy', '/terms', '/login', '/signup']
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
    def test_distribution_links_open_the_homepage_section(self):
        for path in ('/', '/company', '/partner'):
            with self.subTest(path=path):
                self.assertIn('<a href="/#distribution">Distribution</a>', self.client.get(path).text)
        response = self.client.get('/dealership', follow_redirects=False)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers['location'], '/#distribution')
        home = self.client.get('/').text
        self.assertEqual(home.count('id="distribution"'), 1)
        self.assertIn('State distributors', home)
        self.assertIn('Hospitality &amp; institutional supply', home)

    def test_products_and_no_javascript_fallback(self):
        self.sign_in()
        body = self.client.get('/').text
        for size in ['200', '500', 'litre']:
            self.assertIn(size, body)
        self.assertIn('Packaged drinking water', self.client.get('/water').text)
        self.assertIn('500 ml', self.client.get('/contact?product=500%20ml').text)

    def test_homepage_footer_is_consistent_on_other_pages(self):
        paths=['/', '/water', '/water/200ml', '/water/500ml', '/water/1l', '/quality',
               '/company', '/owner', '/business', '/industries', '/partner', '/bulk-supply', '/contact', '/faq',
               '/privacy', '/terms', '/login', '/signup', '/auth/otp?channel=email', '/missing-page']
        home=self.client.get('/').text
        footer=re.search(r'<footer\b.*?</footer>',home,re.S).group()
        self.assertIn('el-home-footer',footer)
        stylesheets = re.findall(r'<link rel="stylesheet" href="([^"]+)"', home)
        self.assertEqual(len(stylesheets), 1)
        self.assertTrue(stylesheets[0].startswith('/assets/styles.css'))
        for path in paths:
            with self.subTest(path=path):
                response=self.client.get(path)
                self.assertEqual(re.findall(r'<footer\b.*?</footer>', response.text, re.S), [footer])
                self.assertEqual(re.findall(r'<link rel="stylesheet" href="([^"]+)"', response.text), stylesheets)

    def test_director_wording_and_footer_only_location(self):
        paths=['/', '/water', '/water/200ml', '/water/500ml', '/water/1l', '/quality',
               '/company', '/owner', '/business', '/industries', '/partner',
               '/bulk-supply', '/contact', '/faq', '/privacy', '/terms', '/login', '/signup']
        for path in paths:
            with self.subTest(path=path):
                body=self.client.get(path).text
                footer=re.search(r'<footer\b.*?</footer>',body,re.S).group()
                outside=body.replace(footer,'')
                self.assertNotRegex(outside, r'(?i)\b(?:gujarat|gujrat|india|indian|leadership)\b')
                self.assertNotRegex(footer, r'(?i)\bleadership\b')
                self.assertIn('GUJARAT-389350, INDIA',footer)
                self.assertIn('<h2>Director</h2>',footer)

    def test_product_detail_pages_and_enquiry_links(self):
        self.sign_in()
        listing=self.client.get('/water').text
        for slug,size,case in [('200ml','200 ml','48 bottles'),('500ml','500 ml','24 bottles'),('1l','1 litre','12 bottles')]:
            with self.subTest(size=size):
                self.assertIn('href="/water/' + slug + '"',listing)
                response=self.client.get('/water/' + slug)
                self.assertEqual(response.status_code,200)
                self.assertIn('ELARIS ' + size + ' packaged drinking water',response.text)
                self.assertIn('Case of ' + case,response.text)
                self.assertIn('₹240',response.text)
                self.assertNotIn('name="quantity"',response.text)
                contact=re.search(r'href="(/contact\?product=[^"]+)"',response.text).group(1)
                self.assertIn(size + ' water',self.client.get(contact).text)
        self.assertEqual(self.client.get('/water/2l').status_code,404)

    def test_distribution_and_bulk_forms_store_separately_and_validate(self):
        self.sign_in()
        forms=[('/partner','distribution',{'name':'Buyer','company':'Example','phone':'+91 99999 12345',
            'email':'buyer@example.com','city':'Halol','state':'Gujarat','pin':'389350','business_type':'Wholesale',
            'category':'City Distributorship','network':'20 retailers','territories':'Panchmahal'}),
            ('/bulk-supply','bulk',{'name':'Buyer','company':'Example','phone':'+91 99999 12345',
            'email':'buyer@example.com','city':'Halol','pin':'389350','business_type':'Hotel',
            'product':'500 ml - case of 24','quantity':'10 cases','frequency':'Monthly'})]
        for path,kind,values in forms:
            with self.subTest(kind=kind):
                page=self.client.get(path)
                self.assertIn('inputmode="numeric" autocomplete="postal-code" pattern="[0-9]{6}"', page.text)
                self.assertIn('inputmode="tel" autocomplete="tel"', page.text)
                values={**values,'csrf':re.search(r'name="csrf" value="([^"]+)"',page.text).group(1),
                    'submission_id':re.search(r'name="submission_id" value="([^"]+)"',page.text).group(1)}
                self.assertEqual(self.client.post(path,data={**values,'csrf':'wrong'}).status_code,403)
                self.assertEqual(self.client.post(path,data={**values,'pin':'bad'}).status_code,400)
                if kind == 'distribution':
                    invalid=self.client.post(path,data={**values,'category':'Not an offered category','network':'<script>bad</script>'})
                    self.assertEqual(invalid.status_code,400)
                    self.assertNotIn('<script>bad</script>',invalid.text)
                    self.assertIn('&lt;script&gt;bad&lt;/script&gt;',invalid.text)
                with patch.object(site,'notify_public_enquiry') as notify:
                    response=self.client.post(path,data=values)
                    self.assertEqual(response.status_code,200)
                    reference=re.search(r'EL-[0-9A-F]{12}',response.text).group()
                    self.assertIn(reference,self.client.post(path,data=values).text)
                    notify.assert_called_once_with(reference)
                with site.connect() as db:
                    row=db.execute('SELECT enquiry_type,message FROM public_enquiries WHERE reference=?',(reference,)).fetchone()
                    self.assertEqual(row['enquiry_type'],kind)
                    self.assertIn('389350',row['message'])
        admin={'csrf':'valid','role':'admin','name':'Admin','email':'admin@example.com'}
        self.assertIn('Distribution enquiry',site.dashboard_content(admin,public_type='distribution'))
        self.assertNotIn('Bulk supply enquiry',site.dashboard_content(admin,public_type='distribution'))
        self.assertIn('Bulk supply enquiry',site.dashboard_content(admin,public_type='bulk'))
        self.assertNotIn('Distribution enquiry',site.dashboard_content(admin,public_type='bulk'))

    def test_public_enquiry_validation_storage_and_replay(self):
        self.sign_in()
        page = self.client.get('/contact')
        def hidden(name):
            return re.search(r'name="' + name + r'" value="([^"]+)"', page.text).group(1)
        values = {'csrf': hidden('csrf'), 'submission_id': hidden('submission_id'),
                  'name': 'Test buyer', 'email': 'buyer@example.com', 'company': 'Example',
                  'message': '<script>test</script>', 'website': ''}
        invalid = self.client.post('/contact', data={**values, 'email': 'invalid'})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.post('/contact', data={**values, 'csrf': 'bad'}).status_code, 403)
        response = self.client.post('/contact', data=values)
        self.assertEqual(response.status_code, 200)
        reference = re.search(r'EL-[0-9A-F]{12}', response.text).group()
        replay = self.client.post('/contact', data=values)
        self.assertIn(reference, replay.text)
        with site.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM public_enquiries').fetchone()[0], 1)
        html = site.dashboard_content({'csrf': 'x', 'role': 'admin', 'name': 'Admin', 'email': 'a@example.com'})
        self.assertIn(reference, html)
        self.assertIn('&lt;script&gt;test&lt;/script&gt;', html)
        self.assertNotIn('<script>test</script>', html)

    def test_edited_contact_resubmission_is_not_silently_discarded(self):
        self.sign_in()
        page=self.client.get('/contact')
        values={'csrf':re.search(r'name="csrf" value="([^"]+)"',page.text).group(1),
                'submission_id':re.search(r'name="submission_id" value="([^"]+)"',page.text).group(1),
                'name':'Buyer','email':'buyer@example.com','message':'Original requirements'}
        self.assertEqual(self.client.post('/contact',data=values).status_code,200)
        values['message']='Updated requirements'
        edited=self.client.post('/contact',data=values)
        self.assertEqual(edited.status_code,409)
        self.assertIn('Updated requirements',edited.text)
        self.assertIn('earlier enquiry was already recorded',edited.text)
        values['submission_id']=re.search(r'name="submission_id" value="([^"]+)"',edited.text).group(1)
        self.assertEqual(self.client.post('/contact',data=values).status_code,200)
        with site.connect() as db:
            self.assertEqual([row['message'] for row in db.execute('SELECT message FROM public_enquiries ORDER BY id')],
                             ['Original requirements','Updated requirements'])

    def test_edited_distribution_resubmission_preserves_fields(self):
        self.sign_in()
        page=self.client.get('/partner')
        values={'csrf':re.search(r'name="csrf" value="([^"]+)"',page.text).group(1),
            'submission_id':re.search(r'name="submission_id" value="([^"]+)"',page.text).group(1),
            'name':'Buyer','company':'Example','phone':'+91 99999 12345','email':'buyer@example.com',
            'city':'Halol','state':'Gujarat','pin':'389350','business_type':'Wholesale',
            'category':'City Distributorship','network':'Original network'}
        self.assertEqual(self.client.post('/partner',data=values).status_code,200)
        values['network']='Updated network'
        edited=self.client.post('/partner',data=values)
        self.assertEqual(edited.status_code,409)
        self.assertIn('Updated network',edited.text)
        values['submission_id']=re.search(r'name="submission_id" value="([^"]+)"',edited.text).group(1)
        self.assertEqual(self.client.post('/partner',data=values).status_code,200)
        with site.connect() as db:
            rows=db.execute('SELECT message FROM public_enquiries ORDER BY id').fetchall()
            self.assertEqual(len(rows),2)
            self.assertIn('Original network',rows[0]['message'])
            self.assertIn('Updated network',rows[1]['message'])

    def test_contact_storage_failure_does_not_report_success(self):
        self.sign_in()
        page = self.client.get('/contact')
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        submission_id = re.search(r'name="submission_id" value="([^"]+)"', page.text).group(1)
        with patch.object(site, 'store_public_enquiry', side_effect=sqlite3.OperationalError('disk error')):
            response = self.client.post('/contact', data={'csrf': csrf, 'submission_id': submission_id,
                'name': 'Buyer', 'email': 'buyer@example.com', 'message': 'Please contact me.'})
        self.assertEqual(response.status_code, 503)
        self.assertIn('could not be recorded', response.text)

    def test_public_enquiry_rate_limit(self):
        self.sign_in()
        for index in range(6):
            page = self.client.get('/contact')
            csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
            submission_id = re.search(r'name="submission_id" value="([^"]+)"', page.text).group(1)
            response = self.client.post('/contact', data={'csrf': csrf, 'submission_id': submission_id,
                'name': 'Buyer', 'email': 'buyer@example.com', 'message': 'Please contact me.'})
            self.assertEqual(response.status_code, 200 if index < 5 else 429)

    def test_admin_public_enquiries_search_pagination_and_status_authorization(self):
        with site.connect() as db:
            for i in range(23):
                db.execute('INSERT INTO public_enquiries(reference,submission_hash,session_hash,name,email,company,message,created_at) VALUES(?,?,?,?,?,?,?,?)',
                    (f'EL-{i:012X}', f'hash{i}', 'session', f'Buyer {i}', f'buyer{i}@example.com', 'Example', 'Water', i))
        admin={'csrf':'valid','role':'admin','name':'Admin','email':'admin@example.com'}
        page1=site.dashboard_content(admin)
        page2=site.dashboard_content(admin,2)
        self.assertIn('Page 1 of 2',page1)
        self.assertEqual(page1.count('Email alerts not configured'),20)
        self.assertEqual(page2.count('Email alerts not configured'),3)
        self.assertIn('Buyer 3',site.dashboard_content(admin,1,'buyer3@example.com'))
        self.assertNotIn('Buyer 4',site.dashboard_content(admin,1,'buyer3@example.com'))
        with patch.object(site,'current_session',return_value={**admin,'role':'customer'}):
            self.assertEqual(self.client.post('/dashboard/public-enquiries/1/status',data={'csrf':'valid','status':'completed'}).status_code,403)
        with patch.object(site,'current_session',return_value=admin):
            self.assertEqual(self.client.post('/dashboard/public-enquiries/1/status',data={'csrf':'bad','status':'completed'}).status_code,403)
            response=self.client.post('/dashboard/public-enquiries/1/status',data={'csrf':'valid','status':'completed'},follow_redirects=False)
            self.assertEqual(response.status_code,303)
        with site.connect() as db:
            self.assertEqual(db.execute('SELECT status FROM public_enquiries WHERE id=1').fetchone()[0],'completed')

    def test_email_alert_is_optional_and_replay_does_not_resend(self):
        self.sign_in()
        page=self.client.get('/contact')
        values={'csrf':re.search(r'name="csrf" value="([^"]+)"',page.text).group(1),
                'submission_id':re.search(r'name="submission_id" value="([^"]+)"',page.text).group(1),
                'name':'Buyer','email':'buyer@example.com','message':'Interested in water'}
        with patch.object(site,'notify_public_enquiry') as notify:
            self.assertEqual(self.client.post('/contact',data=values).status_code,200)
            self.assertEqual(self.client.post('/contact',data=values).status_code,200)
            notify.assert_called_once()

    def test_configured_email_alert_uses_tls_and_records_result(self):
        with site.connect() as db:
            db.execute("INSERT INTO public_enquiries(reference,submission_hash,session_hash,name,email,message,created_at) VALUES('EL-TEST','hash','session','Buyer','buyer@example.com','Water',0)")
        settings={'ELARIS_NOTIFY_SMTP_HOST':'smtp.example.com','ELARIS_NOTIFY_SMTP_PORT':'587',
                  'ELARIS_NOTIFY_SMTP_USER':'user','ELARIS_NOTIFY_SMTP_PASSWORD':'password',
                  'ELARIS_NOTIFY_FROM':'sender@example.com','ELARIS_NOTIFY_TO':'staff@example.com'}
        with patch.dict(os.environ,settings), patch.object(site.smtplib,'SMTP') as smtp:
            site.notify_public_enquiry('EL-TEST')
            connection=smtp.return_value
            connection.starttls.assert_called_once()
            connection.login.assert_called_once_with('user','password')
            connection.send_message.assert_called_once()
            sent=connection.send_message.call_args.args[0]
            self.assertIn('buyer@example.com',sent.as_string())
            self.assertIn('Water',sent.get_content())
        with site.connect() as db:
            self.assertEqual(db.execute("SELECT notification_status FROM public_enquiries WHERE reference='EL-TEST'").fetchone()[0],'sent')

    def test_old_public_enquiries_are_preserved_when_upgrading(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir,old_path=site.DATA_DIR,site.DB_PATH
            site.DATA_DIR,site.DB_PATH=Path(tmp),Path(tmp)/'legacy.sqlite3'
            try:
                db=sqlite3.connect(site.DB_PATH)
                try:
                    db.execute("CREATE TABLE public_enquiries (id INTEGER PRIMARY KEY, reference TEXT NOT NULL UNIQUE, submission_hash TEXT NOT NULL UNIQUE, session_hash TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL, company TEXT NOT NULL DEFAULT '', message TEXT NOT NULL, created_at INTEGER NOT NULL)")
                    db.execute("INSERT INTO public_enquiries(reference,submission_hash,session_hash,name,email,message,created_at) VALUES('EL-OLD','hash','session','Buyer','buyer@example.com','Keep me',0)")
                    db.commit()
                finally:
                    db.close()
                site.init_db()
                with site.connect() as db:
                    row=db.execute("SELECT message,status,notification_status,enquiry_type FROM public_enquiries WHERE reference='EL-OLD'").fetchone()
                    self.assertEqual(tuple(row),('Keep me','new','not_configured','general'))
            finally:
                site.DATA_DIR,site.DB_PATH=old_dir,old_path
    def test_seo_waits_for_configured_origin(self):
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL': ''}):
            self.assertIn('noindex', self.client.get('/').text)
            self.assertIn('Disallow: /', self.client.get('/robots.txt').text)
            self.assertEqual(self.client.get('/sitemap.xml').status_code, 503)
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL': 'https://example.com'}):
            self.assertIn('href="https://example.com/water"', self.client.get('/water').text)
            sitemap = self.client.get('/sitemap.xml').text
            self.assertIn('https://example.com/water', sitemap)
            self.assertNotIn('/dealership', sitemap)
            self.assertIn('noindex', self.client.get('/login').text)
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL': 'https://example.com/path'}):
            self.assertEqual(self.client.get('/sitemap.xml').status_code, 503)

    def test_favicon_and_not_found(self):
        icon = self.client.get('/favicon.ico')
        self.assertEqual(icon.status_code, 200)
        self.assertEqual(icon.headers['content-type'], 'image/webp')
        missing = self.client.get('/missing-page')
        self.assertEqual(missing.status_code, 404)
        self.assertIn('Page not found', missing.text)
        self.assertIn('noindex', missing.text)

if __name__ == '__main__':
    unittest.main()
