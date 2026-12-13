const timeRanges={'6m':'近半年','1y':'近1年','2y':'近2年','3y':'近3年','5y':'近5年','10y':'近10年'};
const periodName=value=>timeRanges[value]||value+' 个交易日';
const periodValue=value=>Object.prototype.hasOwnProperty.call(timeRanges,value)?value:Number(value);
function periodOptions(selected,quote=false){
 const choices=quote?[60,120,250,...Object.keys(timeRanges).slice(2)]:[60,...Object.keys(timeRanges)];
 if(!choices.includes(selected))choices.push(selected);
 return choices.map(n=>opt(n,periodName(n),selected)).join('')
}
function attachHistory(select,canvas,symbol,initial,stock,remember){
 const note=document.createElement('small');
 note.className='historyNote';note.setAttribute('role','status');select.after(note);
 let version=0;
 function plot(rows,trades,count){
   candleChart(canvas,rows,trades,null,null,count,stock&&d.account.rules[stock.rule])
 }
 async function redraw(){
   const span=periodValue(select.value),request=++version;
   remember(span);
   note.textContent='';
   if(typeof span==='number')return plot(initial,stock?.trades||[],Math.min(span,initial.length));
   note.textContent='正在读取'+periodName(span)+'行情，首次加载需分段下载…';
   try{
     const data=await api('history',{symbol,days:span});
     if(!select.isConnected||request!==version)return;
     plot(data.history,data.trades,data.days);
     note.textContent=(data.short?'历史不足或下载未完成，仅显示可用区间 · ':'')+data.begin+' 至 '+data.end+' · '+data.days+' 个交易日'
   }catch(e){
     if(!select.isConnected||request!==version)return;
     note.textContent='加载失败，已恢复近期行情。'+e.message;
     select.value='120';remember(120);plot(initial,stock?.trades||[],Math.min(initial.length,120))
   }
 }
 select.onchange=redraw;
 if(typeof periodValue(select.value)!=='number')plot(initial,stock?.trades||[],Math.min(initial.length,120));
 redraw()
}
let screenTimer, overview, reviewStock,screenMode='leaders';
function backtestControls(){
  return '<div class="form">'+field('策略','<select id="batchStrategy">'+Object.keys(d.account.rules).map(name=>opt(name,name,testRule)).join('')+'</select>')+
    field('回测周期','<select id="batchDays">'+periodOptions('2y')+'</select>')+'</div>';
}

let lastBatch=null,batchDays=periodValue(localStorage.getItem('stockPeriod')||'2y');
function ranking(rows,rule,windowDays,marketWide){
  const node=document.createElement('div');node.className='scroll section';
  const columns={name:'股票',...(marketWide?{}:{rule:'绑定策略'}),total:'扣费收益',drawdown:'最大回撤',win:'胜率',holdout:'末段收益',count:'平仓轮数',signalLabel:'收盘信号'};
  function draw(key,desc){
    const ordered=[...rows].sort((a,b)=>{
      if(a.reason||b.reason)return Number(!!a.reason)-Number(!!b.reason);
      if(a[key]==null||b[key]==null)return Number(a[key]==null)-Number(b[key]==null);
      return (desc?-1:1)*(typeof a[key]==='number'?a[key]-b[key]:a[key].localeCompare(b[key],'zh-CN'))
    });
    node.innerHTML='<table><thead><tr>'+Object.entries(columns).map(([k,v])=>'<th><button class="text-action" data-key="'+k+'">'+v+(k===key?(desc?' ↓':' ↑'):' ↕')+'</button></th>').join('')+(marketWide?'<th>自选</th>':'')+'</tr></thead><tbody>'+ordered.map((r,i)=>{
      const name=esc(r.name)+' '+esc(r.symbol.slice(2));
      if(r.reason)return '<tr><td>'+name+'</td><td colspan="7">'+esc(r.reason)+'</td></tr>';
      return '<tr><td><button class="text-action" data-review="'+i+'">'+name+'</button></td>'+(marketWide?'':'<td>'+esc(r.rule)+'</td>')+'<td class="'+tint(r.total)+'">'+pct(r.total)+'</td><td>'+pct(-r.drawdown)+'</td><td>'+pct(r.win)+'</td><td>'+pct(r.holdout)+'</td><td>'+r.count+'</td><td>'+r.date+' · '+esc(r.signalLabel)+'</td>'+(marketWide?'<td>'+(d.items.some(x=>x.symbol===r.symbol)?'已添加':'<button class="mini" data-watch="'+i+'">＋ 自选</button>')+'</td>':'')+'</tr>'
    }).join('')+'</tbody></table>';
    node.querySelectorAll('[data-key]').forEach(b=>b.onclick=()=>draw(b.dataset.key,b.dataset.key===key?!desc:true));
    node.querySelectorAll('[data-review]').forEach(b=>b.onclick=()=>{
      const stock=ordered[b.dataset.review];$('#modal').close();
      if(!marketWide&&!picked.has(stock.symbol))filter='全部';
      openReplay(stock,stock.rule||rule,windowDays,marketWide)
    });
    node.querySelectorAll('[data-watch]').forEach(b=>b.onclick=async()=>{
      b.disabled=true;
      try{await api('watch',{symbol:ordered[b.dataset.watch].symbol});d=await api('dashboard');b.textContent='已添加'}catch(e){toast(e.message);b.disabled=false}
    })
  }
  draw('total',true);return node
}

function batchReplay(source,symbols,saved=null){
  modal('批量回测 · '+source+'（'+symbols.length+' 只）',
    '<label>按各股绑定策略回测 <select id="boundDays">'+periodOptions(batchDays)+'</select></label>'+
    '<div id="batchResult" role="status"></div><p class="foot">末段取最后 30% 独立回测。收盘信号按当日规则计算，实际持仓调整见「我的股票」操作计划。</p>');
  const period=$('#boundDays'),host=$('#batchResult');
  async function run(){
    batchDays=periodValue(period.value);
    const windowDays=batchDays;
    localStorage.setItem('stockPeriod',batchDays);
    period.disabled=true;host.textContent='正在计算'+periodName(windowDays)+'表现，历史不足时自动补取…';
    try{
      const rows=saved||await api('scan',{symbols,days:windowDays});
      saved=null;
      lastBatch=()=>{batchDays=windowDays;batchReplay(source,symbols,rows)};
      const valid=rows.filter(x=>!x.reason),first=valid[0];
      host.textContent='已完成 '+valid.length+' / '+rows.length+' 只'+(first?' · '+first.begin+' 至 '+first.end+' · 有效交易日 '+first.days+' 天 · 预热另计':' · 无完整回测结果');
      host.append(ranking(rows,null,windowDays,false));
    }catch(err){host.textContent=err.message}finally{period.disabled=false}
  }
  period.onchange=run;
  run();
}

function screenFilters(){return {rule:$('#batchStrategy').value,days:periodValue($('#batchDays').value),minCount:+$('#minCount').value,maxDD:+$('#maxDD').value,excludeST:$('#noST').checked}}
function screenPage(){
  $('#content').innerHTML='<section class="card"><h2>沪深北 A 股 · 策略筛选</h2>'+backtestControls()+
    '<div class="tools"><label><input type="checkbox" id="noST" checked> 排除 ST</label><label>至少平仓 <input type="number" id="minCount" value="0" min="0" max="3000"> 轮</label><label>最大回撤 ≤ <input type="number" id="maxDD" value="100" min="0" max="100"> %</label><select id="screenMode"><option value="leaders">历史收益 Top 10</option><option value="entries">最新收盘新增入场 Top 10</option></select></div>'+
    '<div class="inline section"><button class="primary" id="startScreen">开始全市场回测</button><button id="stopScreen" disabled>停止</button></div>'+
    '<p class="foot">按当前上市名单逐股回测，不含已退市股票。长周期首次需分段下载，可切换页面。仅排名交易日与沪深300逐日一致、预热完整的样本。历史榜要求有模拟成交。新增入场指上个交易日未满足、本次收盘满足入场条件，按同区间收益排序。收盘策略信号仅反映当日规则，实际买卖还取决于持仓和资金。末段收益取最后 30% 独立重跑，平仓轮数少时排名容易受单次交易影响。</p><div id="screenState"></div></section>';
  const host=$('#screenState'),start=$('#startScreen'),stop=$('#stopScreen');
  let restore=true;
  async function refresh(action){
    clearTimeout(screenTimer);
    start.disabled=true;
    try{
      const r=await api('screen/'+action,screenFilters());
      if(!host.isConnected)return;
      host.scan=r;
      const busy=r.status==='扫描中';
      start.disabled=busy;stop.disabled=!busy;
      if(!r.status)return;
      if(restore){
        $('#batchStrategy').value=r.rule;$('#batchDays').innerHTML=periodOptions(r.days);
        $('#noST').checked=!!r.excludeST;$('#minCount').value=r.minCount??0;$('#maxDD').value=r.maxDD??100;
        restore=false
      }
      host.innerHTML='<h3>'+esc(r.rule)+' · '+periodName(r.days)+' · '+esc(r.status)+'</h3><progress value="'+r.done+'" max="'+(r.total||1)+'"></progress><p>'+ (r.total?r.done+' / '+r.total+' 只 · 区间完整 '+r.valid+' · 日线或预热不足、日期不齐 '+r.short+' · 获取失败 '+r.failed:'正在获取市场名单与基准日期')+'</p>';
      if(r.end)host.insertAdjacentHTML('beforeend','<small>'+(r.cachedIndex?'沿用本地基准日线 · ':'')+r.begin+' 至 '+r.end+' · '+(r.effectiveDays?'有效交易日 '+r.effectiveDays+' 天 · 另用 '+r.warmup+' 日预热':'旧版结果包含预热时间，请重新回测后比较')+' · '+(busy||r.status==='已停止'?'部分排名':'已完成样本排名')+'</small>');
      const list=r[$('#screenMode').value]||[];
      host.insertAdjacentHTML('beforeend','<p class="foot">'+(r.excludeST?'排除 ST · ':'')+'平仓 ≥ '+(r.minCount||0)+' 轮 · 回撤 ≤ '+(r.maxDD??100)+'%</p>');
      if(list.length)host.append(ranking(list,r.rule,r.days,true));
      else host.insertAdjacentHTML('beforeend','<p>暂无符合条件的股票</p>');
      if(busy)screenTimer=setTimeout(()=>refresh('status'),3000);
    }catch(err){host.textContent=err.message;start.disabled=false}
  }
  $('#screenMode').value=screenMode;
  $('#screenMode').onchange=()=>{screenMode=$('#screenMode').value;refresh('status')};
  start.onclick=()=>refresh('start');stop.onclick=()=>refresh('stop');refresh('status');
}

let indexWindow=120,selectedIndexCode='sh000001',indexData={};
const indexNames={sh000001:'上证指数',sz399001:'深证成指',sz399006:'创业板指',sh000300:'沪深300',sh000905:'中证500',sh000852:'中证1000'};
function market(){
 $('#content').innerHTML='<div id="indices"></div><section class="card" id="indexChart"></section><div class="marketLayout"><section class="card" id="overview"></section><div id="industries"></div></div>';
 for(const i of d.indices)if(i.history?.length&&(!indexData[i.symbol]?.length||indexData[i.symbol].at(-1).date<i.date))indexData[i.symbol]=i.history;
 renderIndices();loadIndices();loadOverview()
}
function renderIndices(){
 const host=$('#indices');if(!host)return;
 host.innerHTML=Object.entries(indexNames).map(([code,name])=>{
  const rows=indexData[code],last=rows?.at(-1),day=rows?.length>1?(last.close/rows.at(-2).close-1)*100:null;
  return '<button class="indexCard" data-index="'+code+'" aria-pressed="'+(code===selectedIndexCode)+'">'+name+' <small>'+code.slice(2)+'</small><strong class="'+tint(day)+'">'+(last?last.close.toFixed(2):'—')+'</strong><span class="'+tint(day)+'">'+pct(day)+'</span> <small>'+(last?last.date.slice(5):'暂无日线')+'</small></button>'
 }).join('');
 host.querySelectorAll('button').forEach(b=>b.onclick=()=>{selectedIndexCode=b.dataset.index;renderIndices()});
 const rows=indexData[selectedIndexCode];
 $('#indexChart').innerHTML='<h2>'+indexNames[selectedIndexCode]+' · '+selectedIndexCode.toUpperCase()+'</h2>'+(rows?'<select id="indexWindow" aria-label="指数日 K 区间">'+periodOptions(indexWindow,true)+'</select>'+chart('idx'):'日线暂不可用，请更新全市场。');
 if(rows)attachHistory($('#indexWindow'),'idx',selectedIndexCode,rows,null,n=>indexWindow=n)
}
async function loadIndices(refresh=false){
 const host=$('#indices');
 try{const data=await api('indices',{refresh});if(host?.isConnected){Object.assign(indexData,data);renderIndices()}}
 catch(e){if(host?.isConnected)toast('指数更新失败，显示本地日线')}
}
function renderOverview(m,host){
 const active=m.up+m.down+m.flat;
 const distribution=m.distribution||[m.down,m.flat,m.up],labels=m.distribution?['≤−5%','−5~−2','−2~0','平','0~2','2~5','≥5%']:['跌','平','涨'];
 const maximum=Math.max(1,...distribution);
 host.innerHTML='<div class="cardhead"><h2>市场宽度</h2><small>沪深北 · '+m.coverage+' 只</small></div>'+
 '<div class="tools"><b class="up">涨 '+m.up+'</b> 平 '+m.flat+' <b class="down">跌 '+m.down+'</b></div>'+
 '<div class="distribution">'+distribution.map((n,i)=>'<div>'+n+'<i style="height:'+Math.round(n/maximum*48)+'px;background:'+(i<(distribution.length-1)/2?'#12836d':i===(distribution.length-1)/2?'#98a6a4':'#cd4d49')+'"></i>'+labels[i]+'</div>').join('')+'</div>'+
 '<div class="breadthStats"><span>上涨 '+(100*m.up/active).toFixed(1)+'%</span><span>中位数 '+pct(m.median)+'</span><span>成交 '+money(m.amount)+' 亿</span></div>'+
 '<div class="sizeStrip" title="按总市值排序，前 300 只、随后 500 只及其余个股的等权平均涨跌幅">'+m.sizes.map(x=>'<span>'+esc(x.name)+' <b class="'+tint(x.day)+'">'+pct(x.day)+'</b></span>').join('')+'</div>'+
 '<small>采集于 '+esc(m.at.slice(0,16).replace('T',' '))+'</small>';
 const max=Math.max(.01,...m.boards.map(b=>Math.abs(b.day)));
 $('#industries').innerHTML=[1,-1].map(sign=>{
   const rows=m.boards.filter(b=>b.day*sign>0).sort((a,b)=>sign*(b.day-a.day)).slice(0,5);
   return '<section class="card"><h2>行业'+(sign>0?'领涨':'领跌')+' Top 5</h2>'+(rows.map(x=>'<div class="strength"><span>'+esc(x.name)+'</span><div><i style="display:block;height:8px;background:'+(sign>0?'#cd4d49':'#12836d')+';width:'+100*Math.abs(x.day)/max+'%"></i></div><b class="'+tint(x.day)+'">'+pct(x.day)+'</b></div>').join('')||'暂无符合条件的行业')+'</section>'
 }).join('')
}

async function loadOverview(force=false){
  const host=$('#overview');
  if(!host)return;
  host.textContent='正在获取沪深北市场数据…';
  try{
    overview=overview&&!force?overview:await api('overview',{refresh:force});
    if(host.isConnected)renderOverview(overview,host);
  }catch(err){
    if(!host.isConnected)return;
    if(overview)renderOverview(overview,host);
    else host.textContent='市场数据暂不可用，请点击更新全市场重试。';
    toast(err.message);
  }
}
