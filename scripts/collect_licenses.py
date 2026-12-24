from importlib import metadata as m
from pathlib import Path
import shutil, sys
def collect(out):
    out=Path(out)
    out.mkdir(exist_ok=True,parents=True)
    packages=[]
    for d in sorted(m.distributions(),key=lambda x:x.metadata.get('Name','')):
        name=d.metadata.get('Name','unknown')
        packages.append(f'{name}=={d.version}')
        for f in d.files or []:
            bits=f.as_posix().lower().split('/')
            if '..' in bits:continue
            if not (('license' in bits[-1] or 'copying' in bits[-1] or 'notice' in bits[-1] or 'licenses' in bits) and not bits[-1].endswith(('.py','.pyc'))):continue
            src=Path(d.locate_file(f))
            if not src.is_file():continue
            dest=out/name/Path(*f.parts)
            dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest)
    (out/'build-environment.txt').write_text('\n'.join(packages),encoding='utf8')
if __name__=='__main__':collect(sys.argv[1])
