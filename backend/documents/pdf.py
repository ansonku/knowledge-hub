"""PDF documents (docs/docs/PDF_PLAN.md): checking an uploaded file and taking out its text, page by page.

pdftotext (poppler) does the reading in a process of its own, with limits on time, memory and output, so a damaged
or hostile file cannot take the site down with it."""
import logging
import subprocess
import tempfile

from rest_framework.exceptions import ValidationError

from .search import normalize

logger = logging.getLogger(__name__)

PAGE_BREAK = "\f"
SECONDS = 30
MEMORY = 1024 * 1024 * 1024
MAX_TEXT = 32 * 1024 * 1024  # a 2,700-page datasheet has under 5 MB

INVALID = "這不是有效的 PDF，或檔案已損壞。"
LOCKED = "這個 PDF 有密碼，請先移除密碼再上傳。"
TOO_HEAVY = "這個 PDF 太複雜，無法在時限內讀完。請拆成幾份再上傳。"


def refuse(message):
    raise ValidationError({"file": message})


def extract(path):
    """(text, number of pages) of the PDF at `path`. Pages are kept apart by a form feed, so a match's page is the
    number of form feeds before it plus one. A PDF without any text (a scan) gives ""."""
    with open(path, "rb") as file:
        # Readers accept a little junk before the header.
        if b"%PDF-" not in file.read(1024):
            refuse(INVALID)
    with tempfile.TemporaryFile() as output:
        try:
            done = subprocess.run(
                ["prlimit", f"--as={MEMORY}", f"--fsize={MAX_TEXT}", f"--cpu={SECONDS}", "--core=0",
                 "pdftotext", "-enc", "UTF-8", "-eol", "unix", str(path), "-"],
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.PIPE, timeout=SECONDS,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
            )
        except subprocess.TimeoutExpired:
            refuse(TOO_HEAVY)
        if done.returncode:
            if b"ncorrect password" in done.stderr:
                refuse(LOCKED)
            logger.warning("pdftotext stopped with %d.", done.returncode)
            # 1: it could not open the file. Anything else is a limit above, or a crash on this file.
            refuse(INVALID if done.returncode == 1 else TOO_HEAVY)
        if output.tell() >= MAX_TEXT:
            refuse(TOO_HEAVY)
        output.seek(0)
        text = output.read().decode("utf-8", errors="replace")
    # Every page ends with a form feed, pages without text too.
    pages = [normalize(page) for page in text.split(PAGE_BREAK)[:-1]]
    if not pages:
        refuse(INVALID)
    return PAGE_BREAK.join(pages) if any(pages) else "", len(pages)
