import unittest
from unittest.mock import patch

from server.pdf_text import page_texts
from server.summarizers import align_courseware_pages, matching_page_numbers


def sample_pdf():
    content = b'BT /F1 12 Tf (A) Tj ET\n'
    cmap = b'1 beginbfchar\n<41> <654F>\nendbfchar\n'
    blob = bytearray(b'%PDF-1.3\n')
    offsets = {}

    def add(number, body):
        offsets[number] = len(blob)
        blob.extend(f'{number} 0 obj\n'.encode())
        blob.extend(body)
        blob.extend(b'\nendobj\n')

    add(1, b'<< /Type /Catalog /Pages 2 0 R >>')
    add(2, b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>')
    add(3, b'<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>')
    add(4, b'<< /Length %d >>\nstream\n%s\nendstream' % (len(content), content))
    add(5, b'<< /Type /Font /Subtype /Type1 /BaseFont /Helv /ToUnicode 6 0 R >>')
    add(6, b'<< /Length %d >>\nstream\n%s\nendstream' % (len(cmap), cmap))
    xref = len(blob)
    blob.extend(b'xref\n0 7\n0000000000 65535 f \n')
    for number in range(1, 7):
        blob.extend(f'{offsets[number]:010d} 00000 n \n'.encode())
    blob.extend(b'trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n')
    blob.extend(str(xref).encode() + b'\n%%EOF\n')
    return bytes(blob)


class PageAlignmentTests(unittest.TestCase):
    def test_pdf_text_uses_the_font_unicode_map(self):
        self.assertIn('敏', page_texts(sample_pdf())[0])

    def test_matching_keeps_the_page_that_contains_the_wording(self):
        pages = [
            '本讲概览 敏捷开发概述 极限编程 Scrum Git',
            '敏捷宣言 个体和交互胜过过程和工具 可工作的软件胜过文档',
            '极限编程包含的实践 结对编程 测试驱动开发',
        ]
        self.assertEqual(matching_page_numbers('敏捷宣言强调个体和交互胜过过程和工具', pages), [2])
        self.assertEqual(matching_page_numbers('极限编程使用结对编程和测试驱动开发', pages), [3])

    def test_alignment_replaces_unrelated_page_ids(self):
        result = {'chapters': [{'title': '敏捷宣言', 'summary': '个体和交互胜过过程和工具', 'cueIds': ['c00001'], 'pageIds': ['p3']}]}
        pages = [{'id': 'p1', 'page': 1}, {'id': 'p2', 'page': 2}, {'id': 'p3', 'page': 3}]
        texts = [
            '本讲概览 敏捷开发概述',
            '敏捷宣言 个体和交互胜过过程和工具',
            '极限编程 结对编程',
        ]
        with patch('server.summarizers._courseware_texts', return_value=texts):
            aligned = align_courseware_pages(result, {'filename': 'slides.pdf', 'data': b'%PDF'}, pages)
        self.assertEqual(aligned['chapters'][0]['pageIds'], ['p2'])
