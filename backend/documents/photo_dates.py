"""When a photo was taken, from its EXIF, read before the upload is re-encoded without it.

Only the date and time are kept (and the offset from UTC when the camera wrote one); GPS position, the camera and
everything else in EXIF are still dropped with the rest of the metadata."""
import re
from datetime import datetime, timedelta, timezone

EXIF_IFD = 0x8769
DATE_TIME_ORIGINAL = 0x9003
DATE_TIME_DIGITIZED = 0x9004
OFFSET_TIME_ORIGINAL = 0x9011
OFFSET_TIME_DIGITIZED = 0x9012
# Cameras whose clock was never set say 1970 or 2000-01-01; those years are believable, earlier ones are not.
EARLIEST = datetime(1900, 1, 1)
# Clock time where it was taken can be up to 14 hours ahead of UTC.
AHEAD = timedelta(hours=14, minutes=5)
DATE = re.compile(r"^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})")
OFFSET = re.compile(r"^([+-])(\d{2}):(\d{2})$")


def text(value):
    if isinstance(value, bytes):
        value = value.decode("ascii", "ignore")
    return value.strip("\x00 ").strip() if isinstance(value, str) else ""


def parse_date(value):
    match = DATE.match(text(value))
    if not match:
        return None
    try:
        return datetime(*(int(part) for part in match.groups()))
    except ValueError:  # 0000:00:00 00:00:00 and the like
        return None


def parse_offset(value):
    match = OFFSET.match(text(value))
    if not match:
        return None
    sign, hours, minutes = match.groups()
    total = int(hours) * 60 + int(minutes)
    if int(minutes) >= 60 or total > 14 * 60:
        return None
    return -total if sign == "-" else total


def taken(image, now=None):
    """(taken_at, taken_offset) of an opened Pillow image, or (None, None). Never raises."""
    try:
        details = image.getexif().get_ifd(EXIF_IFD)
    except Exception:
        return None, None
    for date_tag, offset_tag in ((DATE_TIME_ORIGINAL, OFFSET_TIME_ORIGINAL), (DATE_TIME_DIGITIZED, OFFSET_TIME_DIGITIZED)):
        moment = parse_date(details.get(date_tag))
        if moment is None:
            continue
        latest = (now or datetime.now(timezone.utc)).replace(tzinfo=None) + AHEAD
        if not EARLIEST <= moment <= latest:
            return None, None
        return moment.replace(tzinfo=timezone.utc), parse_offset(details.get(offset_tag))
    return None, None
