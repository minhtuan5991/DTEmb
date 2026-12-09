"""Extract and exercise the delivered ZIP using only its bundled fixtures and engines."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from muitheu import APP_NAME, __version__


def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def main():
    archive=ROOT/f'release/{APP_NAME}-{__version__}-Windows-x64.zip'
    expected=json.loads((ROOT/f'release/SHA256SUMS-{__version__}.json').read_text(encoding='utf-8'))
    assert digest(archive)==expected['sha256']
    portable=ROOT/'.runtime'/f'portable-{__version__}'
    portable.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as zipped:
        for name in zipped.namelist():(portable/name).resolve().relative_to(portable.resolve())
        zipped.extractall(portable)
        for entry in zipped.infolist():
            if not entry.is_dir():
                import zlib
                assert zlib.crc32((portable/entry.filename).read_bytes())==entry.CRC,entry.filename
    portable=portable/APP_NAME
    exe=portable/(APP_NAME+'.exe')
    assert digest(exe)==expected['critical_files'][APP_NAME+'.exe']
    target=ROOT/'.runtime'/f'portable-test-{__version__}';target.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy();env['PATH']=r'C:\Windows\System32;C:\Windows;C:\Windows\System32\Wbem'
    env['DTEMB_NO_UPDATE']='1'
    env.pop('QT_QPA_PLATFORM',None);env['MUITHEU_LOG_DIR']=str(target/'logs')
    productivity={'lettering':{'stitches':2444},'vietnamese':{'stitches':4370},'blend':{'stitches':7310}}
    checks={}
    fixtures=(('lettering','examples/productivity/Chu_theu_va_phoi_mau.muitheu',productivity['lettering']['stitches']),
              ('vietnamese','examples/productivity/Chu_tieng_Viet.muitheu',productivity['vietnamese']['stitches']),
              ('blend','examples/productivity/Phoi_hai_mau_thu_nghiem.muitheu',productivity['blend']['stitches']),
              ('objects','examples/objects/Chinh_vung_va_Satin.muitheu',9772),
              ('legacy','examples/legacy/Huy_hieu_Saigon_0.1.2.muitheu',12364))
    for name,path,count in fixtures:
        out=target/name
        process=subprocess.run([str(exe),str(portable/path),'--smoke-test',str(out)],cwd=portable,env=env,
                               capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=280)
        assert process.returncode==0,(name,process.returncode,process.stderr)
        smoke=json.loads((out/'smoke.json').read_text(encoding='utf-8'))
        report=json.loads(next(Path(p) for p in smoke['files'] if p.endswith('_report.json')).read_text(encoding='utf-8'))
        assert len({Path(p).parent for p in smoke['files']})==1 and Path(smoke['files'][0]).parent.parent==out
        assert smoke['frozen'] and smoke['ready'] and smoke['version']==__version__ and smoke['stitches']==count
        assert smoke['playback_matches_commands']
        assert len(report['readback'])==5 and all(r['coordinates_match'] for r in report['readback'].values())
        if name in {'lettering','vietnamese'}:
            assert smoke['productivity']['batch_jobs_checked']==2
            reports=list((out/'batch').rglob('*_report.json'));assert len(reports)==2
            for path in reports:
                results=json.loads(path.read_text(encoding='utf-8'))['readback']
                assert len(results)==2 and all(r['coordinates_match'] for r in results.values())
        if name=='blend':assert smoke['productivity']['blend_groups']==1
        checks[name]={'stitches':count,'readback':report['readback'],'frozen':True,'ready':True,
                      'productivity':smoke['productivity']}
        print(name,'ok',count,flush=True)
    out=target/'svg'
    process=subprocess.run([str(exe),str(portable/'examples/import/Mang_vector.svg'),'--cli','--engine','inkstitch',
                            '--format','dst','pes','exp','jef','vp3','--output',str(out),'--overwrite'],cwd=portable,env=env,
                           capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=280)
    assert process.returncode==0,(process.returncode,process.stderr)
    report=json.loads(next(out.rglob('*_report.json')).read_text(encoding='utf-8'))
    assert report['stitches']==2983 and len(report['readback'])==5 and all(r['coordinates_match'] for r in report['readback'].values())
    checks['svg']={'stitches':report['stitches'],'readback':report['readback']}
    receipt={'version':__version__,'zip_crc_ok':True,'files_checked':expected['files'],
             'isolated_path':env['PATH'],'portable_root':str(portable),'exe_sha256':digest(exe),
             'zip_sha256':digest(archive),'checks':checks}
    destination=ROOT/f'release/PORTABLE-CHECK-{__version__}.json'
    destination.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Portable checks passed; '+str(destination),flush=True)


if __name__=='__main__':main()
