"""One part of a file (HTTP Range), so a reader can show the first page of a large PDF without all of it."""
import re

from django.http import FileResponse, HttpResponse

RANGE = re.compile(r"bytes=(\d*)-(\d*)", re.ASCII)


class Part:
    """`length` bytes of an open file from `start` on."""
    def __init__(self, file, start, length):
        self.file, self.left = file, length
        file.seek(start)

    def read(self, size=-1):
        data = self.file.read(self.left if size is None or size < 0 else min(size, self.left))
        self.left -= len(data)
        return data

    def close(self):
        self.file.close()


def wanted(header, size):
    """(first, last) byte of a Range header; None to send the whole file; False when it lies outside the file.
    Several ranges at once, or a header that makes no sense, get the whole file, as HTTP allows."""
    match = RANGE.fullmatch((header or "").strip())
    if not match or not any(match.groups()) or max(map(len, match.groups())) > 18:
        return None
    first, last = match.groups()
    if not first:  # the last N bytes
        count = int(last)
        return (max(0, size - count), size - 1) if count and size else False
    first, last = int(first), int(last) if last else size - 1
    if last < first and match.group(2):
        return None
    return (first, min(last, size - 1)) if first < size else False


def file_response(request, file, size, etag, **options):
    """A FileResponse for `file`, or for the part of it the request asks for."""
    tag = f'"{etag}"'
    part = wanted(request.headers.get("Range"), size) if request.headers.get("If-Range", tag) == tag else None
    if part is False:
        file.close()
        response = HttpResponse(status=416)
        response["Content-Range"] = f"bytes */{size}"
    elif part is None:
        response = FileResponse(file, **options)
    else:
        first, last = part
        response = FileResponse(Part(file, first, last - first + 1), status=206, **options)
        response["Content-Length"] = str(last - first + 1)
        response["Content-Range"] = f"bytes {first}-{last}/{size}"
    response["Accept-Ranges"] = "bytes"
    response["ETag"] = tag
    return response
