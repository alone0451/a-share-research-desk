"""Local-only settings for OpenAI-compatible chat endpoints."""
import json
import os
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from engine import DATA


def endpoint(value):
    base = value.strip().rstrip('/')
    url = urlsplit(base)
    local = url.hostname in ('localhost', '127.0.0.1', '::1')
    if not url.hostname or url.username or url.password or url.query or url.fragment or not (
        url.scheme == 'https' or (local and url.scheme == 'http')
    ):
        raise ValueError('接口地址须使用 HTTPS，本机地址也支持 HTTP')
    return base


def configured(cfg):
    return bool(cfg['base'] and cfg['model'] and (
        cfg['key'] or urlsplit(cfg['base']).hostname in ('localhost','127.0.0.1','::1')
    ))


def current():
    path = DATA / 'llm.local.json'
    if path.exists():
        cfg=json.loads(path.read_text())
        return {**cfg,'enabled':configured(cfg)}
    key = os.getenv('STOCKLAB_LLM_KEY', '')
    cfg=dict(base=os.getenv('STOCKLAB_LLM_BASE','https://api.openai.com/v1').rstrip('/'),
                model=os.getenv('STOCKLAB_LLM_MODEL','gpt-4o-mini'), key=key)
    return {**cfg,'enabled':configured(cfg)}


def auto_insight(cfg):
    return cfg['enabled'] and cfg.get('autoInsight',True) is True


def public(cfg):
    return {**{k:cfg[k] for k in ('enabled','base','model')}, 'has_key':bool(cfg['key']),'autoInsight':cfg.get('autoInsight',True),'holdingInsight':cfg.get('holdingInsight') is True}


def candidate(fields):
    old = current()
    base = endpoint(fields['base'])
    model = str(fields['model']).strip()
    if not model or len(model)>180:
        raise ValueError('请输入模型 ID')
    key = str(fields.get('key','')).strip()
    if not key and base == old['base'] and not fields.get('clear_key'):
        key = old['key']
    auto=fields.get('autoInsight',old.get('autoInsight',True))
    if not isinstance(auto,bool):raise ValueError('自动市场解读开关无效')
    personal=fields.get('holdingInsight',base==old['base'] and old.get('holdingInsight') is True)
    if not isinstance(personal,bool):raise ValueError('持仓解读开关无效')
    cfg=dict(base=base,model=model,key=key,autoInsight=auto,holdingInsight=personal)
    return {**cfg,'enabled':configured(cfg)}


def persist(cfg):
    with tempfile.NamedTemporaryFile(mode='w',dir=DATA,delete=False) as f:
        json.dump(cfg,f,ensure_ascii=False)
    os.replace(f.name, DATA/'llm.local.json')
    return public(cfg)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def chat(cfg,messages):
    headers={'Content-Type':'application/json'}
    if cfg['key']:
        headers['Authorization']='Bearer '+cfg['key']
    req=Request(endpoint(cfg['base'])+'/chat/completions', headers=headers,
                data=json.dumps(dict(model=cfg['model'],messages=messages)).encode())
    try:
        with build_opener(NoRedirect()).open(req,timeout=45) as response:
            answer=json.load(response)['choices'][0]['message']['content']
        if not isinstance(answer,str) or not answer.strip():
            raise ValueError('模型返回空文本')
        return answer
    except HTTPError as exc:
        raise ValueError(f'接口返回 HTTP {exc.code}，请核对地址、模型 ID 和密钥') from None
    except (URLError,TimeoutError,OSError):
        raise ValueError('无法连接模型服务，请检查地址、网络和服务运行状态') from None
    except (KeyError,IndexError,TypeError,json.JSONDecodeError):
        raise ValueError('接口响应不符合聊天补全格式') from None
