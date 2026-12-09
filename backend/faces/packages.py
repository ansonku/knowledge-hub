"""The model packages the ai service offers, as the faces service records them on each face."""
PACKAGES = {
    "buffalo_l": {"detector": "buffalo_l/det_10g", "recognizer": "buffalo_l/w600k_r50", "size": 288_621_354},
}


def recognizer(package):
    return PACKAGES.get(package, {}).get("recognizer", "")
