"""Fetch official pinned engines on developer/CI machines; never runs in the app."""
from __future__ import annotations
import argparse,hashlib,shutil,sys,zipfile
from pathlib import Path,PurePosixPath
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[1]
ENGINES={
 'inkstitch':{
  'url':'https://github.com/inkstitch/inkstitch/releases/download/v3.3.0/inkstitch-v3.3.0-windows-64bit.zip',
  'archive_sha256':'992a0aec0cf05ad3af1e68e89acd3a0ec65434f4e1d1a418eb54df106984addb',
  'prefix':'inkstitch/','target':'muitheu/vendor/inkstitch/runtime',
  'binary':'bin/inkstitch.exe','sha256':'81cfcaae81598171b3889c28dd51322e510cf87a6ff81906af36e2ce5c0b3a8f'},
 'zigzag':{
  'url':'https://github.com/simpsoka/zigzag/releases/download/v0.1.18/ZigZag-0.1.18-x86_64-windows.zip',
  'archive_sha256':'1ededf09e4389d70eca3856024fa57661cfb57c8daed590194af8617a5af5392',
  'prefix':'ZigZag-0.1.18-x86_64-windows/','target':'muitheu/vendor/zigzag',
  'only':['zigzag-cli.exe','LICENSE','NOTICE','THIRD-PARTY-NOTICES.md'],
  'binary':'zigzag-cli.exe','sha256':'ea61958aadcb8e56ee75616ee5dd2570484e0a8010c030afd1683d41692140bb'}
}

def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def bootstrap(name,cache):
    spec=ENGINES[name];target=ROOT/spec['target'];binary=target/spec['binary']
    if binary.is_file() and digest(binary)==spec['sha256']:
        print(name+': pinned runtime ready',flush=True);return
    cache.mkdir(parents=True,exist_ok=True);archive=cache/spec['url'].rsplit('/',1)[1]
    if not archive.is_file() or digest(archive)!=spec['archive_sha256']:
        temporary=archive.with_suffix('.partial')
        print('Downloading '+name+' official release…',flush=True)
        with urlopen(Request(spec['url'],headers={'User-Agent':'DTEmb-build'}),timeout=60) as source,temporary.open('wb') as out:
            shutil.copyfileobj(source,out,1024*1024)
        if digest(temporary)!=spec['archive_sha256']:
            temporary.unlink();raise RuntimeError(name+' archive SHA-256 mismatch')
        temporary.replace(archive)
    with zipfile.ZipFile(archive) as zipped:
        for entry in zipped.infolist():
            if entry.is_dir() or not entry.filename.startswith(spec['prefix']):continue
            name_in=entry.filename[len(spec['prefix']):];parts=PurePosixPath(name_in)
            if '\\' in name_in or ':' in name_in or parts.is_absolute() or '..' in parts.parts:raise RuntimeError('Unsafe upstream path')
            if spec.get('only') and name_in not in spec['only']:continue
            path=(target/name_in).resolve();path.relative_to(target.resolve());path.parent.mkdir(parents=True,exist_ok=True)
            with zipped.open(entry) as source,path.open('wb') as out:shutil.copyfileobj(source,out)
    if digest(binary)!=spec['sha256']:raise RuntimeError(name+' executable SHA-256 mismatch')
    print(name+': verified and extracted',flush=True)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--cache',type=Path,default=ROOT/'.runtime/downloads');args=parser.parse_args()
    for name in ENGINES:bootstrap(name,args.cache)

if __name__=='__main__':main()
