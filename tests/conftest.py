"""Keep automated tests isolated from the user's Windows credential store."""
import sys

import pytest

from ai.credentials import Credentials


class _TestVault:
    def __init__(self):
        self.passwords = {}

    def get_password(self, service, username):
        return self.passwords.get((service, username))

    def set_password(self, service, username, password):
        self.passwords[(service, username)] = password

    def delete_password(self, service, username):
        del self.passwords[(service, username)]


@pytest.fixture(autouse=True)
def isolated_windows_credentials(monkeypatch):
    # Each test gets an empty vault shared by its Credentials instances.
    # Tests can still override _vault to simulate real vault failures.
    if sys.platform == 'win32':
        vault = _TestVault()
        monkeypatch.setattr(Credentials, '_vault', lambda self: vault)
