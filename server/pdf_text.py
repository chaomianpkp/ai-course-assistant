"""Read the text of each PDF page with the standard library."""
import re
import zlib


def page_texts(data):
    """Return one string per page, in page order. Empty when a page has no text."""
    objects = _objects(data)
    if not objects:
        return []
    root = _pages_root(objects, data)
    if root is None:
        return []
    texts = []
    for number in _page_numbers(objects, root):
        texts.append(_page_text(objects, number))
    return texts


def _objects(data):
    offsets = _xref(data)
    objects = {}
    for number, offset in offsets.items():
        header, raw = _read_object(data, offset)
        if raw is not None and b'/FlateDecode' in header:
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = b''
        objects[number] = (header, raw)
    return objects


def _xref(data):
    marker = data.rfind(b'startxref')
    if marker < 0:
        return {}
    xref_at = int(data[marker:].split()[1])
    lines = data[xref_at:].splitlines()
    if not lines or lines[0] != b'xref':
        return {}
    offsets, index = {}, 1
    while index < len(lines) and not lines[index].startswith(b'trailer'):
        start, count = (int(part) for part in lines[index].split()[:2])
        for number in range(count):
            index += 1
            offset, _generation, use = lines[index].split()[:3]
            if use == b'n' and int(offset) > 0:
                offsets[start + number] = int(offset)
        index += 1
    return offsets


def _read_object(data, offset):
    match = re.match(rb'\d+\s+\d+\s+obj\s*', data[offset:offset + 32])
    if not match:
        return b'', None
    start = offset + match.end()
    stream_at = data.find(b'stream', start)
    endobj = data.find(b'endobj', start)
    if stream_at < 0 or (endobj >= 0 and stream_at > endobj):
        return data[start:endobj], None
    header = data[start:stream_at]
    body = stream_at + len(b'stream')
    if data[body:body + 2] == b'\r\n':
        body += 2
    elif data[body:body + 1] == b'\n':
        body += 1
    length = re.search(rb'/Length\s+(\d+)\b', header)
    if length:
        return header, data[body:body + int(length.group(1))]
    return header, data[body:data.find(b'endstream', body)]


def _pages_root(objects, data):
    trailer = data[data.rfind(b'trailer'):data.rfind(b'startxref')]
    root = _ref(trailer, 'Root')
    if root is None:
        return None
    catalog, _stream = objects.get(root, (b'', None))
    return _ref(catalog, 'Pages')


def _page_numbers(objects, number):
    header, _stream = objects.get(number, (b'', None))
    if re.search(rb'/Type\s*/Page(?!s)\b', header):
        return [number]
    return [page for kid in _refs(header, 'Kids') for page in _page_numbers(objects, kid)]


def _page_text(objects, number):
    header, _stream = objects.get(number, (b'', None))
    resources = _resolve(objects, header, 'Resources')
    fonts = _font_maps(objects, resources)
    pieces = []
    for content in _contents(objects, header):
        pieces.append(_show_text(content, fonts))
    return ''.join(pieces)


def _font_maps(objects, resources):
    font_dict = _resolve(objects, resources, 'Font')
    maps = {}
    for name, target in re.findall(rb'/([A-Za-z0-9]+)\s+(\d+)\s+0\s+R', font_dict):
        font, _stream = objects.get(int(target), (b'', None))
        unicode_map = _resolve(objects, font, 'ToUnicode')
        maps[name.decode('ascii')] = _cmap(unicode_map)
    return maps


def _contents(objects, header):
    streams = []
    for target in _refs(header, 'Contents'):
        _body, stream = objects.get(target, (b'', None))
        if stream:
            streams.append(stream)
    return streams


def _resolve(objects, header, name):
    match = re.search(rb'/' + name.encode() + rb'\s*<<', header)
    if match:
        return _dict_body(header, match.end() - 2)
    target = _ref(header, name)
    if target is None:
        return b''
    body, stream = objects.get(target, (b'', None))
    return stream if stream else body


def _dict_body(data, start):
    depth, index = 0, start
    while index < len(data) - 1:
        token = data[index:index + 2]
        if token == b'<<':
            depth += 1
            index += 2
        elif token == b'>>':
            depth -= 1
            index += 2
            if depth == 0:
                return data[start:index]
        else:
            index += 1
    return data[start:]


def _ref(header, name):
    match = re.search(rb'/' + name.encode() + rb'\s+(\d+)\s+0\s+R', header)
    return int(match.group(1)) if match else None


def _refs(header, name):
    array = re.search(rb'/' + name.encode() + rb'\s*\[(.*?)\]', header, re.S)
    if array:
        return [int(value) for value in re.findall(rb'(\d+)\s+0\s+R', array.group(1))]
    single = _ref(header, name)
    return [single] if single is not None else []


def _cmap(data):
    mapping = {}
    for block in re.findall(rb'beginbfrange(.*?)endbfrange', data, re.S):
        for start, end, destination in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', block):
            width = max(1, len(start) // 2)
            first, last = int(start, 16), int(end, 16)
            if len(destination) != 4:
                mapping[first.to_bytes(width, 'big')] = bytes.fromhex(destination.decode()).decode('utf-16-be', 'ignore')
                continue
            origin = int(destination, 16)
            for code in range(first, last + 1):
                mapping[code.to_bytes(width, 'big')] = chr(origin + code - first)
    for block in re.findall(rb'beginbfchar(.*?)endbfchar', data, re.S):
        for source, destination in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', block):
            mapping[bytes.fromhex(source.decode())] = bytes.fromhex(destination.decode()).decode('utf-16-be', 'ignore')
    return mapping


def _show_text(content, fonts):
    characters, index, active = [], 0, {}
    while index < len(content):
        font = re.match(rb'/([A-Za-z0-9]+)\s+\d+(?:\.\d+)?\s+Tf\b', content[index:])
        if font:
            active = fonts.get(font.group(1).decode('ascii'), {})
            index += font.end()
            continue
        if content[index:index + 1] == b'(':
            literal, index = _literal(content, index)
            if b'Tj' in content[index:index + 80] or b'TJ' in content[index:index + 80]:
                characters.append(_decode(literal, active))
            continue
        hex_string = re.match(rb'<([0-9A-Fa-f\s]+)>', content[index:])
        if hex_string:
            if b'Tj' in content[index:index + 80] or b'TJ' in content[index:index + 80]:
                cleaned = re.sub(rb'\s+', b'', hex_string.group(1))
                characters.append(_decode(bytes.fromhex(cleaned.decode('ascii')), active))
            index += hex_string.end()
            continue
        index += 1
    return ''.join(characters)


def _literal(content, start):
    chars, index, escape = bytearray(), start + 1, False
    while index < len(content):
        byte = content[index]
        if escape:
            chars.append({ord('n'): 10, ord('r'): 13, ord('t'): 9}.get(byte, byte))
            escape = False
        elif byte == ord('\\'):
            escape = True
        elif byte == ord(')'):
            return bytes(chars), index + 1
        else:
            chars.append(byte)
        index += 1
    return bytes(chars), index


def _decode(raw, mapping):
    if not mapping or not raw:
        return ''
    width = len(next(iter(mapping)))
    return ''.join(mapping.get(raw[index:index + width], '') for index in range(0, len(raw) - width + 1, width))
