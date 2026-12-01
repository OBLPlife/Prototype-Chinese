"""Supplement the private Times New Roman face in both rolling credits screens."""
import base64
import struct

from full_resources import map_tags
from resources import font3, font_name, pack_font3, swf_tags


MOVIES = (r'\art\hud\protoendcredits.gfx', r'\art\hud\protocredits.gfx')
FACE = 'Times New Roman'


def face(movie, name=FACE):
    matches = [p for code, p, _ in swf_tags(movie)[1] if code == 75 and font_name(p) == name]
    if len(matches) != 1:
        raise ValueError(f'Expected one embedded credits font: {name}')
    return font3(matches[0])


def glyph_recipe(donor, codepoints):
    indices = {cp: i for i, cp in enumerate(donor['codes'])}
    rows = []
    for cp in sorted(codepoints):
        if cp not in indices:
            raise ValueError(f'Missing credits donor glyph U+{cp:04X}')
        i = indices[cp]
        rows.append([cp, donor['advances'][i], donor['bounds'][i].hex(),
                     base64.b64encode(donor['glyphs'][i]).decode('ascii')])
    return rows


def localize(movie, recipe):
    font = face(movie)
    entries = dict(zip(font['codes'], zip(font['glyphs'], font['advances'], font['bounds']), strict=True))
    if len(entries) != len(font['codes']):
        raise ValueError('Ambiguous local credits font code table')
    added = set()
    for cp, advance, bounds, shape in recipe:
        if cp not in entries:
            entries[cp] = base64.b64decode(shape, validate=True), advance, bytes.fromhex(bounds)
            added.add(cp)
    if not added:
        return movie
    codes = sorted(entries)
    shapes, advances, bounds = zip(*(entries[cp] for cp in codes))
    body = pack_font3(font, codes, shapes, advances, bounds)

    def replace(code, payload):
        if code == 75 and struct.unpack_from('<H', payload)[0] == font['id'] and font_name(payload) == FACE:
            return body
        # Static text can contain glyph indices, and font alignment zones are
        # positional. The stock credits use dynamic text for both layers.
        if code in (11, 33) or (code in (13, 62, 73) and struct.unpack_from('<H', payload)[0] == font['id']):
            raise ValueError('Local credits have additional glyph-indexed records')
        return None

    return map_tags(movie, replace)


def build(movie, donor, translated):
    required = {ord(c) for c in translated if c not in '\r\n\t'}
    recipe = glyph_recipe(donor, required.difference(face(movie)['codes']))
    return localize(movie, recipe), [row[0] for row in recipe]
