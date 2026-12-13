"""Start or refresh the local research service at its published address."""
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.request import ProxyHandler, Request, build_opener

PORT = 8769
URL = f'http://127.0.0.1:{PORT}'


def listener():
    result = subprocess.run(['/usr/sbin/lsof','-nP','-a',f'-iTCP@127.0.0.1:{PORT}',
                             '-sTCP:LISTEN','-t'],capture_output=True,text=True)
    ids = set(result.stdout.split())
    if len(ids)>1:
        raise RuntimeError('固定端口存在多个监听进程')
    return int(ids.pop()) if ids else None


def belongs(pid, root):
    args = subprocess.run(['/bin/ps','-ww','-p',str(pid),'-o','command='],
                          capture_output=True,text=True).stdout.strip()
    return any(args.endswith(f' -E {root}/server.py {flags}') for flags in ('--open',f'--port {PORT}'))


def healthy(revision):
    try:
        with build_opener(ProxyHandler({})).open(URL+'/api/version',timeout=1) as response:
            return json.load(response)=={'service':'stock-lab','revision':revision}
    except (OSError,ValueError):
        return False


def deploy(root, support, revision):
    root, support = Path(root), Path(support)
    logs=support/'logs'
    logs.mkdir(parents=True,exist_ok=True)
    with (support/'.service.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if healthy(revision):
            return
        handoff={}
        pid=listener()
        if pid:
            if not belongs(pid,root):
                raise RuntimeError(f'{PORT} 被其他程序占用，已保留该程序')
            # Preserve just the latest completed ranking during an in-place upgrade.
            req=Request(URL+'/api/screen/status',data=b'{}',headers={'Content-Type':'application/json'})
            with build_opener(ProxyHandler({})).open(req,timeout=5) as response:
                current=json.load(response)
            if current.get('status')=='扫描中':
                raise RuntimeError('请等待全市场扫描结束再更新，当前服务已保留')
            if current.get('status') in ('已完成','已停止'):
                handoff['STOCKLAB_SCAN']=json.dumps(current,ensure_ascii=False)
            os.kill(pid,signal.SIGTERM)
            for _ in range(50):
                if listener()!=pid:break
                time.sleep(.1)
            else:raise RuntimeError('旧服务仍在退出，请稍后重试')
        with (logs/'server.log').open('ab') as log:
            child=subprocess.Popen([sys.executable,'-E',str(root/'server.py'),'--port',str(PORT)],
                                   cwd=root,env=dict(os.environ,STOCKLAB_REVISION=revision,**handoff),
                                   stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
        for _ in range(100):
            if child.poll() is not None:break
            if healthy(revision):return
            time.sleep(.1)
        raise RuntimeError(f'新版服务未就绪，请查看 {logs}/server.log')
