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


# Commands supported by the reviewed developer toolchain bundle.  Git and
# Node are always staged below.  The remaining entries can be supplied by the
# deployment host under ``packages/developer-tools/bin`` and are reported as
# missing instead of silently falling through to a shared host PATH.
TOOLCHAIN_COMMANDS=(
    "git", "rg", "jq", "zip", "unzip", "pdftotext", "soffice", "npm",
    "curl", "wget", "gcc", "make", "ffmpeg", "convert", "tesseract", "docker", "ssh",
)


def stage_toolchain(docker, flags, user, base, target):
    """Install the reviewed native tools into the immutable runtime bundle.

    This runs once while publishing a release.  The resulting worker has no
    package manager or host filesystem access, so commands cannot change after
    the image is switched.  A pre-staged ``developer-tools/bin`` directory is
    still accepted for air-gapped deployments.
    """
    if all((target/"bin"/name).is_file() for name in TOOLCHAIN_COMMANDS if name not in {"git","npm"}):
        return
    target.mkdir(parents=True,exist_ok=True)
    (target/"bin").mkdir(exist_ok=True)
    (target/"lib").mkdir(exist_ok=True)
    command=r"""
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends git ripgrep jq zip unzip poppler-utils libreoffice-writer-nogui curl wget gcc make imagemagick tesseract-ocr openssh-client >/dev/null
for name in rg jq zip unzip pdftotext soffice curl wget gcc make convert tesseract ssh; do
  path=$(command -v "$name")
  cp -L "$path" "/target/bin/$name"
done
for path in /target/bin/*; do
  ldd "$path" 2>/dev/null | sed -n 's/.*=> \/\([^ ]*\).*/\/\1/p;s/^\(\/[^ ]*\) .*/\1/p' | while read -r lib; do
    [ -f "$lib" ] && cp -L "$lib" /target/lib/ || true
  done
done
chmod 555 /target/bin/* /target/lib/* || true
"""
    tool_flags=["run","--rm","--network=bridge","--user","0:0","--memory=700m","--pids-limit=128"]
    docker(*tool_flags,"-v",f"{target}:/target",
           base,"sh","-ec",command)


def toolchain_status(root: Path) -> dict[str, bool]:
    bin_dir=root / "tools" / "bin"
    return {name: ((root / "git" / "git").is_file() if name == "git" else
                   (root / "node" / "npm" / "bin" / "npm-cli.js").is_file() if name == "npm" else
                   (bin_dir / name).is_file()) for name in TOOLCHAIN_COMMANDS}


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
        tools=bundle/"tools"/"bin"
        for d in [bundle,git,node,test,tools]:
            d.mkdir(parents=True,exist_ok=True)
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
        npm_wrapper=tools/"npm"
        npm_wrapper.write_text("#!/bin/sh\nexec /opt/developer/node/node /opt/developer/node/npm/bin/npm-cli.js \"$@\"\n",encoding="utf8")
        npm_wrapper.chmod(0o555)
        git_wrapper=tools/"git"
        git_wrapper.write_text("#!/bin/sh\nexec /opt/developer/git/loader --library-path /opt/developer/git /opt/developer/git/git \"$@\"\n",encoding="utf8")
        git_wrapper.chmod(0o555)
        stage_test_packages(packages/"site311",test)
        for f in test.rglob("*"):f.chmod(0o755 if f.is_dir() else 0o444)
        reviewed=packages/"developer-tools"/"bin"
        if reviewed.is_dir():
            for name in TOOLCHAIN_COMMANDS:
                source=reviewed/name
                if source.is_file() and not source.is_symlink():
                    shutil.copyfile(source,tools/name)
                    (tools/name).chmod(0o555)
        stage_toolchain(docker,flags,user,base,bundle/"tools")
        docker(*flags,"-v",f"{bundle}:/opt/developer:ro","-e","PYTHONPATH=/opt/developer/test",
               "-e","PYTHONDONTWRITEBYTECODE=1","-e","PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",base,"sh","-ec",
               'D=/opt/developer; "$D/git/loader" --library-path "$D/git" "$D/git/git" --version; '
               'export LD_LIBRARY_PATH="$D/node"; "$D/node/node" --version; '
               '"$D/node/node" "$D/node/npm/bin/npm-cli.js" --version; python -m pytest --version')
        bundle.rename(target)
    return target
