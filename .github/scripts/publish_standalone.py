"""Stage and publish verified Shiur Player candidates on the legacy update feed."""
import argparse, hashlib, json, pathlib, re, shutil, subprocess, zipfile

REPO = pathlib.Path(__file__).resolve().parents[2]
ROOT = REPO / 'standalone'

def digest(path):
 return hashlib.sha256(path.read_bytes()).hexdigest()

def git(*args):
 subprocess.run(['git',*args],cwd=REPO,check=True)

def stage():
 qa=REPO/'downloads/qa';qa.mkdir(parents=True,exist_ok=True)
 setup=f'shiur-player-setup-{VERSION}.exe'
 shutil.copy2(REPO/'downloads'/setup,qa/setup)
 shutil.copy2(ROOT/'build/release-metadata.json',qa/setup.replace('.exe','.json'))
 git('add','--sparse','-f',f'downloads/qa/{setup}',f'downloads/qa/{setup.replace(".exe",".json")}')
 git('commit','-m',f'Stage standalone {VERSION} installer for native Windows verification')
 # Building the candidate leaves local generated files; stash them while rebasing
 # the staging commit, then restore them for the install and publish steps.
 before=subprocess.run(['git','rev-parse','-q','--verify','refs/stash'],cwd=REPO,text=True,capture_output=True).stdout.strip()
 git('stash','push','--include-untracked','-m','Preserve standalone release candidate outputs')
 after=subprocess.run(['git','rev-parse','-q','--verify','refs/stash'],cwd=REPO,text=True,capture_output=True).stdout.strip()
 git('fetch','origin','main')
 git('rebase','origin/main')
 if after and after!=before:git('stash','pop')
 git('push','origin','HEAD:main')
def publish():
 metadata=json.loads((ROOT/'build/release-metadata.json').read_text(encoding='utf-8'))
 setup=REPO/'downloads'/f'shiur-player-setup-{VERSION}.exe'
 assert digest(setup)==metadata['sha256'] and setup.stat().st_size==metadata['size']
 portable=REPO/'downloads'/f'shiur-player-windows-x64-{VERSION}.zip'
 shutil.copy2(ROOT/portable.name,portable)
 source=REPO/'downloads'/f'shiur-player-standalone-source-{VERSION}.zip'
 with zipfile.ZipFile(source,'w',zipfile.ZIP_DEFLATED) as archive:
  for path in sorted(ROOT.rglob('*')):
   if not path.is_file():continue
   relative=path.relative_to(ROOT)
   if '__pycache__' in relative.parts or path.suffix in ('.zip','.exe','.pyc') or relative.name=='release-metadata.json':continue
   archive.write(path,'standalone/'+relative.as_posix())
  archive.write(REPO/'.github/workflows/release-standalone.yml','.github/workflows/release-standalone.yml')
 sums=REPO/'downloads/SHA256SUMS.txt'
 text=sums.read_text(encoding='utf-8').rstrip()+'\n'
 for path in (setup,portable,source):
  text+=f'{digest(path)}  {path.name}\n'
 sums.write_text(text,encoding='utf-8')
 (REPO/'downloads/standalone-latest.json').write_text(json.dumps(metadata,indent=2)+'\n')
 readme=REPO/'downloads/README.md'
 text=readme.read_text(encoding='utf-8')
 notes=(ROOT/'RELEASE-NOTES.md').read_text(encoding='utf-8').strip()
 text=re.sub(r'## Current standalone:.*?(?=\n## )',f'## Current standalone: {VERSION}\n\n[Download setup](shiur-player-setup-{VERSION}.exe) or choose **Check for updates** in the app. {notes} Existing listening positions are preserved. Windows and Linux desktop checks and the actual packaged Windows installer pass.\n',text,count=1,flags=re.S)
 readme.write_text(text,encoding='utf-8')
 paths=[f'downloads/{path.name}' for path in (setup,portable,source)]+['downloads/SHA256SUMS.txt','downloads/standalone-latest.json','downloads/README.md']
 git('add','--sparse','-f',*paths)
 git('commit','-m',f'Release Shiur Player {VERSION} after native installer verification')
 git('push','origin','HEAD:main')
 print(f'Published standalone {VERSION}: {metadata}',flush=True)

if __name__=='__main__':
 parser=argparse.ArgumentParser()
 parser.add_argument('step',choices=['stage','publish'])
 args=parser.parse_args()
 metadata=json.loads((ROOT/'build/release-metadata.json').read_text(encoding='utf-8'))
 VERSION=metadata['version']
 if not re.fullmatch(r'\d+\.\d+\.\d+',VERSION):raise ValueError('Invalid candidate version')
 current=json.loads((REPO/'downloads/standalone-latest.json').read_text(encoding='utf-8'))['version']
 if tuple(map(int,VERSION.split('.'))) <= tuple(map(int,current.split('.'))):
  raise ValueError(f'Candidate {VERSION} must be newer than public version {current}.')
 globals()[args.step]()
