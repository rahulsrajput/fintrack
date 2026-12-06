"""Public GitHub release checker and bounded, checksum-verified installer download.
No credentials or financial data are sent. Never automatically execute unsigned code.
"""
import hashlib
import json
import re
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
import httpx
from version import VERSION
from storage.json_storage import atomic_write

class UpdateError(ValueError): pass
REPO=re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z')
VERSION_RE=re.compile(r'v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:-rc\.(\d{1,5}))?\Z')
MAX_INSTALLER=350*1024*1024

def version_key(tag):
    m=VERSION_RE.fullmatch(tag) if isinstance(tag,str) else None
    if not m:return None
    a,b,c,rc=m.groups()
    return int(a),int(b),int(c),rc is None,int(rc or 0)

def valid_repo(repo):
    if isinstance(repo,str):
        repo=repo.strip()
        if repo.startswith('https://github.com/'):repo=repo[len('https://github.com/'):].rstrip('/').removesuffix('.git')
    if not isinstance(repo,str) or not REPO.fullmatch(repo) or repo.split('/')[1] in ('.','..'):
        raise UpdateError('Enter a public GitHub repository as owner/repository.')
    return repo

def get_config(root):
    p=Path(root)/'config'/'updates.json'
    if not p.exists():return {'repo':'','automatic':False}
    data=json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or set(data)!={'repo','automatic'} or type(data['automatic']) is not bool:raise UpdateError('Update preferences are invalid. Save them again.')
    if data['repo']:valid_repo(data['repo'])
    return data

def set_config(root,repo,automatic):
    if type(automatic) is not bool:raise UpdateError('Invalid update preference.')
    if repo!='':repo=valid_repo(repo)
    data={'repo':repo,'automatic':automatic and bool(repo)}
    atomic_write(Path(root)/'config'/'updates.json',data)
    return data

def allowed_url(url):
    try:
        p=urlsplit(str(url));port=p.port
    except ValueError:return False
    return p.scheme=='https' and p.hostname in {'api.github.com','github.com','release-assets.githubusercontent.com','objects.githubusercontent.com','github-releases.githubusercontent.com'} and not p.username and not p.password and port in (None,443)

@contextmanager
def response_stream(client,url):
    for _ in range(5):
        if not allowed_url(url):raise UpdateError('Unexpected update download destination.')
        with client.stream('GET',url,headers={'Accept-Encoding':'identity',**({'Accept':'application/vnd.github+json'} if urlsplit(str(url)).hostname=='api.github.com' else {})}) as r:
            if r.status_code in (301,302,303,307,308):
                from urllib.parse import urljoin
                location=r.headers.get('location')
                if not location:raise UpdateError('GitHub returned a redirect without a destination.')
                url=urljoin(str(url),location);continue
            if r.status_code!=200:raise UpdateError(f'GitHub download returned HTTP {r.status_code}. Check repository access or retry later.')
            yield r
            return
    raise UpdateError('Too many update redirects.')

def request_bytes(client,url,limit):
    with response_stream(client,url) as r:
        chunks=bytearray()
        for chunk in r.iter_bytes():
            if len(chunks)+len(chunk)>limit:raise UpdateError('Update response exceeds the supported size.')
            chunks.extend(chunk)
        return bytes(chunks)

def select_release(releases,repo,current=VERSION):
    if not isinstance(releases,list):raise UpdateError('Invalid release list.')
    cv=version_key(current); candidates=[]
    for r in releases:
        if not isinstance(r,dict) or r.get('draft') or (cv[3] and r.get('prerelease')):continue
        tag=r.get('tag_name'); key=version_key(tag)
        if key is None or key<=cv or (cv[3] and not key[3]):continue
        version=tag.removeprefix('v'); name=f'FinTrack-Setup-{version}-x64.exe'
        assets=r.get('assets')
        if not isinstance(assets,list):continue
        names={a.get('name') for a in assets if isinstance(a,dict) and isinstance(a.get('name'),str)}
        if not {name,'SHA256SUMS.txt'}<=names:continue
        candidates.append((key,{'version':version,'tag':tag,'name':name,'notes':str(r.get('body') or '')[:4000]}))
    return max(candidates,key=lambda x:x[0])[1] if candidates else None

def check(repo,client):
    valid_repo(repo)
    raw=request_bytes(client,f'https://api.github.com/repos/{repo}/releases?per_page=30',2*1024*1024)
    return select_release(json.loads(raw),repo)

def checksum_for(raw,name):
    matches=[]
    try:lines=raw.decode('ascii').splitlines()
    except UnicodeError:raise UpdateError('Installer checksum file has invalid encoding.') from None
    for line in lines:
        m=re.fullmatch(r'([0-9a-fA-F]{64})\s+\*?([^\r\n]+)',line.strip())
        if m and m.group(2)==name:matches.append(m.group(1).lower())
    if len(matches)!=1:raise UpdateError('Installer checksum is missing or ambiguous.')
    return matches[0]

def download(root,repo,release,client,progress=None,*,progress_detail=None,cancelled=None):
    # Derive URLs, never follow arbitrary asset URLs from API responses.
    valid_repo(repo);tag=release['tag'];version=release['version'];name=release['name']
    if version_key(tag) is None or tag.removeprefix('v')!=version or name!=f'FinTrack-Setup-{version}-x64.exe' or version_key(tag)<=version_key(VERSION):raise UpdateError('Invalid or outdated installer selection.')
    base=f'https://github.com/{repo}/releases/download/{tag}/'
    def check_cancelled():
        if cancelled and cancelled():raise UpdateError('Download cancelled. No installer was installed.')
    check_cancelled()
    digest=checksum_for(request_bytes(client,base+'SHA256SUMS.txt',65536),name)
    check_cancelled()
    folder=Path(root)/'updates';folder.mkdir(parents=True,exist_ok=True);dest=folder/name
    fd,tmp_name=tempfile.mkstemp(prefix='.download-',suffix='.tmp',dir=folder)
    tmp=Path(tmp_name)
    try:
        with os.fdopen(fd,'wb') as f:
            digest_actual=hashlib.sha256();size=0;magic=bytearray()
            with response_stream(client,base+name) as response:
                if response.headers.get('content-encoding','identity').lower()!='identity':raise UpdateError('Unexpected installer content encoding.')
                length=response.headers.get('content-length');total=None
                if length is not None:
                    if not length.isdigit() or len(length)>12:raise UpdateError('Invalid installer content length.')
                    total=int(length)
                    if total>MAX_INSTALLER:raise UpdateError('Installer exceeds the supported download size.')
                if progress_detail:progress_detail(0,total)
                for chunk in response.iter_bytes(chunk_size=65536):
                    check_cancelled();size+=len(chunk)
                    if size>MAX_INSTALLER:raise UpdateError('Installer exceeds the supported download size.')
                    if len(magic)<2:magic.extend(chunk[:2-len(magic)])
                    digest_actual.update(chunk);f.write(chunk)
                    if progress:progress(size)
                    if progress_detail:progress_detail(size,total)
            check_cancelled()
            if total is not None and size!=total:raise UpdateError('Installer download was truncated or length changed. Retry.')
            if magic!=b'MZ':raise UpdateError('Downloaded file is not a Windows installer. Nothing installed.')
            if digest_actual.hexdigest()!=digest:raise UpdateError('Installer checksum mismatch. Nothing installed.')
            f.flush();os.fsync(f.fileno())
        check_cancelled()
        os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    return dest

def client():return httpx.Client(timeout=httpx.Timeout(60,connect=15),follow_redirects=False,trust_env=False)
