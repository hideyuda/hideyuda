"""プロフィールの README の画像を作る。

readme/content.json（手で直す中身）と GitHub の公開データから、assets/ に明暗 2 種の SVG を書き、
README.md の目印（<!-- name:start --> と <!-- name:end -->）の間を作り直す。標準ライブラリだけで動く。

    python3 readme/build.py

- 公開データだけを使う。リポジトリは private が false のものだけ、検索には is:public を付ける。
  GITHUB_TOKEN があれば API の回数の上限を上げるために使う（無くても動く）。
- 字は readme/glyphs.json の輪郭を path で埋め込む（GitHub の README の SVG は Web フォントを読めないため）。
  輪郭の無い字（PR の題名の日本語など）を含む行だけ、閲覧側のフォントの <text> で描く。
- 途中で取得に失敗したら何も書かずに止まる（前回の画像が残る）。
- README_CACHE にフォルダを指定すると、取得結果をそこに保存して使い回す（手元で何度も試すとき用）。
"""
import datetime as dt
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / 'readme'
ASSETS = ROOT / 'assets'
README = ROOT / 'README.md'

CONTENT = json.loads((HERE / 'content.json').read_text())
USER = CONTENT['user']
OWNERS = CONTENT.get('ownOwners', [USER])

W = 900          # カードの幅（README では 100% か 50% に縮む）
PAD = 48
INNER = W - 2 * PAD

THEMES = {
    'light': dict(
        panel='#f6f7f9', stroke='#e3e6eb', ink='#14161a', sub='#4b5361', faint='#8a919e',
        rule='#e3e6eb', accent='#1a4fff', soft='#e6ecff',
        heat=['#e9ecf1', '#c5d2ff', '#8ba5ff', '#4a70ff', '#1a4fff'],
    ),
    'dark': dict(
        panel='#12151b', stroke='#252a33', ink='#e8ebf0', sub='#a6adba', faint='#6b7382',
        rule='#252a33', accent='#7d99ff', soft='#1a2140',
        heat=['#1b1f27', '#1f2c5e', '#2c47aa', '#4b6df0', '#93abff'],
    ),
}
FALLBACK_FONT = ("Geist, 'Hiragino Sans', 'Hiragino Kaku Gothic ProN', 'Noto Sans JP', "
                 "'Yu Gothic', 'Segoe UI', system-ui, sans-serif")
MOTION = '@media (prefers-reduced-motion:no-preference){%s}'
FADE = '@keyframes up{from{opacity:0;transform:translateY(6px)}}@keyframes in{from{opacity:0}}'


# ---------------------------------------------------------------- 取得

def get(url, accept='application/vnd.github+json'):
    cache = os.environ.get('README_CACHE')
    if cache:
        path = Path(cache) / hashlib.sha256(url.encode()).hexdigest()
        if path.exists():
            return path.read_text()
    headers = {'User-Agent': 'profile-readme-build', 'Accept': accept}
    token = os.environ.get('GITHUB_TOKEN')
    if token and url.startswith('https://api.github.com/'):
        headers['Authorization'] = f'Bearer {token}'
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as res:
                body = res.read().decode()
            break
        except urllib.error.HTTPError as e:
            if e.code in (403, 429, 500, 502, 503) and attempt < 3:
                time.sleep(2 ** attempt * 5)
                continue
            raise SystemExit(f'取得に失敗: {url} ({e.code})')
        except urllib.error.URLError as e:
            if attempt < 3:
                time.sleep(2 ** attempt * 5)
                continue
            raise SystemExit(f'取得に失敗: {url} ({e.reason})')
    if cache:
        Path(cache).mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    return body


def api(path):
    return json.loads(get('https://api.github.com/' + path))


def q(s):
    return urllib.parse.quote(s, safe=':')


def search_count(kind, query):
    return api(f'search/{kind}?per_page=1&q={q(query)}')['total_count']


def public_repo(full_name):
    repo = api(f'repos/{full_name}')
    if repo.get('private') is not False or repo.get('visibility', 'public') != 'public':
        raise SystemExit(f'公開でないリポジトリは載せない: {full_name}')
    return repo


def contributions():
    """公開のプロフィールに出る過去 1 年の contributions（日付ごとの段階と件数）。"""
    page = get(f'https://github.com/users/{USER}/contributions', accept='text/html')
    counts = {}
    for target, text in re.findall(r'<tool-tip[^>]*\bfor="([^"]+)"[^>]*>([^<]*)</tool-tip>', page):
        m = re.match(r'\s*([\d,]+|No) contributions?', text)
        if m:
            counts[target] = 0 if m.group(1) == 'No' else int(m.group(1).replace(',', ''))
    days = []
    for tag in re.findall(r'<td\b[^>]*ContributionCalendar-day[^>]*>', page):
        attr = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        if 'data-date' in attr:
            days.append((dt.date.fromisoformat(attr['data-date']), int(attr.get('data-level', 0)),
                         counts.get(attr.get('id'), 0)))
    m = re.search(r'id="js-contribution-activity-description"[^>]*>\s*([\d,]+)\s+contribution', page)
    if len(days) < 300 or not m:
        raise SystemExit('contributions の表が読めない（ページの形が変わった可能性）')
    return int(m.group(1).replace(',', '')), sorted(days)


def owned_repos():
    repos, page = [], 1
    while True:
        batch = api(f'users/{USER}/repos?type=owner&per_page=100&page={page}')
        repos += [r for r in batch if r.get('private') is False]
        if len(batch) < 100:
            return repos
        page += 1


def load():
    total, days = contributions()
    repos = owned_repos()
    originals = [r for r in repos if not r['fork']]
    langs = {}
    for r in originals:
        if r['size'] == 0:
            continue
        for name, size in api(f"repos/{r['full_name']}/languages").items():
            langs[name] = langs.get(name, 0) + size
    own = ' '.join(f'user:{o}' for o in OWNERS)
    stats = dict(
        commits=search_count('commits', f'author:{USER} is:public'),
        commits_own=search_count('commits', f'author:{USER} is:public {own}'),
        prs=search_count('issues', f'author:{USER} type:pr is:public'),
        prs_merged=search_count('issues', f'author:{USER} type:pr is:public is:merged'),
        prs_open=search_count('issues', f'author:{USER} type:pr is:public is:open'),
        issues=search_count('issues', f'author:{USER} type:issue is:public'),
        issues_open=search_count('issues', f'author:{USER} type:issue is:public is:open'),
        stars=sum(r['stargazers_count'] for r in originals),
        top_starred=sorted((r for r in originals if r['stargazers_count']),
                           key=lambda r: (-r['stargazers_count'], r['name'].lower()))[:3],
        repos=len(repos), forks=len(repos) - len(originals),
    )
    not_own = ' '.join(f'-user:{o}' for o in OWNERS)
    found = api(f'search/issues?per_page=50&sort=created&order=desc&q='
                + q(f'author:{USER} type:pr is:merged is:public {not_own}'))['items']
    oss, seen = [], set()
    for it in found:
        if it['html_url'] in seen or not it.get('pull_request', {}).get('merged_at'):
            continue
        seen.add(it['html_url'])
        full = it['repository_url'].split('/repos/', 1)[1]
        oss.append(dict(pr=it, repo=public_repo(full)))
    oss.sort(key=lambda o: o['pr']['pull_request']['merged_at'], reverse=True)
    by_name = {r['name'].lower(): r for r in repos}
    projects = []
    for p in CONTENT['projects']:
        repo = by_name.get(p['repo'].lower())
        if repo is None:
            print(f"公開のリポジトリに無いので飛ばす: {p['repo']}", file=sys.stderr)
            continue
        projects.append(dict(p, info=repo))
    return dict(total=total, days=days, langs=langs, stats=stats, oss=oss[:6],
                oss_total=len(oss), projects=projects)


# ---------------------------------------------------------------- 字と SVG

GLYPHS = json.loads((HERE / 'glyphs.json').read_text())
assert all(g['upm'] == 1000 for g in GLYPHS.values()), 'glyphs.json は 1000 unit/em を前提にしている'
CODE = {'sans/400': 'a', 'sans/600': 'b', 'mono/400': 'm', 'jp/400': 'j', 'jp/600': 'k'}


def glyph(ch, style):
    if ch in GLYPHS[style]['glyphs']:
        return style
    jp = 'jp/600' if style.endswith('600') else 'jp/400'
    return jp if ch in GLYPHS[jp]['glyphs'] else None


def covered(s, style):
    return all(glyph(c, style) for c in s)


def char_w(c, style):
    st = glyph(c, style)
    if st:
        return GLYPHS[st]['glyphs'][c][1] / GLYPHS[st]['upm']
    return 1.0 if ord(c) >= 0x2E80 else 0.62   # 閲覧側のフォントで描く字の見込みの幅


def measure(s, size, style='sans/400'):
    return sum(char_w(c, style) for c in s) * size


def fit(s, size, style, maxw):
    if measure(s, size, style) <= maxw:
        return s
    while s and measure(s + '…', size, style) > maxw:
        s = s[:-1]
    return s.rstrip() + '…'


def wrap(s, size, style, maxw, lines=2):
    out, cur = [], ''
    for tok in re.findall(r'\S+\s*|\s+', s.strip()):
        if measure((cur + tok).rstrip(), size, style) <= maxw:
            cur += tok
            continue
        if cur:
            out.append(cur.rstrip())
            cur = ''
        while measure(tok.rstrip(), size, style) > maxw:      # 空白の無い長い語（日本語など）は字で折る
            i = len(tok)
            while i > 1 and measure(tok[:i], size, style) > maxw:
                i -= 1
            out.append(tok[:i])
            tok = tok[i:]
        cur = tok
    if cur.strip():
        out.append(cur.rstrip())
    if len(out) > lines:
        out = out[:lines]
        last = out[-1]
        while last and measure(last + '…', size, style) > maxw:
            last = last[:-1]
        out[-1] = last.rstrip(' ,.;:') + '…'
    return out


def esc(s):
    return html.escape(str(s), quote=True)


def n(v):
    return f'{v:.1f}'.rstrip('0').rstrip('.')


class Svg:
    def __init__(self, w, h, theme, label, css=''):
        self.w, self.h, self.t, self.label, self.css = w, h, THEMES[theme], label, css
        self.els, self.defs = [], {}

    def add(self, s):
        self.els.append(s)

    def text(self, x, y, s, size, style='sans/400', fill='ink', anchor='start', cls='', attrs=''):
        s = str(s)
        width = measure(s, size, style)
        x = x - width if anchor == 'end' else x - width / 2 if anchor == 'middle' else x
        color = self.t.get(fill, fill)
        c = f' class="{cls}"' if cls else ''
        if not covered(s, style):
            weight = 600 if style.endswith('600') else 400
            family = "'Geist Mono', ui-monospace, monospace" if style.startswith('mono') else FALLBACK_FONT
            self.add(f'<text x="{n(x)}" y="{n(y)}" font-family="{esc(family)}" font-size="{size}" '
                     f'font-weight="{weight}" fill="{color}"{c}{attrs}>{esc(s)}</text>')
            return width
        uses, cx = [], 0.0
        k = size / 1000
        for ch in s:
            st = glyph(ch, style)
            path, adv = GLYPHS[st]['glyphs'][ch]
            if path:
                gid = f'{CODE[st]}{ord(ch):x}'
                self.defs[gid] = path
                uses.append(f'<use href="#{gid}" x="{n(cx)}"/>')
            cx += adv
        run = f'<g transform="translate({n(x)} {n(y)}) scale({k:g})" fill="{color}">{"".join(uses)}</g>'
        # CSS の transform は要素の transform 属性を上書きするので、動きは外側の g に付ける
        self.add(f'<g{c}{attrs}>{run}</g>' if c or attrs else run)
        return width

    def rect(self, x, y, w, h, fill, r=0, stroke=None, extra=''):
        st = f' stroke="{self.t.get(stroke, stroke)}"' if stroke else ''
        rr = f' rx="{n(r)}"' if r else ''
        self.add(f'<rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}"{rr} '
                 f'fill="{self.t.get(fill, fill)}"{st}{extra}/>')

    def line(self, x1, y, x2, color='rule'):
        self.add(f'<path d="M{n(x1)} {n(y)}H{n(x2)}" stroke="{self.t.get(color, color)}"/>')

    def star(self, cx, cy, r, fill='faint'):
        pts = []
        for i in range(10):
            a = -math.pi / 2 + i * math.pi / 5
            rad = r if i % 2 == 0 else r * 0.45
            pts.append(f'{n(cx + rad * math.cos(a))},{n(cy + rad * math.sin(a))}')
        self.add(f'<polygon points="{" ".join(pts)}" fill="{self.t.get(fill, fill)}"/>')

    def panel(self, inset=5, r=12):
        self.rect(inset + .5, inset + .5, self.w - 2 * inset - 1, self.h - 2 * inset - 1, 'panel', r, 'stroke')

    def render(self):
        defs = ''.join(f'<path id="{k}" d="{v}"/>' for k, v in sorted(self.defs.items()))
        css = f'<style>{self.css}</style>' if self.css else ''
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
                f'viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{esc(self.label)}">'
                f'{css}<defs>{defs}</defs>{"".join(self.els)}</svg>\n')


# ---------------------------------------------------------------- カード

def section_head(s, y, title, meta=None):
    s.text(PAD, y, title, 28, 'sans/600')
    if meta:
        s.text(W - PAD, y, meta, 14, 'sans/400', 'sub', anchor='end')


def card_hero(theme):
    h = CONTENT['hero']
    css = FADE + MOTION % ('.l1{animation:up .7s cubic-bezier(.2,.7,.2,1) both}'
                           '.l2{animation:up .7s cubic-bezier(.2,.7,.2,1) .12s both}'
                           '.l3{animation:up .7s cubic-bezier(.2,.7,.2,1) .24s both}'
                           '.l4{animation:in .8s ease-out .5s both}'
                           '.d{animation:in 1.2s ease-out both}')
    role, location = h.get('role', ''), h.get('location', '')
    dy = 0 if role else -48          # 肩書きの行が無ければ、その分を詰める
    label = ' — '.join(x for x in (f"{h['name']} / {h['nameJa']}", role, ' / '.join(h['focus'])) if x)
    s = Svg(W, 380 + dy, theme, label, css)
    s.panel()
    t = s.t
    # 右上の点の並び（名前から決まる固定の模様）
    seed = int(hashlib.sha256(h['name'].encode()).hexdigest(), 16)
    cols, rows, pitch = 12, 7, 18
    x0, y0 = W - PAD - (cols - 1) * pitch, PAD + 6
    dots = []
    for i in range(cols * rows):
        c, r = i % cols, i // cols
        v = (seed >> (i * 2)) & 3
        fade = (c + 1) / cols * (1 - r / rows * 0.6)
        op = [0.10, 0.22, 0.45, 0.9][v] * fade
        if op < 0.05:
            continue
        dots.append(f'<circle cx="{x0 + c * pitch}" cy="{y0 + r * pitch}" r="{2.2 + v * 0.7:.1f}" '
                    f'fill="{t["accent"]}" opacity="{op:.2f}" style="animation-delay:{(c + r) * 0.03:.2f}s" class="d"/>')
    s.add('<g>' + ''.join(dots) + '</g>')
    s.text(PAD, PAD + 18, f'@{USER}', 15, 'mono/400', 'faint', cls='l1')
    if location:
        s.text(PAD + measure(f'@{USER}  ', 15, 'mono/400'), PAD + 18, '· ' + location, 15, 'mono/400', 'faint', cls='l1')
    nw = s.text(PAD, 172, h['name'], 64, 'sans/600', cls='l1')
    s.text(PAD + nw + 20, 172, h['nameJa'], 30, 'jp/400', 'sub', cls='l1')
    if role:
        s.text(PAD, 220, role, 24, 'sans/400', 'sub', cls='l2')
    s.add(f'<g class="l3"><path d="M{PAD} {262.5 + dy}H{W - PAD}" stroke="{t["rule"]}"/>'
          f'<path d="M{PAD} {262.5 + dy}h56" stroke="{t["accent"]}" stroke-width="2"/></g>')
    x = PAD
    for item in h['focus']:
        w = measure(item, 15, 'mono/400') + 28
        s.add(f'<g class="l4"><rect x="{x + .5}" y="{290.5 + dy}" width="{n(w)}" height="33" rx="16.5" '
              f'fill="none" stroke="{t["stroke"]}"/></g>')
        s.text(x + 14, 312 + dy, item, 15, 'mono/400', 'ink', cls='l4')
        x += w + 10
    link = h['link']['label'] + ' ↗'
    s.text(W - PAD, 312 + dy, link, 16, 'sans/400', 'accent', anchor='end', cls='l4')
    return s


MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def card_github(theme, d):
    css = FADE + MOTION % '.c{animation:in .5s ease-out both}.f{animation:in .8s ease-out .2s both}'
    st = d['stats']
    langs = top_langs(d['langs'])
    lang_rows = math.ceil(len(langs) / 3)
    y_lang = 372
    y_stats = y_lang + 40 + lang_rows * 30 + 36
    height = y_stats + 150
    s = Svg(W, height, theme, alt_github(d), css)
    s.panel()
    t = s.t
    section_head(s, PAD + 30, 'GitHub', f'@{USER} · public activity')
    s.line(PAD, 104.5, W - PAD)
    # contributions
    s.text(PAD, 142, 'Contributions in the last year', 16, 'sans/400', 'sub')
    s.text(W - PAD, 142, f"{d['total']:,}", 16, 'mono/400', 'ink', anchor='end')
    days = d['days']
    first = days[0][0] - dt.timedelta(days=(days[0][0].weekday() + 1) % 7)
    weeks = (days[-1][0] - first).days // 7 + 1
    pitch = min(15.0, (INNER + 3) / weeks)
    cell = pitch - 3
    left = PAD + (INNER - (weeks * pitch - 3)) / 2
    top = 164
    cols = {}
    for day, level, _ in days:
        c = (day - first).days // 7
        r = (day.weekday() + 1) % 7
        cols.setdefault(c, []).append(
            f'<rect x="{n(left + c * pitch)}" y="{n(top + r * pitch)}" width="{n(cell)}" height="{n(cell)}" '
            f'rx="2.5" fill="{t["heat"][min(level, 4)]}"/>')
    for c in sorted(cols):
        s.add(f'<g class="c" style="animation-delay:{c * 0.012:.3f}s">{"".join(cols[c])}</g>')
    ly = top + 7 * pitch + 20
    legend_x = W - PAD - measure('Less', 12, 'mono/400') - measure('More', 12, 'mono/400') - 5 * 14 - 20
    last_m = None
    for day, _, _ in days:
        if day.day <= 7 and (day.weekday() + 1) % 7 == 0 and day.month != last_m:
            last_m = day.month
            c = (day - first).days // 7
            if left + c * pitch + 30 < legend_x:
                s.text(left + c * pitch, ly, MONTHS[day.month - 1], 12, 'mono/400', 'faint')
    lx = W - PAD - s.text(W - PAD, ly, 'More', 12, 'mono/400', 'faint', anchor='end') - 8
    for lv in range(4, -1, -1):
        lx -= 10
        s.rect(lx, ly - 10, 10, 10, t['heat'][lv], 2)
        lx -= 4
    s.text(lx - 4, ly, 'Less', 12, 'mono/400', 'faint', anchor='end')
    s.line(PAD, 318.5, W - PAD)
    # 言語
    s.text(PAD, 356, 'Languages', 16, 'sans/400', 'sub')
    s.text(W - PAD, 356, 'by code size, public repositories', 13, 'sans/400', 'faint', anchor='end')
    tones = lang_tones(t, len(langs))
    x = PAD
    bar = []
    for i, (name, share) in enumerate(langs):
        w = INNER * share
        bar.append(f'<rect x="{n(x)}" y="{y_lang}" width="{n(max(w - 2, 1))}" height="8" rx="2" fill="{tones[i]}"/>')
        x += w
    s.add('<g class="f">' + ''.join(bar) + '</g>')
    colw = INNER / 3
    for i, (name, share) in enumerate(langs):
        cx, cy = PAD + (i % 3) * colw, y_lang + 46 + (i // 3) * 30
        s.rect(cx, cy - 10, 10, 10, tones[i], 2)
        s.text(cx + 20, cy, name, 15, 'sans/400', 'ink')
        s.text(cx + colw - 24, cy, f'{share * 100:.1f}%', 14, 'mono/400', 'sub', anchor='end')
    s.line(PAD, y_stats - 24.5, W - PAD)
    # 数
    colw = INNER / 5
    for i, (label, value, notes) in enumerate(stat_cols(st)):
        x = PAD + i * colw
        s.text(x, y_stats + 16, label, 14, 'sans/400', 'sub')
        s.text(x, y_stats + 60, f'{value:,}', 34, 'mono/400', 'ink')
        for j, note in enumerate(notes[:3]):
            s.text(x, y_stats + 88 + j * 19, fit(note, 12, 'sans/400', colw - 14), 12, 'sans/400', 'faint')
    return s


def top_langs(langs, k=6):
    total = sum(langs.values()) or 1
    items = sorted(langs.items(), key=lambda kv: -kv[1])
    top = [(name, size / total) for name, size in items[:k]]
    rest = sum(size for _, size in items[k:]) / total
    if rest > 0:
        top.append(('Other', rest))
    return top


def lang_tones(t, count):
    def mix(a, b, f):
        a, b = [int(a[i:i + 2], 16) for i in (1, 3, 5)], [int(b[i:i + 2], 16) for i in (1, 3, 5)]
        return '#' + ''.join(f'{round(x + (y - x) * f):02x}' for x, y in zip(a, b))
    end = t['faint']
    return [mix(t['accent'], end, i / max(count - 1, 1) * 0.85) for i in range(count)]


def stat_cols(st):
    other = st['commits'] - st['commits_own']
    stars = [f"{r['name']} {r['stargazers_count']}" for r in st['top_starred']]
    return [
        ('Commits', st['commits'], [f"Own repos {st['commits_own']:,}", f'Other repos {other:,}']),
        ('Pull requests', st['prs'], [f"Merged {st['prs_merged']:,}", f"Open {st['prs_open']:,}"]),
        ('Issues', st['issues'], [f"Closed {st['issues'] - st['issues_open']:,}", f"Open {st['issues_open']:,}"]),
        ('Stars', st['stars'], stars),
        ('Repositories', st['repos'], [f"Original {st['repos'] - st['forks']:,}", f"Forks {st['forks']:,}"]),
    ]


def alt_github(d):
    langs = ', '.join(f'{name} {share * 100:.1f}%' for name, share in top_langs(d['langs']))
    stats = '; '.join(f'{label} {value:,} ({", ".join(notes)})' if notes else f'{label} {value:,}'
                      for label, value, notes in stat_cols(d['stats']))
    return (f"GitHub — Contributions in the last year: {d['total']:,} / "
            f'Languages by code size in public repositories: {langs} / Stats: {stats}')


def card_head(theme, title, meta, height=104):
    s = Svg(W, height, theme, f'{title} — {meta}' if meta else title, FADE + MOTION % '.h{animation:up .6s ease-out both}')
    s.panel()
    s.text(PAD, height / 2 + 10, title, 28, 'sans/600', cls='h')
    if meta:
        s.text(W - PAD, height / 2 + 6, meta, 14, 'sans/400', 'sub', anchor='end', cls='h')
    return s


def card_tile(theme, p, wide):
    w, h = (W, 212) if wide else (W // 2, 212)
    info = p['info']
    desc = p.get('desc') or info.get('description') or ''
    lang = info.get('language') or ''
    s = Svg(w, h, theme, tile_alt(p), FADE + MOTION % '.t{animation:up .6s ease-out both}')
    s.panel()
    t = s.t
    x0 = PAD
    maxw = w - 2 * x0
    s.rect(x0, 39, 8, 8, 'accent', 1.5)
    s.text(x0 + 16, 47, p.get('category', '').upper(), 12, 'mono/400', 'accent', cls='t')
    s.text(w - x0, 48, '↗', 16, 'sans/400', 'faint', anchor='end')
    size = 26
    while size > 18 and measure(info['name'], size, 'sans/600') > maxw:   # 長い名前は字を小さくしてから切る
        size -= 1
    s.text(x0, 90, fit(info['name'], size, 'sans/600', maxw), size, 'sans/600', cls='t')
    for i, line in enumerate(wrap(desc, 15, 'sans/400', maxw, 2)):
        s.text(x0, 120 + i * 22, line, 15, 'sans/400', 'sub', cls='t')
    by = h - 5 - 26
    x = x0
    if lang:
        s.add(f'<circle cx="{x + 5}" cy="{by - 5}" r="5" fill="{t["accent"]}"/>')
        x += 16 + s.text(x + 16, by, lang, 13, 'sans/400', 'sub') + 18
    s.star(x + 6, by - 5, 6.5)
    s.text(x + 18, by, f"{info['stargazers_count']:,}", 13, 'mono/400', 'sub')
    return s


def tile_alt(p):
    info = p['info']
    bits = [p.get('category', ''), info.get('language') or '', f"{info['stargazers_count']} stars"]
    return f"{info['name']} — {', '.join(b for b in bits if b)}: {p.get('desc') or info.get('description') or ''}"


def tile_rows(projects):
    rows, buf = [], []
    for p in projects:
        if p.get('wide'):
            if buf:
                rows.append(buf)
                buf = []
            rows.append([p])
            continue
        buf.append(p)
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    return rows


def card_oss(theme, o):
    pr, repo = o['pr'], o['repo']
    s = Svg(W, 104, theme, oss_alt(o), FADE + MOTION % '.o{animation:up .6s ease-out both}')
    s.panel()
    x0 = PAD
    nw = s.text(x0, 46, repo['full_name'], 17, 'sans/600', cls='o')
    if repo['stargazers_count']:
        s.star(x0 + nw + 18, 40, 6)
        s.text(x0 + nw + 30, 46, short(repo['stargazers_count']), 13, 'mono/400', 'faint', cls='o')
    date = pr['pull_request']['merged_at'][:10]
    s.text(W - x0, 46, f'Merged {date}', 13, 'mono/400', 'faint', anchor='end', cls='o')
    num = f"#{pr['number']}"
    s.text(x0, 76, num, 14, 'mono/400', 'accent', cls='o')
    title = fit(pr['title'].strip(), 15, 'sans/400', W - 2 * x0 - 70)
    s.text(x0 + measure(num, 14, 'mono/400') + 12, 76, title, 15, 'sans/400', 'sub', cls='o')
    return s


def short(v):
    return f'{v / 1000:.1f}k'.replace('.0k', 'k') if v >= 1000 else str(v)


def oss_alt(o):
    pr, repo = o['pr'], o['repo']
    return (f"{repo['full_name']} ({repo['stargazers_count']} stars). Merged PR: #{pr['number']} "
            f"{pr['title'].strip()} ({pr['pull_request']['merged_at'][:10]})")


def card_skills(theme):
    groups = CONTENT['skills']
    label_w = 190
    x_max = W - PAD
    layout, y = [], 0
    for g in groups:
        x, row_y, chips = PAD + label_w, y, []
        for item in g['items']:
            w = measure(item, 14, 'sans/400') + 26
            if x + w > x_max and x > PAD + label_w:
                x, row_y = PAD + label_w, row_y + 40
            chips.append((x, row_y, w, item))
            x += w + 8
        layout.append((g['group'], y, chips))
        y = row_y + 52
    height = 104 + y + 28
    alt = 'Skills — ' + ' / '.join(f"{g['group']}: {', '.join(g['items'])}" for g in groups)
    s = Svg(W, height, theme, alt, FADE + MOTION % '.k{animation:in .6s ease-out both}')
    s.panel()
    section_head(s, PAD + 30, 'Skills')
    s.line(PAD, 104.5, W - PAD)
    top = 128
    for i, (group, gy, chips) in enumerate(layout):
        s.text(PAD, top + gy + 20, group, 13, 'mono/400', 'sub')
        for x, cy, w, item in chips:
            s.add(f'<rect x="{n(x + .5)}" y="{n(top + cy + .5)}" width="{n(w)}" height="30" rx="15" '
                  f'fill="none" stroke="{s.t["stroke"]}" class="k" style="animation-delay:{i * 0.06:.2f}s"/>')
            s.text(x + 13, top + cy + 20, item, 14, 'sans/400', 'ink', cls='k', attrs=f' style="animation-delay:{i * 0.06:.2f}s"')
    return s


def card_timeline(theme):
    items = CONTENT.get('timeline') or []
    height = 104 + len(items) * 56 + 32
    alt = 'Timeline — ' + '; '.join(f"{it['date']} {it['title']}" for it in items)
    s = Svg(W, height, theme, alt)
    s.panel()
    section_head(s, PAD + 30, 'Timeline')
    s.line(PAD, 104.5, W - PAD)
    for i, it in enumerate(items):
        y = 140 + i * 56
        s.add(f'<circle cx="{PAD + 160}" cy="{y - 5}" r="4" fill="{s.t["accent"]}"/>')
        s.text(PAD, y, it['date'], 14, 'mono/400', 'sub')
        s.text(PAD + 184, y, fit(it['title'], 16, 'sans/400', INNER - 184), 16, 'sans/400', 'ink')
        if it.get('note'):
            s.text(PAD + 184, y + 22, fit(it['note'], 13, 'sans/400', INNER - 184), 13, 'sans/400', 'faint')
    return s


def card_footer(theme):
    f = CONTENT['footer']
    s = Svg(W, 96, theme, f"{f['left']} — {f['link']['label']}")
    s.panel()
    s.text(PAD, 55, f['left'], 14, 'sans/400', 'sub')
    s.text(W - PAD, 55, f['link']['label'] + ' ↗', 14, 'sans/400', 'accent', anchor='end')
    return s


# アイコン。web・github・mail は Primer Octicons（MIT, GitHub Inc.）、x・zenn は Simple Icons（CC0）の形
ICONS = {
    'web': 'M12 1c6.075 0 11 4.925 11 11s-4.925 11-11 11S1 18.075 1 12 5.925 1 12 1Zm3.241 10.5v-.001c-.1-2.708-.992-4.904-1.89-6.452a13.919 13.919 0 0 0-1.304-1.88L12 3.11l-.047.059c-.354.425-.828 1.06-1.304 1.88-.898 1.547-1.79 3.743-1.89 6.451Zm-12.728 0h4.745c.1-3.037 1.1-5.49 2.093-7.204.39-.672.78-1.233 1.119-1.673C6.11 3.329 2.746 7 2.513 11.5Zm18.974 0C21.254 7 17.89 3.329 13.53 2.623c.339.44.729 1.001 1.119 1.673.993 1.714 1.993 4.167 2.093 7.204ZM8.787 13c.182 2.478 1.02 4.5 1.862 5.953.382.661.818 1.29 1.304 1.88l.047.057.047-.059c.354-.425.828-1.06 1.304-1.88.842-1.451 1.679-3.471 1.862-5.951Zm-1.504 0H2.552a9.505 9.505 0 0 0 7.918 8.377 15.773 15.773 0 0 1-1.119-1.673C8.413 18.085 7.47 15.807 7.283 13Zm9.434 0c-.186 2.807-1.13 5.085-2.068 6.704-.39.672-.78 1.233-1.118 1.673A9.506 9.506 0 0 0 21.447 13Z',
    'github': 'M10.226 17.284c-2.965-.36-5.054-2.493-5.054-5.256 0-1.123.404-2.336 1.078-3.144-.292-.741-.247-2.314.09-2.965.898-.112 2.111.36 2.83 1.01.853-.269 1.752-.404 2.853-.404 1.1 0 1.999.135 2.807.382.696-.629 1.932-1.1 2.83-.988.315.606.36 2.179.067 2.942.72.854 1.101 2 1.101 3.167 0 2.763-2.089 4.852-5.098 5.234.763.494 1.28 1.572 1.28 2.807v2.336c0 .674.561 1.056 1.235.786 4.066-1.55 7.255-5.615 7.255-10.646C23.5 6.188 18.334 1 11.978 1 5.62 1 .5 6.188.5 12.545c0 4.986 3.167 9.12 7.435 10.669.606.225 1.19-.18 1.19-.786V20.63a2.9 2.9 0 0 1-1.078.224c-1.483 0-2.359-.808-2.987-2.313-.247-.607-.517-.966-1.034-1.033-.27-.023-.359-.135-.359-.27 0-.27.45-.471.898-.471.652 0 1.213.404 1.797 1.235.45.651.921.943 1.483.943.561 0 .92-.202 1.437-.719.382-.381.674-.718.944-.943',
    'mail': 'M1.75 3h20.5c.966 0 1.75.784 1.75 1.75v14a1.75 1.75 0 0 1-1.75 1.75H1.75A1.75 1.75 0 0 1 0 18.75v-14C0 3.784.784 3 1.75 3ZM1.5 7.412V18.75c0 .138.112.25.25.25h20.5a.25.25 0 0 0 .25-.25V7.412l-9.52 6.433c-.592.4-1.368.4-1.96 0Zm0-2.662v.852l10.36 7a.25.25 0 0 0 .28 0l10.36-7V4.75a.25.25 0 0 0-.25-.25H1.75a.25.25 0 0 0-.25.25Z',
    'x': 'M14.234 10.162 22.977 0h-2.072l-7.591 8.824L7.251 0H.258l9.168 13.343L.258 24H2.33l8.016-9.318L16.749 24h6.993zm-2.837 3.299-.929-1.329L3.076 1.56h3.182l5.965 8.532.929 1.329 7.754 11.09h-3.182z',
    'zenn': 'M.264 23.771h4.984c.264 0 .498-.147.645-.352L19.614.874c.176-.293-.029-.645-.381-.645h-4.72c-.235 0-.44.117-.557.323L.03 23.361c-.088.176.029.41.234.41zM17.445 23.419l6.479-10.408c.205-.323-.029-.733-.41-.733h-4.691c-.176 0-.352.088-.44.235l-6.655 10.643c-.176.264.029.616.352.616h4.779c.234-.001.468-.118.586-.353z',
}


def icon_svg(name, label):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" role="img" '
            f'aria-label="{esc(label)}"><path fill="#8a919e" d="{ICONS[name]}"/></svg>\n')


# ---------------------------------------------------------------- README

def pic(name, alt, width='100%', href=None):
    img = (f'<picture><source media="(prefers-color-scheme: dark)" srcset="assets/{name}-dark.svg">'
           f'<img src="assets/{name}-light.svg" width="{width}" alt="{esc(alt)}"></picture>')
    return f'<a href="{esc(href)}">{img}</a>' if href else img


def slug(s):
    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')


def build(d):
    files, sections = {}, {}

    def put(name, make):
        for theme in THEMES:
            s = make(theme)
            files[f'{name}-{theme}.svg'] = s.render()
        return s.label

    h = CONTENT['hero']
    sections['hero'] = pic('hero', put('hero', card_hero), href=h['link']['url'])
    sections['github'] = pic('github', put('github', lambda t: card_github(t, d)))

    rows = tile_rows(d['projects'])
    lines = [pic('projects', put('projects', lambda t: card_head(t, 'Projects', f"{len(d['projects'])} selected · public repositories")))]
    for row in rows:
        wide = len(row) == 1
        cells = []
        for p in row:
            name = 'tile-' + slug(p['info']['name'])
            label = put(name, lambda t, p=p: card_tile(t, p, wide))
            cells.append(pic(name, label, '100%' if wide else '50%', p['info']['html_url']))
        lines.append(''.join(cells))
    sections['projects'] = '\n'.join(lines)

    if d['oss']:
        count = d['oss_total']
        meta = f"{count} merged pull request{'s' if count != 1 else ''} in other projects"
        lines = [pic('oss', put('oss', lambda t: card_head(t, 'OSS Contributions', meta)))]
        for o in d['oss']:
            name = 'oss-' + slug(o['repo']['full_name']) + f"-{o['pr']['number']}"
            lines.append(pic(name, put(name, lambda t, o=o: card_oss(t, o)), href=o['pr']['html_url']))
        sections['oss'] = '\n'.join(lines)
    else:
        sections['oss'] = ''

    sections['skills'] = pic('skills', put('skills', card_skills))
    sections['timeline'] = pic('timeline', put('timeline', card_timeline)) if CONTENT.get('timeline') else ''

    links = []
    for ln in CONTENT.get('links', []):
        files[f"icon-{ln['icon']}.svg"] = icon_svg(ln['icon'], ln['label'])
        links.append(f'<a href="{esc(ln["url"])}"><img src="assets/icon-{ln["icon"]}.svg" width="24" alt="{esc(ln["label"])}"></a>')
    sections['links'] = '<p>\n' + '&nbsp;&nbsp;\n'.join(links) + '\n</p>' if links else ''

    f = CONTENT['footer']
    sections['footer'] = pic('footer', put('footer', card_footer), href=f['link']['url'])
    return files, sections


ORDER = ['hero', 'github', 'projects', 'oss', 'skills', 'timeline', 'links', 'footer']
GENERATED = re.compile(r'^(hero|github|projects|tile-.+|oss|oss-.+|skills|timeline|footer)-(light|dark)\.svg$|^icon-[a-z]+\.svg$')


def update_readme(sections):
    text = README.read_text() if README.exists() else ''
    if not all(f'<!-- {k}:start -->' in text for k in ORDER):
        text = '\n\n'.join(f'<!-- {k}:start -->\n<!-- {k}:end -->' for k in ORDER) + '\n'
    for k in ORDER:
        body = sections[k]
        inner = f'\n{body}\n' if body else '\n'
        text = re.sub(rf'(<!-- {k}:start -->).*?(<!-- {k}:end -->)',
                      lambda m: m.group(1) + inner + m.group(2), text, flags=re.S)
    return text


def main():
    d = load()
    files, sections = build(d)
    readme = update_readme(sections)
    ASSETS.mkdir(exist_ok=True)
    changed = 0
    for name, body in files.items():
        path = ASSETS / name
        if not path.exists() or path.read_text() != body:
            path.write_text(body)
            changed += 1
    for path in ASSETS.glob('*.svg'):
        if GENERATED.match(path.name) and path.name not in files:
            path.unlink()
            changed += 1
    if README.read_text() != readme if README.exists() else True:
        README.write_text(readme)
        changed += 1
    print(f'{len(files)} 枚の画像を作成、{changed} 件を更新')


if __name__ == '__main__':
    main()
