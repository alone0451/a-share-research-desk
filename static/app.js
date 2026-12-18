'use strict';
const $=s=>document.querySelector(s), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const yuanFormat=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const money=v=>Number.isFinite(v)?yuanFormat.format(v):'—';
const costPrice=v=>Number.isFinite(v)&&v>0?v.toFixed(3):'—';
function inputDecimal(v,digits){
 const fixed=Number(v).toFixed(digits);
 return Number(fixed)===Number(v)?fixed:String(v)
}
const pct=v=>v==null?'—':(v>0?'+':'')+v.toFixed(2)+'%', tint=v=>v>0?'up':v<0?'down':'', opt=(v,t,sel)=>'<option value="'+esc(v)+'" '+(v===sel?'selected':'')+'>'+esc(t)+'</option>';
let d,page='stocks',selected='',filter='全部',result=null,resultKey='',testStock='',testRule='',days='2y',timer;
// Session-local reads. Navigation may share a pending request, never a mutation.
const viewReads=new Map();
function shanghaiDay(){return new Date(Date.now()+8*3600000).toISOString().slice(0,10)}
function isMarketDay(day){
 const weekday=new Date(day+'T00:00:00Z').getUTCDay();
 return weekday>0&&weekday<6&&!d?.holidays?.includes(day)
}
function quoteSession(){
 const local=new Date(Date.now()+8*3600000).toISOString(),t=local.slice(11,16);
 if(!isMarketDay(local.slice(0,10)))return local.slice(0,10)+'/closed';
 return local.slice(0,10)+'/'+(t<'09:30'?'before':t<'11:30'?'morning':t<'13:00'?'lunch':t<'15:00'?'afternoon':'closed')
}
function readKey(path,b){
 if(path==='quotes')return path+JSON.stringify([...b.symbols].sort());
 if(path==='compare')return path+JSON.stringify([b.symbol,b.days,b.screen,b.batchId,b.scanId,b.latest,b.minDate,d.account.capital,d.account.rules,d.account.feeRates]);
 return path+JSON.stringify([b.symbol,b.days])
}
function viewRead(path,b,force=false){
 const key=readKey(path,b),live=['live','quotes','market/quotes'].includes(path);
 const period=live?quoteSession():shanghaiDay();
 const old=viewReads.get(key);
 if(old&&old.period===period&&!force){
   if(old.pending)return old;
   if(!live){
     if(!old.failedUntil||Date.now()<old.failedUntil)return old
   }else{
     const behind=path==='live'&&old.value.at<latestQuotes.get(b.symbol)?.at;
     if(!behind&&((!tradingHours()&&!old.retry)||Date.now()<old.until))return old
   }
 }
 const entry={period,pending:true,until:Date.now()+15000};
 if(viewReads.size>=80&&!old)viewReads.delete(viewReads.keys().next().value);
 viewReads.set(key,entry);
 const start=performance.now();
 entry.promise=request(path,b).then(value=>{
   if(path==='compare'&&!value.reports?.some(r=>!r.reason))entry.failedUntil=Date.now()+300000;
   entry.value=value;entry.elapsed=Math.round(performance.now()-start);
   entry.retry=!!(value.stale||value.failed||value.quotes?.some(q=>q.stale));
   entry.pending=false;
   return value
 },error=>{
   entry.pending=false;
   if(path==='compare')entry.failedUntil=Date.now()+300000;
   else if(viewReads.get(key)===entry)viewReads.delete(key);
   throw error
 });
 return entry
}
function api(path,b,force=false){
 if(['live','quotes','market/quotes','indices','history','fundamentals'].includes(path))
   return viewRead(path,b,force||!!b.refresh).promise;
 return request(path,b)
}
function resetResearchViews(){
 viewReads.clear();latestActions.clear();latestQuotes.clear();latestIndexQuotes.clear();
 financialResults.clear();previewCache.clear();quoteMessages.clear()
}
async function request(path,b){if(location.protocol==='file:' && window.webkit?.messageHandlers?.research)return window.webkit.messageHandlers.research.postMessage({path,body:b||{}});const r=await fetch('/api/'+path,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});const v=await r.json();if(!r.ok)throw Error(v.error||'请求失败');return v}
function toast(t){$('#toast').textContent=t;$('#toast').style.display='block';clearTimeout(timer);timer=setTimeout(()=>$('#toast').style.display='none',4500)}
function modal(title,html){$('#mt').textContent=title;$('#mb').innerHTML=html;if(!$('#modal').open)$('#modal').showModal()}
$('#close').onclick=()=>$('#modal').close();
async function load(){const next=await api('dashboard');if(d){
 const held=state=>JSON.stringify(state.items.filter(x=>x.qty>0).map(x=>[x.symbol,x.qty,x.cost,x.buyDate,x.rule,state.account.rules[x.rule],state.account.capital]).sort());
 if(held(d)!==held(next)&&typeof overviewPeriod!=='undefined'){if(overview?.holdingInsight)resetInsight();overviewPeriod='';if(overview)overview.holdings=[]}
 resetResearchViews()
}d=next;seedPrices(next);if(!d.items.some(x=>x.symbol===selected))selected=d.items[0]?.symbol||'';render()}
function stat(k,v,sub){return '<div class="stat"><small>'+k+'</small><div class="value">'+v+'</div><small>'+sub+'</small></div>'}
const picked=new Set();
let replayNeedsRefresh=false,replayBatchId=null,stockWindow=120, replayOpen=false,financialOpen=false;
function showQuote(){financialOpen=false;replayOpen=false;reviewStock=null;result=null;stocks()}
function openReplay(stock,rule,period,external=false,batchId=null,scanId=null){
  if(replayNeedsRefresh){
    for(const key of viewReads.keys())if(key.startsWith('compare'))viewReads.delete(key);
    replayNeedsRefresh=false
  }
  replayBatchId=batchId;
  financialOpen=false;
  reviewStock=external?{...stock,scanId}:null;
  if(!external){selected=stock.symbol;if(!d.items.some(x=>x.symbol===selected))return}
  testStock=stock.symbol;testRule=rule||'';
  days=period;result=null;replayOpen=true;page='stocks';render();
}
let updatingStocks=false;
function industryLabel(){
 const p=d.industryProgress;
 return p?p.matched+' / '+p.total+' 已匹配':''
}
function closeLabel(state){
 if(!state?.date)return '交易日 15:10 起自动检查';
 const failed=(state.missing||[]).length+(state.missingReports||[]).length;
 const stamp=state.updated?.slice(0,10)===state.date?' '+state.updated.slice(11,16):'';
 return state.date+stamp+' · '+state.status+(failed?' · '+failed+' 项未完成':'')
}
let syncingClose=false;
async function syncClose(){
 if(!d||syncingClose||document.hidden||updatingStocks)return;
 const base=d,progress=d.industryProgress;
 if(!progress)return;
 if(d.closeUpdate?.date===shanghaiDay()&&d.closeUpdate.status==='已完成'&&progress.total===progress.matched)return;
 syncingClose=true;
 try{
  const status=await api('close/status',{});
  if(d!==base||updatingStocks)return;
  if(status.holidays)d.holidays=status.holidays;
  const changed=(status.updated&&status.updated!==d.closeUpdate?.updated)||status.industryProgress?.matched!==progress.matched;
  stockButton(status);
  if(changed){
   const latest=await api('dashboard');
   if(d!==base||updatingStocks)return;
   financialResults.clear();previewCache.clear();
   for(const key of viewReads.keys()){
     if(/^(history|fundamentals)/.test(key)||(!replayOpen&&key.startsWith('compare')))viewReads.delete(key)
   }
   if(replayOpen)replayNeedsRefresh=true;
   d=latest;seedPrices(latest);if($('#industryProgress'))$('#industryProgress').textContent=industryLabel();
   if(page==='stocks'&&!$('#modal').open&&!replayOpen)render()
  }
 }catch{}finally{syncingClose=false}
}
setInterval(syncClose,60000);
document.addEventListener('visibilitychange',syncClose);

function stockButton(state=d.closeUpdate||{}){
 const symbols=new Set((d.items||[]).map(r=>r.symbol)),indices=['sh000001','sh000300'];
 const missing=(state.missing||[]).filter(s=>symbols.has(s)||indices.includes(s));
 const reports=(state.missingReports||[]).filter(s=>symbols.has(s));
 const busy=updatingStocks||state.status==='更新中';
 const retry=$('#retryStocks');
 if(retry){
  const n=missing.length+reports.length;
  retry.hidden=!n;
  retry.disabled=busy;
  retry.textContent=busy?'同步中…':n+' 项同步异常 · 重试';
  retry.title=[...missing.map(s=>s+' 日线'),...reports.map(s=>s+' 财报')].join('、');
  retry.onclick=()=>updateStocks('retry')
 }
 const label=$('#closeUpdate');
 if(!label)return;
 label.textContent=updatingStocks?'正在检查日线与财报…':closeLabel(state);
 const count=(list,done=[])=>list.filter(s=>done.includes(s)).length+' / '+list.length;
 const stocks=[...symbols];
 $('#syncCounts').textContent=state.date?'股票日线 '+count(stocks,state.complete)+'　基准指数 '+count(indices,state.complete)+'　财报 '+count(stocks,state.reports):'等待首次同步';
 for(const mode of ['check','force']){
  const btn=$('#'+mode+'Stocks');
  btn.disabled=!!busy;
  btn.onclick=()=>updateStocks(mode)
 }
}
async function updateStocks(mode){
 if(updatingStocks)return;
 updatingStocks=true;stockButton();
 try{
  const response=await api('refresh',{mode});
  const next=await api('dashboard');
  if(replayOpen)replayNeedsRefresh=true;
  d=next;financialResults.clear();previewCache.clear();
  for(const key of viewReads.keys())if(/^(history|compare|fundamentals)/.test(key))viewReads.delete(key);
  // Reuse this tick's prices and in-flight requests on a daily history refresh.
  seedPrices(next);
  if(page==='stocks'&&!replayOpen&&!$('#modal').open)render();
  if($('#dailyCache'))dailyCachePanel($('#dailyCache'));
  toast(response.message)
 }catch(err){toast(err.message)}
 finally{updatingStocks=false;stockButton()}
}
function render(focusModel=false){stopOverview();stopLive();stopQuoteList();if(typeof stopIndexLive==='function')stopIndexLive();document.body.dataset.view=page;
$('#title').textContent=$('nav [data-page="'+page+'"]').textContent;
document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active',b.dataset.page===page));
$('#actions').innerHTML={
 stocks:'<button id="retryStocks" hidden></button><button class="primary" id="add">＋ 添加股票</button>',
 market:'<button id="marketInsightButton" hidden>AI 深度解读</button>',
 screen:'',
 settings:'<button class="primary" id="newrule">＋ 自定义策略</button>'
}[page];
if(page==='screen')screenPage();else if(page==='stocks')stocks();else if(page==='market')market();else if(page==='settings')settings(focusModel===true);
if($('#retryStocks'))stockButton();
if($('#add'))$('#add').onclick=()=>edit(null);if($('#newrule'))$('#newrule').onclick=()=>ruleForm()}
let orderBy='',descending=false,savingOrder=false;
const columns={name:'名称',symbol:'代码',price:'现价',pct:'涨跌幅',action:'当前动作'};
function defaultStockOrder(a,b){
 return Number(!!b.n)-Number(!!a.n)||Number(b.qty>0)-Number(a.qty>0)
}
function compareStocks(a,b){
  if(!orderBy){
    if(d.account.stockOrder)return d.account.stockOrder.indexOf(a.symbol)-d.account.stockOrder.indexOf(b.symbol);
    return Number(!!b.n)-Number(!!a.n)||Number(b.qty>0)-Number(a.qty>0)
  }
  const quoteField=['price','pct'].includes(orderBy);
  const x=orderBy==='action'?displayAction(a).action:(quoteField?displayQuote(a):a)[orderBy],y=orderBy==='action'?displayAction(b).action:(quoteField?displayQuote(b):b)[orderBy];
  if(x==null||y==null)return Number(x==null)-Number(y==null);
  const delta=typeof x==='number'?x-y:String(x).localeCompare(String(y),'zh-CN');
  return descending?-delta:delta;
}
function bindStockOrder(list){
 const body=$('.stocks-table tbody'),button=$('#defaultSort');
 let source=null,target=null,after=false;
 function label(){
  button.textContent=d.account.stockOrder?(orderBy?'回到手动排序':'恢复默认排序'):'默认排序';
  button.title='拖动股票行可保存自定义顺序。默认排序优先显示有操作建议的股票，其次为持仓。'
 }
 label();
 async function save(symbols,visible,focus){
  if(savingOrder)return;
  savingOrder=true;button.disabled=true;
  try{
   await api('stock-order',{symbols});
   d.account.stockOrder=symbols;
   if(!body.isConnected){if(page==='stocks')stocks();return}
   orderBy='';
   const rows=new Map([...body.rows].map(row=>[row.dataset.s,row]));
   const next=visible||d.items.filter(item=>rows.has(item.symbol)).sort(defaultStockOrder);
   list.splice(0,list.length,...next);
   const scroll=body.closest('.listbox'),top=scroll.scrollTop;
   for(const item of list)body.append(rows.get(item.symbol));
   scroll.scrollTop=top;
   for(const btn of document.querySelectorAll('[data-sort]')){
    btn.textContent=columns[btn.dataset.sort];btn.parentNode.setAttribute('aria-sort','none')
   }
   label();
   if(focus)rows.get(focus).querySelector('.stockname').focus()
  }catch(e){toast('排序保存失败，'+e.message)}
  finally{savingOrder=false;button.disabled=false}
 }
 button.onclick=()=>{
  if(orderBy){orderBy='';stocks()}
  else if(d.account.stockOrder)save(null)
 };
 function move(from,to,focus=false){
  if(from<0||to<0||to>=list.length||from===to||savingOrder)return;
  const visible=list.slice(),[item]=visible.splice(from,1);
  visible.splice(to,0,item);
  // Replace only the visible slots in the unfiltered, saved order.
  const shown=new Set(list.map(s=>s.symbol));
  const base=d.account.stockOrder||[...d.items].sort(defaultStockOrder).map(s=>s.symbol);
  let i=0;
  const symbols=base.map(s=>shown.has(s)?visible[i++].symbol:s);
  return save(symbols,visible,focus&&item.symbol)
 }
 function clear(){
  source?.classList.remove('dragging');target?.classList.remove('insertBefore','insertAfter');
  source=target=null
 }
 body.ondragstart=e=>{
  source=e.target.closest('[data-s]');
  if(!source||savingOrder||e.target.closest('input')){e.preventDefault();clear();return}
  e.dataTransfer.effectAllowed='move';
  e.dataTransfer.setData('text/plain',source.dataset.s);
  source.classList.add('dragging')
 };
 body.ondragover=e=>{
  if(!source)return;
  const row=e.target.closest('[data-s]');if(!row)return;
  e.preventDefault();e.dataTransfer.dropEffect='move';
  target?.classList.remove('insertBefore','insertAfter');target=row;
  const rect=row.getBoundingClientRect();
  const offset=e.clientY-rect.top-rect.height/2;
  after=Math.abs(offset)<2?row.sectionRowIndex>source.sectionRowIndex:offset>0;
  if(row!==source)row.classList.add(after?'insertAfter':'insertBefore')
 };
 body.ondrop=e=>{
  if(!source||!target)return;
  e.preventDefault();
  const from=source.sectionRowIndex,at=target.sectionRowIndex;
  clear();
  if(from!==at)move(from,at+Number(after)-Number(from<at))
 };
 body.ondragend=clear;
 body.onkeydown=e=>{
  if(!e.altKey||!['ArrowUp','ArrowDown'].includes(e.key)||!e.target.closest('.stockname'))return;
  e.preventDefault();
  const from=e.target.closest('tr').sectionRowIndex;
  move(from,from+(e.key==='ArrowUp'?-1:1),true)
 }
}
function stockTable(list){
  const heads=Object.entries(columns).map(([k,label])=>'<th aria-sort="'+(orderBy!==k?'none':descending?'descending':'ascending')+'"><button class="sortcol" data-sort="'+k+'">'+label+(orderBy===k?(descending?' ↓':' ↑'):'')+'</button></th>');
  const rows=list.map(r=>{const q=displayQuote(r),action=displayAction(r),waiting=pendingPrices.has(r.symbol);return '<tr draggable="true" data-s="'+esc(r.symbol)+'" title="'+esc(waiting?'正在同步报价':q.at?'行情 '+q.at.slice(0,19).replace('T',' '):'收盘 '+r.date)+'" class="'+(selected===r.symbol?'current':'')+'"><td><input type="checkbox" data-pick="'+r.symbol+'" aria-label="选择'+esc(r.name)+'" '+(picked.has(r.symbol)?'checked':'')+'></td><td><button class="stockname" title="拖动调整顺序，也可按 Alt + 上下方向键">'+esc(r.name)+'</button></td><td>'+esc(r.symbol.slice(2))+'</td><td class="'+(waiting?'quotePending':tint(q.pct))+'">'+(waiting?'—':q.price.toFixed(2))+'</td><td class="'+(waiting?'quotePending':tint(q.pct))+'">'+(waiting?'—':pct(q.pct))+'</td><td class="'+(action.temporary?'temporaryAction':'')+'">'+esc(action.text)+'</td></tr>'});
  return '<div class="scroll listbox"><table class="stocks-table"><thead><tr><th><input type="checkbox" id="pickAll" aria-label="全选当前列表"></th>'+heads.join('')+'</tr></thead><tbody>'+rows.join('')+'</tbody></table></div>'
}
function batchDialog(list){
  const symbols=list.map(x=>x.symbol);
  modal('批量设置策略 · '+symbols.length+' 只','<p>'+list.map(x=>esc(x.name)).join('、')+'</p><select id="batchRule"><option value="" disabled selected>选择策略</option>'+ruleOptions()+'<option value="">解除绑定</option></select> <button class="primary" id="batchApply" disabled>应用</button> <button id="applyReplay" disabled>应用并回测</button><p id="batchMsg"></p>');
  const apply=$('#batchApply'),rules=$('#batchRule');
  function sync(){
   apply.disabled=!rules.selectedIndex;$('#applyReplay').disabled=!rules.value;
   const r=d.account.rules[rules.value];
   const missing=list.filter(x=>x.qty&&((!x.buyDate&&needsBuyDate(r))||(!x.cost&&needsCost(r)))).length;
   $('#batchMsg').textContent=missing?missing+' 只持仓缺少首次买入日或成本，绑定后请核对。历史回测可照常使用。':''
  }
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
const oldScroll=$('.stockList .listbox')?.scrollTop||0;
stopLive();stopQuoteList();
const held=d.items.filter(x=>x.qty>0);
let list=d.items.filter(x=>filter==='全部'||(filter==='持仓'?x.qty>0:x.qty===0)).sort(compareStocks);
if(!list.some(x=>x.symbol===selected))selected=list[0]?.symbol||'';
const x=list.find(r=>r.symbol===selected);
$('#content').innerHTML='<div class="stats">'+stat('账户总资产','¥'+money(d.account.capital),'持仓 '+held.length+' 只')+stat('持仓市值','¥'+money(d.mv),'总仓位 '+(100*d.mv/d.account.capital).toFixed(2)+'%')+stat('估算可用现金','¥'+money(d.cash),'按持仓变动估算')+stat('持仓浮动盈亏','—','持仓收益率 —')+'</div><div class="split'+(x&&!reviewStock&&!replayOpen&&!financialOpen?' quoteLayout':'')+'"><section class="card stockList" aria-label="股票列表"><div class="listHeader"><div class="tabs">'+['全部','持仓','自选'].map(f=>'<button data-filter="'+f+'" class="'+(filter===f?'on':'')+'">'+f+'</button>').join('')+'</div><button class="mini" id="defaultSort">默认排序</button></div><div class="tools"><small id="chosen"></small><button class="text-action" id="unpick">取消选择</button><button class="mini" id="batchBtn">设置策略</button><button class="mini" id="batchReplay">批量回测</button></div>'+stockTable(list)+'</section><section class="card detail">'+((x||reviewStock)?'<div class="tabs stockTabs"><button id="quoteTab" class="'+(!replayOpen&&!financialOpen?'on':'')+'">'+(reviewStock?'返回选股':'个股行情')+'</button><button id="tryReplay" class="'+(replayOpen?'on':'')+'">策略回测</button>'+(!reviewStock?'<button id="financeTab" class="'+(financialOpen?'on':'')+'">财报解读</button>':'')+'</div><div id="stockPane" '+('tabindex="0" aria-label="'+(replayOpen?'策略回测':financialOpen?'财报解读':'个股行情')+'" ')+'class="'+(replayOpen?'replayPane':financialOpen?'financePane':'quotePane')+'">'+(replayOpen?'<div id="trial"></div>':financialOpen?financialPanel(x.name):detail(x))+'</div>':'当前列表为空。')+'</section></div>';
$('.stockList .listbox').scrollTop=oldScroll;
bindStockOrder(list);
document.querySelectorAll('[data-sort]').forEach(btn=>btn.onclick=()=>{const key=btn.dataset.sort;descending=orderBy===key?!descending:['price','pct'].includes(key);orderBy=key;stocks()});
const chosen=()=>list.filter(r=>picked.has(r.symbol)),all=$('#pickAll');
function sync(){
 const n=chosen().length;
 all.disabled=!list.length;all.checked=n>0&&n===list.length;all.indeterminate=n>0&&n<list.length;
 $('#chosen').textContent=n?'已选 '+n+' / '+list.length:'共 '+list.length+' 只';
 $('#unpick').hidden=!n;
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
document.querySelectorAll('[data-s]').forEach(b=>b.onclick=e=>{if(e.target.closest('td')===b.cells[0]||(selected===b.dataset.s&&!replayOpen))return;selected=b.dataset.s;if(financialOpen)stocks();else showQuote()});
paintPortfolio();
attachQuoteList([...new Set([...list.map(r=>r.symbol),...held.map(r=>r.symbol)])]);
if(!x&&!reviewStock)return;
$('#quoteTab').onclick=()=>{if(reviewStock){reviewStock=null;replayOpen=false;page='screen';render()}else if(replayOpen||financialOpen)showQuote()};
$('#tryReplay').onclick=()=>{if(!replayOpen)openReplay(x,testStock===x.symbol&&d.account.rules[testRule]?testRule:x.rule,batchDays)};
if($('#financeTab'))$('#financeTab').onclick=()=>{if(financialOpen)return;financialOpen=true;replayOpen=false;reviewStock=null;stocks()};
if(financialOpen){attachFinancial(x);return}
if(replayOpen){trial(x);return}
if(x){
paintQuoteAction(x.symbol);
attachHistory($('#stockWindow'),'stockChart',x.symbol,x.history,x,n=>stockWindow=n);
attachLive(x);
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

}
function tradingHours(){
  const local=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Shanghai',weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date());
  const parts=Object.fromEntries(local.map(x=>[x.type,x.value])),time=parts.hour+parts.minute;
  return isMarketDay(shanghaiDay())&&((time>='0930'&&time<='1130')||(time>='1300'&&time<='1510'));
}

function stockMetrics(stock){
 const fields=stock.qty>0?
   [['holdingCost','持仓成本'],['holdingAge','持仓天数'],['currentWeight','当前仓位'],['stockProfit','浮动盈亏']]:
   [5,20,60,120].map(n=>['move'+n,'近'+n+'日涨跌']);
 return '<div id="stockMetrics" class="kv'+(stock.qty>0?' heldMetrics':'')+'" data-symbol="'+esc(stock.symbol)+'">'+
   fields.map(([id,label])=>'<div><small>'+label+'</small><span id="'+id+'">—</span></div>').join('')+'</div>'
}
function detail(x){
 const action=latestActions.get(x.symbol);
 const message=quoteMessages.get(x.symbol);
 const previous=message&&message.at===action?.at?message:null;
 const quote=displayQuote(x),waiting=pendingPrices.has(x.symbol);
return '<div class="quoteHeader"><div class="row"><div><small title="'+esc(x.parentSector&&x.parentSector!==x.sector?'原行业 · '+x.parentSector:'')+'">'+x.symbol.toUpperCase()+'　/　'+esc(x.sector)+'</small><h2>'+esc(x.name)+'</h2></div><button class="mini" id="edit">持仓与策略设置</button></div><div class="inline"><span class="price" id="livePrice">'+(waiting?'—':quote.price.toFixed(2))+'</span><b id="liveChange" class="'+(waiting?'quotePending':tint(quote.pct))+'">'+(waiting?'—':pct(quote.pct))+'</b></div><small id="liveStatus">'+esc(previous?.status||'正在同步行情…')+'</small><div class="quoteSwitch compactActions"><button class="mini" id="showDaily" title="仅显示最新动作，历史模拟成交见策略回测" aria-pressed="true">动态日K</button><button class="mini" id="showIntraday" aria-pressed="false">分时</button><button class="mini" id="refreshLive" hidden>重试</button></div></div>'+'<div id="quoteFacts" class="quoteFacts"><span title="成交股数占流通股本的比例">换手率 <b>—</b></span><span title="日内平均每分钟成交量与前5日平均每分钟成交量之比">量比 <b>—</b></span><span>成交额 <b>—</b></span><span title="今日最高价与最低价之差占昨收的比例">振幅 <b>—</b></span></div>'+stockMetrics(x)+closingPlan(x,action)+chart('stockChart','<select id="stockWindow" aria-label="日 K 区间">'+periodOptions(stockWindow,true)+'</select>')+'<div id="intradayPanel" class="intraday" hidden><div id="intradayLegend" class="legend">正在读取分时…</div><canvas id="intradayCanvas" aria-label="当日分时价格与成交量"></canvas></div><small id="liveSignal" class="liveSignal">'+esc(previous?.signal)+'</small>'}
function actionReason(sig,n,qty){
 if(!sig||n==null)return '';
 if(sig.blocked)return sig.reason+'。';
 if(sig.stage==='hold')return qty?'未触发调仓条件，维持现有持仓。':'未触发入场条件，继续观察。';
 if(!sig.reason)return '';
 if(n)return sig.reason+'。';
 if(sig.stage==='reduce')return sig.reason+(qty?'，未超过上限，无需减仓。':'，仅限制仓位，不开新仓。');
 if(sig.fraction===0&&!qty)return sig.reason+'，已空仓。';
 return sig.reason+'，无需调整股数。';
}
function planHelp(x,rule,stamp){
 if(!rule)return '';
 const holding=x.sig?.heldDays?' · 持仓第 '+x.sig.heldDays+' 个交易日':'';
 const lot=x.symbol?.startsWith('sh688')?200:100;
 return '<details class="closingRule financialHelp"><summary aria-label="查看策略规则和仓位计算说明">?</summary>'+
  '<div tabindex="0"><b>'+esc(x.rule)+'</b><p>'+describeRule(rule)+'</p>'+
  '<p>策略资金基准 ¥'+money(d.account.capital)+holding+'</p>'+
  '<p>按资金基准和目标比例计算目标市值，再结合股价、现有持仓和每 '+lot+' 股的交易单位估算变动。买入还受可用现金、税费和滑点限制。仓位上限只用于减仓。</p>'+
  '<p>盘中预估随行情变化，收盘动作按收盘价计算。两者均为策略提示，不会自动交易。</p>'+
  '<p>计算依据 · '+esc(stamp)+'</p></div></details>'
}
function closingPlan(x,liveAction=null){
 if(waveRules()[x.rule])return wavePlan(x,liveAction,waveRules()[x.rule]);
 const temporary=!!liveAction?.temporary;
 if(liveAction)x={...x,...liveAction,sig:liveAction.sig??null,n:liveAction.n??null};
 const rule=d.account.rules[x.rule],sig=x.sig,n=x.n;
 const time=x.at?.slice(11,19)||'',date=x.at?.slice(0,10)||x.date||'';
 const stamp=[date,time,temporary?'盘中行情':'收盘行情'].filter(Boolean).join(' ');
 const tone=x.action==='观察'?'watch':x.action==='持有'?'keep':n<0?'sell':n>0?'buy':'';
 let reason=actionReason(sig,n,x.qty);
 if(n==null){
  if(!rule)reason=x.bindingPaused?'原策略已暂停，可在持仓设置或左侧批量绑定日线策略。':'绑定策略后，按实际持仓计算收盘动作。';
  else reason=sig?.reason||'历史数据不足，暂不计算调整数量。'
 }
 if(x.paused)reason=x.reason||'行情未更新，暂不提供调仓建议。';
 const target=sig?.fraction==null?'维持当前':money(sig.fraction*100)+'%';
 const change=Number.isFinite(n)&&n!==0?
  '<div class="planChange"><span><small>'+(sig?.stage==='reduce'?'仓位上限':'目标仓位')+'</small> <b>'+target+'</b></span>'+
  '<span><small>调整后</small> <b>'+quantity(x.qty+n)+' 股</b></span></div>':'';
 const label=esc(x.action)+(change?' '+quantity(Math.abs(n))+' 股':'');
 return '<section class="plan dailyPlan" id="closingPlan"><div class="planHeading">'+
  '<h3>'+(x.paused?'行情提示':temporary?'盘中预估':'收盘动作')+'</h3>'+
  '<span id="quoteAction" class="tag '+tone+(temporary?' temporary':'')+'" title="'+esc(x.paused?reason:'')+'">'+label+'</span>'+
  change+(rule?'<small class="planStrategy" title="'+esc(x.rule)+'">'+esc(x.rule)+'</small>':'')+
  planHelp(x,rule,stamp)+'<time title="'+esc(stamp)+'">'+esc(temporary&&time?time:date)+'</time></div>'+
  (reason?'<p class="actionReason">'+esc(reason)+'</p>':'')+'</section>'
}
function applyClosingAction(stock,closing,rows){
 if(!closing||closing.symbol!==stock.symbol)return;
 Object.assign(stock,closing);
 if(rows?.length){const closed=rows.filter(r=>r.date<=closing.date);if(closed.length&&closed.at(-1).date===closing.date)stock.history=closed}
 const item=d.items?.find(i=>i.symbol===stock.symbol);if(item&&item!==stock)Object.assign(item,stock);
 const row=document.querySelector('[data-s="'+stock.symbol+'"]');
 if(row)paintListAction(stock.symbol);
}
function field(label,control){return '<label>'+label+control+'</label>'}
function input(name,v,type='number',extra=''){return '<input name="'+name+'" type="'+type+'" value="'+esc(v)+'" '+extra+' required>'}
function edit(x){modal(x?'持仓与策略设置':'添加股票','<form id="editor" class="form">'+field('股票代码',input('symbol',x?.symbol||'','text',x?'readonly':'placeholder="sh600036" list="codes"')+'<datalist id="codes">'+Object.entries(d.catalog).filter(([k,v])=>v.sector!=='指数').map(([k,v])=>opt(k,v.name)).join('')+'</datalist>')+field('实际持仓（股）',input('qty',x?.qty||0,'number','min="0"'))+field('成本价（元）',input('cost',inputDecimal(x?.cost||0,3),'number','min="0" step="any"'))+field('本轮首次买入日（可选）','<input type="date" name="buyDate" value="'+esc(x?.buyDate||'')+'" max="'+shanghaiDay()+'">')+field('最近清仓日（未清仓可留空）','<input type="date" name="lastExitDate" value="'+esc(x?.lastExitDate||'')+'" max="'+shanghaiDay()+'">')+field('账户总资产校准值（元）',input('capital',inputDecimal(d.account.capital,2),'number','min="1" step="any"'))+field('本股绑定策略','<select name="rule">'+opt('','暂不绑定',x?.rule)+ruleOptions(x?.rule)+'</select>')+'<p class="full foot">持仓填 0 即加入自选。修改股数或校准总资产时，按最近有效报价估算现金，无有效报价时采用最近确认收盘价。</p><button class="primary full">保存</button>'+(x&&!x.qty?'<button type="button" id="remove" class="full">移出自选</button>':'')+'</form>');
const form=$('#editor'),f=form.elements;
const sector=document.createElement('small');sector.className='full';f.symbol.closest('label').after(sector);
function showSector(){
 const code=f.symbol.value.trim().toLowerCase();
 const record=d.catalog[code]||d.items.find(i=>i.symbol.slice(2)===code);
 sector.textContent=record?.sector?'所属行业 · '+record.sector:'';
 sector.hidden=!sector.textContent
}
f.symbol.addEventListener('input',showSector);showSector();
function syncDate(){
 const held=Number(f.qty.value)>0,rule=d.account.rules[f.rule.value],limit=needsBuyDate(rule);
 f.cost.min=held&&needsCost(rule)?'0.0001':'0';
 f.lastExitDate.closest('label').hidden=held||(!rule?.cooldownDays&&!x?.qty);
 if(!held&&x?.qty&&!f.lastExitDate.value)f.lastExitDate.value=shanghaiDay();
 f.lastExitDate.required=!held&&!!x?.qty;
 f.lastExitDate.title='清仓后从下一个交易日起暂停买入，按实际成交日期填写';
 f.buyDate.closest('label').hidden=!held;
 f.buyDate.required=held&&!!limit;
 f.buyDate.closest('label').firstChild.textContent=limit?'本轮首次买入日（必填）':'本轮首次买入日（可选）';
 f.buyDate.title='首次买入日算第 1 个交易日，加仓、部分减仓不重置，清仓后重新计算'
}
f.qty.oninput=f.rule.onchange=syncDate;syncDate();
form.onsubmit=e=>{e.preventDefault();const values=Object.fromEntries(new FormData(e.target));if(x?.bindingPaused&&!values.rule)values.keepPaused=true;commit('account',values)};if($('#remove'))$('#remove').onclick=()=>commit('account',{...Object.fromEntries(new FormData($('#editor'))),remove:true})}
async function commit(path,b){try{await api(path,b);$('#modal').close();if(path==='rule'){testRule=b.name;result=null}else{replayOpen=false;reviewStock=null;lastBatch=null;picked.clear();if(!b.remove){filter='全部';selected=b.symbol}}await load();toast('已保存')}catch(e){alert(e.message)}}
const stages={entry:'入场 / 恢复目标仓位',reduce:'减仓',exit:'清仓'};
const metrics={rising:'均线高于前一日',reclaim:'收盘重新站上均线',above:'收盘高于均线',below:'收盘低于均线',breakout:'收盘突破此前最高收盘',volume:'成交量达到此前均量倍数',drawdown:'距窗口最高收盘回撤达到',atr_drawdown:'回撤达到ATR倍数'};
function conditionText(c){
  if(c.conditions)return '（'+c.conditions.map(conditionText).join(c.mode==='all'?' 且 ':' 或 ')+'）';
  if(+c.within>1)return '近'+c.within+'日内曾'+conditionText({...c,within:1});
  if(!metrics[c.metric]){
    const fields=['days','slow','signal','width'].filter(k=>k in c).map(k=>c[k]).join(', ');
    const unit=c.metric==='quiet'?'倍':/^(gain|loss|bias_gt|bias_lt|box|boll_narrow)$/.test(c.metric)?'%':'';
    return esc(d.metricSchema?.[c.metric]?.title||c.metric)+'（'+esc(fields)+'）'+(c.value!=null?' '+esc(c.value)+unit:'')
  }
  const n=c.days+'日';
  if(c.metric==='atr_drawdown')return '距'+n+'最高收盘回撤 ≥ '+c.value+' × ATR（'+n+'简单平均真实波幅）';
  if(c.metric==='volume')return '成交量 ≥ 此前'+n+'均量 × '+c.value;
  if(c.metric==='drawdown')return '距'+n+'最高收盘回撤 ≥ '+c.value+'%';
  return (c.confirm>1?'连续'+c.confirm+'日':'')+metrics[c.metric]+'（'+n+'）';
}
function describeRule(r){
 const limits=Object.entries(dailyOptions).filter(([key])=>r[key]).map(([key,labels])=>labels[3]+' '+esc(r[key])+labels[4]);
 return ruleDetails(r)+(limits.length?'<br>'+limits.join(' · '):'')
}
function ruleDetails(r){
  if(r.kind==='range_breakout')return waveDescription(r);
  if(r.kind!=='combo')return r.fast+' / '+r.slow+' 日均线 · 目标仓位 '+r.weight+'% · 窗口高点回撤 '+r.stop+'% 退出';
  return Object.entries(stages).map(([k,title])=>!r[k].conditions.length?title+'：未设置':title+'：'+r[k].conditions.map(conditionText).join(r[k].mode==='all'?' 且 ':' 或 ')+' → '+({entry:r.weight+'%',reduce:'最高 '+r.reduced+'%',exit:'0%'}[k])).join('<br>');
}
const dailyOptions={
 minHoldDays:['最短持仓（交易日）',1,500,'最短持仓',' 日'],
 trailStartPct:['移动止盈启动盈利（%）',.01,10000,'移动止盈启动','%'],
 maxHoldDays:['最长持仓（交易日）',1,500,'最长持仓',' 日'],
 cooldownDays:['清仓冷却（交易日）',1,500,'清仓后暂停买入',' 日'],
 stopLossPct:['固定止损（%）',0.01,100,'相对成本止损','%'],
 takeProfitPct:['固定止盈（%）',0.01,10000,'相对成本止盈','%'],
 trailPct:['盈利后回撤（%）',0.01,100,'盈利后从最高收盘回撤','%'],
 marketDays:['沪深300均线（交易日）',2,200,'买入或加仓要求沪深300高于',' 日均线']
};
function needsBuyDate(r){return r?.minHoldDays||r?.maxHoldDays||r?.trailPct}
function needsCost(r){return r?.stopLossPct||r?.takeProfitPct||r?.trailPct}
function holdField(rule){
 const controls=Object.entries(dailyOptions).map(([key,[label,min,max]])=>field(label,
   '<input name="'+key+'" type="number" min="'+min+'" max="'+max+'" step="'+(key.endsWith('Days')?'1':'any')+'" placeholder="不限" value="'+esc(rule?.[key]??'')+'">')).join('');
 return '<details class="full advancedDaily" '+(Object.keys(dailyOptions).some(k=>rule?.[k])?'open':'')+'><summary>高级风控与交易条件（可选）</summary>'+
   '<div class="form">'+controls+'</div><p class="foot">最短持仓内暂停普通调仓，风控退出优先。启动盈利留空时，盈利即启动移动止盈。固定止盈、止损按持仓成本计算。最高收盘价曾高于成本后，按该高点计算回撤。任一退出条件触发即清仓。</p>'+
   '<p class="foot">首次买入日算第 1 日，加减仓不重置。清仓后跳过指定交易日再买入。大盘过滤只限制买入和加仓。收盘判断，回测按下一交易日开盘成交。</p></details>'
}
function saveDaily(e,draft={}){
 e.preventDefault();
 const fields=Object.fromEntries(new FormData(e.target));fields.name=fields.name.trim();
 if(!fields.name||Object.hasOwn(d.account.rules,fields.name))return toast('请填写未使用的新策略名称');
 const spec={...draft,...fields,saveAs:true};
 for(const key of Object.keys(dailyOptions))if(!fields[key])delete spec[key];
 commit('rule',spec)
}
function averageForm(r){
 modal('均线策略 · 另存模板','<form class="form" id="rule">'+field('新策略名称',input('name','','text','maxlength="32" placeholder="另存为新名称"'))+
  field('目标仓位（总资产 %）',input('weight',r.weight,'number','min="1" max="100" step="any"'))+
  field('短均线（交易日）',input('fast',r.fast,'number','min="2" max="100"'))+
  field('长均线（交易日）',input('slow',r.slow,'number','min="3" max="200"'))+
  field('长均线周期内最高收盘回撤（%）',input('stop',r.stop,'number','min="1" max="80" step="any"'))+
  '<p class="full foot">短均线高于长均线且未跌破回撤线时，收盘不低于短均线取目标仓位，介于两线之间取目标的一半。其余情况清仓。</p>'+
  holdField(r)+'<button class="primary full">另存策略</button></form>');
 $('#rule').onsubmit=e=>saveDaily(e)
}
function ruleForm(seed=null,name=''){
  if(seed?.fast&&seed?.slow)return averageForm(seed);
  if(seed?.kind==='range_breakout')return waveForm(seed,name);
  const base=seed;
  const group=(conditions,mode='all')=>({mode,conditions});
  const draft=base?.kind==='combo'?JSON.parse(JSON.stringify(base)):{
    weight:15,reduced:7,entry:group([{metric:'above',days:60},{metric:'breakout',days:20}]),
    reduce:group([{metric:'below',days:10}]),exit:group([{metric:'below',days:60},{metric:'drawdown',days:20,value:8}],'any')
  };
  const groups=Object.entries(stages).map(([k,label])=>'<fieldset class="full"><legend>'+label+'</legend><select aria-label="'+label+'组合方式" data-mode="'+k+'">'+opt('all','全部满足（且）',draft[k].mode)+opt('any','任一满足（或）',draft[k].mode)+'</select><div id="conditions-'+k+'"></div><button type="button" data-add="'+k+'">＋ 条件</button></fieldset>').join('');
  modal('组合策略','<form class="form" id="rule">'+field('新策略名称',input('name',name,'text','maxlength="32" placeholder="例如：趋势突破 A"'))+field('入场目标仓位（总资产 %）',input('weight',draft.weight,'number','min="1" max="100" step="any"'))+field('减仓后仓位上限（总资产 %）',input('reduced',draft.reduced,'number','min=".1" max="99.9" step="any"'))+'<p class="full foot">从趋势突破示例开始，或基于当前组合另存。减仓可以留空。近N日内含当日，1 代表仅当日。每阶段最多8条，可增加一层子组。收盘判断，清仓优先，其次减仓、入场。均未触发时维持股数。</p>'+groups+holdField(draft)+'<button class="primary full">保存组合</button></form>');
  const schema=d.metricSchema||Object.fromEntries(Object.entries(metrics).map(([m,title])=>[m,{title,fields:{days:[2,200,20]}}]));
  const labels={days:'周期',slow:'长周期',signal:'信号周期',width:'标准差倍数',confirm:'连续确认',within:'近N日内'};
  const leafCount=g=>g.conditions.reduce((n,c)=>n+(c.conditions?leafCount(c):1),0);
  function draw(k){
    const root=draft[k],box=$('#conditions-'+k);
    box.replaceChildren();
    function add(group,child){
      if(leafCount(root)>=8)return toast('每阶段最多 8 条条件');
      group.conditions.push(child);draw(k)
    }
    function controls(g,host){
      g.conditions.forEach((c,i)=>{
        const row=document.createElement('div');
        row.className=c.conditions?'subGroup':'condition';
        host.append(row);
        const remove=()=>{
          if(g===root&&g.conditions.length===1&&k!=='reduce')return toast('请至少保留一条条件');
          g.conditions.splice(i,1);
          if(g!==root&&!g.conditions.length)root.conditions.splice(root.conditions.indexOf(g),1);
          draw(k)
        };
        if(c.conditions){
          row.innerHTML='<select aria-label="子组逻辑">'+opt('all','组内全部满足',c.mode)+opt('any','组内任一满足',c.mode)+'</select> <button type="button" class="mini">删除组</button>';
          row.querySelector('select').onchange=e=>c.mode=e.target.value;
          row.querySelector('button').onclick=remove;
          controls(c,row);
          const plus=document.createElement('button');plus.type='button';plus.className='mini';plus.textContent='＋ 组内条件';
          plus.onclick=()=>add(c,{metric:'above',days:20});row.append(plus);
          return
        }
        const fields=schema[c.metric].fields;
        const unit=['volume','quiet','atr_drawdown'].includes(c.metric)?'倍数':/^(kdj|rsi|atr)_/.test(c.metric)?'阈值':'阈值 %';
        row.innerHTML='<label>指标<select data-key="metric">'+Object.entries(schema).map(([m,s])=>opt(m,s.title,c.metric)).join('')+'</select></label>'+
          Object.entries(fields).map(([p,[min,max,def]])=>'<label title="'+(p==='within'?'含当日，1 表示只看当日':'范围 '+min+' 至 '+max)+'">'+(p==='value'?unit:p==='days'&&fields.slow?'短周期':labels[p])+'<input type="number" required data-key="'+p+'" min="'+min+'" max="'+max+'" step="'+(['width','value'].includes(p)?'any':'1')+'" value="'+Number(c[p]??def)+'"></label>').join('')+
          '<button type="button" aria-label="删除条件">×</button>';
        row.querySelector('select').onchange=e=>{
          const metric=e.target.value;
          g.conditions[i]={metric,...Object.fromEntries(Object.entries(schema[metric].fields).map(([p,v])=>[p,v[2]]))};draw(k)
        };
        row.querySelectorAll('input').forEach(el=>el.oninput=()=>c[el.dataset.key]=el.value);
        row.querySelector('button').onclick=remove
      })
    }
    controls(root,box);
    if(!root.conditions.length)box.textContent='不设减仓';
    if(k==='reduce'){
      const cap=$('#rule [name=reduced]');cap.disabled=!root.conditions.length;
      cap.closest('label').hidden=cap.disabled
    }
    const plus=document.querySelector('[data-add="'+k+'"]');
    if(!plus.nextElementSibling){
      const nested=document.createElement('button');nested.type='button';nested.textContent='＋ 条件组';
      nested.onclick=()=>add(root,{mode:'any',conditions:[{metric:'above',days:20}]});plus.after(nested)
    }
  }
  Object.keys(stages).forEach(k=>{
    draw(k);document.querySelector('[data-mode="'+k+'"]').onchange=e=>draft[k].mode=e.target.value;
    document.querySelector('[data-add="'+k+'"]').onclick=()=>{if(draft[k].conditions.length>=8)return toast('每组最多 8 项');draft[k].conditions.push({metric:'volume',days:20,value:1.3});draw(k)};
  });
  $('#rule').onsubmit=e=>{
    if(!draft.reduce.conditions.length)draft.reduced=Math.min(+draft.reduced||7,Number(e.target.elements.weight.value)/2);
    saveDaily(e,{...draft,kind:'combo'})
  };
}
function waveReport(box,r){
 const title=r.rule+' · '+r.step+' 分钟 · '+r.begin+' 至 '+r.end+'（'+r.days+' 日）';
 const stats=[['扣费收益',pct(r.total)],['最大回撤',pct(-r.drawdown)],['平仓胜率',pct(r.win)],['完整平仓',r.count+' 轮'],['期末持仓',quantity(r.open_qty)+' 股'],['沪深300',pct(r.benchmark)]];
 const reasons=Object.entries(r.filters).map(([why,n])=>esc(why)+' '+n+' 天').join(' · ');
 box.report=r;
 box.innerHTML='<div class="row"><b>'+esc(title)+'</b><small>'+esc(r.source)+'</small></div>'+
   '<div class="minuteStats">'+stats.map(([label,value])=>'<div><small>'+label+'</small><b>'+value+'</b></div>').join('')+'</div>'+
   (r.warning?'<small>'+esc(r.warning)+'</small>':'')+
   '<p class="foot">'+(r.trades.length?'模拟成交 '+r.trades.length+' 笔，费用 ¥'+money(r.fees)+'。':'区间内没有模拟成交。')+
   (r.count<30?'完整平仓不足 30 轮，样本有限。':'')+(reasons?'<br>'+reasons:'')+'</p>'+
   '<details class="foot"><summary>成交与数据口径</summary>初始现金 ¥'+money(r.capital)+'，前复权价格。用前一交易日数据筛选，按当前名称过滤 ST。分钟线收盘确认上穿和累计量，下根开盘模拟买入。T+1 起检查开盘退出、预设止损、冲高回落及到期退出。开盘条件按开盘价模拟，止损按触发价或更低的跳空价模拟，止损时间为所在分钟线结束时间。回落和到期按下一根开盘模拟。未计滑点、涨跌停排队。含佣金、过户费和印花税。收益及回撤按每日收盘净值，未平仓计入净值。分钟内的穿越可能遗漏。</details>'+
   (r.trades.length?chart('waveChart')+'<div class="trade-inspector"><label>模拟成交 <select id="wavePick">'+[...r.trades].reverse().map(t=>opt(t.date,t.date+' '+t.time+(t.qty>0?' B 买入':' S 卖出'))).join('')+'</select></label><p id="waveTrade"></p></div>':'');
 if(!r.trades.length)return;
 const pick=box.querySelector('#wavePick');
 function focus(date){
   const t=r.trades.find(t=>t.date===date);
   if(t){
     pick.value=date;
     box.querySelector('#waveTrade').textContent=t.signal+' '+t.reason+' · '+t.time+' '+(t.qty>0?'买入':'卖出')+quantity(Math.abs(t.qty))+' 股 × ¥'+t.price.toFixed(3)+' · 费用 ¥'+money(t.fee)+(t.pnl==null?'':' · 本轮净盈亏 ¥'+money(t.pnl))
   }
   candleChart('waveChart',r.bars,r.trades,date,focus)
 }
 pick.onchange=()=>focus(pick.value);
 focus(pick.value)
}
const expandedReports=new Set();
function trial(x){
 const host=$('#trial'),stock=reviewStock||x;
 const releaseSnapshot=()=>{replayBatchId=null;if(reviewStock)reviewStock.scanId=null};
 host.innerHTML='<div class="cardhead"><h2>'+esc(stock.name)+' · '+(reviewStock?.scanId?'选股回测':'策略对比')+'</h2>'+(lastBatch&&!reviewStock?'<button id="backBatch" class="mini">返回批量结果</button>':'')+'<div class="compactActions"><select id="range" aria-label="日线回测周期">'+periodOptions(days)+'</select><button id="run" class="primary">重新回测全部</button></div></div>'+
   '<div id="trialWave"></div><section id="minuteOutput" hidden><div class="row"><b id="minuteTitle"></b><button class="mini" id="backDaily">返回日线对比</button></div><div id="minuteBody" role="status"></div></section><div id="dailyOutput"><div id="compareStatus"  role="status"></div><div id="comparison" class="scroll"></div>'+
   '<section id="trialActions" hidden><div class="trialBar"><h3 id="trialName"></h3><div class="compactActions"><button class="mini" id="starTrial" title="收藏策略"></button><button class="mini" id="trialRule" aria-haspopup="dialog">策略规则</button><button class="mini" id="trialFees" aria-haspopup="dialog">费用明细</button><button class="mini" id="bindTrial" hidden>应用策略</button></div></div><div id="trialMeta"></div></section><div id="output"></div></div>';
 const waveBox=$('#trialWave'),panel=$('#minuteOutput'),body=$('#minuteBody'),daily=$('#dailyOutput');
 let serial=0;
 function showDaily(){
   serial++;panel.hidden=true;daily.hidden=false;body.report=null;
   host.querySelector('.compactActions').hidden=false;
   waveBox.querySelectorAll('.runMinute').forEach(b=>b.disabled=false)
 }
 $('#backDaily').onclick=showDaily;
 async function runMinute(row,name){
   const id=++serial,step=Number(row.querySelector('.minuteStep').value),limit=Number(row.querySelector('.minuteLimit').value);
   daily.hidden=true;panel.hidden=false;host.querySelector('.compactActions').hidden=true;
   body.report=null;
   $('#minuteTitle').textContent=name+' · 分钟回测';
   body.textContent='正在读取 '+step+' 分钟行情并核对交易日…';
   waveBox.querySelectorAll('.runMinute').forEach(b=>b.disabled=true);
   try{
     const r=await api('wave/test',{symbol:stock.symbol,rule:name,step,limit});
     if(id===serial&&host.isConnected)waveReport(body,r)
   }catch(e){if(id===serial)body.textContent='回测未完成 · '+e.message}
   finally{if(id===serial)waveBox.querySelectorAll('.runMinute').forEach(b=>b.disabled=false)}
 }
 function renderWave(){
   waveBox.replaceChildren();
   for(const [name,rule] of Object.entries(waveRules())){
     const bound=!reviewStock&&x.rule===name;
     const row=document.createElement('div');
     row.className='trialWaveRow';
     row.innerHTML='<details><summary>'+esc(name)+' <small>盘中策略'+(bound?' · 已绑定':'')+'</small></summary><p>'+waveDescription(rule)+'</p></details>'+
       '<select class="minuteStep" aria-label="分钟粒度"><option value="5">5 分钟</option><option value="1">1 分钟</option></select>'+
       '<select class="minuteLimit" aria-label="分钟回测区间"><option value="0">全部连续数据</option><option value="5">近 5 日</option><option value="10">近 10 日</option><option value="20">近 20 日</option></select>'+
       '<button class="mini primary runMinute">分钟回测</button>'+
       (reviewStock?'':'<button class="mini waveBind">'+(bound?'查看盘中监测':'绑定到本股')+'</button>');
     row.querySelector('.runMinute').dataset.waveName=name;
     row.querySelector('.runMinute').onclick=()=>runMinute(row,name);
     row.querySelectorAll('select').forEach(el=>el.onchange=showDaily);
     if(!reviewStock)row.querySelector('.waveBind').onclick=()=>bound?showQuote():edit({...x,rule:name});
     waveBox.append(row)
   }
 }
 renderWave();
 if($('#backBatch'))$('#backBatch').onclick=()=>lastBatch?.();
 const run=$('#run'),bind=$('#bindTrial'),out=$('#output'),table=$('#comparison'),status=$('#compareStatus'),actions=$('#trialActions'),range=$('#range');
 let binding=false;
 function syncBinding(){
   const applied=x?.rule===testRule;
   bind.textContent=applied?'✓ 已应用':'应用策略';
   bind.disabled=applied||binding
 }
 bind.onclick=()=>{
   const name=testRule,symbol=testStock;
   if(bind.disabled||bind.hidden)return;
   modal('应用策略','<p>将「'+esc(name)+'」应用到'+esc(stock.name)+'？</p><p class="foot">这会更新该股的策略绑定，不会执行交易。</p><div class="compactActions"><button id="cancelBind">取消</button><button id="confirmBind" class="primary">确认应用</button></div>');
   $('#cancelBind').onclick=()=>$('#modal').close();
   $('#confirmBind').onclick=()=>{
     $('#modal').close();
     if(host.isConnected&&name===testRule&&symbol===testStock)applyBinding(name,symbol)
   }
 };
 async function applyBinding(name,symbol){
   if(x.qty&&((needsBuyDate(d.account.rules[name])&&!x.buyDate)||(needsCost(d.account.rules[name])&&!x.cost))){edit({...x,rule:name});return}
   binding=true;syncBinding();
   try{
     await api('batch-rule',{symbols:[symbol],rule:name});
     lastBatch=null;
     if(!host.isConnected){await load();return}
     x.rule=name;d.account.stocks[symbol].rule=name;if(x.qty&&overview?.holdingInsight)resetInsight();
     const latest=await api('dashboard');resetResearchViews();d=latest;
     if(host.isConnected){renderWave();table.querySelectorAll('[data-label]').forEach(el=>el.textContent=el.dataset.label===name?'已绑定':'');table.refreshFilter?.()}
     toast('已绑定 '+name)
   }catch(e){toast(e.message)}finally{binding=false;syncBinding()}
 }
 function unavailable(message){
   table.replaceChildren();out.replaceChildren();result=null;
   bind.hidden=actions.hidden=true;
   const [reason,...details]=message.split('\n');
   status.classList.add('replayIssue');
   status.innerHTML='<b>'+esc(periodName(days))+'暂时无法回测</b><p>'+esc(reason)+'</p>';
   if(details.length)status.insertAdjacentHTML('beforeend','<details><summary>查看日线补取记录</summary>'+esc(details.join(' '))+'</details>');
   const shorter={'10y':'5y','5y':'3y','3y':'2y','2y':'1y','1y':'6m','6m':60}[days];
   if(shorter&&/上市|区间|预热|历史|日线不足/.test(reason)){
     const button=document.createElement('button');
     button.className='mini';button.textContent='改测'+periodName(shorter);
     button.onclick=()=>{days=shorter;range.value=shorter;releaseSnapshot();calculate()};
     status.append(button)
   }
 }
 function compare(data,elapsed){
   const {reports,bars}=data,available=reports.filter(r=>!r.reason);
   if(!available.length)return unavailable([...new Set(reports.map(r=>r.reason))].join('。')||'暂无可回测的日线策略');
   const summary=(data.recovered?'旧榜复核 · 原任务参数':data.scanId?'选股快照 · 原任务参数':data.batchRules?'批量快照 · 严格对齐交易日':'单股 · 有效交易日')+
     ' · '+bars.length+' 天 · 已计算 '+available.length+' / '+reports.length+' 个策略';
   status.title='耗时 '+elapsed+' 毫秒，点击策略查看买卖点';
   status.textContent=summary;
   if(data.calendar_warning){
     const warning=document.createElement('span');
     warning.className='trialWarning';warning.textContent=' · '+data.calendar_warning;
     status.append(warning)
   }
   table.innerHTML='<table><thead><tr><th>策略</th><th aria-sort="descending"><button class="text-action" data-return="total" title="'+returnTip+'">收益 ↓</button></th><th><button class="text-action" data-return="holdout" title="'+esc(holdoutTip(available[0]))+'">末段收益 ⓘ ↕</button></th><th>费用（元）</th><th>最大回撤</th><th>平仓胜率</th><th>成交笔数</th><th>平仓轮数</th></tr></thead><tbody>'+
     reports.map((r,i)=>{
       const label=esc(r.rule);
       const badge='<small data-label="'+label+'">'+(data.batchRules?(!data.scanId&&data.boundRule===r.rule?'本次绑定':''):!reviewStock&&x.rule===r.rule?'已绑定':'')+'</small>';
       if(r.reason)return '<tr><td>'+label+badge+'</td><td colspan="7">'+esc(r.reason)+'</td></tr>';
       return '<tr data-report="'+i+'"><td><button class="text-action">'+label+'</button>'+badge+'</td>'+
         (!r.trades.length&&holdoutValue(r)==null?'<td colspan="7">本区间无模拟成交</td>':'<td class="'+tint(r.total)+'">'+(r.trades.length?pct(r.total):'无成交')+'</td><td>'+holdoutCell(r)+'</td><td>'+(r.fees==null?'—':money(r.fees))+'</td><td>'+pct(-r.drawdown)+'</td><td>'+pct(r.win)+'</td><td>'+r.trades.length+'</td><td>'+r.count+'</td>')+'</tr>'
     }).join('')+'</tbody></table>';
   const body=table.querySelector('tbody'),allRows=[...body.rows],buttons=table.querySelectorAll('[data-return]');
   let sortKey='total',descending=true;
   for(const button of buttons)button.onclick=()=>{
     const key=button.dataset.return;
     descending=key!==sortKey||!descending;sortKey=key;
     for(const b of buttons){
       b.parentElement.setAttribute('aria-sort',b===button?(descending?'descending':'ascending'):'none');
       b.textContent=b.textContent.slice(0,-1)+(b===button?(descending?'↓':'↑'):'↕')
     }
     const value=r=>r.reason?null:key==='holdout'?holdoutValue(r):r.trades.length?r.total:null;
     const order=reports.map((r,i)=>({row:allRows[i],v:value(r)}));
     order.sort((a,b)=>a.v==null||b.v==null?Number(a.v==null)-Number(b.v==null):(descending?-1:1)*(a.v-b.v));
     body.append(...order.map(x=>x.row));filterRows(true)
   };
   const rows=table.querySelectorAll('[data-report]');
   function select(report){
     testRule=report.rule;selectedTradeDate='';resultKey=[testRule,testStock,periodName(days),report.begin+' 至 '+report.end].join('|');
     result={...report,bars,seed:data.indicatorSeed,ruleConfig:(data.batchRules||d.account.rules)[testRule],
       scanId:data.scanId,batchId:data.batchRules?replayBatchId:null,symbol:testStock,period:days};
     for(const row of rows){
       const active=reports[row.dataset.report]===report;
       row.classList.toggle('current',active);row.querySelector('button').setAttribute('aria-pressed',String(active))
     }
     actions.hidden=false;
     bind.hidden=!!data.batchRules||!!reviewStock;
     syncBinding();
     $('#trialName').textContent=report.rule;
     $('#trialName').title=report.rule;
     const star=$('#starTrial');star.hidden=!!data.batchRules||!!reviewStock;
     star.textContent=favorites().has(report.rule)?'★':'☆';
     star.onclick=()=>{flipFavorite(report.rule);star.textContent=favorites().has(report.rule)?'★':'☆';table.refreshFilter?.()};
     $('#trialMeta').innerHTML='<span>'+esc(report.begin)+' 至 '+esc(report.end)+'</span>'+
       (report.buy_hold==null?'':'<span title="首日开盘至末日收盘的股价涨跌，未扣费">买入持有 <b class="'+tint(report.buy_hold)+'">'+pct(report.buy_hold)+'</b></span>')+
       '<span>沪深300 '+pct(report.benchmark)+'</span>';
     const rule=result.ruleConfig,capital=data.batchCapital??d.account.capital;
     $('#trialRule').onclick=()=>modal('策略规则 · '+report.rule,
       '<div class="trialInfo"><h3>交易条件</h3><p>'+describeRule(rule).split('<br>').join('</p><p>')+'</p>'+
       '<h3>模拟规则</h3><p>初始资金 ¥'+money(capital)+'，从现金开始。使用区间前 '+report.warmup+' 个交易日预热，预热期不计收益。</p>'+
       '<p>收盘确认信号，次日开盘模拟成交。首日可根据前一交易日的信号成交。计入佣金、过户费、印花税和滑点，未模拟涨跌停排队。</p>'+
       '<h3>对比基准</h3><p>买入持有和沪深300均按首日开盘至末日收盘计算涨跌，未计费用、整数手和现金余额。</p>'+
       '<p>末段收益 '+holdoutText(report)+' · '+esc(holdoutTip(report))+'</p></div>');
     $('#trialFees').disabled=!report.costs;
     $('#trialFees').onclick=()=>modal('费用明细 · '+report.rule,feeDetails(report));
     output()
   }
   for(const row of rows)row.onclick=()=>select(reports[row.dataset.report]);
   let expanded=expandedReports.has(testStock),pageNo=0;
   const nav=document.createElement('span');
   nav.className='compareNav';
   if(!data.batchRules&&!reviewStock)status.prepend(nav);
   function filterRows(reset=false){
     if(reset)pageNo=0;
     const fav=favorites(),bound=data.boundRule||x?.rule;
     const pinned=r=>r.rule===bound||fav.has(r.rule);
     const limited=!data.batchRules&&!reviewStock&&reports.some(pinned);
     const ordered=[...body.rows].filter(row=>!limited||expanded||pinned(reports[row.reportIndex]));
     const pages=Math.ceil(ordered.length/20);
     const visible=new Set(ordered.slice(20*pageNo,20*pageNo+20));
     for(const row of allRows)row.hidden=!visible.has(row);
     table.scrollTop=0;
     nav.innerHTML=(limited?'<button class="text-action" id="toggleReports">'+(expanded?'仅绑定与收藏':'全部策略（'+reports.length+'）')+'</button>':'')+
       (pages>1?'<button class="text-action" data-prev '+(pageNo?'':'disabled')+'>上页</button> '+(pageNo+1)+'/'+pages+' <button class="text-action" data-next '+(pageNo+1<pages?'':'disabled')+'>下页</button>':'');
     const toggle=nav.querySelector('#toggleReports');
     if(toggle)toggle.onclick=()=>{expanded=!expanded;if(expanded)expandedReports.add(testStock);else expandedReports.delete(testStock);filterRows(true)};
     if(!nav.isConnected&&pages>1)status.prepend(nav);
     if(pages>1){
       nav.querySelector('[data-prev]').onclick=()=>{pageNo--;filterRows()};
       nav.querySelector('[data-next]').onclick=()=>{pageNo++;filterRows()}
     }
     const first=ordered.find(row=>visible.has(row)&&row.hasAttribute('data-report'));
     if(first&&(!result||![...visible].some(row=>row.classList.contains('current'))))select(reports[first.reportIndex]);
     if(!first){actions.hidden=true;out.replaceChildren();result=null;allRows.forEach(row=>row.classList.remove('current'))}
   }
   allRows.forEach((row,i)=>row.reportIndex=i);
   table.refreshFilter=()=>filterRows(true);
   const preferred=available.find(r=>r.rule===(data.boundRule||testRule))||available.find(r=>r.rule===x?.rule);
   if((expanded||!nav.isConnected)&&preferred)pageNo=Math.floor(reports.indexOf(preferred)/20);
   select(preferred||available[0]);filterRows();
 }
 async function calculate(force=false){
   run.disabled=range.disabled=true;result=null;
   out.replaceChildren();table.replaceChildren();bind.hidden=actions.hidden=true;
   status.classList.remove('replayIssue');status.title='';
   host.querySelector('h2').textContent=stock.name+' · '+(reviewStock?.scanId?'选股回测':'策略对比');
   run.textContent=replayBatchId||reviewStock?.scanId?'按最新数据回测':'重新回测全部';
   status.textContent=reviewStock?.scanId?'正在读取选股快照…':replayBatchId?'正在读取批量快照…':'正在回测 '+Object.keys(d.account.rules).length+' 个策略，首次加载长周期时会分段下载历史行情…';
   try{
     const entry=viewRead('compare',{symbol:testStock,days,screen:!!reviewStock,scanId:reviewStock?.scanId,latest:!!reviewStock&&!reviewStock.scanId,minDate:reviewStock?.end,batchId:replayBatchId},force);
     const data=entry.value||await entry.promise;
     if(host.isConnected)compare(data,entry.elapsed)
   }catch(e){if(host.isConnected)unavailable(e.message)}finally{run.disabled=range.disabled=false}
 }
 range.onchange=()=>{releaseSnapshot();days=periodValue(range.value);batchDays=days;localStorage.setItem('stockPeriod',days);calculate()};
 run.onclick=()=>{releaseSnapshot();calculate(true)};
 calculate()
}
let selectedTradeDate='';
function output(){let o=$('#output');if(!result){o.innerHTML='<h2>回测结果</h2><p class="foot">运行后查看日 K、收益与模拟成交。</p>';return}let r=result;
o.innerHTML=chart('replayChart')+'<div class="tradeSlot"><details id="tradeLog"><summary>模拟成交记录 · '+r.trades.length+' 笔</summary>'+
 '<div class="trade-inspector" id="inspector"></div><p class="foot">完整平仓 '+r.count+' 轮。'+(r.count<30?'胜率样本少于30轮。':'')+'期末持仓 '+quantity(r.open_qty)+' 股已按收盘价计入净值。</p></details></div>';
function draw(){
  const bars=r.bars, first=bars[0].date, last=bars.at(-1).date, inspector=$('#inspector');
  const log=$('#tradeLog');
  log.ontoggle=()=>{
    const pane=$('#stockPane');
    if(log.open&&pane?.clientHeight&&pane.scrollHeight>pane.clientHeight)pane.scrollTop=pane.scrollHeight
  };
  const trades=r.trades.filter(t=>t.date>=first&&t.date<=last);
  const equityByDate=new Map(bars.map((bar,i)=>[bar.date,r.curve[i]]));
  function selectTrade(date){
    selectedTradeDate=date;
    const t=trades.find(t=>t.date===date);
    if(t){
      $('#tradePick').value=date;
      $('#tradeInfo').textContent='信号日 '+t.signal+' · 模拟成交日 '+t.date+' · '+(t.qty>0?'买入':'卖出')+' '+quantity(Math.abs(t.qty))+' 股 · 成交价 ¥'+t.price.toFixed(3)+(t.fee==null?'':' · 税费 ¥'+money(t.fee)+' · 滑点 ¥'+money(t.slippage))+' · 当日收盘总资产 ¥'+money(equityByDate.get(date))+(t.reason?' · '+t.reason:'');
    }
    candleChart('replayChart',bars,trades,date,picked=>{log.open=true;selectTrade(picked)},bars.length,r.ruleConfig,r.seed);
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
    const wave=$('#minuteBody')?.report;
    if(wave)return {title:'分钟回测',summary:wave.rule+' · '+wave.step+' 分钟 · '+wave.begin+' 至 '+wave.end+' · 扣费收益 '+pct(wave.total)+'，最大回撤 '+pct(wave.drawdown)+'，完整平仓 '+wave.count+' 轮。'};
    return {title:'策略回测',summary:result?resultKey.split('|').join(' · ')+'。扣费后收益 '+pct(result.total)+'，最大回撤 '+pct(result.drawdown)+'，完整平仓 '+result.count+' 轮，胜率 '+pct(result.win)+'。':'运行一次回测后，这里会列出收益、回撤、胜率和完整平仓轮数。'};
  }
  if(page==='screen'){
    const scan=$('#screenState').scan;
    const mode=$('#screenMode').selectedOptions[0].textContent;
    const filters=screenFilters();
    const summary=scan?.status?scan.rule+' · '+periodName(scan.days)+' · '+scan.status+'（'+scan.done+'/'+scan.total+'） · 榜单 '+(scan[screenMode]?.length||0)+' 只。':filters.rule+' · '+periodName(filters.days)+' · 暂无扫描结果，可先询问筛选条件。';
    return {title:'策略选股 · '+mode,summary}
  }
  if(page==='settings')return {title:'系统设置',summary:'可询问模型配置、策略管理和数据初始化。助手使用已保存的配置，不会把表单内容作为提问上下文。请勿在问题中粘贴密钥。'};
  const financial=financialResults.get(selected);
  const stockSummary=item?item.date+' 收盘 '+money(item.price)+' 元，涨跌 '+pct(item.pct)+'，持仓 '+quantity(item.qty)+' 股。'+(item.rule?item.rule+' · '+item.action+'，'+(item.n==null?'数据不足，暂无法计算股数。':'计划变动 '+quantity(item.n)+' 股。'):'尚未绑定策略。'):'股票列表为空。';
  return {title:item?.name||'我的股票',summary:stockSummary+(financial?' 财报截至 '+financial.latest.date+'：'+(financial.analysis.summary||financial.analysis.headline)+(financial.stale?'当前沿用缓存，更新尚未核验。':''):'')};
}
function configureModel(){
  $('#modal').close();
  if(page!=='settings'){
    page='settings';render(true);return
  }
  if($('#modelForm'))$('#modelForm').elements.model.focus()
}
function modelRequired(feature){
  modal('需要配置大模型','<p>'+esc(feature)+'需要先在系统设置中配置并保存大模型（LLM）。</p><button class="primary section" id="configureModel">配置大模型</button>');
  $('#configureModel').onclick=configureModel
}
function showAssistant(cfg){
  const ctx=assistantContext(), enabled=cfg.enabled;
  if(!enabled){
    modal('研究助手','<p class="foot">'+esc(ctx.title)+'</p><div class="assistantAnswer"><b>本地数据摘要</b><br>'+esc(ctx.summary)+'</div><p class="section">自由提问需要先配置大模型。</p><button class="primary section" id="configureModel">配置大模型</button>');
    $('#configureModel').onclick=configureModel;
    return
  }
  const title=page==='stocks'&&!replayOpen&&selected?'当前个股 · '+ctx.title:ctx.title;
  modal('研究助手','<div class="compactHead researchHead"><span>'+esc(title)+'</span><button class="mini" id="newChat" hidden>新建对话</button></div><div id="answer" role="log" aria-label="研究对话"></div><form id="askform"><textarea rows="3" maxlength="1500" name="q" required aria-label="研究问题" placeholder="想了解哪只股票或哪段行情？"></textarea><div class="compactHead"><small id="askStatus" role="status"></small><button class="primary">发送</button></div></form>');
  const form=$('#askform'),input=form.elements.q,log=$('#answer'),send=form.querySelector('button'),reset=$('#newChat'),status=$('#askStatus');
  let conversation='';
  function line(kind,text){
    const node=document.createElement('div');node.className=kind;node.textContent=text;
    log.append(node);log.scrollTop=log.scrollHeight;
    return node
  }
  reset.onclick=()=>{
    conversation='';log.replaceChildren();input.value='';status.textContent='';reset.hidden=true;input.placeholder='想了解哪只股票或哪段行情？';input.focus()
  };
  input.focus();
  form.onsubmit=async e=>{
    e.preventDefault();
    const question=input.value.trim();
    if(!question||send.disabled)return;
    send.disabled=reset.disabled=input.readOnly=true;
    status.textContent='正在核对数据…';
    const questionLine=line('researchQuestion',question);
    input.value='';
    try{
      const payload={page,question};
      if(conversation)payload.conversation=conversation;
      if(page==='screen')Object.assign(payload,{mode:screenMode,filters:screenFilters()});
      if(page==='stocks'&&replayOpen){
        payload.page='strategy';
        const wave=$('#minuteBody')?.report;
        if(wave){const {bars,curve,trades,...stats}=wave;payload.result={...stats,trades:trades.slice(-10)}}
        else if(result){
          payload.rule=result.rule;
          if(result.batchId||result.scanId)Object.assign(payload,{scanId:result.scanId,batchId:result.batchId,symbol:result.symbol,days:result.period});
          else payload.ruleConfig=result.ruleConfig;
          payload.result={total:result.total,gross:result.gross,costs:result.costs,feeRates:result.feeRates,drawdown:result.drawdown,count:result.count,win:result.win,benchmark:result.benchmark,holdout:holdoutValue(result),holdoutTrades:result.holdoutTrades,holdoutBegin:result.holdoutBegin,holdoutDays:result.holdoutDays,calendar_warning:result.calendar_warning,settings:resultKey};
        }
      }else if(page==='stocks')payload.symbol=selected;
      const r=await api('ask',payload);
      if(!form.isConnected||!$('#modal').open)return;
      conversation=r.conversation||conversation;
      const reply=line('assistantAnswer',r.answer);
      log.scrollTop=Math.min(log.scrollTop,reply.offsetTop);
      reset.hidden=false;status.textContent='';input.placeholder='继续追问…'
    }catch(err){
      questionLine.remove();input.value=question;
      status.textContent=err.message||'请求失败，请重试';
      if(conversation)reset.hidden=false
    }finally{
      send.disabled=reset.disabled=input.readOnly=false;
      if(form.isConnected&&$('#modal').open)input.focus()
    }
  };
}
$('#ask').onclick=async()=>{
  if(!d)return;
  try{showAssistant(await api('settings',{}))}catch(err){toast('读取助手配置失败：'+err.message)}
};
document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>{if(!d||page===b.dataset.page)return;if(reviewStock)replayOpen=false;reviewStock=null;page=b.dataset.page;render()});
load().catch(e=>$('#content').textContent=e.message);

function rateText(f){
 return f?'佣金万'+f.commission+'（每笔最低 ¥'+money(f.minimum)+'） · 卖出印花税万'+f.stamp+' · 过户费万'+f.transfer+' · 单边滑点 '+f.slippage+'%':''
}
function feeDetails(r){
 if(!r.costs)return '';
 const c=r.costs;
 return '<div class="feeDetails"><b>扣费前 '+pct(r.gross)+'　扣费后 '+pct(r.total)+'　累计费用 ¥'+money(r.fees)+'　滑点成本 ¥'+money(r.slippage)+'</b>'+
  '<p>佣金 ¥'+money(c.commission)+' · 印花税 ¥'+money(c.stamp)+' · 过户费 ¥'+money(c.transfer)+'</p><p>'+esc(rateText(r.feeRates))+'</p>'+
  '<p>扣费前按相同股数和开盘价还原。累计费用只含税费，滑点已计入模拟成交价。扣费后收益、回撤和胜率均已计入两项成本。</p></div>'
}
function feeSettings(host){
 const defaults=d.feeDefaults;
 if(!defaults)return;
 const fields={commission:'佣金（万分之）',minimum:'每笔最低佣金（元）',stamp:'卖出印花税（万分之）',transfer:'过户费（万分之）',slippage:'单边滑点（%）'};
 const section=document.createElement('section');section.className='card section feeSettings';
 section.innerHTML='<div class="cardhead"><h2>交易费率</h2><button class="mini" type="button" id="feeReset">填入默认值</button></div><form id="feeForm">'+
  '<div class="feeGrid">'+Object.entries(fields).map(([key,label])=>field(label,input(key,(d.account.feeRates||defaults)[key],'number','min="0" max="'+(key==='minimum'?10000:key==='slippage'?99:1000)+'" step="any"'))).join('')+'</div>'+
  '<p class="foot">佣金和过户费双向收取，印花税仅卖出收取。最低佣金填 0 可取消最低限制。滑点 0.1 表示买价上浮、卖价下调各 0.1%。</p>'+
  '<div class="tools"><button class="primary" id="feeSave">保存费率</button><small id="feeHint" role="status"></small></div></form>';
 host.prepend(section);
 const form=section.querySelector('form'),hint=section.querySelector('#feeHint'),reset=section.querySelector('#feeReset');
 const values=()=>Object.fromEntries(Object.keys(fields).map(k=>[k,form.elements[k].valueAsNumber]));
 function preview(){
   if(!form.checkValidity()){hint.textContent='请核对各项数值';return}
   const f=values(),n=10000;
   const cost=sell=>{
     const v=n*(1+(sell?-1:1)*f.slippage/100);
     return Math.max(f.minimum,v*f.commission/10000)+v*(f.transfer+(sell?f.stamp:0))/10000
   };
   hint.textContent='以开盘价计每边 1 万元，买入税费 ¥'+cost(false).toFixed(2)+'，卖出税费 ¥'+cost(true).toFixed(2)+'，双边滑点 ¥'+(2*n*f.slippage/100).toFixed(2)
 }
 form.oninput=preview;preview();
 reset.onclick=()=>{for(const key of Object.keys(fields))form.elements[key].value=defaults[key];preview();hint.textContent+=' · 尚未保存'};
 form.onsubmit=async e=>{
   e.preventDefault();const rates=values();
   reset.disabled=true;for(const el of form.elements)el.disabled=true;
   try{
     const saved=await api('fees',rates);
     d.account.feeRates=saved.feeRates;if(overview?.holdingInsight)resetInsight();result=null;resultKey='';resetResearchViews();
     hint.textContent='已保存。新回测使用新费率，已有任务和断点保留原费率。';
     const updated=await api('dashboard');
     d=updated;
     if(page==='stocks')render()
   }catch(err){hint.textContent=err.message}
   finally{reset.disabled=false;for(const el of form.elements)el.disabled=false}
 }
}
async function settings(focusModel=false){
  const host=$('#content');host.textContent='正在读取设置…';
  let cfg;
  try{cfg=await api('settings',{})}catch(err){if(page==='settings')host.textContent=err.message;return}
  if(page!=='settings')return;
  host.innerHTML='<section class="card modelSettings"><div class="cardhead"><h2>大模型配置</h2><span class="tag" id="modelstatus"></span></div><form id="modelForm" class="form">'+
    field('接口预设','<select name="preset">'+opt('custom','自定义 / 已配置')+opt('openai','OpenAI')+opt('deepseek','DeepSeek')+opt('local','本机兼容接口')+'</select>')+
    '<label class="full">接口基础地址'+input('base',cfg.base,'url')+'</label>'+
    field('模型 ID',input('model',cfg.model,'text'))+field('API 密钥','<input name="key" type="password" autocomplete="new-password">')+
    '<label><span><input type="checkbox" name="clear_key" style="width:auto"> 清除已存密钥</span></label>'+
    '<small class="full">点击「AI 深度解读」时才向模型发送公开行情和新闻，可能产生费用。刷新行情和查看历史不会调用模型。</small>'+
    '<label class="full"><span><input type="checkbox" name="holdingInsight" style="width:auto"> 允许 AI 分析持仓</span></label>'+
    '<small class="full">随市场解读发送持仓名称、代码、成本、仓位比例、行情、策略信号和财报摘要。不会发送股数、账户总额或自选名单。本机保留最近 30 个交易日的盘中、午间和收盘解读。关闭持仓授权会清空解读历史。</small>'+
    '<p class="foot full">未配置时使用本地摘要。密钥保存在本机，免认证接口可留空。测试只发送测试文本。提问时会向所填接口发送相关数据和最近 4 轮问答。当前个股数据包含持仓和成本，组合分析需单独授权。</p><div class="inline full"><button type="button" id="checkModel">测试连接</button><button class="primary">保存设置</button><button type="button" id="clearModel">清除模型配置</button></div><p id="modelMessage" class="full" role="status"></p></form></section>';
  const dataSettings=document.createElement('div');
  dataSettings.className='dataSettings';host.append(dataSettings);
  dataSettings.insertAdjacentHTML('beforeend','<section class="card"><div class="row"><h2>数据管理</h2><button class="mini" id="cacheReload">刷新统计</button></div><div id="dailyCache" role="status"></div><small>仅清理自选、持仓和基准指数以外的行情缓存。保留回测断点，后续按需重新下载。</small></section>');
  dataSettings.querySelector('#dailyCache').insertAdjacentHTML('beforebegin','<div class="compactHead"><b>收盘同步</b><small id="closeUpdate">'+esc(closeLabel(d.closeUpdate))+'</small></div><div class="compactHead syncTools"><small id="syncCounts"></small><div class="compactActions"><button class="mini" id="checkStocks" title="检查收盘日线和财报，只补缺失或过期数据">检查更新</button><button class="mini" id="forceStocks" title="重新请求全部自选、持仓及基准日线和个股财报">强制更新</button></div></div><div class="compactHead"><b>行业归属</b><small id="industryProgress">'+esc(industryLabel())+'</small></div>');
  stockButton();
  $('#cacheReload').onclick=()=>dailyCachePanel($('#dailyCache'));
  dailyCachePanel($('#dailyCache'));
  dataSettings.insertAdjacentHTML('beforeend','<section class="card"><h2>数据初始化</h2><p>可清空持仓与自选，或删除未使用的个股行情及财报缓存。</p><button id="initialize">选择清理范围</button></section>');
  feeSettings(host);
  host.insertAdjacentHTML('afterbegin','<section class="card section strategySettings"><h2>策略管理</h2><div class="tools"><select id="ruleBase">'+ruleOptions(testRule)+'</select> <button id="starRule"></button><button id="copyRule" title="另存新策略，保留原策略和绑定">以此为模板</button> <button id="aiStrategy">自然语言生成策略</button></div><p id="ruleDesc"></p></section>');
  $('#ruleBase').onchange=()=>{const name=$('#ruleBase').value,rule=d.account.rules[name]||waveRules()[name];const tip=d.builtins?.includes(name)&&summaries[name];$('#ruleDesc').innerHTML=(tip?esc(tip)+'<br>':'')+describeRule(rule);$('#starRule').textContent=favorites().has(name)?'★ 已收藏':'☆ 收藏';$('#copyRule').hidden=false};
  $('#aiStrategy').onclick=async event=>{
    const button=event.currentTarget;
    button.disabled=true;
    try{
      const saved=await api('settings',{});
      if(!button.isConnected)return;
      if(saved.enabled)strategyDraft();
      else modelRequired('自然语言生成策略')
    }catch(err){toast(err.message)}finally{button.disabled=false}
  };
  $('#starRule').onclick=()=>{const el=$('#ruleBase'),n=el.value;flipFavorite(n);el.innerHTML=ruleOptions(n);el.onchange()};
  $('#ruleBase').onchange();$('#copyRule').onclick=()=>{testRule=$('#ruleBase').value;ruleForm(d.account.rules[testRule]||waveRules()[testRule])};
  $('#newrule').onclick=()=>{testRule='';ruleForm()};
  $('#initialize').onclick=()=>{
    modal('初始化数据','<form id="resetForm"><p>勾选要清理的数据。账户总资产、策略、模型配置和基准指数会保留。</p>'+[['stocks','清空全部持仓、自选及其策略绑定'],['cache','清除闲置个股行情、财报及全市场回测断点（保留自选、持仓和基准指数行情）']].map(([k,v])=>'<label class="batchline"><input type="checkbox" name="choices" value="'+k+'">'+v+'</label>').join('')+'<p>输入“初始化”确认删除所选数据。</p><input required name="confirm" autocomplete="off"><button class="primary">执行清理</button></form>');
    $('#resetForm').onsubmit=async e=>{e.preventDefault();const form=e.currentTarget, data=new FormData(form), button=form.querySelector('button');button.disabled=true;
      try{await api('initialize',{choices:data.getAll('choices'),confirm:data.get('confirm')});previewCache.clear();picked.clear();lastBatch=null;result=null;testStock='';selected='';await load();$('#modal').close();toast('已完成所选清理')}catch(err){toast(err.message)}finally{button.disabled=false}};
  };
  const form=$('#modelForm'),f=form.elements,msg=$('#modelMessage');
  function status(){
    $('#aiStrategy').title=cfg.enabled?'根据描述生成可编辑的策略草稿':'请先配置并保存大模型（LLM）';
    f.holdingInsight.checked=cfg.holdingInsight===true;f.key.placeholder=cfg.has_key?'已配置，留空保留':'可留空（本机无需认证时）';$('#modelstatus').textContent=cfg.enabled?'模型已启用':'未配置大模型'}
  status();
  if(focusModel)f.model.focus();
  f.base.oninput=()=>{if(f.base.value!==cfg.base)f.holdingInsight.checked=false};
  f.preset.onchange=()=>{const presets={deepseek:['https://api.deepseek.com',''],openai:['https://api.openai.com/v1','gpt-4o-mini'],local:['http://127.0.0.1:11434/v1','']};const v=presets[f.preset.value];if(v){f.base.value=v[0];f.base.oninput();f.model.value=v[1];f.key.value='';f.model.focus()}};
  async function act(check){
    if(!form.reportValidity())return;
    const b={base:f.base.value,model:f.model.value,key:f.key.value,clear_key:f.clear_key.checked,holdingInsight:f.holdingInsight.checked};
    if(check){
      let url;
      try{url=new URL(b.base.trim())}catch{msg.textContent='请填写有效的接口基础地址。';f.base.focus();return}
      if(!b.model.trim()){msg.textContent='请填写模型 ID。';f.model.focus();return}
      const saved=cfg.has_key&&!b.clear_key&&b.base.trim().replace(/\/+$/,'')===cfg.base;
      if(!saved&&!b.key.trim()&&!['localhost','127.0.0.1','[::1]'].includes(url.hostname)){
        msg.textContent='测试远程模型连接需要填写 API 密钥。';f.key.focus();return
      }
    }
    const buttons=form.querySelectorAll('button');buttons.forEach(el=>el.disabled=true);msg.textContent=check?'正在测试连接…':'正在保存…';
    try{const r=await api(check?'settings/check':'settings/save',b);
      if(check){msg.textContent=r.message}else{resetInsight();cfg=r;f.key.value='';f.clear_key.checked=false;status();msg.textContent=cfg.enabled?'已保存，研究助手即时生效。':'已保存。请补充 API 密钥后启用大模型。'}
    }catch(err){msg.textContent=err.message}finally{buttons.forEach(el=>el.disabled=false)}
  }
  $('#clearModel').onclick=async()=>{try{await api('settings/clear',{});resetInsight();await settings();toast('已清除配置，使用本地摘要')}catch(err){msg.textContent=err.message}};
  form.onsubmit=e=>{e.preventDefault();act(false)};$('#checkModel').onclick=()=>act(true);
}


function strategyDraft(source=''){
 modal('自然语言策略草稿','<form id="draftForm"><p class="foot">描述日线买卖条件和仓位，或粘贴文章、代码片段。链接不会自动读取，草稿需手动保存和绑定。</p><textarea id="draftSource" rows="7" minlength="10" maxlength="8000" required placeholder="例如：连续两天收盘高于60日均线且60日均线上行，目标15%；连续两天低于20日均线，降至最高7%；跌破60日均线或距20日最高收盘回撤8%，清仓。">'+esc(source)+'</textarea><p class="foot">只发送这段材料与支持的规则格式，不发送持仓、账户和模型密钥。</p><button class="primary section">生成草稿</button><div id="draftStatus" role="status"></div></form>');
 const form=$('#draftForm'),status=$('#draftStatus');
 form.onsubmit=async e=>{
  e.preventDefault();const button=form.querySelector('button'),text=$('#draftSource').value;button.disabled=true;status.textContent='正在转换并校验规则…';
  try{const draft=await api('strategy/draft',{source:text});if(form.isConnected&&$('#modal').open)reviewStrategyDraft(draft,text)}
  catch(err){status.textContent=err.message}finally{button.disabled=false}
 };
}
function reviewStrategyDraft(draft,source){
 const list=(title,items)=>items.length?'<p><b>'+title+'</b></p><ul>'+items.map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>':'';
 modal('策略草稿 · '+draft.name,'<p class="foot">本地校验'+(draft.executable?'通过；仍需核对规则是否符合原意。':'未通过完整性检查，需补充后重新生成。')+' 参数不是经过优化的结论。</p>'+list('模型补充的假设（请核对）',draft.assumptions)+list('缺少的参数',draft.missing)+list('暂不支持',draft.unsupported)+(draft.rule?'<div class="assistantAnswer">'+describeRule(draft.rule)+'</div>':'')+'<details class="section"><summary>查看原始描述</summary><p class="strategySource"></p></details><div id="draftControls" class="section"></div><p id="draftTestResult" role="status"></p><button id="reviseDraft" class="section">修改描述</button>');
 $('.strategySource').textContent=source;$('#reviseDraft').onclick=()=>strategyDraft(source);
 if(!draft.executable)return;
 if(draft.rule.kind==='range_breakout'){
  $('#draftControls').innerHTML='<p>保存后可在个股策略回测中运行分钟回测。</p><button id="editDraft" class="primary">编辑并保存</button>';
  $('#editDraft').onclick=()=>waveForm(draft.rule,draft.name);return
 }
 $('#draftControls').innerHTML='<div class="tools"><select id="draftSymbol" aria-label="草稿回测股票">'+d.items.map(s=>opt(s.symbol,s.name)).join('')+'</select><select id="draftDays" aria-label="草稿回测周期">'+periodOptions('2y')+'</select><button id="testDraft" '+(!d.items.length?'disabled':'')+'>回测草稿</button><button id="editDraft" class="primary">编辑并保存</button></div><p class="foot">回测不会保存策略或改变绑定；保存后可在个股策略设置中手动绑定。</p>';
 $('#editDraft').onclick=()=>ruleForm(draft.rule,draft.name);
 $('#testDraft').onclick=async e=>{
  const button=e.currentTarget,host=$('#draftTestResult');button.disabled=true;host.textContent='正在回测…';
  try{const r=await api('strategy/draft/test',{rule:draft.rule,symbol:$('#draftSymbol').value,days:$('#draftDays').value});host.textContent=r.begin+' 至 '+r.end+' · 扣费后收益 '+pct(r.total)+(r.fees==null?'':' · 扣费前 '+pct(r.gross)+' · 费用 ¥'+money(r.fees)+' · 滑点 ¥'+money(r.slippage))+' · 最大回撤 '+pct(-r.drawdown)+' · 已平仓 '+r.count+' 轮 · 末段收益 '+holdoutText(r)+' · 本股价格涨跌 '+pct(r.buy_hold)+'（首日开盘至末日收盘，未计费用）'+(r.calendar_warning?' · '+r.calendar_warning:'')+(r.short?' · 历史不足所选区间':'')}
  catch(err){host.textContent=err.message}finally{button.disabled=false}
 };
}

function waveRules(){return d.account.intraday||{}}
const families={
 '趋势跟踪':['均线趋势','趋势确认（两日）','均线多头排列','MACD趋势共振'],
 '突破交易':['趋势突破 A','放量突破 B','低波动箱体突破','海龟日线简化版'],
 '回踩交易':['趋势回踩企稳','缩量回踩放量企稳'],
 '震荡反弹':['RSI超跌反弹','布林带回归'],
 '动量策略':['相对强势动量'],'波动管理':['波动适应（ATR）']
};
const summaries={
 '均线趋势':'双均线判断方向，随价格位置调整仓位','趋势确认（两日）':'连续两日确认，过滤短暂穿越',
 '均线多头排列':'观察多条短中期均线同步向上排列','MACD趋势共振':'在长期均线上方寻找快线上穿慢线',
 '趋势突破 A':'顺势跟踪收盘新高','放量突破 B':'要求收盘新高同时放量','低波动箱体突破':'关注窄幅整理后放量突破',
 '海龟日线简化版':'跟踪高低价通道突破，固定目标仓位','趋势回踩企稳':'上升趋势中观察价格重回均线',
 '缩量回踩放量企稳':'近期出现缩量，重新站上均线时放量','RSI超跌反弹':'观察超卖后回升，限制持仓天数',
 '布林带回归':'观察跌破下轨后向中轨回归','相对强势动量':'比较个股和沪深300的同期涨幅','波动适应（ATR）':'按真实波幅调整回撤退出距离'
};
function favorites(){
 try{const a=JSON.parse(localStorage.getItem('dailyFavorites'));return new Set(Array.isArray(a)?a:[])}catch{return new Set()}
}
function flipFavorite(name){
 const fav=favorites();if(fav.has(name))fav.delete(name);else fav.add(name);
 try{localStorage.setItem('dailyFavorites',JSON.stringify([...fav]))}catch{toast('当前环境无法保存收藏')}
}
function ruleOptions(selectedRule){
 const names=Object.keys(d.account.rules),built=new Set(d.builtins||Object.values(families).flat()),fav=favorites();
 const groups=Object.entries(families).map(([label,a])=>[label,a.filter(n=>built.has(n)&&names.includes(n))]);
 const assigned=new Set(groups.flatMap(g=>g[1]));
 groups.push(['自定义策略',names.filter(n=>!assigned.has(n))]);
 return groups.filter(g=>g[1].length).map(([label,a])=>'<optgroup label="'+(label==='自定义策略'?'': '内置 · ')+label+'">'+a.map(n=>opt(n,(fav.has(n)?'★ ':'')+n,selectedRule)).join('')+'</optgroup>').join('')+
  Object.keys(waveRules()).map(n=>opt(n,n+' · 盘中',selectedRule)).join('')
}
function waveDescription(r){
 return '沪深300高于'+r.indexDays+'日均线，排除 ST，至少交易 '+r.minDays+' 日，前日成交额超过 '+r.minAmount+' 亿元，振幅低于含当日在内的 '+r.window+' 日均值 × '+r.squeeze+
  '。<br>波幅取买入前 '+r.rangeDays+' 日平均高低差。'+r.start+' 至 '+r.end+' 上穿开盘价 + '+r.factor+' × 波幅，累计量超过昨日 '+r.volumePct+'%，目标仓位 '+r.weight+'%。'+
  '<br>T+1 起，开盘盈利超过 '+r.gapPct+'% 时退出。仅 T+1 低于昨收开盘也退出。止损取成本下方 '+r.stopRange+' 倍波幅与 '+r.stopPct+'% 中较近的一条。涨超 '+r.trail+' 倍波幅再跌破分时均价时退出。第 '+r.maxDays+' 个交易日 '+r.exitTime+' 到期。'
}
function waveForm(rule,name=''){
 const fields={indexDays:'沪深300均线（日）',minDays:'最少交易天数',minAmount:'成交额门槛（亿元）',window:'振幅均值天数',squeeze:'振幅收缩倍数',rangeDays:'平均波幅天数',factor:'突破倍数',volumePct:'昨量门槛（%）',start:'开仓开始',end:'开仓截止',weight:'目标仓位（%）',gapPct:'开盘止盈（%）',trail:'回落观察倍数',stopRange:'波幅止损倍数',stopPct:'固定止损（%）',maxDays:'最长持仓天数',exitTime:'到期退出时刻'};
 modal('盘中波幅策略 · 另存模板','<form class="form" id="waveForm">'+field('新策略名称',input('name',name,'text','maxlength="32"'))+
 Object.entries(fields).map(([k,label])=>field(label,typeof rule[k]==='string'?input(k,rule[k],'time'):input(k,rule[k],'number','min="0" step="any"'))).join('')+
 '<p class="foot full">只生成盘中提示，不自动成交。保存后可在个股持仓设置中绑定，或在策略选股中筛选候选。</p><button class="primary full">另存为新策略</button></form>');
 $('#waveForm').onsubmit=e=>{
  e.preventDefault();const form=e.currentTarget,b={kind:rule.kind,name:form.elements.namedItem('name').value};
  for(const k of Object.keys(fields))b[k]=typeof rule[k]==='string'?form.elements[k].value:form.elements[k].valueAsNumber;
  commit('rule',b)
 }
}
function wavePlan(stock,action,r){
 const info=action?.wave;
 const values=Object.entries(info?.lines||{}).map(([label,price])=>[label,'¥'+price.toFixed(3)]);
 if(info?.volumePct!=null)values.push(['累计量 / 昨量',info.volumePct.toFixed(2)+'%']);
 if(info?.width!=null)values.push(['基准波幅',money(info.width)]);
 if(info?.age!=null)values.push(['持仓天数',info.age+' / '+r.maxDays]);
 if(action?.n)values.push(['计划变动',(action.n>0?'+':'')+action.n+' 股']);
 return '<section class="plan" id="closingPlan"><div class="row"><h3>'+esc(stock.rule)+'</h3><div class="planHeaderActions"><span id="quoteAction" class="tag">'+esc(info?.action||'等待行情')+'</span><details class="closingRule financialHelp"><summary aria-label="波幅规则">?</summary><div>'+waveDescription(r)+'</div></details></div></div>'+
 '<p>'+esc(info?.reason||'尚无有效监测结果，请核对行情时间。')+'</p><div class="kv waveValues">'+values.map(([k,v])=>'<div><small>'+esc(k)+'</small>'+esc(v)+'</div>').join('')+'</div><small>分钟采样 · 仅提示，未模拟成交 · 不参与日线回测</small></section>'
}
