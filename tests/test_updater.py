import io,json,hashlib,os,stat,subprocess,sys,zipfile
from pathlib import Path
from threading import Event
import pytest

from muitheu import __version__,updater
from muitheu.models import DigitizeError,Cancelled

def release_data(version='0.9.0'):
    name=f'DTEmb-{version}-Windows-x64.zip'
    return {'tag_name':'v'+version,'body':'Changes','draft':False,'prerelease':False,'assets':[
        {'name':name,'state':'uploaded','size':12,'digest':'sha256:'+'a'*64,
         'browser_download_url':'https://github.com/'+updater.REPOSITORY+'/releases/download/v'+version+'/'+name}]}

def test_only_complete_new_stable_release_from_official_repo():
    data=release_data();result=updater.parse_release(data,current='0.8.0')
    assert result.version=='0.9.0' and result.sha256=='a'*64
    assert updater.parse_release(data,current='0.9.0') is None
    assert updater.parse_release(data,current='1.0.0') is None
    for field in ('draft','prerelease'):
        changed={**data,field:True};assert updater.parse_release(changed,current='0.8.0') is None
    for key,value in [('digest',None),('size',-1),('size',True),('browser_download_url','https://evil.test/app.zip')]:
        changed=release_data();changed['assets'][0][key]=value
        with pytest.raises(DigitizeError):updater.parse_release(changed,current='0.8.0')
    with pytest.raises(DigitizeError):updater.parse_release({**data,'assets':[]},current='0.8.0')

@pytest.mark.parametrize('name',['../outside','/absolute','DTEmb/../outside','DTEmb/a\\b','DTEmb/C:/x',
    'DTEmb/CON.txt','DTEmb/a.','DTEmb/a /x','DTEmb/./a','DTEmb//a'])
def test_unsafe_archive_paths_rejected(name):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as z:
        z.writestr('DTEmb/DTEmb.exe',b'app');z.writestr('DTEmb/installed-files.json','{}')
        entry=zipfile.ZipInfo();entry.filename=name;z.writestr(entry,b'bad')
    with zipfile.ZipFile(stream) as z,pytest.raises(DigitizeError):updater.inspect_archive(z)

def test_duplicate_and_symlink_members_rejected():
    for unsafe in ('duplicate','link'):
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as z:
            z.writestr('DTEmb/DTEmb.exe',b'app');z.writestr('DTEmb/installed-files.json','{}')
            item=zipfile.ZipInfo('DTEmb/dtemb.EXE' if unsafe=='duplicate' else 'DTEmb/link')
            if unsafe=='link':item.external_attr=(stat.S_IFLNK|0o777)<<16
            z.writestr(item,b'x')
        with zipfile.ZipFile(stream) as z,pytest.raises(DigitizeError):updater.inspect_archive(z)

def make_install(root,version,files):
    root.mkdir(parents=True,exist_ok=True)
    for name,content in files.items():
        target=root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
    manifest={'version':version,'files':{name:hashlib.sha256(value).hexdigest() for name,value in files.items()}}
    (root/'installed-files.json').write_text(json.dumps(manifest),encoding='utf-8')

def archive_bytes(tmp_path,version='0.9.0'):
    root=tmp_path/'payload'/'DTEmb';make_install(root,version,{'DTEmb.exe':b'new app','_internal/data.txt':b'new'})
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as z:
        for file in root.rglob('*'):
            if file.is_file():z.write(file,'DTEmb/'+file.relative_to(root).as_posix())
    return stream.getvalue()

def mock_download(monkeypatch,data):
    class Response(io.BytesIO):
        def geturl(self):return 'https://release-assets.githubusercontent.com/asset.zip'
    monkeypatch.setattr(updater,'urlopen',lambda *a,**kw:Response(data))
    return updater.UpdateRelease('0.9.0','https://github.com/'+updater.REPOSITORY+'/asset',hashlib.sha256(data).hexdigest(),len(data),'','')

def test_download_verified_and_staged_then_detected(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'appdata'))
    root=tmp_path/'install'/'DTEmb';make_install(root,'0.8.0',{'DTEmb.exe':b'old'})
    release=mock_download(monkeypatch,archive_bytes(tmp_path));progress=[]
    job=updater.download_and_stage(release,root,progress=lambda p,m:progress.append(p))
    data=json.loads(job.read_text());stage=Path(data['stage'])
    assert data['phase']=='ready' and root.joinpath('DTEmb.exe').read_bytes()==b'old'
    assert updater.verify_stage(stage,'0.9.0')['version']=='0.9.0'
    assert updater.pending_job(root)==job and progress[-1]==100
    assert not (job.parent/'download.zip').exists()
    (stage/'DTEmb.exe').write_bytes(b'corruption')
    with pytest.raises(DigitizeError):updater.verify_stage(stage,'0.9.0')

def test_corruption_and_cancel_leave_install_untouched(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'appdata'))
    root=tmp_path/'install'/'DTEmb';make_install(root,'0.8.0',{'DTEmb.exe':b'old'})
    data=archive_bytes(tmp_path);release=mock_download(monkeypatch,data)
    bad=updater.UpdateRelease(release.version,release.url,'b'*64,release.size,'','')
    with pytest.raises(DigitizeError):updater.download_and_stage(bad,root)
    event=Event();event.set()
    with pytest.raises(Cancelled):updater.download_and_stage(release,root,cancel=event)
    assert root.joinpath('DTEmb.exe').read_bytes()==b'old'
    assert not list(root.parent.glob('.DTEmb-*'))
    assert not list(updater.update_home().glob('*/job.json'))

def test_manifest_requires_complete_file_list(tmp_path):
    make_install(tmp_path,'0.9.0',{'DTEmb.exe':b'new'})
    (tmp_path/'unlisted').write_text('extra')
    with pytest.raises(DigitizeError):updater.verify_stage(tmp_path,'0.9.0')

@pytest.mark.skipif(sys.platform!='win32',reason='Windows update helper')
def test_installer_swap_preserves_user_files_recovers_edits_and_finalizes(tmp_path):
    root=tmp_path/'install'/'DTEmb';make_install(root,'0.8.0',{'DTEmb.exe':b'old','source/example.txt':b'original'})
    (root/'source/example.txt').write_bytes(b'user edited owned file')
    user=root/'My projects'/'Tên.muitheu';user.parent.mkdir();user.write_bytes(b'user project')
    job_dir=tmp_path/'jobs';job_dir.mkdir();key='a'*32;stage=root.parent/('.DTEmb-stage-'+key);backup=root.parent/('.DTEmb-backup-'+key)
    make_install(stage,'0.9.0',{'DTEmb.exe':b'new','source/example.txt':b'new example'})
    data={'id':key,'version':'0.9.0','install':str(root),'stage':str(stage),'backup':str(backup),
          'phase':'ready','pid':0,'restart':False}
    path=job_dir/'job.json';path.write_text(json.dumps(data),encoding='utf-8')
    script=Path(updater.__file__).parent/'assets/apply-update.ps1'
    command=['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(script),'-Job',str(path)]
    result=subprocess.run(command,capture_output=True,timeout=30)
    assert result.returncode==0,(result.stderr,(job_dir/'error.log').read_text(encoding='utf-8-sig') if (job_dir/'error.log').exists() else '')
    assert (root/'DTEmb.exe').read_bytes()==b'new' and user.read_bytes()==b'user project'
    assert (job_dir/'recovered/source/example.txt').read_bytes()==b'user edited owned file'
    assert backup.is_dir() and json.loads(path.read_text(encoding='utf-8-sig'))['phase']=='installed'
    (job_dir/'healthy.json').write_text(json.dumps({'version':'0.9.0'}))
    result=subprocess.run(command+['-Finalize'],capture_output=True,timeout=30)
    assert result.returncode==0 and not backup.exists() and user.is_file()

@pytest.mark.skipif(sys.platform!='win32',reason='Windows update helper')
def test_installer_rejects_outside_stage_and_preserves_conflicting_user_file(tmp_path):
    root=tmp_path/'DTEmb';make_install(root,'0.8.0',{'DTEmb.exe':b'old'})
    (root/'user.txt').write_bytes(b'valuable');key='b'*32;stage=root.parent/('.DTEmb-stage-'+key)
    make_install(stage,'0.9.0',{'DTEmb.exe':b'new','user.txt':b'new managed file'})
    path=tmp_path/'job.json';data={'id':key,'version':'0.9.0','install':str(root),'stage':str(tmp_path/'outside'),
        'backup':str(tmp_path/('.DTEmb-backup-'+key)),'pid':0,'phase':'ready','restart':False}
    script=Path(updater.__file__).parent/'assets/apply-update.ps1'
    cmd=['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(script),'-Job',str(path)]
    path.write_text(json.dumps(data));assert subprocess.run(cmd,capture_output=True,timeout=30).returncode!=0
    data['stage']=str(stage);path.write_text(json.dumps(data))
    assert subprocess.run(cmd,capture_output=True,timeout=30).returncode!=0
    assert (root/'user.txt').read_bytes()==b'valuable' and (root/'DTEmb.exe').read_bytes()==b'old'

def test_preferences_and_stale_marker_are_safe(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path));assert updater.load_preferences()['automatic']
    updater.save_preferences(False);assert not updater.load_preferences()['automatic']
    (updater.update_home()/'active-job.json').write_text(json.dumps({'job':str(tmp_path.parent/'outside.json')}))
    assert updater.pending_job(tmp_path/'DTEmb') is None

@pytest.mark.skipif(sys.platform!='win32',reason='Windows helper path')
def test_installer_launch_uses_absolute_system_path_with_empty_path(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    job=updater.update_home()/('c'*32)/'job.json';job.parent.mkdir(parents=True)
    job.write_text(json.dumps({'version':__version__,'phase':'ready'}))
    monkeypatch.setenv('PATH','')
    calls=[];monkeypatch.setattr(updater.subprocess,'Popen',lambda args,**kw:calls.append((args,kw)))
    updater.launch_installer(job)
    executable=Path(calls[0][0][0])
    assert executable.is_absolute() and executable.is_file()
    assert executable.name=='powershell.exe' and 'WindowsPowerShell' in str(executable)
    assert calls[0][1]['creationflags']==subprocess.CREATE_NO_WINDOW

def test_manual_update_check_failure_does_not_lock_editor(qtbot,monkeypatch,tmp_path):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    from PySide6.QtWidgets import QMainWindow
    from muitheu.update_ui import UpdateController
    window=QMainWindow();window.exporting=False;qtbot.addWidget(window)
    controller=UpdateController(window)
    def offline():raise OSError('offline')
    monkeypatch.setattr(updater,'check_latest',offline)
    controller.check();qtbot.waitUntil(lambda:not controller.busy,timeout=5000)
    assert 'offline' in controller.message
    monkeypatch.setattr(updater,'check_latest',lambda:None)
    controller.check();qtbot.waitUntil(lambda:not controller.busy,timeout=5000)
    assert 'mới nhất' in controller.message and controller.root is None
    controller.show();assert controller.dialog.isVisible();controller.dialog.close()

@pytest.mark.skipif(sys.platform!='win32',reason='Windows PowerShell 5.1 compatibility')
def test_release_and_update_scripts_parse_in_windows_powershell():
    root=Path(__file__).resolve().parents[1]
    for path in (root/'tools/build.ps1',root/'tools/clean_workspace.ps1',root/'muitheu/assets/apply-update.ps1'):
        script='$tokens=$null;$errors=$null;[System.Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$tokens,[ref]$errors) | Out-Null;if ($errors.Count) { $errors | Out-String | Write-Output;exit 1 }'
        # Quote the path as a PowerShell string literal.
        command=script.replace('$args[0]',"'"+str(path).replace("'","''")+"'")
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],capture_output=True,timeout=30)
        assert result.returncode==0,(path.name,result.stdout,result.stderr)
