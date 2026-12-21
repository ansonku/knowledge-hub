"""Which documents a person may know about, beyond what is in the trash."""
from linkbooks import hooks as linkbooks
from mistakes import hooks as mistakes


def visible(user=None, prefix=""):
    """A condition on Document rows (`prefix` reaches them through a relation): mistake notebooks while the site has
    them on, and link books for admins only. Without a user, link books are left out."""
    return mistakes.visible(prefix) & linkbooks.visible(user, prefix)
