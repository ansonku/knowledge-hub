"""P29b: the part of a cover its author chose to show — always 4:3, in pixels of the original picture.

Stored on the document as {"x", "y", "width"}; the height follows from the width, so the shape cannot drift.
"""
from rest_framework.exceptions import ValidationError

# A card is about 320 px wide: a smaller part would only be enlarged. Smaller pictures may use all they have.
MIN_WIDTH = 320


def crop_height(width):
    return max(1, width * 3 // 4)


def largest_width(image):
    return min(image.width, max(1, image.height * 4 // 3))


def checked(crop, image):
    """The crop as it is stored, or a ValidationError when it does not fit this picture."""
    x, y, width = crop["x"], crop["y"], crop["width"]
    if width < min(MIN_WIDTH, largest_width(image)):
        raise ValidationError({"cover_crop": "選取的範圍太小。"})
    if x + width > image.width or y + crop_height(width) > image.height:
        raise ValidationError({"cover_crop": "選取的範圍超出圖片。"})
    return {"x": x, "y": y, "width": width}


def crop_key(crop):
    return f"{crop['x']}-{crop['y']}-{crop['width']}"


def crop_url(image_id, crop):
    """The key only keeps browsers from showing the previous crop; the server always sends the saved one."""
    return f"/api/images/{image_id}/cover/?v={crop_key(crop)}"
