"""Public first-run defaults. Never copy an existing user's runtime data."""
import json
from pathlib import Path
from combinations import pullback_rule, research_rules, new_rules


def default_account():
    def breakout(volume=False):
        conditions=[dict(metric='above',days=60),dict(metric='breakout',days=20)]
        if volume:
            conditions.append(dict(metric='volume',days=20,value=1.3))
        return dict(kind='combo',weight=15,reduced=7,
                    entry=dict(mode='all',conditions=conditions),
                    reduce=dict(mode='all',conditions=[dict(metric='below',days=10)]),
                    exit=dict(mode='any',conditions=[dict(metric='below',days=60),dict(metric='drawdown',days=20,value=8)]))
    return dict(capital=100000,stocks={},rules={
        '均线趋势':dict(fast=10,slow=30,weight=15,stop=6),
        '趋势突破 A':breakout(), '放量突破 B':breakout(True),
        '趋势回踩企稳':pullback_rule(),**research_rules(),**new_rules()})


def initialize_data(directory):
    directory=Path(directory)
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    defaults={'account.json':default_account(),
              'catalog.json':{'sh000001':dict(name='上证指数',sector='指数'),
                              'sh000300':dict(name='沪深300',sector='指数')},
              'funds.json':{}, 'market.json':dict(at='',up=0,down=0,flat=0)}
    for name,value in defaults.items():
        try:
            with (directory/name).open('x',encoding='utf-8') as file:
                json.dump(value,file,ensure_ascii=False)
        except FileExistsError:
            pass
