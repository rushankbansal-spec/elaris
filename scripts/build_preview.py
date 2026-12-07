"""Build a self-contained, non-transactional HTML preview of the current site.

Run with the project's Python environment:
    python scripts/build_preview.py --output path/to/ELARIS_Website_Preview.html

The exported file embeds styles, JavaScript and images. It does not export local
databases or environment settings; account and enquiry forms are visibly disabled.
"""
from __future__ import annotations

import argparse
import base64
import html
import mimetypes
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app as site  # noqa: E402


PAGE_TEMPLATES = {
    'home': 'home', 'water': 'water', 'quality': 'quality', 'company': 'company',
    'owner': 'owner', 'business': 'business', 'industries': 'industries',
    'contact': 'contact', 'faq': 'faq',
    'privacy': 'privacy', 'terms': 'terms', 'login': 'login', 'signup': 'signup',
}
URL_PAGES = {('/' if name == 'home' else '/' + name): name for name in PAGE_TEMPLATES}
URL_PAGES.update({'/partner': 'partner', '/bulk-supply': 'bulk-supply'})


def collect_pages() -> dict[str, str]:
    pages = {key: site.render(template, None) for key, template in PAGE_TEMPLATES.items()}
    pages['partner'] = site.render('partner', None)
    pages['bulk-supply'] = site.render('bulk_supply', None)
    for slug, product in site.WATER_PRODUCTS.items():
        size = product['size']
        pages['product-' + slug] = site.render(
            'water_product', None, product_size=site.field(size),
            product_case=site.field(product['case']), product_image=site.field(product['image']),
            product_intro=site.field(product['intro']),
            product_enquiry=site.field('/contact?product=' + quote(size)))
    return pages


def preview_link(match: re.Match) -> str:
    raw = html.unescape(match.group(1))
    parts = urlsplit(raw)
    if parts.path.startswith('/water/') and parts.path[7:] in site.WATER_PRODUCTS:
        page = 'product-' + parts.path[7:]
    else:
        page = URL_PAGES.get(parts.path)
    if not page:
        raise ValueError('Unmapped site link: ' + raw)
    target = '#page=' + page
    if parts.fragment:
        target += '&section=' + quote(parts.fragment)
    product = parse_qs(parts.query).get('product', [''])[0]
    if product:
        target += '&product=' + quote(product)
    return 'href="' + html.escape(target, quote=True) + '"'


def disable_forms(content: str) -> str:
    pattern = r'(<form\b[^>]*method="post"[^>]*>)'
    content, count = re.subn(pattern, r'\1<p class="preview-form-note" role="status">'
        'Preview only: this form cannot send or save information in this HTML file.'
        r'</p><fieldset class="preview-form-fields" disabled>', content, flags=re.I)
    if count != 1:
        raise ValueError('Expected exactly one form in a form page')
    content = content.replace('</form>', '</fieldset></form>')
    return re.sub(r'(<button\b[^>]*type="submit")(?![^>]*\bdisabled\b)',
                  r'\1 disabled', content, flags=re.I)


def build(output: Path) -> tuple[int, int]:
    pages = collect_pages()
    home = pages['home']
    header = re.search(r'(<a class="skip-link".*?</header>)', home, re.S)
    footer = re.search(r'(<footer\b.*?</footer>)', home, re.S)
    if not header or not footer:
        raise ValueError('Current home template is missing its header or footer')

    templates = []
    for name, source in pages.items():
        main = re.search(r'<main id="main">(.*?)</main>', source, re.S)
        if not main:
            raise ValueError('Missing main content: ' + name)
        content = main.group(1)
        if name in {'login', 'signup'}:
            content = disable_forms(content)
        templates.append('<template id="preview-' + html.escape(name, quote=True) + '">'
                         + content + '</template>')
    body = header.group(1) + '<main id="main"></main>' + footer.group(1) + ''.join(templates)
    body = re.sub(r'href="(/[^\"]*)"', preview_link, body)

    assets: dict[str, str] = {}
    def embed(path: str) -> str:
        path = path.split('?', 1)[0]
        if path not in assets:
            asset = ROOT / path.lstrip('/')
            if not asset.is_file() or not asset.resolve().is_relative_to((ROOT / 'assets').resolve()):
                raise ValueError('Missing or invalid asset: ' + path)
            mime = mimetypes.guess_type(asset.name)[0] or 'application/octet-stream'
            assets[path] = 'data:' + mime + ';base64,' + base64.b64encode(asset.read_bytes()).decode('ascii')
        return assets[path]

    body = re.sub(r'src="(/assets/[^\"]+)"', lambda m: 'src="' + embed(m.group(1)) + '"', body)
    css = (ROOT / 'assets' / 'styles.css').read_text(encoding='utf-8')
    css = re.sub(r'url\(([^)]*?/assets/[^)]*)\)',
                 lambda m: 'url("' + embed(m.group(1).strip(' "\'')) + '")', css)
    script = (ROOT / 'assets' / 'site.js').read_text(encoding='utf-8')
    if '</script' in script.lower() or '</style' in css.lower():
        raise ValueError('Unexpected closing tag in source assets')

    preview_css = '''
.preview-banner{background:#e8f1f5;color:#172536;text-align:center;padding:10px 16px;font:600 13px/1.4 system-ui,sans-serif}
.preview-form-note{padding:12px;background:#edf5f8;border-left:4px solid #52728a;color:#172536;font-size:14px}
.preview-form-fields{border:0;margin:0;padding:0;min-width:0}.preview-form-fields button[disabled]{opacity:.55;cursor:not-allowed}
'''
    router = r'''
(()=>{
  const main=document.querySelector('#main');
  function scrollToSection(section){
    const target=document.getElementById(section);
    if(target&&main.contains(target)){
      requestAnimationFrame(()=>target.scrollIntoView());
    }
  }
  function showPage(){
    const params=new URLSearchParams(location.hash.startsWith('#page=')?location.hash.slice(1):'');
    const name=params.get('page')||'home';
    const legacyDistribution=name==='dealership';
    const template=document.getElementById('preview-'+(legacyDistribution?'home':name))||document.getElementById('preview-home');
    main.replaceChildren(template.content.cloneNode(true));
    document.title=(main.querySelector('h1')?.textContent?.trim()||'ELARIS')+' | ELARIS preview';
    const nav=document.querySelector('#main-nav'),menu=document.querySelector('.menu-toggle');
    if(nav)nav.classList.remove('is-open'); if(menu)menu.setAttribute('aria-expanded','false');
    const section=legacyDistribution?'distribution':params.get('section');
    if(section)scrollToSection(section);
    else window.scrollTo(0,0);
  }
  document.addEventListener('submit',event=>{if(main.contains(event.target))event.preventDefault();},true);
  document.addEventListener('click',event=>{
    const link=event.target.closest('a');
    if(!link)return;
    if(link.getAttribute('href')===location.hash&&location.hash==='#page=home&section=distribution'){
      event.preventDefault();
      scrollToSection('distribution');
    }
  },true);
  window.addEventListener('hashchange',()=>{if(!location.hash||location.hash.startsWith('#page='))showPage();});
  showPage();
})();
'''
    document = ('<!doctype html><html lang="en" data-preview-router="hash"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex, nofollow"><title>ELARIS Website Preview</title><style>'
        + css + preview_css + '</style></head><body><div class="preview-banner">Website preview · '
        'Enquiry forms and sign-in require the running website.</div>' + body + '<script>' + router
        + '</script><script>' + script + '</script></body></html>')
    if re.search(r'(?:src|href)="/assets/', document) or re.search(r'url\(["\']?/assets/', document):
        raise ValueError('A local asset was not embedded')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding='utf-8')
    return len(pages), len(assets)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='Destination HTML file')
    args = parser.parse_args()
    pages, assets = build(args.output)
    print(f'Created {args.output} with {pages} pages and {assets} embedded assets.')


if __name__ == '__main__':
    main()
