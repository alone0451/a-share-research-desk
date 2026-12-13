'use strict';
const $=s=>document.querySelector(s), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2}), pct=v=>v==null?'—':(v>0?'+':'')+v.toFixed(2)+'%', tint=v=>v>0?'up':v<0?'down':'', opt=(v,t,sel)=>'<option value="'+esc(v)+'" '+(v===sel?'selected':'')+'>'+esc(t)+'</option>';
let d,page='stocks',selected='',filter='全部',result=null,resultKey='',testStock='',testRule='',days='2y',timer;
async function api(path,b){if(location.protocol==='file:' && window.webkit?.messageHandlers?.research)return window.webkit.messageHandlers.research.postMessage({path,body:b||{}});const r=await fetch('/api/'+path,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});const v=await r.json();if(!r.ok)throw Error(v.error||'请求失败');return v}
function toast(t){$('#toast').textContent=t;$('#toast').style.display='block';clearTimeout(timer);timer=setTimeout(()=>$('#toast').style.display='none',4500)}
function modal(title,html){$('#mt').textContent=title;$('#mb').innerHTML=html;if(!$('#modal').open)$('#modal').showModal()}
$('#close').onclick=()=>$('#modal').close();
async function load(){d=await api('dashboard');if(!d.items.some(x=>x.symbol===selected))selected=d.items[0]?.symbol||'';render()}
function stat(k,v,sub){return '<div class="stat"><small>'+k+'</small><div class="value">'+v+'</div><small>'+sub+'</small></div>'}
const picked=new Set();
let stockWindow=120, replayOpen=false;
function showQuote(){replayOpen=false;reviewStock=null;result=null;stocks()}
function openReplay(stock,rule,period,external=false){
  reviewStock=external?stock:null;
  if(!external){selected=stock.symbol;if(!d.items.some(x=>x.symbol===selected))return}
  testStock=stock.symbol;testRule=rule||'';
  days=period;result=null;replayOpen=true;page='stocks';render();
}
function render(){const titles={screen:'全市场选股',stocks:'我的股票',market:'市场行情',settings:'设置'};
$('#title').textContent=titles[page];$('#dateline').textContent=page==='market'?'沪深北 A 股　/　日线收盘':'研究工作台　/　'+d.sectorDate.replaceAll('-','.');
document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active',b.dataset.page===page));
$('#actions').innerHTML=page==='stocks'?'<button id="refresh">↻ 更新数据</button><button class="primary" id="add">＋ 添加股票</button>':page==='market'?'':'<button class="primary" id="newrule">＋ 自定义策略</button>';
if(page==='screen')$('#actions').replaceChildren();
if(page==='screen')screenPage();else if(page==='stocks')stocks();else if(page==='market')market();else if(page==='settings')settings();
if(page==='market')$('#actions').insertAdjacentHTML('afterbegin','<button id="allRefresh">更新全市场</button>');
if($('#allRefresh'))$('#allRefresh').onclick=async e=>{const btn=e.currentTarget;btn.disabled=true;await Promise.all([loadOverview(true),loadIndices(true)]);btn.disabled=false};
if($('#refresh'))$('#refresh').onclick=async e=>{const b=e.currentTarget;b.disabled=true;b.textContent='正在更新…';try{toast((await api('refresh',{})).message);result=null;lastBatch=null;await load()}catch(err){toast(err.message);b.disabled=false;b.textContent='↻ 更新数据'}};
if($('#add'))$('#add').onclick=()=>edit(null);if($('#newrule'))$('#newrule').onclick=ruleForm}
let orderBy='',descending=false;
const columns={name:'名称',symbol:'代码',price:'现价',pct:'涨跌幅',action:'动作'};
function compareStocks(a,b){
  if(!orderBy)return Number(!!b.n)-Number(!!a.n)||Number(b.qty>0)-Number(a.qty>0);
  const x=a[orderBy],y=b[orderBy];
  if(x==null||y==null)return Number(x==null)-Number(y==null);
  const delta=typeof x==='number'?x-y:String(x).localeCompare(String(y),'zh-CN');
  return descending?-delta:delta;
}
function stockTable(list){
  const heads=Object.entries(columns).map(([k,label])=>'<th aria-sort="'+(orderBy!==k?'none':descending?'descending':'ascending')+'"><button class="sortcol" data-sort="'+k+'">'+label+(orderBy===k?(descending?' ↓':' ↑'):'')+'</button></th>');
  const rows=list.map(r=>'<tr data-s="'+esc(r.symbol)+'" class="'+(selected===r.symbol?'current':'')+'"><td><input type="checkbox" data-pick="'+r.symbol+'" aria-label="选择'+esc(r.name)+'" '+(picked.has(r.symbol)?'checked':'')+'></td><td><button class="stockname">'+esc(r.name)+'</button></td><td>'+esc(r.symbol.slice(2))+'</td><td>'+r.price.toFixed(2)+'</td><td class="'+tint(r.pct)+'">'+pct(r.pct)+'</td><td>'+esc(r.action)+'</td></tr>');
  return '<div class="scroll listbox"><table class="stocks-table"><thead><tr><th><input type="checkbox" id="pickAll" aria-label="全选当前列表"></th>'+heads.join('')+'</tr></thead><tbody>'+rows.join('')+'</tbody></table></div>'
}
function batchDialog(list){
  const symbols=list.map(x=>x.symbol);
  modal('批量设置策略 · '+symbols.length+' 只','<p>'+list.map(x=>esc(x.name)).join('、')+'</p><select id="batchRule"><option value="" disabled selected>选择策略</option>'+Object.keys(d.account.rules).map(n=>opt(n,n)).join('')+'<option value="">解除绑定</option></select> <button class="primary" id="batchApply" disabled>应用</button> <button id="applyReplay" disabled>应用并回测</button><p id="batchMsg"></p>');
  const apply=$('#batchApply'),rules=$('#batchRule');
  function sync(){apply.disabled=!rules.selectedIndex;$('#applyReplay').disabled=!rules.value}
  rules.onchange=sync;
  apply.onclick=()=>saveBindings(false);
  $('#applyReplay').onclick=()=>saveBindings(true);
  async function saveBindings(replayNow){
    apply.disabled=true;
    $('#applyReplay').disabled=true;
    try{await api('batch-rule',{symbols,rule:rules.value});lastBatch=null;replayOpen=false;reviewStock=null;await load();
      if(replayNow)batchReplay('已选股票',symbols);
      else {$('#modal').close();toast('已更新 '+symbols.length+' 只股票')}}
    catch(err){$('#batchMsg').textContent=err.message;sync()}
  };
}
function stocks(){
const held=d.items.filter(x=>x.qty>0),idx=d.indices[0];
let list=d.items.filter(x=>filter==='全部'||(filter==='持仓'?x.qty>0:x.qty===0)).sort(compareStocks);
if(!list.some(x=>x.symbol===selected))selected=list[0]?.symbol||'';
const x=list.find(r=>r.symbol===selected);
$('#content').innerHTML='<div class="stats">'+stat('账户总资产','¥'+money(d.account.capital),'已录入持仓 '+held.length+' 只')+stat('持仓市值','¥'+money(d.mv),'总仓位 '+(100*d.mv/d.account.capital).toFixed(1)+'%')+stat('估算可用现金','¥'+money(d.cash),'按总资产减持仓市值')+stat('沪深300',idx.price==null?'—':money(idx.price),'<span class="'+tint(idx.day)+'">'+pct(idx.day)+'</span>　'+idx.date)+'</div><div class="split"><section class="card"><div class="cardhead"><h2>股票列表</h2><div><button class="mini" id="defaultSort">默认排序</button> </div></div><div class="tabs">'+['全部','持仓','自选'].map(f=>'<button data-filter="'+f+'" class="'+(filter===f?'on':'')+'">'+f+'</button>').join('')+'</div><div class="tools"><small id="chosen"></small><button class="mini" id="batchBtn">设置策略</button><button class="mini" id="batchReplay">批量回测</button><button class="text-action" id="unpick">取消选择</button></div>'+stockTable(list)+'</section><section class="card detail">'+((x||reviewStock)?'<div class="tabs"><button id="quoteTab" class="'+(!replayOpen?'on':'')+'">'+(reviewStock?'返回选股':'个股行情')+'</button><button id="tryReplay" class="'+(replayOpen?'on':'')+'">策略回测</button></div>'+(replayOpen?'<div id="trial"></div>':detail(x)):'当前列表为空。')+'</section></div>';
$('#defaultSort').onclick=()=>{orderBy='';stocks()};
document.querySelectorAll('[data-sort]').forEach(btn=>btn.onclick=()=>{const key=btn.dataset.sort;descending=orderBy===key?!descending:['price','pct'].includes(key);orderBy=key;stocks()});
const chosen=()=>list.filter(r=>picked.has(r.symbol)),all=$('#pickAll');
function sync(){
 const n=chosen().length;
 all.disabled=!list.length;all.checked=n>0&&n===list.length;all.indeterminate=n>0&&n<list.length;
 $('#chosen').textContent='已选 '+n+' / '+list.length;
 for(const id of ['batchReplay','batchBtn','unpick'])$('#'+id).disabled=!n;
}
document.querySelectorAll('[data-pick]').forEach(box=>{
 box.onclick=e=>e.stopPropagation();
 box.onchange=()=>{picked[box.checked?'add':'delete'](box.dataset.pick);sync()};
});
all.onchange=()=>{document.querySelectorAll('[data-pick]').forEach(b=>{b.checked=all.checked;picked[all.checked?'add':'delete'](b.dataset.pick)});sync()};
$('#unpick').onclick=()=>{all.checked=false;all.onchange()};
$('#batchReplay').onclick=()=>batchReplay('已选股票',chosen().map(r=>r.symbol));
$('#batchBtn').onclick=()=>batchDialog(chosen());sync();
document.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{picked.clear();filter=b.dataset.filter;showQuote()});
document.querySelectorAll('[data-s]').forEach(b=>b.onclick=e=>{if(e.target.closest('td')===b.cells[0])return;selected=b.dataset.s;showQuote()});
if(!x&&!reviewStock)return;
$('#quoteTab').onclick=()=>{if(reviewStock){reviewStock=null;replayOpen=false;page='screen';render()}else showQuote()};
$('#tryReplay').onclick=()=>{if(!replayOpen)openReplay(x,x.rule,batchDays)};
if(replayOpen){trial(x);return}
if(x){
$('#stockMarkers').textContent=x.rule?'':'未绑定策略，暂无模拟买卖点。';
attachHistory($('#stockWindow'),'stockChart',x.symbol,x.history,x,n=>stockWindow=n);
if($('#preview'))bindPreview(x.symbol,x.rule);
$('#edit').onclick=()=>edit(x)}}
const previewCache=new Map();
function bindPreview(symbol,rule){
  const button=$('#preview'), status=$('#previewStatus'), key=symbol+'|'+rule;
  const previous=previewCache.get(key);
  status.textContent=previous?.message||(tradingHours()?'等待检查':'非交易时段 · 操作计划按最近收盘计算');
  button.onclick=async()=>{
    button.disabled=true;status.textContent='正在检查…';
    try{
      const data=await api('preview',{symbol}), now=new Date();
      const message=now.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})+' 已检查 · '+data.message;
      previewCache.set(key,{message,at:now.getTime()});status.textContent=message;
    }catch(e){status.textContent='检查失败 · '+e.message}finally{button.disabled=false}
  };
  if(tradingHours()&&(!previous||Date.now()-previous.at>=60000))button.click();
}
function tradingHours(){
  const local=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date());
  const parts=Object.fromEntries(local.map(x=>[x.type,x.value])),time=parts.hour+parts.minute;
  return !['Sat','Sun'].includes(parts.weekday)&&((time>='0930'&&time<='1130')||(time>='1300'&&time<='1510'));
}
setInterval(()=>{if(!document.hidden&&tradingHours()&&page==='stocks')$('#preview')?.click()},60000);
function detail(x){const history=x.history,first=history[0],last=history.at(-1),sig=x.sig;let f=x.fund;
return '<div class="row"><div><small>'+x.symbol.toUpperCase()+'　/　'+esc(x.sector)+'</small><h2>'+esc(x.name)+'</h2></div><button class="mini" id="edit">持仓与策略设置</button></div><div class="inline"><span class="price">'+x.price.toFixed(2)+'</span><b class="'+tint(x.pct)+'">'+pct(x.pct)+'</b></div><small>日线收盘 · '+last.date+'</small>'+'<select id="stockWindow" aria-label="日 K 区间">'+periodOptions(stockWindow,true)+'</select>'+chart('stockChart')+'<small id="stockDates"></small><div class="chart-note"><small id="stockMarkers"></small></div><div class="plan"><div class="row"><h3>操作计划</h3><span class="tag">'+x.action+'</span></div>'+(x.rule?'<div class="chart-note"><small role="status" id="previewStatus">等待检查</small><button class="text-action refresh-icon" id="preview" title="立即检查预警" aria-label="立即检查预警">↻</button></div>':'')+(sig?'<p>'+esc(x.rule)+(sig.stage?' · '+(stages[sig.stage]||'保持股数')+'<br>'+describeRule(d.account.rules[x.rule]):' · 短均线 '+sig.fast+' 元，长均线 '+sig.slow+' 元，回撤退出线 '+sig.stop+' 元。')+'</p><div class="kv"><div><small>目标仓位</small>'+(sig.fraction===null?'维持当前':(sig.stage==='reduce'?'上限 ':'')+money(sig.fraction*100)+'%')+'</div><div><small>计划变动</small>'+((x.n||0)>0?'+':'')+money(x.n||0)+' 股</div><div><small>调整后持仓</small>'+money(x.qty+(x.n||0))+' 股</div></div><small>'+(sig.stage?'退出优先，其次减仓、入场。':'短均线高于长均线且收盘守住短均线和退出线时配置完整仓位；跌破短均线但守住长均线与退出线时配置半仓，其余空仓。')+'按收盘价估算，成交与可卖数量需手动核对。</small>':'<p>当前'+(x.qty?'持有 '+money(x.qty)+' 股':'在自选中')+'。'+(x.rule?'历史长度不足以计算信号。':'可在策略回测检验规则，再为本股绑定策略以计算买卖点与数量。')+'</p>')+'</div><div class="kv"><div><small>持仓成本</small>'+(x.qty?money(x.cost)+' 元':'—')+'</div><div><small>当前仓位</small>'+money(x.qty*x.price/d.account.capital*100)+'%</div><div><small>近 '+(history.length-1)+' 日涨跌</small>'+pct((last.close/first.close-1)*100)+'</div></div><div class="foot">'+(f?'财报 · '+esc(f.report_date)+'　营收同比 '+pct(f.revenue_growth)+'　净利润同比 '+pct(f.profit_growth):'暂缺财报快照')+'</div>'}
function field(label,control){return '<label>'+label+control+'</label>'}
function input(name,v,type='number',extra=''){return '<input name="'+name+'" type="'+type+'" value="'+esc(v)+'" '+extra+' required>'}
function edit(x){modal(x?'持仓与策略设置':'添加股票','<form id="editor" class="form">'+field('股票代码',input('symbol',x?.symbol||'','text',x?'readonly':'placeholder="sh600036" list="codes"')+'<datalist id="codes">'+Object.entries(d.catalog).filter(([k,v])=>v.sector!=='指数').map(([k,v])=>opt(k,v.name)).join('')+'</datalist>')+field('实际持仓（股）',input('qty',x?.qty||0,'number','min="0"'))+field('成本价（元）',input('cost',x?.cost||0,'number','min="0" step="any"'))+field('账户总资产（元）',input('capital',d.account.capital,'number','min="1" step="any"'))+field('本股绑定策略','<select name="rule">'+opt('','暂不绑定',x?.rule)+Object.keys(d.account.rules).map(n=>opt(n,n,x?.rule)).join('')+'</select>')+'<p class="full foot">持仓填 0 即加入自选。账户总资产用于计算每只股票的目标仓位。</p><button class="primary full">保存</button>'+(x&&!x.qty?'<button type="button" id="remove" class="full">移出自选</button>':'')+'</form>');
$('#editor').onsubmit=e=>{e.preventDefault();commit('account',Object.fromEntries(new FormData(e.target)))};if($('#remove'))$('#remove').onclick=()=>commit('account',{...Object.fromEntries(new FormData($('#editor'))),remove:true})}
async function commit(path,b){try{await api(path,b);$('#modal').close();if(path==='rule'){testRule=b.name;result=null}else{replayOpen=false;reviewStock=null;lastBatch=null;picked.clear();if(!b.remove){filter='全部';selected=b.symbol}}await load();toast('已保存')}catch(e){alert(e.message)}}
const stages={entry:'入场 / 恢复目标仓位',reduce:'减仓',exit:'清仓'};
const metrics={rising:'均线高于前一日',reclaim:'收盘重新站上均线',above:'收盘高于均线',below:'收盘低于均线',breakout:'收盘突破此前最高收盘',volume:'成交量达到此前均量倍数',drawdown:'距窗口最高收盘回撤达到'};
function conditionText(c){
  const n=c.days+'日';
  if(c.metric==='volume')return '成交量 ≥ 此前'+n+'均量 × '+c.value;
  if(c.metric==='drawdown')return '距'+n+'最高收盘回撤 ≥ '+c.value+'%';
  return metrics[c.metric]+'（'+n+'）';
}
function describeRule(r){
  if(r.kind!=='combo')return r.fast+' / '+r.slow+' 日均线 · 目标仓位 '+r.weight+'% · 窗口高点回撤 '+r.stop+'% 退出';
  return Object.entries(stages).map(([k,title])=>title+'：'+r[k].conditions.map(conditionText).join(r[k].mode==='all'?' 且 ':' 或 ')+' → '+({entry:r.weight+'%',reduce:'最高 '+r.reduced+'%',exit:'0%'}[k])).join('<br>');
}
function ruleForm(){
  const base=d.account.rules[testRule];
  const group=(conditions,mode='all')=>({mode,conditions});
  const draft=base?.kind==='combo'?JSON.parse(JSON.stringify(base)):{
    weight:15,reduced:7,entry:group([{metric:'above',days:60},{metric:'breakout',days:20}]),
    reduce:group([{metric:'below',days:10}]),exit:group([{metric:'below',days:60},{metric:'drawdown',days:20,value:8}],'any')
  };
  const groups=Object.entries(stages).map(([k,label])=>'<fieldset class="full"><legend>'+label+'</legend><select aria-label="'+label+'组合方式" data-mode="'+k+'">'+opt('all','全部满足（且）',draft[k].mode)+opt('any','任一满足（或）',draft[k].mode)+'</select><div id="conditions-'+k+'"></div><button type="button" data-add="'+k+'">＋ 条件</button></fieldset>').join('');
  modal('组合策略','<form class="form" id="rule">'+field('新策略名称',input('name','','text','maxlength="32" placeholder="例如：趋势突破 A"'))+field('入场目标仓位（总资产 %）',input('weight',draft.weight,'number','min="1" max="100" step="any"'))+field('减仓后仓位上限（总资产 %）',input('reduced',draft.reduced,'number','min=".1" max="99.9" step="any"'))+'<p class="full foot">从趋势突破示例开始，或基于当前组合另存。收盘判断，清仓优先，其次减仓、入场。均未触发时维持股数。</p>'+groups+'<button class="primary full">保存组合</button></form>');
  function draw(k){
    const conditions=draft[k].conditions,box=$('#conditions-'+k);
    box.innerHTML=conditions.map((c,i)=>'<div class="condition"><label>指标<select data-key="metric">'+Object.keys(metrics).map(m=>opt(m,metrics[m],c.metric)).join('')+'</select></label><label>交易日<input data-key="days" type="number" required min="2" max="200" value="'+Number(c.days)+'"></label>'+(['volume','drawdown'].includes(c.metric)?'<label>'+(c.metric==='volume'?'倍数':'回撤 %')+'<input data-key="value" type="number" min=".01" max="100" step="any" required value="'+Number(c.value)+'"></label>':'')+'<button type="button" data-remove="'+i+'" '+(conditions.length===1?'disabled':'')+' aria-label="删除条件">×</button></div>').join('');
    [...box.children].forEach((row,i)=>{
      const c=conditions[i];
      row.querySelectorAll('[data-key]').forEach(el=>el.oninput=()=>{
        if(el.dataset.key==='metric'){c.metric=el.value;c.value=c.metric==='volume'?1.3:8;draw(k)}
        else c[el.dataset.key]=el.value;
      });
      row.querySelector('button').onclick=()=>{conditions.splice(i,1);draw(k)};
    });
  }
  Object.keys(stages).forEach(k=>{
    draw(k);document.querySelector('[data-mode="'+k+'"]').onchange=e=>draft[k].mode=e.target.value;
    document.querySelector('[data-add="'+k+'"]').onclick=()=>{if(draft[k].conditions.length>=8)return toast('每组最多 8 项');draft[k].conditions.push({metric:'volume',days:20,value:1.3});draw(k)};
  });
  $('#rule').onsubmit=e=>{e.preventDefault();commit('rule',{...draft,...Object.fromEntries(new FormData(e.target)),kind:'combo'})};
}
function trial(x){
 const host=$('#trial'),stock=reviewStock||x;
 host.innerHTML='<div class="cardhead"><h2>'+esc(stock.name)+' · 全部策略对比</h2>'+(lastBatch&&!reviewStock?'<button id="backBatch" class="mini">返回批量结果</button>':'')+'</div>'+
   '<div class="tools"><select id="range" aria-label="回测周期">'+periodOptions(days)+'</select><button id="run" class="primary">重新回测全部</button></div>'+
   '<div id="compareStatus" role="status"></div><div id="comparison" class="scroll"></div>'+
   '<div class="tools"><button id="bindTrial" hidden>应用到本股</button><details id="trialRule" hidden></details></div><div id="output"></div>';
 if($('#backBatch'))$('#backBatch').onclick=()=>lastBatch();
 const run=$('#run'),bind=$('#bindTrial'),out=$('#output'),table=$('#comparison'),status=$('#compareStatus'),description=$('#trialRule'),range=$('#range');
 bind.onclick=async()=>{
   const name=testRule,symbol=testStock;
   bind.disabled=true;
   try{
     await api('batch-rule',{symbols:[symbol],rule:name});
     lastBatch=null;
     if(!host.isConnected){await load();return}
     x.rule=name;d.account.stocks[symbol].rule=name;
     const latest=await api('dashboard');d=latest;
     if(host.isConnected){bind.hidden=name===testRule;table.querySelectorAll('[data-label]').forEach(el=>el.textContent=el.dataset.label===name?'已绑定':'')}
     toast('已绑定 '+name)
   }catch(e){toast(e.message)}finally{bind.disabled=false}
 };
 function compare(data,elapsed){
   const {reports,bars}=data,available=reports.filter(r=>!r.reason);
   const period=available.length?bars[0].date+' 至 '+bars.at(-1).date+' · 有效交易日 '+bars.length+' 天':'无可用回测结果';
   const summary=period+' · 已计算 '+available.length+' / '+reports.length+' 个策略 · 耗时 '+elapsed+' 毫秒';
   status.textContent=summary;
   table.innerHTML='<table><thead><tr><th>策略</th><th>扣费收益 ↓</th><th>最大回撤</th><th>平仓胜率</th><th>成交笔数</th><th>平仓轮数</th></tr></thead><tbody>'+
     reports.map((r,i)=>{
       const label=esc(r.rule);
       const badge='<small data-label="'+label+'">'+(!reviewStock&&x.rule===r.rule?'已绑定':'')+'</small>';
       if(r.reason)return '<tr><td>'+label+badge+'</td><td colspan="5">'+esc(r.reason)+'</td></tr>';
       return '<tr data-report="'+i+'"><td><button class="text-action">'+label+'</button>'+badge+'</td>'+
         (!r.trades.length?'<td colspan="5">本区间无模拟成交</td>':'<td class="'+tint(r.total)+'">'+pct(r.total)+'</td><td>'+pct(-r.drawdown)+'</td><td>'+pct(r.win)+'</td><td>'+r.trades.length+'</td><td>'+r.count+'</td>')+'</tr>'
     }).join('')+'</tbody></table>';
   const rows=table.querySelectorAll('[data-report]');
   function select(report,reused){
     testRule=report.rule;selectedTradeDate='';resultKey=[testRule,testStock,periodName(days),report.begin+' 至 '+report.end].join('|');
     result={...report,bars,seed:data.indicatorSeed};
     for(const row of rows){
       const active=reports[row.dataset.report]===report;
       row.classList.toggle('current',active);row.querySelector('button').setAttribute('aria-pressed',String(active))
     }
     status.textContent=summary+(reused?' · 已复用本轮结果':' · 点击策略查看买卖点');
     bind.hidden=!!reviewStock||x.rule===testRule;
     bind.textContent='将「'+testRule+'」应用到本股';
     description.hidden=false;
     description.innerHTML='<summary>策略与模拟规则</summary>'+describeRule(d.account.rules[testRule])+'<p>首日从现金开始，可按前一交易日收盘信号在首日开盘成交。初始资金 ¥'+money(d.account.capital)+'，收盘确认，次日开盘模拟成交。含佣金、过户费与印花税，未模拟涨跌停排队和滑点。</p>';
     output()
   }
   for(const row of rows)row.onclick=()=>select(reports[row.dataset.report],true);
   const preferred=available.find(r=>r.rule===testRule);
   if(available.length)select(preferred||available[0],false);
   else out.textContent='可用日线不足，请缩短回测区间或更新行情。'
 }
 async function calculate(){
   run.disabled=range.disabled=true;result=null;
   out.replaceChildren();table.replaceChildren();bind.hidden=description.hidden=true;
   status.textContent='正在回测 '+Object.keys(d.account.rules).length+' 个策略，首次加载长周期时会分段下载历史行情…';
   const start=performance.now();
   try{
     const data=await api('compare',{symbol:testStock,days,screen:!!reviewStock});
     if(host.isConnected)compare(data,Math.round(performance.now()-start))
   }catch(e){status.textContent=e.message}finally{run.disabled=range.disabled=false}
 }
 range.onchange=()=>{days=periodValue(range.value);batchDays=days;localStorage.setItem('stockPeriod',days);calculate()};
 run.onclick=calculate;
 calculate()
}
let selectedTradeDate='';
function output(){let o=$('#output');if(!result){o.innerHTML='<h2>回测结果</h2><p class="foot">运行后查看日 K、收益与模拟成交。</p>';return}let r=result;
o.innerHTML='<div class="cardhead"><h2>'+esc(d.catalog[testStock]?.name||reviewStock?.name||testStock)+' · '+esc(testRule)+'</h2><small>'+r.begin+' — '+r.end+'</small></div>'+chart('replayChart')+'<small id="barDates"></small><div class="trade-inspector" id="inspector"></div><p class="foot">完整平仓 '+r.count+' 轮 · 沪深300（首日开盘至末日收盘） '+pct(r.benchmark)+' · 末段 30% 独立回测 '+pct(r.holdout)+'（自 '+r.holdoutBegin+' 起，'+r.holdoutDays+' 日）</p><p class="foot">'+(r.count<30?'完整平仓少于30轮，胜率样本有限。':'')+'期末持仓 '+r.open_qty+' 股已按收盘价计入净值。</p>';
function draw(){
  const bars=r.bars, first=bars[0].date, last=bars.at(-1).date, inspector=$('#inspector');
  $('#barDates').textContent='正式回测 '+bars.length+' 个交易日 · 另用区间前 '+r.warmup+' 日预热，预热期不计收益';
  const trades=r.trades.filter(t=>t.date>=first&&t.date<=last);
  const equityByDate=new Map(bars.map((bar,i)=>[bar.date,r.curve[i]]));
  function selectTrade(date){
    selectedTradeDate=date;
    const t=trades.find(t=>t.date===date);
    if(t){
      $('#tradePick').value=date;
      $('#tradeInfo').textContent='信号日 '+t.signal+' · 模拟成交日 '+t.date+' · '+(t.qty>0?'买入':'卖出')+' '+money(Math.abs(t.qty))+' 股 · 成交价 ¥'+t.price.toFixed(2)+' · 当日收盘总资产 ¥'+money(equityByDate.get(date));
    }
    candleChart('replayChart',bars,trades,date,selectTrade,bars.length,d.account.rules[testRule],r.seed);
  }
  if(trades.length){
    inspector.innerHTML='<label>模拟成交（'+trades.length+' 笔） <select id="tradePick">'+trades.slice().reverse().map(t=>opt(t.date,t.date+' '+(t.qty>0?'B 买入':'S 卖出'))).join('')+'</select></label><p role="status" id="tradeInfo"></p>';
    $('#tradePick').onchange=e=>selectTrade(e.target.value);
  }else inspector.textContent='当前区间没有模拟成交。';
  selectTrade(trades.some(t=>t.date===selectedTradeDate)?selectedTradeDate:trades.at(-1)?.date||'');
}
draw()}
function assistantContext(){
  const item=d.items.find(i=>i.symbol===selected);
  if(page==='market'){
    return {title:'市场行情',summary:overview?'上涨 '+overview.up+' 家，平盘 '+overview.flat+' 家，下跌 '+overview.down+' 家。':'等待市场数据更新'};
  }
  if(page==='stocks'&&replayOpen){
    return {title:'策略回测',summary:result?resultKey.split('|').join(' · ')+'。扣费后收益 '+pct(result.total)+'，最大回撤 '+pct(result.drawdown)+'，完整平仓 '+result.count+' 轮，胜率 '+pct(result.win)+'。':'运行一次回测后，这里会列出收益、回撤、胜率和完整平仓轮数。'};
  }
  if(page==='screen'){
    const scan=$('#screenState').scan;
    const mode=$('#screenMode').selectedOptions[0].textContent;
    const filters=screenFilters();
    const summary=scan?.status?scan.rule+' · '+periodName(scan.days)+' · '+scan.status+'（'+scan.done+'/'+scan.total+'） · 榜单 '+(scan[screenMode]?.length||0)+' 只。':filters.rule+' · '+periodName(filters.days)+' · 暂无扫描结果，可先询问筛选条件。';
    return {title:'全市场选股 · '+mode,summary}
  }
  if(page==='settings')return {title:'设置',summary:'可询问模型配置、策略管理和数据初始化。助手使用已保存的配置，不会把表单内容作为提问上下文。请勿在问题中粘贴密钥。'};
  return {title:item?.name||'我的股票',summary:item?item.date+' 收盘 '+money(item.price)+' 元，涨跌 '+pct(item.pct)+'，持仓 '+money(item.qty)+' 股。'+(item.rule?item.rule+' · '+item.action+'，'+(item.n==null?'数据不足，暂无法计算股数。':'计划变动 '+money(item.n)+' 股。'):'尚未绑定策略。'):'股票列表为空。'};
}
function showAssistant(cfg){
  const ctx=assistantContext(), enabled=cfg.enabled;
  const explanation=cfg.enabled?'已配置 '+esc(cfg.model)+'。可就当前页面自由提问，每次回答只使用本次问题和页面数据。':'自由提问、解释信号触发原因和解读回测指标需要配置大模型。行情、板块排名、买卖计划和回测均可照常使用。';
  modal('研究助手','<p class="foot">当前页面 · '+esc(ctx.title)+'</p><div class="assistantAnswer"><b>本地数据摘要</b><br>'+esc(ctx.summary)+'</div><p class="section">'+explanation+'</p>'+(enabled?'<form id="askform" class="section"><textarea rows="3" name="q" required placeholder="就当前页面提问"></textarea><button class="primary section">询问大模型</button></form><div id="answer" role="status"></div>':'<button class="primary section" id="configureModel">配置大模型</button>'));
  if($('#configureModel'))$('#configureModel').onclick=()=>{$('#modal').close();if(page==='settings'&&$('#modelForm')){$('#modelForm').elements.model.focus();return}page='settings';render()};
  if(!enabled)return;
  const form=$('#askform');
  form.elements.q.focus();
  form.onsubmit=async e=>{
    e.preventDefault();const button=form.querySelector('button'),answer=$('#answer');
    button.disabled=true;answer.textContent='正在请求模型…';
    try{
      const question=form.elements.q.value;
      const payload={page,question};
      if(page==='screen')Object.assign(payload,{mode:screenMode,filters:screenFilters()});
      if(page==='stocks'&&replayOpen){
        payload.page='strategy';
        if(result)payload.result={total:result.total,drawdown:result.drawdown,count:result.count,win:result.win,benchmark:result.benchmark,holdout:result.holdout,settings:resultKey};
      }else if(page==='stocks')payload.symbol=selected;
      const r=await api('ask',payload);
      answer.innerHTML='<div class="assistantAnswer"><b>'+esc(r.mode)+'</b><br>'+esc(r.answer)+'</div>';
    }catch(err){answer.textContent='模型请求失败：'+err.message+'。上方仍可查看本地摘要。'}finally{button.disabled=false}
  };
}
$('#ask').onclick=async()=>{
  if(!d)return;
  try{showAssistant(await api('settings',{}))}catch(err){toast('读取助手配置失败：'+err.message)}
};
document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>{if(!d)return;reviewStock=null;replayOpen=false;page=b.dataset.page;render()});
load().catch(e=>$('#content').textContent=e.message);

async function settings(){
  const host=$('#content');host.textContent='正在读取设置…';
  let cfg;
  try{cfg=await api('settings',{})}catch(err){if(page==='settings')host.textContent=err.message;return}
  if(page!=='settings')return;
  host.innerHTML='<section class="card" style="max-width:740px"><div class="cardhead"><h2>大模型配置</h2><span class="tag" id="modelstatus"></span></div><form id="modelForm" class="form">'+
    field('接口预设','<select name="preset">'+opt('custom','自定义 / 已配置')+opt('openai','OpenAI')+opt('deepseek','DeepSeek')+opt('local','本机兼容接口')+'</select>')+
    '<label class="full">接口基础地址'+input('base',cfg.base,'url')+'</label>'+
    field('模型 ID',input('model',cfg.model,'text'))+field('API 密钥','<input name="key" type="password" autocomplete="new-password">')+
    '<label><span><input type="checkbox" name="clear_key" style="width:auto"> 清除已存密钥</span></label>'+
    '<p class="foot full">保存完整配置后自动使用模型，未配置时使用本地摘要。本机免认证接口可留空密钥。测试连接只发送一句测试文本。使用模型后，研究助手会将问题及当前页数据发送到所填接口；个股上下文含持仓和成本。密钥保存在本机。</p><div class="inline full"><button type="button" id="checkModel">测试连接</button><button class="primary">保存设置</button><button type="button" id="clearModel">清除模型配置</button></div><p id="modelMessage" class="full" role="status"></p></form></section>';
  host.insertAdjacentHTML('beforeend','<section class="card section"><h2>数据初始化</h2><p>可清空持仓与自选，或删除未使用的个股行情及财报缓存。</p><button id="initialize">选择清理范围</button></section>');
  host.insertAdjacentHTML('afterbegin','<section class="card section"><h2>策略管理</h2><select id="ruleBase">'+Object.keys(d.account.rules).map(n=>opt(n,n)).join('')+'</select> <button id="copyRule">以此为模板</button><p id="ruleDesc"></p></section>');
  $('#ruleBase').onchange=()=>{const rule=d.account.rules[$('#ruleBase').value];$('#ruleDesc').innerHTML=describeRule(rule);$('#copyRule').hidden=rule.kind!=='combo'};
  $('#ruleBase').onchange();$('#copyRule').onclick=()=>{testRule=$('#ruleBase').value;ruleForm()};
  $('#newrule').onclick=()=>{testRule='';ruleForm()};
  $('#initialize').onclick=()=>{
    modal('初始化数据','<form id="resetForm"><p>勾选要清理的数据。账户总资产、策略、模型配置和基准指数会保留。</p>'+[['stocks','清空全部持仓、自选及其策略绑定'],['cache','清除闲置个股行情、财报和全市场回测缓存']].map(([k,v])=>'<label class="batchline"><input type="checkbox" name="choices" value="'+k+'">'+v+'</label>').join('')+'<p>输入“初始化”确认删除所选数据。</p><input required name="confirm" autocomplete="off"><button class="primary">执行清理</button></form>');
    $('#resetForm').onsubmit=async e=>{e.preventDefault();const form=e.currentTarget, data=new FormData(form), button=form.querySelector('button');button.disabled=true;
      try{await api('initialize',{choices:data.getAll('choices'),confirm:data.get('confirm')});previewCache.clear();picked.clear();lastBatch=null;result=null;testStock='';selected='';await load();$('#modal').close();toast('已完成所选清理')}catch(err){toast(err.message)}finally{button.disabled=false}};
  };
  const form=$('#modelForm'),f=form.elements,msg=$('#modelMessage');
  function status(){f.key.placeholder=cfg.has_key?'已配置，留空保留':'可留空（本机无需认证时）';$('#modelstatus').textContent=cfg.enabled?'模型已启用':'本地摘要'}
  status();
  f.preset.onchange=()=>{const presets={deepseek:['https://api.deepseek.com',''],openai:['https://api.openai.com/v1','gpt-4o-mini'],local:['http://127.0.0.1:11434/v1','']};const v=presets[f.preset.value];if(v){f.base.value=v[0];f.model.value=v[1];f.key.value='';f.model.focus()}};
  async function act(check){
    if(!form.reportValidity())return;
    const b={base:f.base.value,model:f.model.value,key:f.key.value,clear_key:f.clear_key.checked};
    const buttons=form.querySelectorAll('button');buttons.forEach(el=>el.disabled=true);msg.textContent=check?'正在测试连接…':'正在保存…';
    try{const r=await api(check?'settings/check':'settings/save',b);
      if(check){msg.textContent=r.message}else{cfg=r;f.key.value='';f.clear_key.checked=false;status();msg.textContent='已保存，研究助手即时生效。'}
    }catch(err){msg.textContent=err.message}finally{buttons.forEach(el=>el.disabled=false)}
  }
  $('#clearModel').onclick=async()=>{try{await api('settings/clear',{});await settings();toast('已清除配置，使用本地摘要')}catch(err){msg.textContent=err.message}};
  form.onsubmit=e=>{e.preventDefault();act(false)};$('#checkModel').onclick=()=>act(true);
}
