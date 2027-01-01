"""Small PDFs for the tests, written by hand: nobody's real document belongs in the repository."""
import hashlib

PADDING = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")


def rc4(key, data):
    state, j = list(range(256)), 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    out, i, j = bytearray(), 0, 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(out)


def sample(pages, *, password=None, no_copying=False, bookmarks=(), link=None):
    """A PDF with one line of text per page ("": an empty page). `password`: needed to open it.
    `no_copying`: anyone can open it, but it asks readers not to copy or print.
    `bookmarks`: (title, page number) for its table of contents. `link`: an address the first page's text leads to."""
    chinese = "/F2 12 Tf"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        # Not embedded: reading its text needs the character maps of poppler-data.
        b"<< /Type /Font /Subtype /Type0 /BaseFont /MSung-Light /Encoding /ETen-B5-H /DescendantFonts [5 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /MSung-Light /FontDescriptor 6 0 R"
        b" /CIDSystemInfo << /Registry (Adobe) /Ordering (CNS1) /Supplement 0 >> >>",
        b"<< /Type /FontDescriptor /FontName /MSung-Light /Flags 4 /FontBBox [0 -200 1000 900] /ItalicAngle 0"
        b" /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>",
    ]
    file_id = b"0123456789abcdef"
    key = entry = None
    if password is not None or no_copying:
        permissions = -3904 if no_copying else -4
        padded = ((password or "").encode() + PADDING)[:32]
        owner = rc4(hashlib.md5((b"owner" + PADDING)[:32]).digest()[:5], padded)
        key = hashlib.md5(padded + owner + permissions.to_bytes(4, "little", signed=True) + file_id).digest()[:5]
        entry = b"<< /Filter /Standard /V 1 /R 2 /P %d /O <%s> /U <%s> >>" % (
            permissions, owner.hex().encode(), rc4(key, PADDING).hex().encode())
    kids = []
    for text in pages:
        if not text:
            drawing = b""
        elif text.isascii():
            escaped = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            drawing = f"BT /F1 12 Tf 40 780 Td ({escaped}) Tj ET".encode()
        else:
            drawing = f"BT {chinese} 40 780 Td <{text.encode('big5').hex()}> Tj ET".encode()
        number = len(objects) + 1
        if key:
            drawing = rc4(hashlib.md5(key + number.to_bytes(3, "little") + b"\0\0").digest()[:10], drawing)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(drawing), drawing))
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R"
                       b" /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>" % number)
        kids.append(b"%d 0 R" % (number + 1))
    if link:
        objects.append(b"<< /Type /Annot /Subtype /Link /Rect [40 770 300 800] /Border [0 0 0] /A << /S /URI /URI (%s) >> >>" % link.encode())
        first = int(kids[0].split()[0]) - 1
        objects[first] = objects[first].replace(b" /Resources", b" /Annots [%d 0 R] /Resources" % len(objects))
    if bookmarks:
        top = len(objects) + 1
        objects.append(b"<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>" % (top + 1, top + len(bookmarks), len(bookmarks)))
        for index, (title, page) in enumerate(bookmarks, 1):
            near = (b" /Prev %d 0 R" % (top + index - 1) if index > 1 else b"") + (b" /Next %d 0 R" % (top + index + 1) if index < len(bookmarks) else b"")
            objects.append(b"<< /Title (%s) /Parent %d 0 R /Dest [%s /Fit]%s >>" % (title.encode(), top, kids[page - 1], near))
        objects[0] = b"<< /Type /Catalog /Pages 2 0 R /Outlines %d 0 R >>" % top
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(kids))
    if entry:
        objects.append(entry)
    out, offsets = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    encrypt = b" /Encrypt %d 0 R" % len(objects) if entry else b""
    return out + b"trailer\n<< /Size %d /Root 1 0 R /ID [<%s> <%s>]%s >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, file_id.hex().encode(), file_id.hex().encode(), encrypt, start)
