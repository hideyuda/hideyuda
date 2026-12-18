"""フォントから字形の輪郭を取り出して readme/glyphs.json を作る（手元で一度だけ動かす）。

GitHub の README に載る SVG は Web フォントを読めないため、字を path にして埋め込む。
build.py は標準ライブラリだけで動くよう、この JSON だけを読む。

使い方（fontTools が必要。Actions では動かさない）:
    pip install fonttools
    python3 readme/glyphs.py Geist[wght].ttf GeistMono[wght].ttf NotoSansJP[wght].ttf

フォントは google/fonts の ofl/geist、ofl/geistmono、ofl/notosansjp から取る（いずれも SIL OFL 1.1。
ライセンスの文書は readme/fonts/ に同梱）。字を足したいときは CHARS か JP_CHARS を直して作り直す。
"""
import json
import sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

# 英数字と記号。PR の題名やリポジトリの説明に出そうなものを広めに入れる
CHARS = ''.join(chr(c) for c in range(0x20, 0x7F)) + '—–·•…‘’“”↗→←↑↓×°é©'
# 日本語は名前の表記だけ
JP_CHARS = '湯田英也'

STYLES = [
    # (名前, フォントの引数の位置, 太さ, 字)
    ('sans/400', 0, 400, CHARS),
    ('sans/600', 0, 600, CHARS),
    ('mono/400', 1, 400, CHARS),
    ('jp/400', 2, 400, JP_CHARS),
    ('jp/600', 2, 600, JP_CHARS),
]


def outlines(path, weight, chars):
    font = instancer.instantiateVariableFont(TTFont(path), {'wght': weight})
    upm = font['head'].unitsPerEm
    cmap = font.getBestCmap()
    glyphset = font.getGlyphSet()
    out = {}
    for ch in chars:
        name = cmap.get(ord(ch))
        if name is None:
            continue
        pen = SVGPathPen(glyphset, ntos=lambda v: str(round(v)))
        # フォントは y が上向き。SVG に合わせて反転する
        glyphset[name].draw(TransformPen(pen, (1, 0, 0, -1, 0, 0)))
        out[ch] = [pen.getCommands(), glyphset[name].width]
    return upm, out


def main(paths):
    data = {}
    for key, idx, weight, chars in STYLES:
        upm, glyphs = outlines(paths[idx], weight, chars)
        missing = [c for c in chars if c not in glyphs]
        if missing:
            print(f'{key}: 字形が無い字 {"".join(missing)!r}', file=sys.stderr)
        data[key] = {'upm': upm, 'glyphs': glyphs}
    dest = Path(__file__).with_name('glyphs.json')
    dest.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=True) + '\n')
    print(f'{dest}: {dest.stat().st_size:,} bytes')


if __name__ == '__main__':
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(sys.argv[1:])
