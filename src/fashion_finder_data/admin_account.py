"""The admin login that survives the free API's wipe-on-sleep.

The snapshot the API restores on every start carries no users (``snapshot``), so the
start script runs ``fashion-finder ensure-admin`` after ``migrate``: when both
``FASHION_FINDER_ADMIN_USERNAME`` and ``FASHION_FINDER_ADMIN_PASSWORD`` are set, it
creates (or updates) that one active staff superuser. The password is only ever hashed
into the user table; it is never printed or logged.
"""

from __future__ import annotations

import os
import re
from typing import Any

USERNAME_ENV = "FASHION_FINDER_ADMIN_USERNAME"
PASSWORD_ENV = "FASHION_FINDER_ADMIN_PASSWORD"
MIN_PASSWORD_LENGTH = 16
# Django's own username rule (letters, digits and @.+-_), at most 150 characters.
_USERNAME = re.compile(r"[\w.@+-]{1,150}")


def ensure_admin(database: Any) -> dict[str, Any]:
    """Create or update the staff superuser named in the environment.

    Returns ``{"status": ...}``: ``created`` or ``updated`` (with the username),
    ``skipped`` when neither variable is set, ``failed`` with a reason otherwise.
    """
    from django.contrib.auth import get_user_model
    from django.db import transaction

    username = os.environ.get(USERNAME_ENV, "").strip()
    password = os.environ.get(PASSWORD_ENV, "")
    if not username and not password:
        return {"status": "skipped", "reason": f"{USERNAME_ENV} and {PASSWORD_ENV} are not set"}
    if not username or not password:
        return {"status": "failed", "reason": f"set both {USERNAME_ENV} and {PASSWORD_ENV}"}
    if not _USERNAME.fullmatch(username):
        return {
            "status": "failed",
            "reason": f"{USERNAME_ENV} may hold letters, digits and @.+-_ (at most 150)",
        }
    if len(password) < MIN_PASSWORD_LENGTH:
        return {
            "status": "failed",
            "reason": f"{PASSWORD_ENV} must be at least {MIN_PASSWORD_LENGTH} characters",
        }
    if password.casefold() == username.casefold():
        return {"status": "failed", "reason": "the password must differ from the username"}
    User = get_user_model()
    with transaction.atomic(using=database.alias):
        user = User.objects.db_manager(database.alias).filter(username=username).first()
        created = user is None
        if created:
            user = User(username=username)
        user.is_active = user.is_staff = user.is_superuser = True
        user.set_password(password)
        user.save(using=database.alias)
    return {"status": "created" if created else "updated", "username": username}
