"""Published financial statements and plain-language, research-only explanations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
import math
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

SCHEMA = 1
FLOWS = ('revenue', 'operating_revenue', 'profit', 'deducted_profit', 'cash_flow', 'gross_profit', 'net_profit')
MAIN_FIELDS = {
    'revenue':'TOTALOPERATEREVE', 'operating_revenue':'OPERATE_INCOME_PK',
    'profit':'PARENTNETPROFIT', 'deducted_profit':'KCFJCXSYJLR',
    'cash_flow':'NETCASH_OPERATE_PK', 'gross_profit':'MLR',
    'gross_margin':'XSMLL', 'net_margin':'XSJLL', 'roe':'ROEJQ',
    'cash_profit_ratio':'NCO_NETPROFIT', 'debt_ratio':'ZCFZL',
    'net_interest_margin':'NET_INTEREST_MARGIN', 'npl_ratio':'NONPERLOAN',
    'provision_coverage':'BLDKBBL', 'core_capital_ratio':'HXYJBCZL',
    'capital_ratio':'NEWCAPITALADER', 'new_business_value':'NBV_LIFE',
    'new_business_margin':'NBV_RATE', 'net_investment_return':'NET_ROI',
    'total_investment_return':'TOTAL_ROI', 'solvency_ratio':'SOLVENCY_AR',
    'net_capital':'JZB', 'risk_coverage':'RISK_COVERAGE',
    'capital_leverage':'CAPITAL_LEVERAGE_RATIO',
}
BALANCE_FIELDS = {
    'assets':'TOTAL_ASSETS', 'liabilities':'TOTAL_LIABILITIES',
    'cash':'MONETARYFUNDS', 'receivables':'ACCOUNTS_RECE', 'inventory':'INVENTORY',
    'short_loan':'SHORT_LOAN', 'long_loan':'LONG_LOAN', 'bonds':'BOND_PAYABLE',
    'due_within_year':'NONCURRENT_LIAB_1YEAR', 'lease_liabilities':'LEASE_LIAB',
    'current_liabilities':'TOTAL_CURRENT_LIAB',
}


def numeric(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def day(value):
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def published(rows, today):
    result = {}
    for row in rows:
        end, notice = day(row.get('REPORT_DATE')), day(row.get('NOTICE_DATE'))
        if not end or end > today or (notice and notice > today):
            continue
        if end[5:] not in ('03-31', '06-30', '09-30', '12-31'):
            continue
        old = result.get(end)
        if old is None or str(row.get('UPDATE_DATE') or '') > str(old.get('UPDATE_DATE') or ''):
            result[end] = row
    return result


def growth(current, previous):
    # Negative/zero bases produce misleading percentages. Keep the amounts.
    if current is None or previous is None or previous <= 0:
        return None
    return round((current / previous - 1) * 100, 2)


def fraction(numerator, denominator, scale=100):
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return round(numerator / denominator * scale, 4)


def delta(current, previous):
    return round(current - previous, 4) if current is not None and previous is not None else None


def enrich(rows):
    by_date = {r['date']:r for r in rows}
    for row in rows:
        prior = by_date.get(str(int(row['date'][:4])-1)+row['date'][4:], {})
        row['yoy'] = {k:growth(row.get(k), prior.get(k)) for k in (*FLOWS, 'receivables', 'inventory', 'cash', 'liabilities')}
        row['prior'] = {k:prior.get(k) for k in (*FLOWS, 'receivables', 'inventory')}
        row['changes'] = {k:delta(row.get(k), prior.get(k)) for k in
                          ('gross_margin','net_margin','roe','debt_ratio','net_interest_margin','npl_ratio','provision_coverage','core_capital_ratio')}
    return rows


def financial_history(symbol, query):
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    code = symbol[2:]+'.'+symbol[:2].upper()

    def fetch(report):
        params = dict(reportName=report, columns='ALL', filter=f'(SECUCODE="{code}")',
                      pageNumber=1, pageSize=24, sortColumns='REPORT_DATE', sortTypes='-1')
        result = query('https://datacenter.eastmoney.com/securities/api/data/v1/get?'+urlencode(params))
        rows = (result.get('result') or {}).get('data')
        if not isinstance(rows, list) or not rows:
            raise ValueError('未取得可用财报')
        if not all(isinstance(r, dict) for r in rows):
            raise ValueError('财报格式异常')
        if any(r.get('SECUCODE') != code for r in rows):
            raise ValueError('财报证券代码不一致')
        return published(rows, today)

    main = fetch('RPT_F10_FINANCE_MAINFINADATA')
    if not main:
        raise ValueError('暂无已披露的可用财报')
    latest = main[max(main)]
    if any(r.get('CURRENCY') not in (None, 'CNY') for r in main.values()):
        raise ValueError('财报币种暂不支持，不能按人民币展示')
    org_type = latest.get('ORG_TYPE') or '未知'
    kind = 'bank' if '银行' in org_type else 'insurance' if '保险' in org_type else 'securities' if '证券' in org_type else 'general' if org_type == '通用' else 'unknown'
    warnings = []
    balance, income = {}, {}
    reports = [('balance', 'RPT_F10_FINANCE_GBALANCE' if kind == 'general' else 'RPT_DMSK_FN_BALANCE')]
    if kind == 'general':
        reports.append(('income', 'RPT_F10_FINANCE_GINCOME'))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [(key, pool.submit(fetch, name)) for key, name in reports]
        for key, future in futures:
            try:
                result = future.result()
                if key == 'balance':
                    balance = result
                else:
                    income = result
                if max(main) not in result:
                    warnings.append(('资产负债表' if key == 'balance' else '利润表')+'缺少最新报告期，相应指标不混用其他期数据。')
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                warnings.append(('资产负债表' if key == 'balance' else '利润表')+'补充数据暂不可用，缺失项显示为暂无数据。')
    rows = []
    for end, raw in sorted(main.items()):
        b, inc = balance.get(end, {}), income.get(end, {})
        row = dict(date=end, notice_date=day(raw.get('NOTICE_DATE')),
                   updated_date=day(raw.get('UPDATE_DATE')), basis='累计',
                   label=raw.get('REPORT_DATE_NAME') or end)
        row.update({key:numeric(raw.get(field)) for key, field in MAIN_FIELDS.items()})
        row.update({key:numeric(b.get(field)) for key, field in BALANCE_FIELDS.items()})
        row['balance_notice_date'] = day(b.get('NOTICE_DATE'))
        row['income_notice_date'] = day(inc.get('NOTICE_DATE'))
        row['net_profit'] = numeric(inc.get('NETPROFIT'))
        if row['debt_ratio'] is None:
            row['debt_ratio'] = fraction(row['liabilities'], row['assets'])
        # Only construct comparable ratios from known positive denominators.
        if row['net_profit'] is not None:
            row['cash_profit_ratio'] = fraction(row['cash_flow'], row['net_profit'], 1)
        elif kind == 'general' or row['profit'] is None or row['profit'] <= 0:
            row['cash_profit_ratio'] = None
        rows.append(row)
    if not any(r.get(k) is not None for r in rows for k in ('revenue','profit','deducted_profit','cash_flow')):
        raise ValueError('财报核心指标均缺失')
    if any(not r['notice_date'] for r in rows):
        warnings.append('部分公告日期缺失，不能确认实际披露时点。')
    return dict(schema=SCHEMA, symbol=symbol, name=latest.get('SECURITY_NAME_ABBR') or symbol,
                org_type=org_type, kind=kind, fetched_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                reports=enrich(rows), warnings=warnings,
                sources=[dict(title='东方财富财务数据', url='https://data.eastmoney.com/bbsj/'+symbol[2:]+'.html'),
                         dict(title='财报公告列表', url='https://data.eastmoney.com/notices/stock/'+symbol[2:]+'.html')])


def quarters(rows):
    result = []
    lookup = {r['date']:r for r in rows}
    for row in rows:
        quarter = int(row['date'][5:7])//3
        previous = lookup.get(row['date'][:4] + {2:'-03-31',3:'-06-30',4:'-09-30'}.get(quarter,''), {})
        q = dict(row, label=row['date'][:4]+' Q'+str(quarter), basis='单季度')
        for key in FLOWS:
            q[key] = row.get(key) if quarter == 1 else delta(row.get(key), previous.get(key))
        q['gross_margin'] = fraction(q['gross_profit'], q['operating_revenue'])
        q['net_margin'] = fraction(q['net_profit'], q['operating_revenue'])
        q['cash_profit_ratio'] = fraction(q['cash_flow'], q['net_profit'], 1)
        q['roe'] = None  # Weighted ROE cannot be subtracted or annualized.
        result.append(q)
    return enrich(result)


def amount(value):
    if value is None:
        return '暂无数据'
    if abs(value) >= 1e8:
        return f'{value/1e8:,.2f} 亿元'
    if abs(value) >= 1e4:
        return f'{value/1e4:,.2f} 万元'
    return f'{value:,.2f} 元'


def percent(value):
    return '暂无可比同比' if value is None else f'{value:+.2f}%'


def ratio_text(value):
    return '暂无数据' if value is None else f'{value:.2f}%'


def movement(row, key):
    current, prior = row.get(key), row['prior'].get(key)
    if current is None:
        return '缺少本期数据。'
    if prior is None:
        return '缺少去年同期，暂不判断同比变化。'
    if prior <= 0:
        if current > 0 and prior < 0:
            if key == 'cash_flow':
                return '去年同期现金净流出，本期转为净流入；不展示负基数同比百分比。'
            return '去年同期亏损，本期转为盈利；不以百分比描述扭亏。'
        return '去年同期基数为零或负数，请直接比较金额，不展示同比百分比。'
    return '同比 '+percent(row['yoy'].get(key))+'。'


CARD_FIELDS = {
    '生意有没有增长':[('营业总收入','revenue','amount')],
    '盈利能否延续':[('扣非归母净利润','deducted_profit','amount'),('归母净利润','profit','amount')],
    '每卖一元留下多少':[('毛利率','gross_margin','percent'),('净利率','net_margin','percent'),('加权ROE（累计，未自行年化）','roe','percent')],
    '利润有没有现金支撑':[('经营现金流净额','cash_flow','amount'),('经营现金流 / 合并净利润','cash_profit_ratio','multiple')],
    '钱是否压在回款和库存':[('应收账款','receivables','amount'),('存货','inventory','amount')],
    '债务与资金压力':[('资产负债率','debt_ratio','percent'),('货币资金','cash','amount'),('短期借款','short_loan','amount'),('一年内到期非流动负债','due_within_year','amount'),('长期借款','long_loan','amount'),('应付债券','bonds','amount'),('租赁负债','lease_liabilities','amount')],
    '息差变化':[('净息差','net_interest_margin','percent')],
    '贷款资产质量':[('不良贷款率','npl_ratio','percent'),('拨备覆盖率','provision_coverage','percent')],
    '资本缓冲':[('核心一级资本充足率','core_capital_ratio','percent'),('资本充足率','capital_ratio','percent')],
    '股东资金的盈利效率':[('加权ROE（累计，未自行年化）','roe','percent')],
    '寿险新业务价值':[('新业务价值','new_business_value','amount'),('新业务价值率','new_business_margin','percent')],
    '投资收益表现':[('净投资收益率','net_investment_return','percent'),('总投资收益率','total_investment_return','percent')],
    '偿付能力':[('偿付能力充足率','solvency_ratio','percent')],
    '净资本':[('净资本','net_capital','amount'),('风险覆盖率','risk_coverage','percent'),('资本杠杆率','capital_leverage','percent')],
    '资产规模':[('总资产','assets','amount')],
}


def display_metric(value,unit):
    return amount(value) if unit=='amount' else f'{value:.2f} 倍' if unit=='multiple' else ratio_text(value)


def one_sentence(row,kind):
    rg,pg=row['yoy'].get('revenue'),row['yoy'].get('deducted_profit')
    profit,prior=row.get('deducted_profit'),row['prior'].get('deducted_profit')
    if profit is not None and profit<0:
        text='本期扣非利润转亏' if prior is not None and prior>=0 else '扣非仍亏损'
        if prior is not None and prior<0:
            text+='，亏损'+('收窄' if profit>prior else '扩大' if profit<prior else '持平')
    elif profit is not None and profit>0 and prior is not None and prior<0:
        text='扣非利润扭亏为盈'
    elif rg is not None and pg is not None:
        text=('营收和扣非利润同步增长' if rg>0 and pg>0 else
              '营收增长，但扣非利润下降' if rg>0 and pg<0 else
              '营收和扣非利润均下降' if rg<0 and pg<0 else
              '营收下降，扣非利润仍增长' if rg<0 and pg>0 else
              '营收和扣非利润变化不一，需结合明细观察')
    elif pg is not None:
        text='扣非利润'+('增长' if pg>0 else '下降' if pg<0 else '与去年同期持平')
    elif rg is not None:
        text='营收'+('增长' if rg>0 else '下降' if rg<0 else '与去年同期持平')+'，盈利变化尚缺可比数据'
    else:
        return '可比数据较少，暂不判断经营改善或恶化。'
    if kind=='general':
        cash=row.get('cash_flow')
        if cash is not None and cash<0:
            text+='，经营现金为净流出'
        elif rg is not None and row['yoy'].get('receivables') is not None and row['yoy']['receivables']>rg:
            text+='，应收增速高于营收，需关注回款'
        elif rg is not None and row['yoy'].get('inventory') is not None and row['yoy']['inventory']>rg:
            text+='，存货增速高于营收，需关注库存'
        elif cash is not None and cash>0:
            text+='，经营现金为净流入'
    elif kind=='bank':
        change=row['changes'].get('net_interest_margin')
        if change is not None and change!=0:
            text+='，净息差同比'+('收窄' if change<0 else '扩大')
    return text+'。'


def lookup_guide(bundle,row):
    kind=bundle['kind']
    topics=[]
    def add(title,keys,where):
        if not keys or any(row.get(k) is None for k in keys):
            topics.append(dict(title=title,where=where))
    if kind=='general':
        add('借款及到期明细',['short_loan','long_loan','bonds','due_within_year','lease_liabilities'],
            '公司年报或季报 → 合并资产负债表，以及借款、应付债券、租赁负债等附注。')
        add('受限资金',[], '公司年报 → 财务报表附注 → 货币资金、受限资产；货币资金余额不等于可自由动用现金。')
        add('应收与存货明细',['receivables','inventory'], '公司年报 → 应收账款账龄、减值准备及存货分类附注。')
    elif kind=='insurance':
        add('偿付能力',['solvency_ratio'], '集团及旗下寿险、财险公司官网 → 公开信息披露 → 季度偿付能力报告；分别核对集团和子公司。')
        add('新业务价值及投资收益',['new_business_value','net_investment_return','total_investment_return'],
            '集团年报、半年报 → 经营情况讨论与分析 → 寿险业务、保险资金投资；注意集团与业务分部口径。')
    elif kind=='bank':
        add('息差、贷款质量与资本',['net_interest_margin','npl_ratio','core_capital_ratio'],
            '银行年报或半年报 → 经营分析、贷款质量、资本管理，以及资本充足率信息披露报告。')
    else:
        add('行业专用指标',[], '公司官网或交易所公告 → 定期报告及行业专项披露；证券公司另查风险控制指标报告。')
    return topics


def explain(bundle, row):
    kind = bundle['kind']
    cards = []

    def card(title, value, detail, meaning, watch, tone='neutral'):
        fields = CARD_FIELDS.get(title, [])
        available = [(label,key,unit) for label,key,unit in fields if row.get(key) is not None]
        if fields and not available:
            return
        if available:
            label,key,unit = available[0]
            value = display_metric(row[key],unit)
            pieces = [label]
            if key in row['prior']:
                pieces.append(movement(row,key))
            elif row['changes'].get(key) is not None:
                pieces.append('同比变化 '+pp(row,key))
            for label,key,unit in available[1:]:
                text=label+' '+display_metric(row[key],unit)
                if row['yoy'].get(key) is not None:
                    text+=' · 同比 '+percent(row['yoy'][key])
                pieces.append(text)
            detail='；'.join(pieces)
        cards.append(dict(title=title, value=value, detail=detail, meaning=meaning, watch=watch, tone=tone))

    rg, pg = row['yoy'].get('revenue'), row['yoy'].get('deducted_profit')
    card('生意有没有增长', amount(row.get('revenue')), '营业总收入 · '+movement(row,'revenue'),
         '营业总收入反映业务规模；增长可能来自销量、价格、并表或业务结构变化。',
         '结合后续订单、价格和下一期同口径收入确认原因。',
         'positive' if rg is not None and rg>0 else 'attention' if rg is not None and rg<0 else 'neutral')
    card('盈利能否延续', amount(row.get('deducted_profit')), '扣非归母净利润 · '+movement(row,'deducted_profit')+' 归母净利润 '+amount(row.get('profit'))+'。',
         '扣非剔除部分非经常性损益，有助观察盈利持续性；并不等于纯粹主营利润。',
         '若归母利润与扣非利润方向不同，应核对投资收益、补贴、处置损益等附注。',
         'attention' if row.get('deducted_profit') is not None and row['deducted_profit']<0 else 'positive' if pg is not None and pg>0 else 'attention' if pg is not None and pg<0 else 'neutral')

    if kind == 'general':
        margin = row.get('gross_margin')
        change = row['changes'].get('gross_margin')
        card('每卖一元留下多少', ratio_text(margin), '毛利率'+(f' · 同比变化 {change:+.2f} 个百分点' if change is not None else ' · 暂无可比变化')+'；净利率 '+ratio_text(row.get('net_margin'))+'；加权 ROE '+ratio_text(row.get('roe'))+'（本期累计，未自行年化）。',
             '毛利率看收入扣除营业成本后的空间，净利率还受费用、税费和其他损益影响。',
             '需结合同行、产品结构和成本变化；不设置跨行业统一及格线。',
             'attention' if change is not None and change<0 else 'positive' if change is not None and change>0 else 'neutral')
        cash = row.get('cash_flow')
        cash_ratio = row.get('cash_profit_ratio')
        card('利润有没有现金支撑', amount(cash), '经营活动现金流净额 · '+movement(row,'cash_flow')+(' 现金流 / 合并净利润 '+f'{cash_ratio:.2f} 倍。' if cash_ratio is not None else ' 利润现金匹配比例暂不可用。'),
             '利润按权责发生制确认，经营现金流记录收付，两者不必在单期相等。',
             '若盈利同时现金净流出，需检查回款、备货、付款及季节性，不能直接判定利润失真。',
             'attention' if cash is not None and cash<0 else 'neutral')
        receivable_yoy, inventory_yoy = row['yoy'].get('receivables'), row['yoy'].get('inventory')
        unusual = rg is not None and any(v is not None and v>rg for v in (receivable_yoy,inventory_yoy))
        card('钱是否压在回款和库存', amount(row.get('receivables')), '应收账款 · 同比 '+percent(receivable_yoy)+'；存货 '+amount(row.get('inventory'))+' · 同比 '+percent(inventory_yoy)+'。',
             '期末应收和存货反映占用的资金。与去年同一时点比较，再参考同期累计收入增长。',
             ('应收或存货增长快于同期累计收入，需核实账龄、减值、备货和业务季节性。' if unusual else '结合账龄和库存结构判断；缺失值不按零处理。'),
             'attention' if unusual else 'neutral')
        card('债务与资金压力', ratio_text(row.get('debt_ratio')), '资产负债率；货币资金 '+amount(row.get('cash'))+'；短期借款 '+amount(row.get('short_loan'))+'；一年内到期非流动负债 '+amount(row.get('due_within_year'))+'。',
             '资产负债率包含经营性负债，不能等同有息债务；货币资金也不等于可自由动用现金。',
             '核对受限资金、债务到期明细和授信；仅凭已取得的债务项不能判断是否足以偿债。')
    elif kind == 'bank':
        card('息差变化',ratio_text(row.get('net_interest_margin')),'净息差 · 同比变化 '+pp(row,'net_interest_margin'),
             '反映生息资产与计息负债形成的利息收益空间。','结合贷款收益率、存款成本与资产规模解释变化。')
        card('贷款资产质量',ratio_text(row.get('npl_ratio')),'不良贷款率；拨备覆盖率 '+ratio_text(row.get('provision_coverage'))+'。',
             '不良率观察已识别的问题贷款，拨备覆盖率反映相应准备覆盖。','还需核对关注类贷款、逾期和核销，不能凭单个比率判断风险。')
        card('资本缓冲',ratio_text(row.get('core_capital_ratio')),'核心一级资本充足率；资本充足率 '+ratio_text(row.get('capital_ratio'))+'。',
             '资本是吸收损失和支撑业务扩张的缓冲。','适用监管要求因银行类型等而异，此处只展示及对比，不自动判定达标。')
        card('股东资金的盈利效率',ratio_text(row.get('roe')),'加权平均净资产收益率（报告期累计，未自行年化）。',
             '衡量净资产对应的盈利水平，需与相同报告期比较。','银行不套用普通企业的存货、现金利润比或高负债率风险标签。')
    elif kind == 'insurance':
        card('寿险新业务价值',amount(row.get('new_business_value')),'新业务价值率 '+ratio_text(row.get('new_business_margin'))+'。',
             '用于观察寿险新业务的价值创造；不等同当期会计利润。','仅适用披露该指标的寿险业务，集团与分部口径需查看公告。')
        card('投资收益表现',ratio_text(row.get('net_investment_return')),'净投资收益率；总投资收益率 '+ratio_text(row.get('total_investment_return'))+'。',
             '投资回报会影响保险盈利，净投资与总投资收益的口径不同。','沿用来源披露口径，不自行年化；同时看资产配置、公允价值及负债成本。')
        card('偿付能力',ratio_text(row.get('solvency_ratio')),'来源披露的偿付能力充足率。',
             '用于观察保险负债对应的资本保障，集团和子公司可能不同。','缺少具体偿付能力报告时不推算，不以普通企业资产负债率替代。')
        card('股东资金的盈利效率',ratio_text(row.get('roe')),'加权平均净资产收益率（报告期累计，未自行年化）。',
             '同时观察归母和扣非利润，保险利润还受投资及精算因素影响。','经营现金流及高负债率不套用普通工商企业的判断方式。')
        if len(cards)<6:
            card('资产规模',amount(row.get('assets')),'',
                 '总资产反映资产规模，规模大不等于盈利或偿付能力强。',
                 '集团与保险子公司的口径不同，需结合具体报告阅读。')
    else:
        if kind == 'securities':
            card('净资本',amount(row.get('net_capital')),'风险覆盖率 '+ratio_text(row.get('risk_coverage'))+'；资本杠杆率 '+ratio_text(row.get('capital_leverage'))+'。',
                 '证券公司需要结合净资本与风险资本准备理解承受能力。','数据缺失时查看风险控制指标报告，不套用普通企业债务警戒线。')
        card('股东资金的盈利效率',ratio_text(row.get('roe')),'加权平均净资产收益率（报告期累计，未自行年化）。',
             '与去年同期及公司历史比较，而非简单横比不同业务。','行业分类或专用指标不足时，仅展示事实，不生成通用风险判断。')
    highlights = []
    if rg is not None:
        highlights.append('营业总收入同比'+percent(rg))
    if pg is not None:
        highlights.append('扣非归母净利润同比'+percent(pg))
    if row.get('deducted_profit') is not None and row['deducted_profit']<0:
        highlights.append('扣非归母净利润为负')
    headline = '；'.join(highlights) if highlights else '可比数据不足，先核对本期金额与披露口径'
    if rg is not None and pg is not None:
        if rg>0 and pg>0:
            influence='本期收入与扣非利润同步增长，为盈利延续提供积极线索；需要后续同口径数据确认，不能由单期推断持续增长。'
        elif rg>0 and pg<0:
            influence='本期收入增长但扣非利润下降，盈利转化承压；若持续，可能拖累盈利预期，需核对成本、费用和业务结构。'
        elif rg<0 and pg<0:
            influence='本期收入与扣非利润均下降，经营承压；若持续，可能影响盈利预期，需结合行业需求与公司公告判断原因。'
        else:
            influence='本期收入与扣非利润变化不一致，需核对利润率、费用及业务结构，暂不直接外推下一期表现。'
    else:
        influence='缺少可比同比或存在非正基数，先核对金额与扭亏、减亏情况，目前不足以外推后续盈利趋势。'
    quality='若利润依赖一次性收益、回款转弱或经营恶化，可能给盈利预期带来压力；原因需公告与后续数据确认。'
    if kind=='general' and row.get('cash_flow') is not None and row['cash_flow']<0 and row.get('profit') is not None and row['profit']>0:
        quality='本期归母盈利但经营现金净流出，需跟踪回款和资金占用；若长期持续可能增加融资压力，单期波动也可能来自季节性。'
    elif kind=='bank':
        quality='后续息差、资产质量与资本缓冲变化会影响盈利承受能力，需要结合贷款结构、拨备和监管披露观察。'
    elif kind=='insurance':
        quality='后续新业务价值、投资回报及负债成本变化会影响经营表现；需核对集团和保险子公司的不同口径。'
    impact = [
        influence,
        quality,
        '财报增长不等于股价上涨。当前没有一致预期或估值比较，无法判断是否超预期、是否已反映在价格中，也不预测涨跌幅。',
    ]
    outlook=('后续关注息差与贷款质量变化。' if kind=='bank' else
             '后续关注新业务价值与投资回报变化。' if kind=='insurance' else
             '后续关注扣非盈利能否改善。' if row.get('deducted_profit') is not None and (row['deducted_profit']<0 or (pg is not None and pg<0)) else
             '后续关注现金回款与资金占用。' if kind=='general' and row.get('cash_flow') is not None and row['cash_flow']<0 else
             '后续观察盈利能否延续。')
    return dict(headline=headline, summary=one_sentence(row,kind), outlook=outlook+'经营变化尚不足以判断股价方向。', cards=cards, impact=impact)


def pp(row,key):
    value=row['changes'].get(key)
    return '暂无可比数据' if value is None else f'{value:+.2f} 个百分点'


def financial_view(bundle):
    rows = bundle['reports']
    annual = [r for r in rows if r['date'].endswith('12-31')][-3:]
    warnings=list(bundle['warnings'])
    if bundle['kind']=='unknown':
        warnings.append('来源未明确公司类型，只展示基础经营指标，不作普通企业风险判断。')
    return dict(**{k:bundle[k] for k in ('schema','symbol','name','org_type','kind','fetched_at','sources')}, warnings=warnings,
                latest=rows[-1], analysis=explain(bundle,rows[-1]),
                lookup=lookup_guide(bundle,rows[-1]),
                cumulative=rows[-8:], quarters=quarters(rows)[-8:], annual=annual,
                scope='仅供财报解读，不参与买卖信号、仓位、选股或回测。',
                methodology='金额单位为人民币元，页面按万、亿缩写。累计数为年初至报告期末；单季度流量由同年累计数相减，Q1直接取累计。比率重新计算，ROE不相减；资产负债项为期末时点。同比对比去年同期，去年基数非正时不显示增速。历史采用来源最新披露或修订口径，不是历史时点数据库。')
