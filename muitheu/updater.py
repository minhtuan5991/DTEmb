"""Public GitHub release updates, verified downloads and staged Windows installs."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json,os,re,shutil,stat,subprocess,sys,tempfile,uuid,zipfile
from pathlib import Path,PurePosixPath
from urllib.parse import urlparse
from urllib.request import Request,urlopen

from . import __version__
from .artwork import check_cancel
from .models import DigitizeError

REPOSITORY='minhtuan5991/DTEmb'
API='https://api.github.com/repos/'+REPOSITORY
MAX_ZIP=2_000_000_000
MAX_UNPACKED=12_000_000_000


def version_tuple(value):
    match=re.fullmatch(r'v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})',str(value))
    if not match:raise DigitizeError('Phiên bản cập nhật không hợp lệ.')
    return tuple(map(int,match.groups()))


def update_home():return Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'DTEmb/updater'


def _json_url(url):
    request=Request(url,headers={'User-Agent':'DTEmb/'+__version__,'Accept':'application/vnd.github+json'})
    with urlopen(request,timeout=15) as response:
        raw=response.read(2_000_001)
    if len(raw)>2_000_000:raise DigitizeError('Thông tin bản cập nhật quá lớn.')
    return json.loads(raw)


@dataclass(frozen=True)
class UpdateRelease:
    version:str
    url:str
    sha256:str
    size:int
    notes:str
    page:str


def parse_release(data,current=__version__):
    if data.get('draft') or data.get('prerelease'):return None
    tag=data.get('tag_name','');version=tag.removeprefix('v')
    if version_tuple(version)<=version_tuple(current):return None
    expected=f'DTEmb-{version}-Windows-x64.zip'
    asset=next((a for a in data.get('assets',[]) if a.get('name')==expected and a.get('state')=='uploaded'),None)
    if not asset:raise DigitizeError('Bản mới chưa có bộ cài Windows hoàn chỉnh.')
    digest=str(asset.get('digest',''))
    if not re.fullmatch(r'sha256:[0-9a-fA-F]{64}',digest):raise DigitizeError('GitHub chưa cung cấp SHA-256 của bộ cập nhật. Thử lại sau.')
    size=asset.get('size')
    if type(size) is not int or not 0<size<=MAX_ZIP:raise DigitizeError('Kích thước bộ cập nhật không hợp lệ.')
    url=str(asset.get('browser_download_url',''))
    prefix='https://github.com/'+REPOSITORY+'/releases/download/'+tag+'/'
    if url!=prefix+expected:raise DigitizeError('Địa chỉ bộ cập nhật không thuộc repository DTEmb.')
    return UpdateRelease(version,url,digest[7:].lower(),size,str(data.get('body') or '')[:12000],
                         'https://github.com/'+REPOSITORY+'/releases/tag/'+tag)


def check_latest(current=__version__):return parse_release(_json_url(API+'/releases/latest'),current)


def load_preferences():
    path=update_home()/'preferences.json'
    try:
        if path.stat().st_size>10000:return {'automatic':True}
        data=json.loads(path.read_text(encoding='utf-8'))
        return {'automatic':data.get('automatic',True) is True}
    except (OSError,ValueError,AttributeError):return {'automatic':True}


def save_preferences(automatic):
    folder=update_home();folder.mkdir(parents=True,exist_ok=True)
    temp=folder/'preferences.json.tmp';temp.write_text(json.dumps({'automatic':bool(automatic)}),encoding='utf-8')
    os.replace(temp,folder/'preferences.json')


def _member_path(name):
    if not name or '\\' in name or ':' in name or name.startswith('/'):
        raise DigitizeError('Bộ cập nhật chứa đường dẫn không hợp lệ.')
    path=PurePosixPath(name)
    if any(p in ('','.','..') for p in name.split('/')):raise DigitizeError('Bộ cập nhật chứa đường dẫn không an toàn.')
    if any(part in ('','..','.') or part.endswith((' ','.')) or
           part.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}
           for part in path.parts):raise DigitizeError('Bộ cập nhật chứa đường dẫn không an toàn.')
    return path


def inspect_archive(archive):
    entries=archive.infolist()
    if not entries or len(entries)>20000 or sum(e.file_size for e in entries)>MAX_UNPACKED:
        raise DigitizeError('Bộ cập nhật vượt giới hạn giải nén.')
    seen=set()
    for entry in entries:
        _member_path(entry.orig_filename.rstrip('/'))
        _member_path(entry.filename.rstrip('/'))
        if stat.S_IFMT(entry.external_attr>>16)==stat.S_IFLNK:raise DigitizeError('Bộ cập nhật chứa liên kết không được hỗ trợ.')
        name=entry.filename.rstrip('/')
        if name=='DTEmb':continue
        if not name.startswith('DTEmb/'):raise DigitizeError('Gói cập nhật phải chứa thư mục DTEmb.')
        key=name[6:].casefold()
        if key in seen:raise DigitizeError('Bộ cập nhật có tên file trùng nhau.')
        seen.add(key)
    if 'dtemb.exe' not in seen or 'installed-files.json' not in seen:raise DigitizeError('Bộ cập nhật thiếu DTEmb.exe hoặc danh sách file cài đặt.')
    return entries


def verify_stage(stage,version):
    path=stage/'installed-files.json'
    if path.stat().st_size>8_000_000:raise DigitizeError('Danh sách file cập nhật quá lớn.')
    manifest=json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('version')!=version or not isinstance(manifest.get('files'),dict):raise DigitizeError('Phiên bản trong gói cập nhật không khớp.')
    if not manifest['files'] or len(manifest['files'])>20000:raise DigitizeError('Danh sách file cập nhật không hợp lệ.')
    actual={p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file()}
    if actual!=set(manifest['files'])|{'installed-files.json'}:raise DigitizeError('Danh sách file cập nhật không đầy đủ.')
    for name,digest in manifest['files'].items():
        _member_path(name)
        if not re.fullmatch('[0-9a-f]{64}',str(digest)):raise DigitizeError('SHA-256 trong gói cập nhật không hợp lệ.')
        target=(stage/name).resolve();target.relative_to(stage.resolve())
        with target.open('rb') as stream:
            from hashlib import file_digest
            if file_digest(stream,'sha256').hexdigest()!=digest:raise DigitizeError('File giải nén không khớp SHA-256: '+name)
    return manifest


def download_and_stage(release,install_root,*,cancel=None,progress=None):
    install_root=Path(install_root).resolve()
    if install_root.name!='DTEmb' or not (install_root/'installed-files.json').is_file():
        raise DigitizeError('Bản này cần giải nén bộ portable mới vào thư mục DTEmb trước khi tự cập nhật.')
    folder=update_home()/uuid.uuid4().hex;folder.mkdir(parents=True)
    archive_path=folder/'download.zip';stage=install_root.parent/('.DTEmb-stage-'+folder.name)
    content=install_root.parent/('.DTEmb-unpack-'+folder.name)
    try:
        digest=sha256();count=0
        request=Request(release.url,headers={'User-Agent':'DTEmb/'+__version__})
        with urlopen(request,timeout=30) as response,archive_path.open('wb') as stream:
            final=urlparse(response.geturl())
            if final.scheme!='https' or final.hostname not in ('github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'):
                raise DigitizeError('Máy chủ tải cập nhật không hợp lệ.')
            while True:
                check_cancel(cancel);chunk=response.read(1024*1024)
                if not chunk:break
                count+=len(chunk)
                if count>release.size:raise DigitizeError('Bộ cập nhật tải về vượt kích thước công bố.')
                digest.update(chunk);stream.write(chunk)
                if progress:progress(min(80,int(count/release.size*80)),f'Đang tải DTEmb {release.version} · {count//1048576}/{release.size//1048576} MB')
        if count!=release.size or digest.hexdigest()!=release.sha256:raise DigitizeError('Bộ cập nhật tải về không khớp SHA-256 hoặc kích thước.')
        check_cancel(cancel)
        with zipfile.ZipFile(archive_path) as archive:
            entries=inspect_archive(archive)
            if shutil.disk_usage(install_root.parent).free<sum(e.file_size for e in entries)+100_000_000:
                raise DigitizeError('Không đủ dung lượng để chuẩn bị bản cập nhật.')
            content.mkdir()
            for i,entry in enumerate(entries):
                check_cancel(cancel);archive.extract(entry,content)
                if progress and i%100==0:progress(80+int((i+1)/len(entries)*15),'Đang giải nén bản mới…')
        inner=(content/'DTEmb').resolve();inner.relative_to(content.resolve())
        if stage.resolve().parent!=install_root.parent:raise DigitizeError('Thư mục chuẩn bị cập nhật không hợp lệ.')
        inner.rename(stage);content.rmdir()
        verify_stage(stage,release.version);check_cancel(cancel)
        job={'schema':1,'id':folder.name,'version':release.version,'install':str(install_root),'stage':str(stage),
             'backup':str(install_root.parent/('.DTEmb-backup-'+folder.name)),'phase':'ready','pid':os.getpid(),'restart':False}
        job_path=folder/'job.json';job_path.write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf-8')
        shutil.copy2(Path(__file__).parent/'assets/apply-update.ps1',folder/'apply-update.ps1')
        (update_home()/'active-job.json').write_text(json.dumps({'job':str(job_path)}),encoding='utf-8')
        archive_path.unlink()
        if progress:progress(100,'Đã sẵn sàng; bản mới sẽ cài khi đóng DTEmb.')
        return job_path
    except BaseException:
        if stage.exists() and stage.resolve().parent==install_root.parent and stage.name=='.DTEmb-stage-'+folder.name:shutil.rmtree(stage)
        if content.exists() and content.resolve().parent==install_root.parent and content.name=='.DTEmb-unpack-'+folder.name:shutil.rmtree(content)
        if folder.exists() and folder.resolve().parent==update_home().resolve():shutil.rmtree(folder)
        raise


def pending_job(install_root):
    try:
        marker=update_home()/'active-job.json'
        if marker.stat().st_size>10000:return None
        path=Path(json.loads(marker.read_text(encoding='utf-8'))['job']).resolve()
        path.relative_to(update_home().resolve())
        if path.name!='job.json' or path.stat().st_size>10000:return None
        job=json.loads(path.read_text(encoding='utf-8-sig'))
        if Path(job['install']).resolve()!=Path(install_root).resolve():return None
        if job.get('phase')=='ready' and version_tuple(job['version'])>version_tuple(__version__) and Path(job['stage']).is_dir():return path
        if job.get('phase')=='installed' and job.get('version')==__version__:return path
    except (OSError,ValueError,KeyError,TypeError):pass
    return None


def launch_installer(job_path,*,restart=False,finalize=False):
    job_path=Path(job_path).resolve();job_path.relative_to(update_home().resolve())
    job=json.loads(job_path.read_text(encoding='utf-8-sig'))
    if finalize:
        if job.get('version')!=__version__:return
        (job_path.parent/'healthy.json').write_text(json.dumps({'version':__version__}),encoding='utf-8')
    else:
        job.update(pid=os.getpid(),restart=bool(restart));job_path.write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf-8')
    powershell=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    if not powershell.is_file():raise DigitizeError('Không tìm thấy Windows PowerShell để cài cập nhật.')
    args=[str(powershell),'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(job_path.parent/'apply-update.ps1'),'-Job',str(job_path)]
    if finalize:args.append('-Finalize')
    subprocess.Popen(args,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
