"""How often one address may sign in, and one connection may call. Counted per hour or minute in the cache."""
import time

from django.core.cache import cache

from comments.guard import address_key


def stretch(seconds):
    return int(time.time() // seconds)


def allowed(name, key, limit, seconds):
    """Count this one; False once there were more than `limit` in the current stretch of time."""
    slot = f"linkbooks:{name}:{key}:{stretch(seconds)}"
    if cache.add(slot, 1, seconds):
        return True
    try:
        return cache.incr(slot) <= limit
    except ValueError:  # ran out just now
        return True


def address_allowed(request, name, limit, seconds=60):
    return allowed(name, address_key(request), limit, seconds)
