"""Generated test-only prices and positions; no personal snapshots."""
import csv
import json
import math
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
import engine
import server
import model_settings
from defaults import initialize_data


class FixtureCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(engine,'CLOSING_HISTORIES',{}))
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        initialize_data(root)
        self.enterContext(patch.object(server,'research_history_fallback',return_value=None))
        days=[]
        day=date(2023,1,2)
        while len(days)<520:
            if day.weekday()<5:
                days.append(day.isoformat())
            day+=timedelta(days=1)
        codes=['sh600000','sz000001','sh600036']
        catalog=json.loads((root/'catalog.json').read_text())
        catalog.update({code:dict(name='测试股票'+str(i+1),sector='测试行业') for i,code in enumerate(codes)})
        account=json.loads((root/'account.json').read_text())
        account['stocks']={code:dict(qty=100,cost=10,rule='均线趋势') for code in codes}
        for name,value in [('account.json',account),('catalog.json',catalog)]:
            (root/name).write_text(json.dumps(value,ensure_ascii=False))
        for j,code in enumerate(catalog):
            rows=[]
            for i,day in enumerate(days):
                price=10+j+i*.01+math.sin(i/8)
                rows.append(dict(date=day,open=price,close=price+.03,high=price+.1,low=price-.1,volume=10000+i))
            with (root/(code+'.csv')).open('w',newline='') as file:
                writer=csv.DictWriter(file,fieldnames=rows[0])
                writer.writeheader()
                writer.writerows(rows[-500:] if code.startswith('sh000') else rows)
        for module in (engine,server,model_settings):
            self.enterContext(patch.object(module,'DATA',root))
