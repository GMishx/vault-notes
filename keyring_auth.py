# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""OS keyring helper using the freedesktop.org Secret Service D-Bus API.

Works natively with both KDE Wallet (kwalletd6 / Secret Service integration)
and GNOME Keyring / Seahorse, prompting the user via the desktop's native
unlock dialog at most once per login session.
"""

from __future__ import annotations

import secretstorage
from secretstorage.exceptions import SecretStorageException

SECRET_LABEL = "Vault Notes SQLCipher Vault"
SECRET_ATTRIBUTES: dict[str, str] = {
    "application": "vault-notes",
    "purpose": "sqlcipher-passphrase",
}
LEGACY_SECRET_ATTRIBUTES: dict[str, str] = {
    "application": "notes-app",
    "purpose": "sqlcipher-passphrase",
}

__all__ = [
    "clear_saved_passphrase",
    "get_saved_passphrase",
    "save_passphrase",
]


def _unlock_default_collection(conn: object) -> secretstorage.Collection | None:
    """Return the unlocked default Secret Service collection, or None if locked."""
    collection = secretstorage.get_default_collection(conn)
    if collection.is_locked():
        collection.unlock()
    if collection.is_locked():
        return None
    return collection


def get_saved_passphrase() -> str | None:
    """Retrieve the saved SQLCipher vault passphrase from the OS keyring."""
    conn = None
    try:
        conn = secretstorage.dbus_init()
        collection = _unlock_default_collection(conn)
        if collection is None:
            return None

        for attrs in (SECRET_ATTRIBUTES, LEGACY_SECRET_ATTRIBUTES):
            for item in collection.search_items(attrs):
                if item.is_locked():
                    item.unlock()
                if item.is_locked():
                    continue
                secret_bytes = item.get_secret()
                if secret_bytes:
                    return secret_bytes.decode("utf-8")
        return None
    except (SecretStorageException, Exception):
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def save_passphrase(passphrase: str) -> bool:
    """Store or update the SQLCipher vault passphrase in the OS keyring."""
    if not passphrase:
        return False

    conn = None
    try:
        conn = secretstorage.dbus_init()
        collection = _unlock_default_collection(conn)
        if collection is None:
            return False

        collection.create_item(
            SECRET_LABEL,
            SECRET_ATTRIBUTES,
            passphrase.encode("utf-8"),
            replace=True,
        )
        return True
    except (SecretStorageException, Exception):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def clear_saved_passphrase() -> bool:
    """Delete any saved SQLCipher vault passphrase from the OS keyring."""
    conn = None
    try:
        conn = secretstorage.dbus_init()
        collection = _unlock_default_collection(conn)
        if collection is None:
            return False

        for attrs in (SECRET_ATTRIBUTES, LEGACY_SECRET_ATTRIBUTES):
            for item in list(collection.search_items(attrs)):
                item.delete()
        return True
    except (SecretStorageException, Exception):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
