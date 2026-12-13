from fixture_data import FixtureCase
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import server


class PoolTests(FixtureCase):
    def test_selective_reset_and_full_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / 'data'
            shutil.copytree(engine.DATA, data)
            with patch.object(engine, 'DATA', data), patch.object(server, 'DATA', data):
                account = engine.read('account.json')
                symbol = next(iter(account['stocks']))
                rule = next(iter(account['rules']))
                # The bundled snapshot has 520 stock bars and 500 index bars.
                # Extend the test calendar to cover 520 days plus prior closes.
                from datetime import date,timedelta
                for code in [*list(account['stocks'])[:3],'sh000300']:
                    path=data/(code+'.csv')
                    header,*lines=path.read_text().splitlines()
                    first,values=lines[0].split(',',1)
                    dates=[(date.fromisoformat(first)-timedelta(days=i)).isoformat() for i in range(100,0,-1)]
                    if code=='sh000300':
                        dates[-20:]=[r['date'] for r in engine.bars(symbol)[-520:-500]]
                    path.write_text('\n'.join([header,*[d+','+values for d in dates],*lines]))
                result = server.dispatch('/api/test', dict(symbol=symbol[2:], days=520, rule=rule))
                self.assertEqual(len(result['bars']), min(520, len(engine.bars(symbol))))
                self.assertEqual(len(result['bars']), len(result['curve']))
                self.assertEqual(result['begin'], result['bars'][0]['date'])
                for code,position in account['stocks'].items():
                    position['rule']=''
                symbols=list(account['stocks'])[:3]
                for code,name in zip(symbols[:2],account['rules']):
                    account['stocks'][code]['rule']=name
                server.store('account.json',account)
                batch=server.dispatch('/api/scan',dict(symbols=symbols,days=520))
                self.assertEqual(len(batch),3)
                self.assertEqual(batch[-1]['symbol'],symbols[2])
                self.assertIn('reason',batch[-1])
                for item in batch[:2]:
                    code=item['symbol']
                    self.assertEqual(item['rule'],account['stocks'][code]['rule'])
                    single=server.dispatch('/api/test',dict(symbol=code,rule=item['rule'],days=520))
                    self.assertEqual(item['total'],single['total'])
                    self.assertTrue(item['signalLabel'])
                self.assertEqual(account['stocks'], engine.read('account.json')['stocks'])
                with self.assertRaises(ValueError):
                    server.dispatch('/api/initialize', dict(choices=['stocks'], confirm=''))
                server.dispatch('/api/initialize', dict(choices=['cache'], confirm='初始化'))
                self.assertEqual(account['stocks'], engine.dashboard()['account']['stocks'])
                server.dispatch('/api/initialize', dict(choices=['stocks','cache'], confirm='初始化'))
                empty = engine.dashboard()
                self.assertEqual(empty['items'], [])
                self.assertEqual(empty['account']['rules'], account['rules'])
                self.assertEqual(empty['account']['capital'], account['capital'])
                self.assertEqual(len(list(data.glob('*.csv'))), 2)
