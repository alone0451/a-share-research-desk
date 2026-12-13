from fixture_data import FixtureCase
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import engine
import server


class LocalRequest(server.Handler):
    def setup(self):
        self.rfile=io.BytesIO(self.request)
        self.wfile=io.BytesIO()
    def finish(self):
        self.response=self.wfile.getvalue()
        super().finish()
    def log_message(self,*args):pass


def request(path, body=None):
    payload=json.dumps(body).encode() if body is not None else b''
    method='POST' if body is not None else 'GET'
    raw=f'{method} {path} HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\n\r\n'.encode()+payload
    handler=LocalRequest(raw,('127.0.0.1',1234),None)
    header,content=handler.response.split(b'\r\n\r\n',1)
    return int(header.split()[1]),content


class ResearchTest(FixtureCase):
    def test_ui_and_data(self):
        for path in ('/','/style.css','/app.js','/api/dashboard'):
            self.assertEqual(request(path)[0],200)
        d=engine.dashboard()
        self.assertAlmostEqual(d['cash']+d['mv'],d['account']['capital'])
        self.assertTrue(all(x['rel']>=y['rel'] for x,y in zip(d['sectors'],d['sectors'][1:])))
    def test_sell_odd_lot_and_cash(self):
        self.assertEqual(engine.order({'fraction':0},30,150,0,10000),-150)
        self.assertEqual(engine.order({'fraction':1},30,0,3000,10000),0)
    def test_binding_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'data';shutil.copytree(engine.DATA,path)
            with patch.object(engine,'DATA',path),patch.object(server,'DATA',path):
                account=engine.read('account.json');s=next(iter(account['stocks']))
                b=dict(name='测试',fast=5,slow=20,weight=20,stop=5)
                self.assertEqual(request('/api/rule',b)[0],200)
                self.assertEqual(engine.read('account.json')['stocks'],account['stocks'])
                b=dict(symbol=s,capital=account['capital'],**account['stocks'][s]);b['rule']='测试'
                self.assertEqual(request('/api/account',b)[0],200)
                self.assertEqual(next(i for i in engine.dashboard()['items'] if i['symbol']==s)['rule'],'测试')
                self.assertEqual(request('/api/account',dict(b,qty=-1))[0],400)
    def test_replay_chronology_and_isolation(self):
        a=engine.read('account.json');s=next(iter(a['stocks']));name=next(iter(a['rules']))
        status,raw=request('/api/test',dict(rule=name,symbol=s,days=250));self.assertEqual(status,200)
        r=json.loads(raw);self.assertTrue(all(t['date']>t['signal'] for t in r['trades']))
        rows=engine.bars(s)[:150];rule=a['rules'][name]
        self.assertEqual(engine.replay(rows,rule,100000)['curve'][:100],engine.replay(rows[:100],rule,100000)['curve'])
        self.assertEqual(a,engine.read('account.json'))
    def test_ask_offline(self):
        with patch.dict('os.environ',{'STOCKLAB_LLM_KEY':''}):
            status,data=request('/api/ask',dict(page='market',question='哪个板块强？'))
            self.assertEqual(status,200);self.assertIn('五日',json.loads(data)['answer'])
