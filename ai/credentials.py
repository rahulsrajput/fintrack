"""Windows Credential Manager, no plaintext fallback; optional session key."""
import sys
from .gemini import AIError
class Credentials:
    def __init__(self): self.session={}; self.persisted=set()
    def _vault(self):
        if sys.platform!='win32':raise AIError('Persistent key storage is available on Windows only. Use a session key.')
        try:
            from keyring.backends.Windows import WinVaultKeyring
            return WinVaultKeyring()
        except Exception:raise AIError('Windows credential storage unavailable. Use a session key.') from None
    def set(self,key,persist,scope="gemini"):
        if not isinstance(key,str) or not key.strip() or len(key)>512 or any(ord(c)<33 or ord(c)>126 for c in key):raise AIError('Enter a valid API key.')
        if persist:
            try:self._vault().set_password('fin.track',scope,key)
            except Exception:raise AIError('Cannot save key in Windows credential storage. Try session-only mode.') from None
        self.session[scope]=key
        if persist:self.persisted.add(scope)
        else:self.persisted.discard(scope)
    def get(self,scope="gemini"):
        if scope in self.session:return self.session[scope]
        if sys.platform=='win32':
            try:return self._vault().get_password('fin.track',scope)
            except Exception:raise AIError('Cannot read Windows credential storage. Enter a session key.') from None
        return None
    def status(self,scope='gemini'):
        if scope in self.session:return 'vault' if scope in self.persisted else 'session'
        return 'vault' if self.get(scope) else 'none'
    def clear(self,scope="gemini"):
        self.session.pop(scope,None); self.persisted.discard(scope)
        if sys.platform=='win32':
            try:
                vault=self._vault()
                if vault.get_password('fin.track',scope):vault.delete_password('fin.track',scope)
            except Exception:raise AIError('Could not remove saved key. Check Windows Credential Manager.') from None
