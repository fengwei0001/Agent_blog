import argparse
import json
import re
import shutil
from base64 import b64decode
from binascii import Error as Base64Error
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from html import escape
from html.parser import HTMLParser
from hashlib import sha256
from pathlib import Path
from string import Template
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent
TOPICS = {
    'engineering': '智能体工程',
    'safety': '对齐与安全',
    'evaluation': '模型评估',
    'human': '人机协作',
    'governance': '治理与规范',
    'infrastructure': '基础设施',
}
LABELS = {
    'full': '正文全译', 'excerpt': '节译', 'note': '原创导读', 'source': '仅原文',
    'abstract-full': '摘要全译', 'abstract-excerpt': '摘要节译',
    'paper-full': '论文文字全译', 'paper-excerpt': '论文节译',
}
READ_ACTIONS = {
    'full': '读全文', 'excerpt': '读节译', 'note': '读导读',
    'abstract-full': '读摘要', 'abstract-excerpt': '读摘要节译',
    'paper-full': '读论文全译', 'paper-excerpt': '读论文节译',
}
PAPER_LICENSES = {
    'cc-by-4.0': ('CC BY 4.0', 'https://creativecommons.org/licenses/by/4.0/'),
    'arxiv-distribution': ('arXiv 非独占分发许可，不授予读者转载权', 'https://arxiv.org/licenses/nonexclusive-distrib/1.0/'),
    'unconfirmed': ('本底本文字及原图的公开复用许可未确认', ''),
}
ARXIV_ID = re.compile(r'\d{4}\.\d{4,5}\Z', re.ASCII)
ARXIV_VERSIONED_ID = re.compile(r'\d{4}\.\d{4,5}v[1-9]\d*\Z', re.ASCII)
SHA256 = re.compile(r'[0-9a-f]{64}\Z')
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
ANCHOR = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.:-]*\Z')
MAILTO = re.compile(r'mailto:[a-z0-9][a-z0-9._+-]*@[a-z0-9-]+(?:\.[a-z0-9-]+)+\Z', re.IGNORECASE | re.ASCII)
RESERVED_IDS = {'top', 'reading', 'article-title', 'article-text', 'contents'}
BODY_TAGS = set('a abbr aside b blockquote br caption cite code dd del details div dl dt em figcaption figure h3 h4 h5 h6 hr i img kbd li mark ol p pre q s samp small span strong sub summary sup table tbody td tfoot th thead time tr ul var'.split())
VOID = {'br', 'hr', 'img'}
GLOBAL_ATTRIBUTES = {'aria-label', 'class', 'id', 'lang', 'role', 'title'}
TAG_ATTRIBUTES = {
    'a': {'href', 'target', 'rel'}, 'img': {'src', 'alt', 'width', 'height', 'loading', 'decoding'},
    'ol': {'start'}, 'li': {'value'}, 'details': {'open'}, 'td': {'colspan', 'rowspan'},
    'th': {'colspan', 'rowspan', 'scope'}, 'time': {'datetime'},
}
IMAGE_HOSTS = {'assets.claude.com', 'www.anthropic.com', 'cdn.sanity.io'}
PAPER_FIGURE_DIR = 'assets/paper-figures'
PAPER_IMAGE_MIME = {'.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg',
                    '.jpeg': 'image/jpeg', '.webp': 'image/webp'}
PAPER_IMAGE_LIMIT = 12 * 1024 * 1024
PNG_HEADER = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
PNG_END = b'\x00\x00\x00\x00IEND\xaeB`\x82'
SVG_PNG_DATA = 'data:image/png;base64,'
SVG_PNG_MAX_DIMENSION = 4096
SVG_NAMESPACE = '{http://www.w3.org/2000/svg}'
SVG_TAGS = {SVG_NAMESPACE + t for t in ('svg', 'g', 'defs', 'clipPath', 'rect', 'path', 'use', 'image')}
SVG_HREF = '{http://www.w3.org/1999/xlink}href'
SVG_ATTRS = set('clip-path clip-rule d data-text fill fill-opacity fill-rule height id stroke '
                'stroke-dasharray stroke-linecap stroke-linejoin stroke-miterlimit stroke-opacity '
                'stroke-width transform version viewBox width x y'.split()) | {SVG_HREF, 'href'}
SVG_REFERENCE = re.compile(r'url\(#[a-zA-Z0-9_.:-]+\)\Z')
SVG_PAINT = re.compile(r'(?:[a-zA-Z]+|#[0-9a-fA-F]{3,8}|rgb\([0-9]+(?:\.[0-9]+)?%'
                       r'(?:,\s*[0-9]+(?:\.[0-9]+)?%){2}\))\Z')
FEATURED = 'effective-context-engineering-for-ai-agents'


@dataclass(frozen=True)
class Edition:
    kind: str
    content: dict
    local: bool = False
    paper: bool = False
    paper_images: tuple[str, ...] = ()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def string(value):
    return isinstance(value, str) and bool(value.strip())


def web_url(value, schemes=('https',)):
    require(string(value) and not any(c.isspace() or ord(c) < 32 for c in value), f'非法 URL：{value!r}')
    uri = urlsplit(value)
    require(uri.scheme in schemes and uri.hostname and not uri.username and not uri.password,
            f'非法 URL：{value!r}')
    return uri


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'{path.relative_to(ROOT)}：{error}') from error


def validate_rights(rights, label, *, paper=False):
    fields = ('label', 'scope', 'source', 'attribution') if paper else ('label', 'scope', 'source')
    require(isinstance(rights, dict) and all(string(rights.get(key)) for key in fields)
            and type(rights.get('images')) is bool, f'{label}：公开授权记录不完整')
    web_url(rights['source'])


def get_catalog():
    rows = read_json(ROOT / 'catalog.json')
    require(isinstance(rows, list) and rows, 'catalog.json 必须是非空列表')
    slugs, urls = set(), set()
    for row in rows:
        require(isinstance(row, dict), '目录项必须是对象')
        slug = row.get('slug')
        require(string(slug) and SLUG.fullmatch(slug) and slug not in slugs, f'目录 slug 无效或重复：{slug!r}')
        require(string(row.get('title')) and row.get('topic') in TOPICS, f'{slug}：需有标题与有效主题')
        require(row.get('sourceKind', 'article') in ('article', 'abstract'), f'{slug}：原文类型无效')
        uri = web_url(row.get('source'))
        require(uri.netloc == 'www.anthropic.com' and uri.path.rstrip('/').rsplit('/', 1)[-1].lower() == slug
                and not uri.query and not uri.fragment and row['source'] not in urls, f'{slug}：原文 URL 无效或重复')
        slugs.add(slug)
        urls.add(row['source'])
        if 'rights' in row:
            validate_rights(row['rights'], slug)
        if 'paper' in row:
            paper = row['paper']
            require(isinstance(paper, dict), f'{slug}：论文底本记录须为对象')
            require(type(paper.get('officialPdf', False)) is bool, f'{slug}：论文底本标记无效')
            require(type(paper.get('linkOfficialPdf', True)) is bool, f'{slug}：英文 PDF 直链标记无效')
            identifier = ARXIV_ID if paper.get('officialPdf') else ARXIV_VERSIONED_ID
            require(string(paper.get('arxiv')) and identifier.fullmatch(paper['arxiv']), f'{slug}：论文版本无效')
            if 'imageArxiv' in paper:
                version = paper['imageArxiv']
                require(paper.get('officialPdf') and string(version) and ARXIV_VERSIONED_ID.fullmatch(version)
                        and version.startswith(paper['arxiv'] + 'v'), f'{slug}：论文图源必须是同题的已核对版本')
            if 'pdfSha256' in paper:
                digest = paper['pdfSha256']
                require(string(digest) and SHA256.fullmatch(digest), f'{slug}：本地 PDF 校验值无效')
            require(type(paper.get('pages')) is int and paper['pages'] > 0, f'{slug}：论文页数无效')
            require(string(paper.get('license')) and paper['license'] in PAPER_LICENSES, f'{slug}：论文许可记录无效')
            if 'rights' in paper:
                validate_rights(paper['rights'], f'{slug} 论文', paper=True)
    return rows


class BodyHTML(HTMLParser):
    """Validate editorial fragments and add original-image links to their existing markup."""

    def __init__(self, allow_images, paper_id=None, *, fixed_paper_images=False):
        super().__init__(convert_charrefs=False)
        self.allow_images = allow_images
        self.fixed_paper_images = fixed_paper_images
        self.paper_image_path = (re.compile(rf'/html/{re.escape(paper_id)}/(?:figures/)?[\w-][\w.-]*\.(?:png|jpe?g|webp|svg)\Z', re.ASCII)
                                 if paper_id and ARXIV_VERSIONED_ID.fullmatch(paper_id) else None)
        self.ids, self.refs = set(), set()
        self.chunks, self.stack = [], []
        self.paper_images = set()

    def start(self, tag, attrs):
        require(tag in BODY_TAGS, f'正文不支持 <{tag}>')
        attrs = dict(attrs)
        invalid = set(attrs) - GLOBAL_ATTRIBUTES - TAG_ATTRIBUTES.get(tag, set())
        require(not invalid, f'<{tag}> 不支持属性 {", ".join(sorted(invalid))}')
        require(all(value is not None or key == 'open' for key, value in attrs.items()), f'<{tag}> 存在空属性')
        if 'id' in attrs:
            ident = attrs['id']
            require(ANCHOR.fullmatch(ident) and ident not in self.ids, f'无效或重复锚点 #{ident}')
            self.ids.add(ident)
        if tag == 'a':
            href = attrs.get('href')
            require(string(href), '链接缺少 href')
            if href.startswith('#'):
                self.refs.add(unquote(href[1:]))
            elif href.lower().startswith('mailto:'):
                require(MAILTO.fullmatch(href), '邮件链接仅支持一个收件地址，不允许附带参数')
            else:
                web_url(href, ('https', 'http'))
            if 'target' in attrs:
                require(attrs['target'] == '_blank', '仅支持 target="_blank"')
                attrs['rel'] = 'noopener noreferrer'
        if tag == 'img':
            src = attrs.get('src')
            uri = web_url(src)
            require(self.allow_images, '公开版译文没有原图授权，请移除嵌入，仅保留原图链接')
            paper_figure = (self.paper_image_path is not None and uri.netloc == 'arxiv.org'
                            and not uri.query and not uri.fragment and self.paper_image_path.fullmatch(uri.path))
            if self.fixed_paper_images:
                require(paper_figure, '公开论文原图须来自已核对的固定版本')
                require('a' not in self.stack, '公开论文原图的固定版本回链由构建生成')
                self.paper_images.add(src)
                attrs['src'] = '../' + paper_figure_output(src)
            else:
                require(uri.netloc in IMAGE_HOSTS or paper_figure, '图片须来自官方域名或本篇论文的固定版本')
            require(string(attrs.get('alt')), '图片须有替代文字')
            require('figure' in self.stack, '官方原图须放在 <figure> 内')
            attrs.update(loading='lazy', decoding='async')
        if tag == 'table':
            self.chunks.append('<div class="table-scroll" tabindex="0" role="region" aria-label="可横向滚动的表格">')
        attr_text = ''.join(f' {key}' if value is None else f' {key}="{escape(value, quote=True)}"'
                            for key, value in attrs.items())
        self.chunks.append(f'<{tag}{attr_text}>')
        if tag == 'img' and 'a' not in self.stack:
            src = escape(src, quote=True)
            self.chunks.append(f'<a class="figure-original" href="{src}" target="_blank" '
                               'rel="noopener noreferrer">查看官方原图 <span aria-hidden="true">↗</span></a>')
        if tag not in VOID:
            self.stack.append(tag)

    def handle_starttag(self, tag, attrs):
        self.start(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        require(tag in VOID, f'非空标签 <{tag}> 不能自闭合')
        self.start(tag, attrs)

    def handle_endtag(self, tag):
        require(self.stack and self.stack[-1] == tag, f'多余或错位的闭合标签 </{tag}>')
        self.stack.pop()
        self.chunks.append(f'</{tag}>')
        if tag == 'table':
            self.chunks.append('</div>')

    def handle_data(self, data):
        self.chunks.append(escape(data, quote=False))

    def handle_entityref(self, name):
        self.chunks.append(f'&{name};')

    def handle_charref(self, name):
        self.chunks.append(f'&#{name};')

    def handle_decl(self, decl):
        raise ValueError(f'正文不允许声明：{decl}')

    def handle_pi(self, data):
        raise ValueError('正文不允许处理指令')

    def take(self, section_id, html):
        require(section_id not in self.ids, f'章节锚点重复：{section_id}')
        self.ids.add(section_id)
        self.chunks.clear()
        self.feed(html)
        self.close()
        require(not self.stack, f'正文存在未闭合标签：{self.stack}')
        return ''.join(self.chunks)


def read_editions(folder, rows, kind):
    source_dir = ROOT / folder
    is_paper = kind in ('paper', 'paper-translation')
    local = kind in ('draft', 'paper')
    if not local:
        require(source_dir.resolve() == source_dir, f'{folder}：公开内容目录不得通过符号链接读取')
    editions = {}
    existing = {row['slug']: row for row in rows}
    for path in sorted(source_dir.glob('*.json')):
        try:
            row = existing.get(path.stem)
            require(row is not None, '文章未登记到目录')
            paper = row.get('paper') if is_paper else None
            require(not is_paper or paper is not None, '论文译稿缺少底本记录')
            rights = (paper if is_paper else row).get('rights')
            require(local or kind == 'note' or rights is not None, '公开译文缺少对应底本的授权记录')
            if not local:
                require(not path.is_symlink() and path.is_file(), '公开内容必须是目录中的普通文件')
            data = read_json(path)
            require(isinstance(data, dict) and all(string(data.get(key)) for key in ('title', 'originalTitle', 'description')),
                    '缺少题名、英文题名或导语')
            if kind != 'draft':
                require('date' in data, '公开内容和论文稿须记录已核实的首发日期')
            if is_paper:
                require(string(data.get('coverage')), '论文译稿缺少译文范围')
            if 'date' in data:
                require(string(data['date']) and date.fromisoformat(data['date']).isoformat() == data['date'],
                        '日期需为 YYYY-MM-DD')
            if kind != 'note':
                edition = data.get('edition', 'full' if kind == 'draft' else None)
                require(edition in ('full', 'excerpt'), '译文须明确标记 edition: full 或 excerpt')
                image_version = paper.get('imageArxiv', paper['arxiv']) if paper else None
                parser = BodyHTML(local or rights['images'], image_version, fixed_paper_images=is_paper and not local)
            else:
                edition = 'note'
                require('edition' not in data, '原创导读不能标记为译文')
                parser = None
            ids = set(RESERVED_IDS)
            sections = data.get('sections')
            require(isinstance(sections, list) and sections, '文章须包含至少一个正文段落组')
            for section in sections:
                require(isinstance(section, dict), '章节应为对象')
                ident, title = section.get('id'), section.get('title')
                require(string(ident) and SLUG.fullmatch(ident) and ident not in ids and string(title),
                        f'章节 ID 或题名无效：{ident!r}')
                ids.add(ident)
                if parser is not None:
                    require('paragraphs' not in section and string(section.get('html')), f'{ident}：译文须使用静态 HTML 正文')
                    section['html'] = parser.take(ident, section['html'])
                else:
                    paragraphs = section.get('paragraphs')
                    require('html' not in section and isinstance(paragraphs, list) and paragraphs and all(string(p) for p in paragraphs),
                            f'{ident}：导读需要纯文本段落')
            if parser is not None:
                missing = parser.refs - parser.ids
                require(not missing, f'存在无目标的正文锚点：{", ".join(sorted(missing))}')
                require(not parser.ids & RESERVED_IDS, '正文锚点和页面锚点冲突')
            editions[path.stem] = Edition(edition, data, local=local, paper=is_paper,
                                          paper_images=tuple(sorted(parser.paper_images)) if parser else ())
        except (ValueError, TypeError, KeyError) as error:
            raise ValueError(f'{path.relative_to(ROOT)}：{error}') from error
    return editions


def paper_figure_output(url):
    return f'{PAPER_FIGURE_DIR}/{urlsplit(url).path.removeprefix("/html/")}'


def validate_inline_png(node, name):
    href = node.get(SVG_HREF, node.get('href', ''))
    require(len(node) == 0 and not node.text and not (SVG_HREF in node.attrib and 'href' in node.attrib)
            and node.attrib.keys() <= {'id', 'width', 'height', 'x', 'y', SVG_HREF, 'href'}
            and href.startswith(SVG_PNG_DATA), f'{name}：SVG 图像只能使用内嵌 PNG')
    encoded = href[len(SVG_PNG_DATA):].translate(str.maketrans('', '', ' \t\r\n'))
    try:
        png = b64decode(encoded, validate=True)
    except (Base64Error, ValueError) as error:
        raise ValueError(f'{name}：内嵌 PNG 编码无效') from error
    require(len(png) >= 45 and png.startswith(PNG_HEADER) and png.endswith(PNG_END)
            and all(0 < int.from_bytes(png[i:i + 4], 'big') <= SVG_PNG_MAX_DIMENSION for i in (16, 20)),
            f'{name}：内嵌 PNG 文件或尺寸无效')


def validate_figure(payload, suffix, name):
    require(0 < len(payload) <= PAPER_IMAGE_LIMIT, f'{name}：原图文件大小无效')
    if suffix == '.png':
        require(payload.startswith(PNG_HEADER), f'{name}：不是有效的 PNG 原图')
    elif suffix in ('.jpg', '.jpeg'):
        require(payload.startswith(b'\xff\xd8\xff') and payload.endswith(b'\xff\xd9'), f'{name}：不是有效的 JPEG 原图')
    elif suffix == '.webp':
        require(payload[:4] == b'RIFF' and payload[8:12] == b'WEBP'
                and int.from_bytes(payload[4:8], 'little') + 8 == len(payload), f'{name}：不是有效的 WebP 原图')
    else:
        # Same-origin SVGs must be static even when opened outside an <img>.
        text = payload.decode('utf-8')
        require(not re.search(r'<\?(?!xml\s)|<!DOCTYPE|<!ENTITY', text, re.IGNORECASE), f'{name}：SVG 含外部声明')
        try:
            root = ElementTree.fromstring(text)
        except ElementTree.ParseError as error:
            raise ValueError(f'{name}：SVG 无效') from error
        require(root.tag == SVG_NAMESPACE + 'svg', f'{name}：不是 SVG 原图')
        for node in root.iter():
            require(node.tag in SVG_TAGS and node.attrib.keys() <= SVG_ATTRS, f'{name}：SVG 含非静态元素或属性')
            if node.tag == SVG_NAMESPACE + 'image':
                validate_inline_png(node, name)
                continue
            for key, value in node.attrib.items():
                if key in (SVG_HREF, 'href'):
                    require(node.tag == SVG_NAMESPACE + 'use' and value.startswith('#') and ANCHOR.fullmatch(value[1:]),
                            f'{name}：SVG 引用了外部资源')
                elif key in ('fill', 'stroke', 'clip-path'):
                    require(SVG_PAINT.fullmatch(value) or SVG_REFERENCE.fullmatch(value),
                            f'{name}：SVG 绘图属性不是颜色或本地引用')


class NoFigureRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download_figure(url):
    suffix = Path(urlsplit(url).path).suffix
    with build_opener(NoFigureRedirect()).open(url, timeout=15) as response:
        require(response.status == 200 and response.url == url and
                response.headers.get_content_type() == PAPER_IMAGE_MIME[suffix], f'{url}：原图响应类型或地址不一致')
        payload = response.read(PAPER_IMAGE_LIMIT + 1)
    validate_figure(payload, suffix, url)
    return payload


def paper_figure_files(urls, source, *, fetch=False):
    """Only copy byte-verified figures actually referenced by licensed editions."""
    groups = {}
    for url in sorted(urls):
        version, name = urlsplit(url).path.removeprefix('/html/').split('/', 1)
        groups.setdefault(version, {})[name] = url
    files = {}
    for version, images in groups.items():
        directory = ROOT / source / version
        manifest = directory / 'manifest.json'
        require(manifest.resolve() == manifest, f'{version}：原图清单或目录不能是符号链接')
        require(fetch or manifest.is_file(), f'{version}：缺少原图清单；请先核验授权再用 --fetch-paper-figures')
        digests = read_json(manifest) if manifest.exists() else {}
        require(isinstance(digests, dict) and all(string(d) and SHA256.fullmatch(d) for d in digests.values()),
                f'{version}：原图清单校验值无效')
        missing = []
        for name, url in images.items():
            path = directory / name
            require(path.resolve() == path, f'{url}：原图不能是符号链接')
            if name not in digests:
                require(fetch, f'{url}：原图未登记；请核对原图清单')
                missing.append((name, url))
                continue
            require(path.is_file() and path.stat().st_size <= PAPER_IMAGE_LIMIT, f'{url}：原图文件缺失或过大')
            payload = path.read_bytes()
            require(sha256(payload).hexdigest() == digests[name], f'{url}：原图 SHA-256 不匹配')
            validate_figure(payload, path.suffix, url)
            files[paper_figure_output(url)] = payload
        if missing:
            with ThreadPoolExecutor(max_workers=6) as pool:
                downloaded = list(pool.map(download_figure, (url for _, url in missing)))
            for (name, url), payload in zip(missing, downloaded):
                path = directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    require(path.is_file() and path.stat().st_size == len(payload) and path.read_bytes() == payload,
                            f'{url}：未登记的原图文件与官方下载不一致')
                else:
                    with path.open('xb') as target:
                        target.write(payload)
                digests[name] = sha256(payload).hexdigest()
                files[paper_figure_output(url)] = payload
            manifest.write_text(json.dumps(digests, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    return files


def template(name):
    return Template((ROOT / 'templates' / (name + '.html')).read_text(encoding='utf-8'))


def display_kind(row, edition):
    if edition.paper:
        return f'paper-{edition.kind}'
    if row.get('sourceKind') == 'abstract' and edition.kind in ('full', 'excerpt'):
        return f'abstract-{edition.kind}'
    return edition.kind


def badge(kind):
    return f'<span class="badge badge-{kind}">{LABELS[kind]}</span>'


def day(data):
    value = data.get('date')
    return f'<time datetime="{value}">{value}</time>' if value else ''


def href_for(slug, edition):
    if edition.paper:
        return f'articles/{slug}-paper.html'
    suffix = '-guide' if edition.kind == 'note' else ''
    return f'articles/{slug}{suffix}.html'


def paper_pdf_path(slug):
    return f'paper-sources/{slug}.pdf'


def read_local_paper_pdf(slug, expected_digest):
    original = ROOT / 'drafts' / paper_pdf_path(slug)
    require(original.is_file() and not original.is_symlink(), f'{slug}：本地论文 PDF 不存在')
    payload = original.read_bytes()
    require(payload.startswith(b'%PDF-') and sha256(payload).hexdigest() == expected_digest,
            f'{slug}：本地论文 PDF 与已核对的底本不一致')
    return payload


def paper_record(row, edition):
    if not edition.paper:
        return ''
    paper = row['paper']
    ref = escape(paper['arxiv'])
    source = f'Anthropic 官网附载 PDF · 同题预印本：arXiv:{ref}' if paper.get('officialPdf') else f'arXiv:{ref}'
    license_label, license_url = PAPER_LICENSES[paper['license']]
    license_text = f'<a href="{license_url}">{license_label}</a>' if license_url else license_label
    pdf, attribution = '', ''
    if not edition.local:
        record = paper['rights']
        evidence = escape(record['source'], quote=True)
        attribution = (f'<p><strong>原文作者：</strong>{escape(record["attribution"])}</p>'
                       f'<p><strong>授权依据：</strong><a href="{evidence}">{escape(record["label"])}</a>。'
                       f'{escape(record["scope"])}</p>')
        if not paper.get('officialPdf'):
            source = f'<a href="https://arxiv.org/abs/{ref}">{source}</a>'
            if paper.get('linkOfficialPdf', True):
                pdf = (f'<a class="paper-pdf" href="https://arxiv.org/pdf/{ref}" target="_blank" '
                       'rel="noopener noreferrer">查看对应版本的英文 PDF <span aria-hidden="true">↗</span></a>')
        if edition.paper_images:
            attribution += '<p><strong>原图：</strong>按已核对的官方版本原样站内显示；每幅图下保留官方回链。</p>'
    elif 'pdfSha256' in paper:
        pdf = (f'<a class="paper-pdf" href="../{paper_pdf_path(row["slug"])}" target="_blank" '
               'rel="noopener">打开本地英文 PDF · 对照图表页码 <span aria-hidden="true">↗</span></a>')
    return (f'<aside class="paper-record" aria-label="论文底本与翻译范围">'
            f'<p><strong>英文底本：</strong>{source} · {paper["pages"]} 页</p>'
            f'<p><strong>底本许可：</strong>{license_text}</p>{attribution}'
            f'<p><strong>翻译范围：</strong>{escape(edition.content["coverage"])}</p>{pdf}</aside>')


def preview_banner(preview, *, candidate=False):
    if candidate:
        return ('<div class="preview-band"><strong>本地发布候选</strong>'
                '<span>按公开版规则生成，尚待确认；不是 GitHub Pages 当前发布内容。</span></div>')
    if not preview:
        return ''
    return ('<div class="preview-band"><strong>本机校对版</strong>'
            '<span>包含未获公开转载许可的校对稿，不是 GitHub Pages 发布内容。</span></div>')


def layout(base, title, description, content, noindex, article=False):
    root = '../' if article else './'
    nav = (f'<a href="{root}index.html#catalog">文章目录</a><a class="nav-source" href="#contents">本文目录</a>'
           if article else '<a href="#catalog">文章目录</a><a class="nav-source" '
           'href="https://github.com/fengwei0001/Agent_blog">GitHub <span aria-hidden="true">↗</span></a>')
    return base.substitute(title=escape(title), description=escape(description, quote=True),
                           robots='<meta name="robots" content="noindex, nofollow">' if noindex else '',
                           root=root, page_class='article-page' if article else 'index-page', nav=nav, content=content)


def render_row(n, row, editions):
    slug, source = row['slug'], escape(row['source'], quote=True)
    main = editions[0] if editions else None
    data = main.content if main else row
    title = escape(data['title'])
    url = href_for(slug, main) if main else source
    statuses = [display_kind(row, edition) for edition in editions]
    if statuses:
        filters = ['readable', *statuses]
        if any(kind.startswith('abstract-') for kind in statuses):
            filters.append('abstract')
        if 'abstract-excerpt' in statuses:
            filters.append('excerpt')
        if any(kind.startswith('paper-') for kind in statuses):
            filters.append('paper')
        kinds = ' '.join(filters)
        badges = ''.join(badge(kind) for kind in statuses)
    else:
        kinds = 'source'
        badges = badge(kinds)
    links = []
    for edition, status in zip(editions, statuses):
        label = READ_ACTIONS[status]
        links.append(f'<a href="{href_for(slug, edition)}" aria-label="{label}：{escape(edition.content["title"], quote=True)}">{label}</a>')
    links.append(f'<a href="{source}" aria-label="英文原文：{escape(row["title"], quote=True)}">原文 <span aria-hidden="true">↗</span></a>')
    search_terms = [slug, row['title']]
    for edition in editions:
        search_terms.extend((edition.content['title'], edition.content['originalTitle']))
    if any(edition.paper for edition in editions):
        search_terms.append(f'arXiv:{row["paper"]["arxiv"]}')
    search = ' '.join(search_terms)
    description = f'<p class="entry-description">{escape(data["description"])}</p>' if main else ''
    return (f'<li class="entry" data-topic="{row["topic"]}" data-kinds="{kinds}" data-search="{escape(search, quote=True)}">'
            f'<span class="entry-number" aria-hidden="true">{n:02d}</span><div class="entry-main">'
            f'<div class="entry-meta"><span>{TOPICS[row["topic"]]}</span>{badges}{day(data)}</div>'
            f'<h3><a href="{url}">{title}</a></h3>{description}</div>'
            f'<div class="entry-actions">{"".join(links)}</div></li>')


def render_article(page, row, edition, editions, banner):
    data, kind = edition.content, edition.kind
    status = display_kind(row, edition)
    rights = ''
    if edition.paper:
        notice = ('按英文论文底本翻译，非官网摘要；此译稿仅在本地校对版收录。' if edition.local
                  else '非官方中文译编，基于英文论文而非官网摘要。第三方材料的许可与取舍单独注明。')
    elif edition.local:
        notice = '本地校对稿，不进入公开版。'
        if kind == 'excerpt':
            notice += ' 收录范围以正文中的编者说明为准。'
    elif kind == 'note':
        notice = '本站独立中文导读，并非原文翻译；引述的研究结果以官方原文为准。'
    else:
        record = row['rights']
        notice = record['scope']
        rights = f'<a href="{escape(record["source"], quote=True)}">许可：{escape(record["label"])}</a>'
    if status.startswith('abstract-'):
        notice += ' 仅收录官网论文摘要及同页材料，不含另链论文全文。'
    alternate = ''
    if len(editions) > 1:
        links = []
        for other in editions:
            label = LABELS[display_kind(row, other)]
            if other is edition:
                links.append(f'<span aria-current="page">{label}</span>')
            else:
                links.append(f'<a href="{Path(href_for(row["slug"], other)).name}">{label}</a>')
        alternate = f'<nav class="edition-links" aria-label="同题阅读版本">{"".join(links)}</nav>'
    contents, sections = [], []
    for n, section in enumerate(data['sections'], 1):
        ident, title = section['id'], escape(section['title'])
        contents.append(f'<li><a href="#{ident}"><span aria-hidden="true">{n:02d}</span><span>{title}</span></a></li>')
        body = (''.join(f'<p>{escape(p)}</p>' for p in section['paragraphs']) if kind == 'note' else section['html'])
        sections.append(f'<section id="{ident}" tabindex="-1"><h2>{title}</h2>{body}</section>')
    home = '../index.html?edition=paper#catalog' if edition.paper else '../index.html#catalog'
    return page.substitute(home=home, preview_banner=banner,
                           topic=TOPICS[row['topic']], badge=badge(status),
                           title=escape(data['title']), original_title=escape(data['originalTitle']),
                           date=day(data), rights=rights, source=escape(row['source'], quote=True),
                           source_label='Anthropic 官网条目' if edition.paper else 'Anthropic 英文原文',
                           edition_notice=escape(notice), alternate=alternate, paper_details=paper_record(row, edition),
                           toc='\n'.join(contents), sections='\n'.join(sections))


def build(preview=False, check=False, *, candidate=False, fetch_paper_figures=False):
    require(not (preview and candidate), '本机校对版与本地发布候选不能同时构建')
    require(not fetch_paper_figures or not (preview or check), '抓取原图不能和 --preview 或 --check 同时使用')
    if preview:
        output, label = 'preview', '本机校对版'
    elif candidate:
        output, label = 'candidate', '本地发布候选'
    else:
        output, label = 'public', '公开版'
    banner = preview_banner(preview, candidate=candidate)
    rows = get_catalog()
    notes = read_editions('notes', rows, 'note')
    translations = read_editions('translations', rows, 'translation')
    published_papers = read_editions('translations/papers', rows, 'paper-translation')
    candidates = read_editions('drafts/paper-candidates', rows, 'paper-translation') if candidate else {}
    require(not candidate or candidates, '没有可预览的论文候选稿（drafts/paper-candidates）')
    drafts = read_editions('drafts', rows, 'draft') if preview else {}
    paper_drafts = read_editions('drafts/papers', rows, 'paper') if preview else {}
    papers = published_papers | candidates | paper_drafts
    figure_urls = {url for edition in papers.values() for url in edition.paper_images}
    published_urls = figure_urls & {url for edition in published_papers.values() for url in edition.paper_images}
    figure_files = paper_figure_files(published_urls, PAPER_FIGURE_DIR, fetch=fetch_paper_figures)
    if candidate:
        figure_files.update(paper_figure_files(figure_urls - published_urls, 'drafts/paper-figures',
                                               fetch=fetch_paper_figures))
    if fetch_paper_figures:
        print(f'已核验 {len(figure_files)} 个官方原图文件；未生成站点。')
        return
    base, index, article = (template(name) for name in ('layout', 'index', 'article'))
    catalog_rows, pages, local_pdfs = [], {}, {}
    counts = {'total': len(rows), 'readable': 0, 'full': 0, 'abstract-full': 0,
              'excerpt': 0, 'notes': len(notes), 'local': len(drafts), 'paper-full': 0, 'paper-excerpt': 0}
    featured = next((row for row in rows if row['slug'] == FEATURED), rows[0])
    if not preview and papers:
        featured = next(row for row in rows if row['slug'] in papers)
    for n, row in enumerate(rows, 1):
        slug = row['slug']
        translation = drafts.get(slug) or translations.get(slug)
        paper = papers.get(slug)
        editions = [value for value in (paper, translation, notes.get(slug)) if value is not None]
        if paper:
            counts[display_kind(row, paper)] += 1
            digest = row['paper'].get('pdfSha256')
            if digest and (paper.local or slug in candidates):
                payload = read_local_paper_pdf(slug, digest)
                if paper.local:
                    local_pdfs[paper_pdf_path(slug)] = payload
        if editions:
            counts['readable'] += 1
        if translation:
            counts['excerpt' if translation.kind == 'excerpt' else display_kind(row, translation)] += 1
        catalog_rows.append(render_row(n, row, editions))
        for edition in editions:
            content = render_article(article, row, edition, editions, banner)
            pages[href_for(slug, edition)] = layout(base, edition.content['title'] + '｜Anthropic 研究译读',
                                                     edition.content['description'], content, preview or candidate, True)
    key = featured['slug']
    feature = papers.get(key) or drafts.get(key) or translations.get(key) or notes.get(key)
    feature_values = dict(featured_title=escape((feature.content if feature else featured)['title']),
                          featured_badge=LABELS[display_kind(featured, feature) if feature else 'source'],
                          featured_url=href_for(featured['slug'], feature) if feature else escape(featured['source'], quote=True),
                          featured_description=escape(feature.content['description'] if feature else '访问 Anthropic 官方文章。'),
                          featured_action='开始阅读' if feature else '前往英文原文')
    abstracts = counts['abstract-full']
    abstract_summary = f'<p class="stats-extra">另有 {abstracts} 篇官网摘要全译，与论文译稿分开统计。</p>' if abstracts else ''
    paper_summary, paper_options = '', ''
    catalog_description = '按原始书单排列。原创导读不是译文；官网摘要与所关联的论文是不同版本。'
    if papers:
        paper_kinds = ('paper-full', 'paper-excerpt')
        breakdown = '、'.join(f'{counts[kind]} 篇{LABELS[kind]}' for kind in paper_kinds if counts[kind])
        paper_summary = (f'<aside class="paper-progress" aria-label="论文译稿进度">'
                         f'<p><strong>{len(papers)} 篇论文译稿</strong> · {breakdown}</p>'
                         '<a data-show-papers href="./index.html?edition=paper#catalog">查看论文译稿 <span aria-hidden="true">→</span></a></aside>')
        paper_options = '<option value="paper">全部论文译稿</option>' + ''.join(
            f'<option value="{kind}">{LABELS[kind]}</option>' for kind in paper_kinds if counts[kind])
        catalog_description = ('按原始书单排列。含论文译稿的条目可切换论文译稿、官网摘要和原创导读。' if preview
                               else '按原始书单排列。已核实许可的论文译稿单独收录，可与原创导读对照阅读。')
    content = index.substitute(preview_banner=banner, total=counts['total'], note_count=counts['notes'],
                               full_count=counts['full'], excerpt_count=counts['excerpt'], entries='\n'.join(catalog_rows),
                               abstract_summary=abstract_summary, paper_summary=paper_summary,
                               paper_options=paper_options, catalog_description=catalog_description,
                               topic_options=''.join(f'<option value="{k}">{v}</option>' for k, v in TOPICS.items()),
                               **feature_values)
    pages['index.html'] = layout(base, 'Anthropic 研究译读｜中文文章目录', '独立 Anthropic 研究中文读本。', content, preview or candidate)
    if not check:
        destination = ROOT / 'build' / output
        if destination.exists():
            shutil.rmtree(destination)
        for filename, html in pages.items():
            path = destination / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(html, encoding='utf-8')
        for name in ('site.css', 'site.js'):
            target = destination / 'assets' / name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / 'assets' / name, target)
        for name, payload in (figure_files | local_pdfs).items():
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        (destination / '.nojekyll').touch()
    print(f'{label}{"校验" if check else "构建"}完成：'
          f'{counts["total"]} 条目录，{counts["readable"]} 篇有中文，'
          f'{counts["notes"]} 篇导读，{counts["full"]} 篇正文全译，'
          f'{counts["abstract-full"]} 篇摘要全译，{counts["excerpt"]} 篇节译'
          + (f'；另有 {len(papers)} 篇论文译稿（{counts["paper-full"]} 篇文字全译、'
             f'{counts["paper-excerpt"]} 篇节译）' if papers else '')
          + (f'，{len(local_pdfs)} 份本地 PDF' if preview else ''))
    return counts


def main():
    parser = argparse.ArgumentParser(description='构建 Anthropic 研究译读站点')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--preview', action='store_true', help='生成仅供本机阅读的校对版')
    mode.add_argument('--candidate', action='store_true', help='从 drafts/paper-candidates 加载待审论文，生成 build/candidate')
    parser.add_argument('--check', action='store_true', help='校验输入和模板而不写文件')
    parser.add_argument('--fetch-paper-figures', action='store_true', help='抓取已授权的固定版原图并记录校验值，不构建站点')
    args = parser.parse_args()
    try:
        build(args.preview, args.check, candidate=args.candidate, fetch_paper_figures=args.fetch_paper_figures)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f'构建失败：{error}\n')


if __name__ == '__main__':
    main()
