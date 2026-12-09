"""Add current source, input fixtures and all required licenses to the portable app."""
from importlib.metadata import distribution
from pathlib import Path
import shutil,sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from muitheu import APP_NAME

FIXTURES=(
 'Huy_hieu_Saigon.png','Chu_O_trong_va_trang.png','Chuyen_sac_nhieu_hat.png',
 'legacy/Huy_hieu_Saigon_0.1.2.muitheu','legacy/Huy_hieu_Saigon_0.1.2.commands.sha256',
 'advanced/Huy_hieu_Saigon_nang_cao.muitheu','advanced/Chu_O_trong_va_trang_nang_cao.muitheu',
 'inkstitch/Mang_vector.muitheu','objects/Chinh_vung_va_Satin.muitheu',
 'productivity/Chu_theu_va_phoi_mau.muitheu','productivity/Chu_tieng_Viet.muitheu',
 'productivity/Phoi_hai_mau_thu_nghiem.muitheu','productivity/Danh_sach_ten.csv',
 'import/Mang_vector.svg','import/Mang_vector.pdf')
DOCUMENTS=('UPDATES.md','ARCHITECTURE.md','CHANGELOG.md')
SOURCE_FILES=('run_app.py','pyproject.toml','requirements.txt','requirements-dev.txt','MuiTheu.spec',
              'README.md','THIRD_PARTY_NOTICES.md','Mo-DTEmb.cmd','.gitignore','.gitattributes')

def copy_file(source,target):
    target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)

def source_ignore(directory,names):
    result={name for name in names if name=='__pycache__' or name.endswith(('.exe','.pyc','.partial'))}
    if Path(directory).name=='inkstitch':result.add('runtime')
    return result

def main():
    destination=ROOT/'dist'/APP_NAME;source=destination/'source'
    if not (destination/(APP_NAME+'.exe')).is_file():raise RuntimeError('Build the app first.')
    for filename in ('README.md','THIRD_PARTY_NOTICES.md'):copy_file(ROOT/filename,destination/filename)
    for name in DOCUMENTS:
        copy_file(ROOT/'docs'/name,destination/'docs'/name)
        copy_file(ROOT/'docs'/name,source/'docs'/name)
    for name in FIXTURES:
        copy_file(ROOT/'examples'/name,destination/'examples'/name)
        copy_file(ROOT/'examples'/name,source/'examples'/name)
    shutil.copytree(ROOT/'muitheu',source/'muitheu',dirs_exist_ok=True,ignore=source_ignore)
    for name in SOURCE_FILES:copy_file(ROOT/name,source/name)
    for name in ('tools','tests','.github'):
        shutil.copytree(ROOT/name,source/name,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(ROOT/'third_party',source/'third_party',dirs_exist_ok=True)
    licenses=destination/'licenses'
    for filename in ('LICENSE','NOTICE','THIRD-PARTY-NOTICES.md','ORIGIN.json'):
        copy_file(ROOT/'muitheu/vendor/zigzag'/filename,licenses/'ZigZag'/filename)
    for filename in ('LICENSE','README.md'):
        copy_file(ROOT/'third_party/InkStitch'/filename,licenses/'InkStitch'/filename)
    copy_file(ROOT/'muitheu/vendor/inkstitch/ORIGIN.json',licenses/'InkStitch/ORIGIN.json')
    shutil.copytree(ROOT/'third_party/Qt',licenses/'Qt',dirs_exist_ok=True)
    for name in ('PySide6-Essentials','shiboken6','Pillow','numpy','opencv-python-headless','shapely',
                 'pyembroidery','pyinstaller','reportlab','charset-normalizer','pypdf','svgelements','defusedxml'):
        dist=distribution(name)
        for file in dist.files or []:
            filename=Path(file).name.lower()
            if 'license' in filename or filename.startswith('copying') or 'licenses' in str(file).lower():
                path=Path(dist.locate_file(file))
                if path.is_file():copy_file(path,licenses/name/str(file).replace('..','up'))
    license_file=Path(sys.base_prefix)/'LICENSE.txt'
    if license_file.is_file():copy_file(license_file,licenses/'Python-LICENSE.txt')
    print('Prepared current source, fixtures and licenses: '+str(destination))

if __name__=='__main__':main()
