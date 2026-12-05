"""Local discovery only: never import income, mask, or transmit files."""
import hashlib
import os
from pathlib import Path
from datetime import datetime, timezone


MAX_PDF_BYTES = 25 * 1024 * 1024

def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def fingerprint(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.suffix.lower() != '.pdf':
        raise ValueError('Not a regular PDF file')
    digest = hashlib.sha256()
    with path.open('rb') as f:
        before = os.fstat(f.fileno())
        if before.st_size > MAX_PDF_BYTES:
            raise ValueError("PDF exceeds 25 MB limit")
        head = f.read(1024)
        if b'%PDF-' not in head:
            raise ValueError('Missing PDF header')
        digest.update(head)
        for block in iter(lambda: f.read(1024 * 1024), b''):
            if f.tell() > MAX_PDF_BYTES:
                raise ValueError('PDF exceeds 25 MB limit')
            digest.update(block)
        after = os.fstat(f.fileno())
    current = path.stat()
    signature = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    if signature(before) != signature(after) or signature(after) != signature(current):
        raise ValueError('File changed during scan')
    return digest.hexdigest(), after.st_size


def folder_files(folder):
    if not isinstance(folder, str) or not folder.strip():
        raise ValueError('Save a payslip folder first.')
    path = Path(folder).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValueError('Saved folder is unavailable. Check the path and permissions.')
    return sorted((p for p in path.iterdir() if p.suffix.lower() == '.pdf'), key=lambda p: p.name.casefold())


def discover(paths):
    found, errors = [], []
    for path in paths:
        p = Path(path)
        try:
            digest, size = fingerprint(p)
            found.append({'file_hash': digest, 'name': p.name, 'path': str(p.resolve()), 'size': size})
        except ValueError as exc:
            reason=str(exc) if str(exc) in {'Not a regular PDF file','Missing PDF header','File changed during scan','PDF exceeds 25 MB limit'} else 'Invalid PDF.'
            errors.append({'name':p.name,'error':reason})
        except OSError:
            errors.append({'name':p.name,'error':'Cannot access file. Check permissions and retry.'})
    return found, errors


def merge(history, found):
    by_hash = {r['file_hash']: r for r in history}
    by_path = {r['path']: r for r in history}
    counts = dict(new=0, modified=0, pending=0, skipped=0, duplicate=0)
    seen = set()
    for file in found:
        key = file['file_hash']
        if key in seen:
            counts['duplicate'] += 1
            continue
        seen.add(key)
        if key in by_hash:
            row = by_hash[key]
            if row['status'] == 'imported':
                counts['skipped'] += 1
            else:
                counts['pending'] += 1
                # Track a renamed/moved pending file without creating another record.
                row.update(file)
            continue
        previous = by_path.get(file['path'])
        row = {**file, 'status': 'pending', 'discovered_at': stamp(), 'previous_hash': previous['file_hash'] if previous else None}
        counts['modified' if previous else 'new'] += 1
        history.append(row)
        by_hash[key] = row
        by_path[file['path']] = row
    return counts
