"""P29b: the part of a cover its author chose to show, in pixels of the original picture.

The card shape is a site setting (SiteSettings.cover_ratio: 4:3, 3:2 or 16:10), so the stored part keeps only its
centre and width: {"cx", "cy", "width"}. The rectangle shown is that centre and width in the current shape, moved
back inside the picture where it would stick out. Switching the shape therefore keeps every author's choice.

The API speaks rectangles in the current shape ({"x", "y", "width"}), which is what the dialog draws.
"""
from rest_framework.exceptions import ValidationError

# A card is about 320 px wide: a smaller part would only be enlarged. Smaller pictures may use all they have.
MIN_WIDTH = 320

RATIOS = {"4:3": (4, 3), "3:2": (3, 2), "16:10": (16, 10)}
DEFAULT_RATIO = "4:3"


def shape(ratio):
    return RATIOS.get(ratio, RATIOS[DEFAULT_RATIO])


def site_ratio():
    from .models import SiteSettings
    return SiteSettings.current().cover_ratio


def crop_height(width, ratio):
    across, down = shape(ratio)
    return max(1, width * down // across)


def largest_width(image, ratio):
    across, down = shape(ratio)
    return min(image.width, max(1, image.height * across // down))


def centre(stored, ratio=DEFAULT_RATIO):
    """(cx, cy, width) of a stored part. Parts saved before the shape became a setting were 4:3 rectangles."""
    if "cx" in stored:
        return stored["cx"], stored["cy"], stored["width"]
    width = stored["width"]
    return stored["x"] + width // 2, stored["y"] + crop_height(width, DEFAULT_RATIO) // 2, width


def placed(stored, image, ratio):
    """The rectangle {"x", "y", "width"} shown in this shape: same centre and width, kept inside the picture."""
    cx, cy, width = centre(stored)
    width = max(1, min(width, largest_width(image, ratio)))
    height = crop_height(width, ratio)
    x = min(max(0, cx - width // 2), image.width - width)
    y = min(max(0, cy - height // 2), image.height - height)
    return {"x": x, "y": y, "width": width}


def checked(crop, image, ratio):
    """What to store for a rectangle drawn in this shape, or a ValidationError when it does not fit the picture."""
    x, y, width = crop["x"], crop["y"], crop["width"]
    if width < min(MIN_WIDTH, largest_width(image, ratio)):
        raise ValidationError({"cover_crop": "選取的範圍太小。"})
    if x + width > image.width or y + crop_height(width, ratio) > image.height:
        raise ValidationError({"cover_crop": "選取的範圍超出圖片。"})
    return {"cx": x + width // 2, "cy": y + crop_height(width, ratio) // 2, "width": width}


def crop_key(rect, ratio):
    across, down = shape(ratio)
    return f"{rect['x']}-{rect['y']}-{rect['width']}-{across}x{down}"


def crop_url(image_id, rect, ratio):
    """The key only keeps browsers from showing an earlier part or shape; the server always sends the saved one."""
    return f"/api/images/{image_id}/cover/?v={crop_key(rect, ratio)}"
