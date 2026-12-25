"""Stage offline command-line dependencies before switching a release.

No package manager, repository, home directory or Docker socket is mounted in
the worker. Copy only the installed system Git binary, its exact runtime loader
and libraries, Node from the existing frontend build image and pytest packages.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def stage_test_packages(site,target):
    """pytest includes a top-level py.py compatibility module outside its package."""
    for name in ("pytest","_pytest","packaging","iniconfig","pluggy","pygments","colorama"):
        source=site/name
        if source.is_dir():shutil.copytree(source,target/name,ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("py.py","typing_extensions.py"):
        source=site/name
        if source.is_file():shutil.copyfile(source,target/name)


def stage(root,docker,safe,user,base,revision):
    packages=root/"packages"
    target=packages/("developer-"+revision)
    if target.is_dir():return target
    flags=["run","--rm",*safe,"--user",user,"--network=none","--cap-drop=ALL","--read-only",
           "--pids-limit=32","--memory=260m"]
    with tempfile.TemporaryDirectory(dir=packages) as tmp:
        bundle=Path(tmp)/"bin"
        git=bundle/"git"
        node=bundle/"node"
        test=bundle/"test"
        for d in [bundle,git,node,test]:
            d.mkdir()
            d.chmod(0o755)
        binary=Path("/usr/bin/git")
        paths=subprocess.check_output(["/usr/bin/ldd",str(binary)],env={"PATH":"/usr/bin:/bin","LC_ALL":"C"},text=True)
        shutil.copyfile(binary,git/"git")
        for f in re.findall(r"(?:^|\s)(/[^ \t\n]+)",paths):
            path=Path(f)
            if not path.resolve().is_relative_to("/usr/lib"):raise RuntimeError("unexpected Git dependency")
            name="loader" if path.name.startswith("ld-linux") else path.name
            shutil.copyfile(path,git/name)
        for f in git.iterdir():f.chmod(0o555)
        docker(*flags,"-v",f"{node}:/target","node:22-slim","sh","-ec",
            'cp -L /usr/local/bin/node /target/node; '
            'cp -RL /usr/local/lib/node_modules/npm /target/npm; '
            'for f in /usr/lib/*/libstdc++.so.6 /usr/lib/*/libgcc_s.so.1 /usr/lib/*/libatomic.so.1; '
            'do if [ -f "$f" ]; then cp -L "$f" /target/; fi; done; chmod 555 /target/*')
        stage_test_packages(packages/"site311",test)
        for f in test.rglob("*"):f.chmod(0o755 if f.is_dir() else 0o444)
        docker(*flags,"-v",f"{bundle}:/opt/developer:ro","-e","PYTHONPATH=/opt/developer/test",
               "-e","PYTHONDONTWRITEBYTECODE=1","-e","PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",base,"sh","-ec",
               'D=/opt/developer; "$D/git/loader" --library-path "$D/git" "$D/git/git" --version; '
               'export LD_LIBRARY_PATH="$D/node"; "$D/node/node" --version; '
               '"$D/node/node" "$D/node/npm/bin/npm-cli.js" --version; python -m pytest --version')
        bundle.rename(target)
    return target
