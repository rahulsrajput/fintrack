"""Privacy-safe error boundary. Never persist exception text, paths or payloads."""
from functools import wraps
from inspect import signature
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import threading

CODES = {
 'income_save_status': ('IMPORT_SAVE','Cannot verify import eligibility.'),
 'reopen_masked_preview': ('MASK','Cannot reopen preview.'),
 'resolve_income_coverage': ('AI_EXTRACT','Cannot classify unresolved references.'),
 'clear_batch_previews': ('DISCARD','Cannot discard batch previews.'),
 'retain_batch_preview': ('APPROVAL','Cannot retain approved preview.'),
 'activate_batch_preview': ('AI_EXTRACT','Cannot open batch result.'),
 'extract_income_batch': ('AI_EXTRACT','Cannot safely extract batch.'),
 'confirm_import_destination': ('APPROVAL','Invalid import destination.'),
 'auto_save_income': ('IMPORT_SAVE','Cannot confirm automatic save. Check local records before retrying.'),
 'clear_selected_data': ('DATA_CLEAR','Cannot confirm selected reset. Retry to recover the local transaction. Credential removal may already have completed.'),
 'clear_financial_data': ('DATA_CLEAR','Cannot confirm data reset. Retry to recover the local transaction.'),
 'update_settings': ('UPDATE_CONFIG','Cannot read update preferences.'),
 'save_update_settings': ('UPDATE_CONFIG','Cannot save update preferences.'),
 'check_updates': ('UPDATE_CHECK','Cannot check for updates. Verify the public release repository or retry.'),
 'download_update': ('UPDATE_DOWNLOAD','Cannot verify or download the update. Nothing installed.'),
 'open_release_page': ('UPDATE_CHECK','Cannot open release page.'),
 'open_updates_folder': ('UPDATE_FOLDER','Cannot open the update folder.'),
 'commit_income_import': ('IMPORT_SAVE','Cannot confirm import. Retry to recover the local transaction.'),
 'set_ai_key': ('AI_KEY','Cannot save AI key.'),
 'clear_ai_key': ('AI_KEY','Cannot remove AI key.'),
 'ai_key_status': ('AI_KEY','Cannot check AI key.'),
 'test_ai_connection': ('AI_CONNECTION','Cannot connect to the selected AI provider.'),
 'extract_income': ('AI_EXTRACT','Cannot extract income safely.'),
 'extraction_activity': ('AI_EXTRACT','Cannot read extraction activity.'),

 'load_state': ('DATA_READ','Unable to load local records. Check permissions or recover from a backup.'),
 'save_state': ('DATA_SAVE','Unable to save local records. Check available disk space and permissions, then retry.'),
 'run_recurring': ('RECURRING','Unable to check recurring payments. Retry after checking local storage.'),
 'get_import_history': ('HISTORY','Unable to read import history. Check local storage and retry.'),
 'sync_payslips': ('SYNC','Unable to scan the folder. Check the saved path and permissions.'),
 'select_income_pdfs': ('SELECT_PDF','Unable to select PDF files. Retry.'),
 'choose_payslip_folder': ('SELECT_FOLDER','Unable to open folder chooser. Retry.'),
 'prepare_masked_preview': ('MASK','Unable to prepare a safe preview. Check the document and masking settings.'),
 'approve_automatic_preview': ('APPROVAL','Automatic approval blocked. Review manually.'),
 'approve_masked_preview': ('APPROVAL','Unable to approve the preview. Regenerate it first.'),
 'discard_masked_preview': ('DISCARD','Unable to discard preview. Restart before continuing.'),
 'export_local_json': ('BACKUP','Unable to export local data. Check the destination and retry.'),
 'validate_financial_backup': ('BACKUP','Unable to validate the backup. Existing data has not been replaced.'),
}
UI_CODES = {"UI_UNEXPECTED","UI_SLOW","UI_STARTUP"}
_lock=threading.RLock()

class QuietRotatingHandler(RotatingFileHandler):
    def handleError(self, record):
        pass  # No traceback or local file paths on stderr.

def record(root, code):
    """Best effort, bounded logs. Fixed codes only; logging cannot break recovery."""
    if code not in {v[0] for v in CODES.values()} | UI_CODES | {'STARTUP','RESTORE','SYNC_FILE'}: return
    try:
        with _lock:
            folder=Path(root)/'logs'; folder.mkdir(parents=True,exist_ok=True)
            handler=QuietRotatingHandler(folder/'errors.log',maxBytes=256*1024,backupCount=3,encoding='utf-8')
            try:
                handler.setFormatter(logging.Formatter('%(asctime)s ERROR %(message)s'))
                handler.emit(logging.LogRecord('fintrack',logging.ERROR,'',0,code,(),None))
            finally: handler.close()
    except Exception: pass

def protect(method):
    code, fallback=CODES[method.__name__]
    @wraps(method)
    def wrapped(self,*args,**kwargs):
        try:
            result=method(self,*args,**kwargs)
            if not isinstance(result,dict) or type(result.get('ok')) is not bool:
                raise ValueError('Invalid bridge response')
        except Exception:
            result={'ok':False,'error':fallback}
        if not result['ok']:
            record(self._store.root,code)
            result={**result,'code':code,'retryable':True}
        elif result.get('errors'):
            record(self._store.root,'SYNC_FILE')
        return result
    wrapped.__signature__ = signature(method)  # Preserve PyWebView bridge parameter discovery.
    return wrapped
