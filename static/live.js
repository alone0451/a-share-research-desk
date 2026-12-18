'use strict';
let liveSession=null;
let quoteListSession=null;
let indexLiveSession=null,indexMode='daily';
const latestIndexQuotes=new Map();
const latestQuotes=new Map();
const latestActions=new Map();
const pendingPrices=new Set();
function seedPrices(state){
 pendingPrices.clear();
 for(const q of state.prices||[])rememberQuote(q,false);
 if(['trading','lunch'].includes(state.session)){
  for(const stock of state.items)if(!displayQuote(stock).at)pendingPrices.add(stock.symbol)
 }
}
async function firstPrices(symbols,active){
 const missing=symbols.filter(s=>pendingPrices.has(s));
 for(let i=0;i<missing.length&&active();i+=100){
  const group=missing.slice(i,i+100);
  try{
   const data=await api('prices',{symbols:group});
   if(!active())return;
   for(const q of data.quotes||[]){
    if(!group.includes(q.symbol)||q.stale||!rememberQuote(q,false))continue;
    paintListQuote(q.symbol)
   }
   paintPortfolio()
  }catch{ /* The full quote request still runs, including its fallback feed. */ }
 }
}
const quoteModes=new Map(),quoteMessages=new Map();
function paintQuoteAction(symbol){
 const panel=document.getElementById('stockMetrics');
 if(panel?.dataset.symbol!==symbol||typeof closingPlan!=='function')return;
 const stock=d.items.find(x=>x.symbol===symbol);
 let plan=document.getElementById('closingPlan');
 if(!stock||!plan)return;
 const action=latestActions.get(symbol),html=closingPlan(stock,action);
 if(plan.rendered!==html){
   const help=plan.querySelector('details'),scroll=help?.querySelector('div')?.scrollTop||0;
   const focus=help?.contains(document.activeElement)?document.activeElement.tagName:null;
   if(plan.rendered!==undefined){
     plan.outerHTML=html;
     plan=document.getElementById('closingPlan');
     const updated=plan.querySelector('details');
     if(updated&&help?.open){
       updated.open=true;updated.querySelector('div').scrollTop=scroll
     }
     if(updated&&focus)updated.querySelector(focus==='SUMMARY'?'summary':'div')?.focus({preventScroll:true})
   }
   plan.rendered=html
 }
 const time=plan.querySelector('time');
 if(time){
   const status=document.getElementById('liveStatus').textContent;
   const stamp=action?.at?.slice(0,19).replace('T',' ');
   time.hidden=!!time.textContent&&status.includes(action?.temporary&&stamp?stamp:time.textContent)
 }
 const cap=plan.querySelector('.planChange'),current=panel.querySelector('#currentWeight');
 if(cap&&current){
   let before=cap.querySelector('.fromWeight');
   if(!before){before=document.createElement('span');before.className='fromWeight';cap.prepend(before)}
   before.textContent=current.textContent==='—'?'':'当前 '+current.textContent+' →'
 }
}
function quoteDelay(path,body){
 if(typeof viewReads==='undefined')return 15000;
 const entry=viewReads.get(readKey(path,body));
 return Math.max(1000,Math.min(15000,(entry?.until||0)-Date.now()))
}
function displayAction(stock){
 const cached=latestActions.get(stock.symbol);
 if(!cached)return {text:stock.rule?'待更新':'待绑定',action:stock.rule?'待更新':'待绑定',temporary:false};
 return {...cached,text:cached.paused?'预估暂停':cached.action+(cached.temporary?'·盘中':'')}
}
function rememberAction(q){
 if(pendingPrices.delete(q.symbol)){paintListQuote(q.symbol);paintPortfolio()}
 const old=latestActions.get(q.symbol);
 if(!q.at&&q.action_failed)q={...q,at:old?.at||''};
 if(old&&q.at<old.at)return;
 if(!q.price&&q.action_failed)markCached(q.symbol,q.fetch_message);
 latestActions.set(q.symbol,q.stale||q.action_failed||!q.current_action?{at:q.at,action:'预估暂停',paused:true,temporary:false,reason:q.fetch_message||q.signal_message}:{...q.current_action,at:q.at,paused:false});
 paintListAction(q.symbol);paintQuoteAction(q.symbol)
}
function paintListAction(symbol){
 const row=document.querySelector('[data-s="'+symbol+'"]');if(!row)return;
 const stock=d.items?.find(s=>s.symbol===symbol)||{symbol},action=displayAction(stock);
 row.cells[5].title=action.paused?(action.reason||'未取得有效动作，请查看个股行情时间及原因'):'';row.cells[5].textContent=action.text;row.cells[5].className=action.temporary?'temporaryAction':''
}
function portfolioTotals(){
 const held=(d.items||[]).filter(s=>s.qty>0);
 const mv=held.reduce((sum,s)=>sum+s.qty*displayQuote(s).price,0);
 const cash=d.cash,total=cash+mv;
 const missing=held.filter(s=>!Number.isFinite(s.cost)||s.cost<=0).length;
 const basis=held.reduce((sum,s)=>sum+s.qty*s.cost,0);
 const profit=missing?null:Math.round((mv-basis)*100)/100;
 const profitRate=!missing&&basis>0?100*profit/basis:null;
 const quotes=held.map(displayQuote);
 const cached=quotes.filter(q=>q.cached).length;
 const updated=quotes.filter(q=>q.at&&!q.cached&&!q.confirmed).length;
 return {mv,cash,total,profit,profitRate,missing,weight:total>0?100*mv/total:null,updated,cached,closed:held.length-updated-cached,count:held.length};
}
function paintStockMetrics(totals,loading){
 const panel=document.querySelector('#stockMetrics');
 if(!panel)return;
 const stock=d.items.find(x=>x.symbol===panel.dataset.symbol);
 if(!stock)return;
 const quote=displayQuote(stock),day=quote.at?.slice(0,10)||stock.date;
 const ready=!pendingPrices.has(stock.symbol)&&Number.isFinite(quote.price)&&quote.price>0;
 // Use only sessions before the quote, so today's close is never counted twice.
 const prior=stock.history.filter(row=>row.date<day);
 function put(id,text,title,color=''){
  const el=panel.querySelector('#'+id);
  el.textContent=text;el.className=color;el.parentElement.title=title
 }
 if(!stock.qty){
  for(const n of [5,20,60,120]){
   const base=prior.at(-n);
   const change=ready&&base?.close>0?(quote.price/base.close-1)*100:null;
   put('move'+n,pct(change),!ready?'等待报价':base?base.date+' 收盘至 '+day+' 最新价':'可用日线不足',tint(change))
  }
  return
 }
 const cost=Number.isFinite(stock.cost)&&stock.cost>0?stock.cost:null;
 put('holdingCost',cost?costPrice(cost)+' 元':'—',cost?'每股持仓成本':'未填写持仓成本');
 const start=stock.buyDate?prior.findIndex(row=>row.date===stock.buyDate):-1;
 const age=stock.buyDate&&stock.buyDate===day?1:start<0?null:prior.length-start+1;
 put('holdingAge',age?age+' 天':'—',!stock.buyDate?'未填写本轮首次买入日':age?'从 '+stock.buyDate+' 起按个股交易日计算，买入日计第 1 天':'日线未覆盖本轮首次买入日');
 put('currentWeight',ready&&!loading&&totals.total>0?money(100*stock.qty*quote.price/totals.total)+'%':'—','当前持仓市值占账户总资产的比例');
 const from=document.querySelector('#closingPlan .fromWeight');
 if(from)from.textContent=loading||!ready||totals.total<=0?'':'当前 '+panel.querySelector('#currentWeight').textContent+' →';
 const basis=stock.qty*cost;
 if(!ready||!basis){
  put('stockProfit','—',cost?'等待报价':'未填写持仓成本');return
 }
 const profit=Math.round((stock.qty*quote.price-basis)*100)/100;
 const amount=(profit>0?'+':profit<0?'−':'')+'¥'+money(Math.abs(profit));
 put('stockProfit',amount+'（'+pct(100*profit/basis)+'）','当前持仓市值减去持仓成本，收益率按持仓成本计算',tint(profit))
}
function paintPortfolio(){
 if(typeof d==='undefined'||!d)return;
 const box=document.querySelector('.stats');if(!box)return;
 const t=portfolioTotals(),cards=box.children;
 const loading=(d.items||[]).some(x=>x.qty>0&&pendingPrices.has(x.symbol));
 if(cards.length<3)return;
 cards[0].querySelector('.value').textContent=loading?'—':'¥'+money(t.total);
 cards[1].querySelector('.value').textContent=loading?'—':'¥'+money(t.mv);
 cards[1].querySelector('small:last-child').textContent=loading?'正在同步持仓报价…':'总仓位 '+(t.weight==null?'—':t.weight.toFixed(2)+'%')+(t.updated?' · 实时 '+t.updated:'')+(t.cached?' · 缓存 '+t.cached:'')+(t.closed?' · 收盘 '+t.closed:'');
 paintStockMetrics(t,loading);
 cards[2].querySelector('.value').textContent='¥'+money(t.cash);
 if(cards[3]){
  const amount=cards[3].querySelector('.value'),note=cards[3].querySelector('small:last-child');
  amount.textContent=loading||t.missing?'—':(t.profit>0?'+':t.profit<0?'−':'')+'¥'+money(Math.abs(t.profit));
  amount.className='value '+(loading?'':tint(t.profit));
  note.textContent=loading?'正在同步持仓报价…':!t.count?'暂无持仓':t.missing?t.missing+' 只持仓待补成本':'持仓收益率 '+pct(t.profitRate);
  note.className=loading?'':tint(t.profit);
  cards[3].title='持仓市值减去持仓总成本，收益率按持仓总成本计算。仅统计当前持仓。'
 }
}
function displayQuote(stock){
 const q=latestQuotes.get(stock.symbol);
 return q&&(!stock.date||q.at.slice(0,10)>stock.date||(q.at.slice(0,10)===stock.date&&q.confirmed&&!q.cached))?q:stock
}
function markCached(symbol,reason){
 const q=latestQuotes.get(symbol);
 if(!q)return;
 q.cached=true;q.reason=reason||'报价未更新，沿用上次价格';
 paintListQuote(symbol);paintPortfolio()
}
function rememberQuote(q,paint=true){
 if(q?.stale){
  const prev=latestQuotes.get(q.symbol);
  if(!prev&&q.at&&Number.isFinite(q.price)&&q.price>0&&Number.isFinite(q.pct)){
   latestQuotes.set(q.symbol,{symbol:q.symbol,at:q.at,price:q.price,pct:q.pct,cached:true})
  }
  markCached(q.symbol,q.fetch_message);return false
 }
 if(!q||!q.symbol||!Number.isFinite(q.price)||q.price<=0||!Number.isFinite(q.pct)||!q.at)return false;
 const old=latestQuotes.get(q.symbol);if(old&&q.at<old.at)return false;
 latestQuotes.set(q.symbol,{symbol:q.symbol,price:q.price,pct:q.pct,at:q.at,details:q.details||(old?.at===q.at?old.details:null),confirmed:!!q.confirmed});pendingPrices.delete(q.symbol);if(paint)paintPortfolio();return true
}
function paintFacts(q){
 const host=document.getElementById('quoteFacts');if(!host)return;
 const t=q?.details||{},fmt=(v,u='')=>Number.isFinite(v)?v.toFixed(2)+u:'—';
 const values=[fmt(t.turnover,'%'),fmt(t.ratio),t.amount>=10000?fmt(t.amount/10000,'亿'):fmt(t.amount,'万'),fmt(t.amplitude,'%')];
 host.querySelectorAll('b').forEach((el,i)=>el.textContent=values[i])
}
function paintListQuote(symbol){
 const stock=d.items?.find(x=>x.symbol===symbol);
 const q=stock?displayQuote(stock):latestQuotes.get(symbol),row=document.querySelector('[data-s="'+symbol+'"]');if(!q||!row)return;
 if(typeof selected!=='undefined'&&symbol===selected&&$('#livePrice')){
  paintFacts(q);$('#livePrice').textContent=q.price.toFixed(2);$('#liveChange').textContent=pct(q.pct);$('#liveChange').className=tint(q.pct)
 }
 row.cells[3].textContent=q.price.toFixed(2);row.cells[3].className=tint(q.pct);row.cells[4].textContent=pct(q.pct);row.cells[4].className=tint(q.pct);row.title=!q.at?'收盘 '+q.date:(q.cached?q.reason+' · ':'行情 ')+q.at.slice(0,19).replace('T',' ')
}
function stopQuoteList(){if(quoteListSession){quoteListSession();quoteListSession=null}}
// Refresh once across a session boundary, including after a hidden tab wakes up.
function sessionRefresh(){
 let period=typeof quoteSession==='function'?quoteSession():'';
 return {
  due:()=>!document.hidden&&(tradingHours()||(typeof quoteSession==='function'&&quoteSession()!==period)),
  started:()=>{if(typeof quoteSession==='function')period=quoteSession()}
 }
}
function attachQuoteList(symbols){
 stopQuoteList();const table=$('.stocks-table');if(!table||!symbols.length)return;
 let disposed=false,timer,busy=false,delay=15000;
 const active=()=>!disposed&&table.isConnected&&page==='stocks';
 const refresh=sessionRefresh();
 function schedule(){clearTimeout(timer);if(active())timer=setTimeout(()=>{if(refresh.due())load();else{delay=15000;schedule()}},delay)}
 async function load(){
  if(!active()||busy)return;busy=true;refresh.started();
  try{
   // Keep the same split on all three tabs, even while the chart is detached.
   const targets=symbols.filter(s=>s!==selected);
   delay=15000;
   let incomplete=false;
   function update(q){
    if(rememberQuote(q,false))paintListQuote(q.symbol);
    rememberAction(q)
   }
   async function fetchGroup(path,body,group){
    try{
     const data=await api(path,body);if(!active())return;
     delay=Math.min(delay,quoteDelay(path,body));
     const quotes=path==='live'?[data]:data.quotes||[];
     if(data.failed||quotes.some(q=>q.stale))incomplete=true;
     const received=new Set();
     for(const q of quotes)if(group.includes(q.symbol)){received.add(q.symbol);update(q)}
     for(const symbol of group)if(!received.has(symbol))pause(symbol);
     paintPortfolio()
    }catch(e){if(active())group.forEach(symbol=>pause(symbol,e.message))}
   }
   function pause(symbol,reason='行情源未返回该股票的报价'){
    incomplete=true;
    rememberAction({symbol,at:latestActions.get(symbol)?.at||'',action_failed:true,fetch_message:reason})
   }
   const detail=!$('#stockChart')&&symbols.includes(selected)?fetchGroup('live',{symbol:selected},[selected]):null;
   for(let i=0;i<targets.length;i+=100){
    const group=targets.slice(i,i+100);
    await fetchGroup('quotes',{symbols:group},group);
    if(!active())return
   }
   await detail;if(!active())return;
   if(incomplete)table.title='部分报价未更新，保留上次报价；各股票可悬停查看行情时间。';else table.removeAttribute('title');
  }finally{busy=false;if(active())schedule()}
 }
 function visibility(){if(refresh.due())load()}
 document.addEventListener('visibilitychange',visibility);
 quoteListSession=()=>{disposed=true;clearTimeout(timer);document.removeEventListener('visibilitychange',visibility)};firstPrices(symbols,active);load()
}
function stopLive(){if(liveSession){liveSession();liveSession=null}}
function stopIndexLive(){if(indexLiveSession){indexLiveSession();indexLiveSession=null}}
function paintIndexQuote(q){
 const old=latestIndexQuotes.get(q.symbol);if(q.stale||(old&&q.at<old.at))return;
 latestIndexQuotes.set(q.symbol,q);
 const card=document.querySelector('[data-index="'+q.symbol+'"]');if(!card)return;
 card.querySelector('strong').textContent=q.price.toFixed(2);card.querySelector('strong').className=tint(q.pct);
 card.querySelector('span').textContent=pct(q.pct);card.querySelector('span').className=tint(q.pct);
 card.querySelector('.indexQuoteTime').textContent=q.at.slice(5,10)+' '+q.at.slice(11,16)
}
function mergeIndexHistory(base,fresh){
 if(!base.length)return fresh;
 const last=fresh.at(-1);
 if(last.date<base.at(-1).date)return null;
 if(base[0].date>=fresh[0].date)return fresh;
 // Index histories can use different volume units. Only replace the current bar.
 const prior=base.filter(r=>r.date<last.date);
 if(!prior.length)return null;
 const overlap=fresh.find(r=>r.date===prior.at(-1).date);
 if(!overlap||Math.abs(overlap.close-prior.at(-1).close)>.011)return null;
 return [...prior,...fresh.filter(r=>r.date>overlap.date)]
}
function attachIndexLive(symbol){
 stopIndexLive();const c=$('#idx'),status=$('#indexLiveStatus');if(!c)return;
 let disposed=false,timer,data=null,inflight=null;
 const active=()=>!disposed&&c.isConnected&&page==='market';
 const panel=$('#idxMinutePanel'),refresh=sessionRefresh();
 function mode(value){
  indexMode=value;
  status.textContent=status.textContent.replace(/^(动态日K|分时) · /,(value==='minute'?'分时':'动态日K')+' · ');
  c.parentNode.hidden=value==='minute';panel.hidden=value!=='minute';
  $('#idxDaily').setAttribute('aria-pressed',String(value==='daily'));
  $('#idxMinute').setAttribute('aria-pressed',String(value==='minute'));
  draw()
 }
 if(panel){
  $('#idxDaily').onclick=()=>mode('daily');$('#idxMinute').onclick=()=>mode('minute');
 }
 function draw(){
  if(!active())return;
  if(panel&&indexMode==='minute'){if(data)intradayChart('idxMinuteCanvas',data);return}
  const base=c.baseRows||indexData[symbol]||[],merged=data?mergeIndexHistory(base,data.history):base;
  const rows=merged||(data.history.at(-1).date>=base.at(-1).date?data.history:base);
  if(!rows.length)return;
  const period=periodValue($('#indexWindow').value),count=typeof period==='number'?Math.min(period,rows.length):Math.min(c.baseCount||rows.length,rows.length),view=c.livePeriod===period&&c.liveBaseCount===c.baseCount?c.viewState:null;
  c.livePeriod=period;c.liveBaseCount=c.baseCount;
  candleChart('idx',rows,[],null,null,count,null,[],null,view);
  if(!merged&&!status.textContent.includes('长周期'))status.textContent+=rows===base?' · 实时报价早于本地日线，保留原图':' · 长周期未对齐，暂用近期动态日K'
 }
 c.paintLive=draw;
 function schedule(){clearTimeout(timer);if(active())timer=setTimeout(()=>{if(refresh.due())load();else schedule()},tradingHours()?quoteDelay('live',{symbol}):15000)}
 function load(){
  if(!active())return Promise.resolve();if(inflight)return inflight;
  inflight=(async()=>{
   try{
    refresh.started();
    api('market/quotes',{}).then(batch=>{
     if(!active())return;
     $('#indices').title=batch.failed?'部分指数报价未更新，请核对报价时间':'';
     for(const q of batch.quotes||[])if(q.symbol!==symbol)paintIndexQuote(q)
    }).catch(()=>{if(active())$('#indices').title='部分指数报价未更新，请核对报价时间'});
    let next=await api('live',{symbol});if(!active())return;
    if(next.at<latestIndexQuotes.get(symbol)?.at){
     next=await api('live',{symbol},true);if(!active())return
    }
    if(!next.history?.length)throw Error('动态指数日K暂不可用');
    if(next.stale)throw Error(next.fetch_message||'行情延迟');
    if(next.at<latestIndexQuotes.get(symbol)?.at){
     throw Error('指数报价时间回退')
    }
    data=next;paintIndexQuote(next);
    status.textContent=(next.confirmed?(next.session==='preopen'?'盘前 · 上一交易日收盘':next.is_today?'今日已收盘':'最近交易日 · 已收盘'):next.session==='lunch'?'午间休市':indexMode==='minute'?'分时 · 未收盘':'动态日K · 未收盘')+' · '+next.at.slice(0,19).replace('T',' ');
    status.title='交易时段约每 15 秒更新';
    draw();renderMarketSummary()
   }catch(e){if(active()){
    status.textContent=(c.source?.length?'指数动态行情未更新，保留上次图表':'日线暂不可用')+' · '+e.message;
    if(panel&&!data)$('#intradayLegend').textContent='分时暂不可用 · '+e.message
   }}
   finally{inflight=null;if(active())schedule()}
  })();return inflight
 }
 function visibility(){if(active()&&refresh.due())load()}
 document.addEventListener('visibilitychange',visibility);
 indexLiveSession=()=>{disposed=true;clearTimeout(timer);delete c.paintLive;c.observer?.disconnect();$('#idxMinuteCanvas')?.observer?.disconnect();document.removeEventListener('visibilitychange',visibility)};
 if(panel&&indexMode==='minute')mode('minute');
 load()
}
function mergeLiveHistory(base,fresh){
 if(!base?.length||base.length<=fresh.length)return fresh;
 const end=fresh.at(-1).date,byDate=new Map(base.map(r=>[r.date,r]));
 const overlap=fresh.filter(r=>r.date<end&&byDate.has(r.date));
 if(overlap.length<3||overlap.some(r=>['open','close','high','low','volume'].some(k=>Math.abs(r[k]-byDate.get(r.date)[k])>.0001)))return null;
 return [...base.filter(r=>r.date<fresh[0].date),...fresh]
}
function intradayChart(canvas,data){
 const c=document.getElementById(canvas);if(!c)return;
 c.observer?.disconnect();
 const ctx=c.getContext('2d'),points=data.points;
 const minute=t=>{const [h,m]=t.split(':').map(Number);return h*60+m};
 const offset=t=>{const m=minute(t);return m<=690?m-570:120+m-780};
 let hover=-1;
 function draw(){
  const w=c.clientWidth,h=c.clientHeight,k=window.devicePixelRatio||1;if(!w||!h)return;
  c.width=w*k;c.height=h*k;ctx.scale(k,k);ctx.font=chartLabelFont();
  if(!points.length){document.getElementById('intradayLegend').textContent=data.minute_message||'暂无分时';ctx.fillStyle='#63746f';ctx.fillText(data.minute_message||'暂无分时',20,30);return}
  const prices=[data.previous,...points.map(p=>p.price),...Object.values(data.levels||{})],distance=Math.max(.01,...prices.map(p=>Math.abs(p-data.previous)))*1.1;
  const low=data.previous-distance,high=data.previous+distance;
  const x=t=>52+offset(t)/240*(w-110),y=p=>20+(high-p)/(high-low)*(h*.7-30);
  const line=(a,b,u,v,color)=>{ctx.beginPath();ctx.strokeStyle=color;ctx.moveTo(a,b);ctx.lineTo(u,v);ctx.stroke()};
  for(let i=0;i<=4;i++){const price=low+i*(high-low)/4,py=y(price);line(50,py,w-55,py,'#e3ebe7');ctx.fillStyle='#63746f';ctx.fillText(price.toFixed(2),1,py+4,47);ctx.fillText(((price/data.previous-1)*100).toFixed(2)+'%',w-53,py+4)}
  ctx.setLineDash([3,3]);line(50,y(data.previous),w-55,y(data.previous),'#93a8a0');ctx.setLineDash([]);
  ctx.beginPath();ctx.strokeStyle='#2e7769';points.forEach((p,i)=>i?ctx.lineTo(x(p.time),y(p.price)):ctx.moveTo(x(p.time),y(p.price)));ctx.stroke();
  if(data.levels)drawLevels(ctx,data.levels,y,52,w-58);
  if(canvas==='intradayCanvas'&&points.some(p=>p.vwap)){
   ctx.strokeStyle='#b49149';ctx.beginPath();let first=true;
   for(const p of points)if(p.vwap){if(first)ctx.moveTo(x(p.time),y(p.vwap));else ctx.lineTo(x(p.time),y(p.vwap));first=false}
   ctx.stroke()
  }
  const max=Math.max(1,...points.map(p=>p.volume));
  points.forEach(p=>{ctx.fillStyle=p.price>=data.previous?'#ce4747':'#11846b';ctx.fillRect(x(p.time)-1,h-29-p.volume/max*h*.17,2,p.volume/max*h*.17)});
  for(const [time,label] of [['09:30','09:30'],['11:30','11:30 / 13:00'],['15:00','15:00']]){ctx.fillStyle='#63746f';ctx.fillText(label,Math.max(50,x(time)-25),h-7)}
  if(data.marker){const p=points.at(-1);ctx.fillStyle=data.marker.temporary?'#a56713':'#12675b';ctx.fillText(data.marker.label,Math.min(w-78,x(p.time)-10),y(p.price)-9)}
  const p=points[hover<0?points.length-1:hover];
  document.getElementById('intradayLegend').textContent=data.date+' '+p.time+' · '+p.price.toFixed(2)+(canvas==='idxMinuteCanvas'?' 点 · ':' 元 · ')+pct((p.price/data.previous-1)*100)+(canvas==='intradayCanvas'&&p.vwap?' · 均价 '+p.vwap.toFixed(2):'')+' · 本分钟成交 '+quantity(p.volume)+' 股';
  if(hover>=0){ctx.setLineDash([3,3]);line(x(p.time),15,x(p.time),h-25,'#78968d');ctx.setLineDash([])}
 }
 c.onpointermove=e=>{if(!points.length)return;const target=(e.offsetX-52)/(c.clientWidth-110)*240;hover=points.reduce((best,p,i)=>Math.abs(offset(p.time)-target)<Math.abs(offset(points[best].time)-target)?i:best,0);draw()};
 c.onpointerleave=()=>{hover=-1;draw()};c.observer=new ResizeObserver(draw);c.observer.observe(c);draw()
}
function attachLive(stock){
 stopLive();
 const c=$('#stockChart'),daily=c.parentNode,intraday=$('#intradayPanel'),status=$('#liveStatus'),signal=$('#liveSignal'),button=$('#refreshLive');
 paintFacts(displayQuote(stock));
 let data=null,timer,disposed=false,busy=false,mode='daily',fetchFailed=false;
 function active(){return !disposed&&c.isConnected&&page==='stocks'&&!replayOpen}
 function draw(){
  if(!active())return;
  if(mode==='minute'){if(data)intradayChart('intradayCanvas',data);return}
  const base=c.baseRows||stock.history,merged=data?mergeLiveHistory(base,data.history):base;
  const rows=merged||base,period=periodValue($('#stockWindow').value),count=typeof period==='number'?Math.min(period,rows.length):Math.min(c.baseCount||rows.length,rows.length);
  const viewport=c.livePeriod===period&&c.liveBaseCount===c.baseCount?c.viewState:null;c.livePeriod=period;c.liveBaseCount=c.baseCount;
  candleChart('stockChart',rows,[],null,null,count,d.account.rules[stock.rule],[],merged&&data?.marker,viewport,merged&&data?.levels||{});
  if(data&&!merged&&!status.textContent.includes('长周期口径未对齐'))status.textContent+=' · 长周期口径未对齐，日K保留收盘数据，可切回近期查看动态日K'
 }
 c.paintLive=draw;
 function showRetry(){
  button.hidden=!(fetchFailed||data?.stale||data?.action_failed||(mode==='minute'&&data&&!data.points?.length&&data.session!=='preopen'));
 }
 function setMode(value){quoteModes.set(stock.symbol,value);mode=value;showRetry();daily.hidden=value!=='daily';intraday.hidden=value!=='minute';$('#showDaily').setAttribute('aria-pressed',String(value==='daily'));$('#showIntraday').setAttribute('aria-pressed',String(value==='minute'));draw()}
 $('#showDaily').onclick=()=>setMode('daily');$('#showIntraday').onclick=()=>setMode('minute');
 const refresh=sessionRefresh();
 function schedule(){clearTimeout(timer);if(active())timer=setTimeout(()=>{if(refresh.due())load();else schedule()},tradingHours()?quoteDelay('live',{symbol:stock.symbol}):15000)}
 async function load(force=false){
  if(!active()||busy)return;
  busy=true;refresh.started();button.disabled=true;
  try{
   const body={symbol:stock.symbol};
   if(force)body.retry=true;
   const entry=typeof viewRead==='function'?viewRead('live',body,force):null;
   const next=entry?(entry.value||await entry.promise):await api('live',body);
   if(!active())return;
   if(next.date<stock.history.at(-1).date)throw Error('动态行情早于已有收盘行情');
   if(data&&next.at<data.at)throw Error('数据源时间回退，保留上次行情');
   const known=latestQuotes.get(stock.symbol);if(known&&Date.parse(known.at)-Date.parse(next.at)>15000)throw Error('日K正在同步最新报价，保留已收到的新报价');
   data=next;fetchFailed=false;showRetry();
   const label=next.stale?'行情延迟 / 缓存':next.confirmed?(next.session==='preopen'?'盘前 · 上一交易日收盘':next.is_today?'今日已收盘':'最近交易日 · 已收盘'):next.session==='lunch'?'午间休市 · 上午盘中预估':next.is_today?'盘中日K · 未收盘':'最近交易日行情';
   status.textContent=label+' · '+next.at.slice(0,19).replace('T',' ');
   status.title='交易时段约每 15 秒更新';
   signal.textContent=next.signal_message;
   if(typeof applyClosingAction==='function')applyClosingAction(stock,next.closing,next.history);
   if($('#previewStatus'))$('#previewStatus').textContent=next.signal_message;
   if(known&&next.at<known.at)status.textContent+=' · 报价 '+known.at.slice(11,19)+'，日K待同步';
   if(next.fetch_message)status.textContent+=' · '+next.fetch_message;
   quoteMessages.set(stock.symbol,{status:status.textContent,signal:signal.textContent,at:next.at});
   if(rememberQuote(next))paintListQuote(stock.symbol);
   const shown=displayQuote(stock);
   paintFacts(shown);$('#livePrice').textContent=shown.price.toFixed(2);$('#liveChange').textContent=pct(shown.pct);$('#liveChange').className=tint(shown.pct);
   paintPortfolio();
   rememberAction(next);
   signal.title='列表与图上使用相同的当前动作，盘中标为盘中预估；历史模拟成交仅在策略回测页显示。';
   draw();
  }catch(e){if(active()){fetchFailed=true;button.hidden=false;quoteMessages.delete(stock.symbol);status.textContent=e.message+' · 动态行情未更新';signal.textContent='新行情获取失败，当前动作预估暂停。';rememberAction({symbol:stock.symbol,at:latestActions.get(stock.symbol)?.at||'',action_failed:true,fetch_message:e.message});if(data){data={...data,marker:null};draw()}}}
  finally{busy=false;if(active()){button.disabled=false;schedule()}}
 }
 function visibility(){if(active()&&refresh.due())load()}
 document.addEventListener('visibilitychange',visibility);button.onclick=()=>load(true);
 liveSession=()=>{disposed=true;clearTimeout(timer);document.removeEventListener('visibilitychange',visibility);delete c.paintLive;c.observer?.disconnect();$('#intradayCanvas')?.observer?.disconnect()};
 if(quoteModes.get(stock.symbol)==='minute')setMode('minute');
 load()
}
