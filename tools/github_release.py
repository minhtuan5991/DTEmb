"""Publish using existing Git Credential Manager credentials; never print tokens."""
import argparse,json,os,subprocess,sys
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError

REPO='minhtuan5991/DTEmb'


def credential():
    token=os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    if token:return token
    result=subprocess.run(['git','credential-manager','get'],input='protocol=https\nhost=github.com\nusername=minhtuan5991\n\n',
        text=True,capture_output=True,timeout=30,env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'never'})
    if result.returncode:raise RuntimeError('GitHub credentials are unavailable in Git Credential Manager.')
    values=dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)
    if not values.get('password'):raise RuntimeError('GitHub credential helper returned no access token.')
    return values['password']


def api(path,method='GET',data=None,token=None):
    headers={'User-Agent':'DTEmb-maintainer','Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28',
             'Authorization':'Bearer '+(token or credential())}
    body=json.dumps(data).encode() if data is not None else None
    if body is not None:headers['Content-Type']='application/json'
    with urlopen(Request('https://api.github.com'+path,data=body,headers=headers,method=method),timeout=60) as response:
        return json.load(response) if response.status!=204 else None


def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['inspect','create','publish'])
    parser.add_argument('--version');parser.add_argument('--notes-file',type=Path)
    parser.add_argument('--replace-draft-assets',action='store_true')
    args=parser.parse_args();token=credential()
    ci=os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')==REPO
    user={'login':'github-actions[bot]','id':None} if ci else api('/user',token=token)
    if not ci and user['login'].lower()!='minhtuan5991':raise RuntimeError('Unexpected authenticated GitHub account.')
    try:repo=api('/repos/'+REPO,token=token)
    except HTTPError as exc:
        if exc.code!=404:raise
        repo=None
    if args.command=='inspect':
        print(json.dumps({'account':user['login'],'id':user['id'],'repository':repo and repo['html_url'],'private':repo and repo['private']}));return
    if args.command=='create':
        if repo is None:
            repo=api('/user/repos','POST',{'name':'DTEmb','description':'DTEmb — Vietnamese offline embroidery digitizer for Windows',
                     'private':False,'auto_init':False,'has_projects':False,'has_wiki':False},token)
        if repo['private']:raise RuntimeError('An existing private repository will not be made public automatically.')
        print(json.dumps({'repository':repo['html_url'],'created_or_ready':True}));return
    if not args.version or not args.notes_file:parser.error('publish requires --version and --notes-file')
    root=Path(__file__).resolve().parents[1];tag='v'+args.version
    # The tag endpoint only returns published releases. List authenticated drafts too.
    release=next((r for r in api('/repos/'+REPO+'/releases?per_page=100',token=token) if r['tag_name']==tag),None)
    if release is None:
        release=api('/repos/'+REPO+'/releases','POST',{'tag_name':tag,'target_commitish':'main','name':'DTEmb '+args.version,
                    'body':args.notes_file.read_text(encoding='utf-8'),'draft':True,'prerelease':False},token)
    if not release['draft']:raise RuntimeError('Refusing to overwrite an already published release.')
    paths=[root/f'release/DTEmb-{args.version}-Windows-x64.zip',root/f'release/SHA256SUMS-{args.version}.json',root/'release/update.json']
    existing={a['name']:a for a in release['assets']}
    for path in paths:
        from hashlib import file_digest
        with path.open('rb') as source:expected='sha256:'+file_digest(source,'sha256').hexdigest()
        if path.name in existing:
            asset=existing[path.name]
            if asset.get('digest')==expected and asset['size']==path.stat().st_size:
                print(json.dumps({'already_verified':path.name}),flush=True);continue
            if not args.replace_draft_assets:
                raise RuntimeError('Different draft asset already exists; refusing silent replacement: '+path.name)
            api('/repos/'+REPO+'/releases/assets/'+str(asset['id']),'DELETE',token=token)
        headers={'User-Agent':'DTEmb-maintainer','Authorization':'Bearer '+token,'Content-Type':'application/octet-stream',
                 'Content-Length':str(path.stat().st_size),'Accept':'application/vnd.github+json'}
        from urllib.parse import quote
        url=release['upload_url'].split('{')[0]+'?name='+quote(path.name)
        with path.open('rb') as stream:
            with urlopen(Request(url,data=stream,headers=headers,method='POST'),timeout=900) as response:asset=json.load(response)
        if asset.get('digest')!=expected or asset['size']!=path.stat().st_size:raise RuntimeError('Uploaded asset hash/size mismatch.')
        print(json.dumps({'uploaded':path.name,'bytes':asset['size'],'digest':asset.get('digest')}),flush=True)
    release=api('/repos/'+REPO+'/releases/'+str(release['id']),'PATCH',{'draft':False,'make_latest':'true'},token)
    print(json.dumps({'published':release['html_url']}),flush=True)


if __name__=='__main__':main()
