"""Package the local service as a background-only macOS application."""
import base64
import hashlib
import plistlib
import subprocess
import sys
import io
from pathlib import Path
import textwrap
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
MODULES = ['ths_history.py','history_evidence.py','trading_calendar.py','industries.py','wave_replay.py','intraday.py','background.py','model_settings.py', 'server.py', 'engine.py', 'defaults.py', 'combinations.py', 'strategy_ai.py','research_dialog.py', 'batch_backtest.py', 'feeds.py', 'fundamentals.py', 'live_quotes.py', 'market_insight.py','market_trends.py', 'desktop_api.py', 'desktop.swift']
SCRIPT = '''#!/bin/zsh
umask 077
if [[ "$1" != "--check" ]]; then
  logdir="${STOCKLAB_SUPPORT_DIR:-$HOME/Library/Application Support/StockLab}/logs"
  /bin/mkdir -p "$logdir" || exit 1
  exec >> "$logdir/launcher.log" 2>&1
fi
for interpreter in /opt/homebrew/bin/python3 /usr/local/bin/python3 "${commands[python3]}" /usr/bin/python3; do
  if [[ -x "$interpreter" ]] && "$interpreter" -I -c 'import zoneinfo' 2>/dev/null; then
    exec "$interpreter" -I - "${0:A:h}" "$@" <<'STOCK_LAB_PY'
import base64, fcntl, hashlib, io, json, os, subprocess, sys, tempfile
from pathlib import Path
from zipfile import ZipFile

project = Path(sys.argv[1])
support = Path(os.getenv("STOCKLAB_SUPPORT_DIR") or (Path.home() / "Library/Application Support/StockLab"))
digest = "__DIGEST__"
payload = b"""__PAYLOAD__"""

def can_read_project():
    try:
        for name in __REQUIRED__:
            with (project / name).open("rb") as file:
                file.read(1)
        return True
    except (OSError, ValueError):
        return False

def prepare_local_copy():
    support.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (support / ".install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        archive = base64.b64decode(payload)
        if hashlib.sha256(archive).hexdigest() != digest:
            raise SystemExit("启动文件不完整，请重新构建砚台研究台.app。")
        with ZipFile(io.BytesIO(archive)) as bundle:
            existing_catalog = support / "data/catalog.json"
            known = set(json.loads(existing_catalog.read_bytes())) if existing_catalog.exists() else None
            for name in bundle.namelist():
                if name.startswith("data/") and name.endswith(".csv") and known is not None and Path(name).stem not in known:
                    continue
                target = support / name
                if name.startswith("data/") and target.exists():
                    continue
                contents = bundle.read(name)
                if target.is_file() and target.read_bytes() == contents:
                    continue
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                    tmp.write(contents)
                os.chmod(tmp.name, 0o700 if name == "desktop-window" else 0o600)
                os.replace(tmp.name, target)
    return support

os.umask(0o077)
root = project if not (support / "data/account.json").is_file() and can_read_project() else prepare_local_copy()
os.chdir(root)
print("研究台数据目录：" + str(root / "data"), flush=True)
if sys.argv[2:] == ["--check"]:
    sys.path.insert(0, str(root))
    from engine import dashboard
    print("已加载股票：", len(dashboard()["items"]))
else:
    sys.path.insert(0,str(root))
    from background import deploy, URL
    deploy(root,support,"__REVISION__")
    print("新版已就绪，可刷新：", URL, flush=True)
STOCK_LAB_PY
  fi
done
print -u2 '未找到 Python 3.9 或更高版本。'
exit 1
'''

if __name__ == '__main__':
    if sys.platform == 'darwin' and not (ROOT/'desktop-window').exists():
        subprocess.run(['xcrun','swiftc',str(ROOT/'desktop.swift'),'-o',str(ROOT/'desktop-window')],check=True)
    modules = MODULES + (['desktop-window'] if (ROOT/'desktop-window').exists() else [])
    assets = [str(p.relative_to(ROOT)) for p in sorted((ROOT/'static').glob('*')) if p.is_file()]
    buf = io.BytesIO()
    with ZipFile(buf, 'w', ZIP_DEFLATED) as out:
        for name in modules + assets:
            out.write(ROOT/name, name)
    raw = buf.getvalue()
    revision = hashlib.sha256(b''.join((ROOT/name).read_bytes() for name in modules+assets)).hexdigest()[:16]
    required = modules + assets
    app=ROOT/'砚台研究台.app'
    contents=app/'Contents'
    executable=contents/'MacOS'/'StockLab'
    executable.parent.mkdir(parents=True,exist_ok=True)
    info=dict(CFBundleIdentifier='local.stocklab.launcher',CFBundleName='砚台研究台',
              CFBundleExecutable=executable.name,CFBundlePackageType='APPL',
              CFBundleVersion='1',CFBundleShortVersionString='1.0',
              LSBackgroundOnly=True,StockLabRevision=revision)
    (contents/'Info.plist').write_bytes(plistlib.dumps(info))
    payload=SCRIPT.replace('__REVISION__',revision).replace('__DIGEST__',hashlib.sha256(raw).hexdigest()).replace('__REQUIRED__',repr(required)).replace('__PAYLOAD__','\n'.join(textwrap.wrap(base64.b64encode(raw).decode(),100)))
    # Finder runs the bundle directly, without associating a script with Terminal.
    temp=executable.with_suffix('.tmp')
    temp.write_text(payload.replace('${0:A:h}', '${0:A:h:h:h:h}'))
    temp.chmod(0o700)
    temp.replace(executable)
    print(f'已打包 {app.name} · {revision}',flush=True)
    if sys.platform == 'darwin' and '--build-only' not in sys.argv:
        result=subprocess.run(['/usr/bin/open','-g',str(app)],capture_output=True,text=True)
        if result.returncode:
            raise SystemExit('自动启动不可用，请通过访达打开砚台研究台.app。')
