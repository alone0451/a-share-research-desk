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
 note.className='historyNote';note.setAttribute('role','status');(select.closest('.technical')?.querySelector('.tools')||select).after(note);
 let version=0;
 function plot(rows,trades,count){
   const target=document.getElementById(canvas);
   target.baseRows=rows;target.baseTrades=trades;target.baseCount=count;
   if(target.paintLive){target.paintLive();return}
   candleChart(canvas,rows,canvas==='stockChart'?[]:trades,null,null,count,stock&&d.account.rules[stock.rule])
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
 symbols=[...new Set(symbols)];
 modal('批量回测 · '+source+'（'+symbols.length+' 只）',
  '<p id="batchSetup" class="foot"></p><div class="tools"><label>回测周期 <select id="boundDays">'+periodOptions(batchDays)+'</select></label><button id="startBatch" class="primary" disabled>开始回测</button><button id="stopBatch" disabled>停止</button><button id="retryBatch" hidden>重试失败／未完成项</button></div><p class="foot">按各股绑定策略计算；先选周期，再手动开始。关闭弹窗任务仍继续，服务重启后需重新开始。</p><progress id="batchProgress" value="0" max="1" hidden></progress><p id="batchStatus" role="status">正在检查后台任务…</p><small id="batchPhase"></small><div id="batchResult"></div><p class="foot">末段取最后30%独立回测。停止会等待当前请求结束，保留已完成结果。本轮使用开始时的策略与资金设置。</p>');
 const period=$('#boundDays'),host=$('#batchResult'),status=$('#batchStatus'),phase=$('#batchPhase'),progress=$('#batchProgress'),start=$('#startBatch'),stop=$('#stopBatch'),retry=$('#retryBatch'),setup=$('#batchSetup');
 let job=null,timer,busy=false,revision='',disposed=false;
 const active=()=>!disposed&&host.isConnected&&$('#modal').open;
 const sameSymbols=s=>s.length===symbols.length&&s.every(v=>symbols.includes(v));
 const running=s=>s&&['计算中','停止中'].includes(s.status);
 function summary(){const bound=symbols.filter(s=>d.account.rules[d.account.stocks[s]?.rule]).length;setup.textContent='已选 '+symbols.length+' 只 · 已绑定 '+bound+' 只 · 未绑定 '+(symbols.length-bound)+' 只将跳过'}
 function controls(){const run=running(job);period.disabled=busy||run;start.disabled=busy||run;stop.disabled=busy||!run||job?.status==='停止中';retry.hidden=!job||run||periodValue(period.value)!==job.days||!(job.failed||job.done<job.total);retry.disabled=busy}
 function paint(next){
  if(!active())return;
  job=next;const run=running(job);
  progress.hidden=false;progress.max=job.total||1;progress.value=job.done;
  status.textContent=job.status+' · 已处理 '+job.done+'/'+job.total+' 只 · 成功 '+job.success+' · 跳过 '+job.skipped+' · 失败 '+job.failed+' · 耗时 '+Math.floor(job.elapsed||0)+' 秒';
  phase.textContent=(job.current?job.current+' · ':'')+(job.phase||'')+(job.error?' · '+job.error:'');
  const key=job.id+':'+job.done;
  if(key!==revision){revision=key;host.replaceChildren();if(job.rows.length)host.append(ranking(job.rows,null,job.days,false))}
  lastBatch=()=>{batchDays=job.days;batchReplay(source,job.symbols,{id:job.id})};
  controls();if(run)schedule();
 }
 function schedule(){clearTimeout(timer);if(active())timer=setTimeout(poll,1000)}
 async function poll(){
  if(!active()||!job)return;
  try{paint(await api('batch/status',{id:job.id}))}
  catch(err){if(active()){phase.textContent='进度查询失败：'+err.message+'；稍后重试';schedule()}}
 }
 async function action(name){
  if(busy||!active())return;busy=true;clearTimeout(timer);controls();
  try{
   const next=await api('batch/'+name,name==='start'?{symbols,days:periodValue(period.value)}:{id:job.id});
   if(!active())return;
   batchDays=next.days;localStorage.setItem('stockPeriod',batchDays);period.value=String(next.days);paint(next)
  }catch(err){if(active()){phase.textContent=err.message;if(running(job))schedule()}}
  finally{busy=false;if(active())controls()}
 }
 period.onchange=()=>{
  batchDays=periodValue(period.value);localStorage.setItem('stockPeriod',batchDays);
  status.textContent='周期已选择为'+periodName(batchDays)+'，点击开始回测。';
  if(job)phase.textContent='下方保留的是'+periodName(job.days)+'已有结果，尚未按新周期计算。';
  controls()
 };
 start.onclick=()=>action('start');stop.onclick=()=>action('stop');retry.onclick=()=>action('retry');
 summary();
 (async()=>{
  try{
   const previous=await api('batch/status',saved?.id?{id:saved.id}:{});if(!active())return;
   if(previous.id&&(running(previous)||saved?.id||sameSymbols(previous.symbols))){
    if(!sameSymbols(previous.symbols)){symbols=previous.symbols;$('#mt').textContent='批量回测 · 后台任务（'+symbols.length+' 只）';summary()}
    period.value=String(previous.days);batchDays=previous.days;paint(previous)
   }else {status.textContent='尚未开始，请选择周期后点击开始回测。';controls()}
  }catch(err){if(active()){phase.textContent=err.message;status.textContent='请点击开始回测创建新任务。';controls()}}
 })();
 // Closing the dialog stops polling; reopening restores the server task.
 const observer=new MutationObserver(()=>{if(!active()){disposed=true;clearTimeout(timer);observer.disconnect()}});
 observer.observe(document.querySelector('#modal'),{attributes:true,attributeFilter:['open'],childList:true,subtree:true});
}

function screenFilters(){return {rule:$('#batchStrategy').value,days:periodValue($('#batchDays').value),minCount:+$('#minCount').value,maxDD:+$('#maxDD').value,excludeST:$('#noST').checked}}
function screenPage(){
  $('#content').innerHTML='<section class="card"><h2>沪深北 A 股 · 策略筛选</h2>'+backtestControls()+
    '<div class="tools"><label><input type="checkbox" id="noST" checked> 排除 ST</label><label>至少平仓 <input type="number" id="minCount" value="0" min="0" max="3000"> 轮</label><label>最大回撤 ≤ <input type="number" id="maxDD" value="100" min="0" max="100"> %</label><select id="screenMode"><option value="leaders">历史收益 Top 10</option><option value="entries">最新收盘新增入场 Top 10</option></select></div>'+
    '<div class="tools"><button class="primary" id="startScreen">开始全市场回测</button><button id="resumeScreen" hidden>继续上次任务</button><button id="retryScreen" hidden>重试失败项</button><button id="stopScreen" disabled>停止</button><small id="scanHint"></small></div>'+
    '<div id="screenState"></div><details class="foot"><summary>排名口径与数据范围</summary>按当前上市名单回测，不含已退市股票。只排名交易日与沪深300逐日一致、预热完整的样本。历史榜要求有模拟成交。新增入场指上个交易日未满足、本次收盘满足入场条件，按同区间收益排序。末段收益取最后 30% 独立重跑，平仓轮数少时排名容易受单次交易影响。</details></section>';
  const host=$('#screenState'),start=$('#startScreen'),stop=$('#stopScreen'),resume=$('#resumeScreen'),retry=$('#retryScreen'),hint=$('#scanHint');
  const controls=['#batchStrategy','#batchDays','#noST','#minCount','#maxDD'].map($);
  let restore=true,pending=false,stopRequested=false;
  function paint(r){
    host.scan=r;
    const busy=r.status==='扫描中';
    start.disabled=busy;stop.disabled=!busy||r.stopping;
    stop.textContent=r.stopping?'正在停止…':'停止';
    controls.forEach(el=>el.disabled=busy);
    resume.hidden=!r.canResume;retry.hidden=!r.canRetry;
    retry.textContent='重试失败项（'+(r.failed||0)+'）';
    start.textContent=r.canResume?'开始新任务':'开始全市场回测';
    hint.textContent=r.canResume?'继续沿用原参数和日期，开始新任务将替换断点':busy?'可切换页面，停止后保留进度':r.canRetry?'仅重试获取失败的股票，保留已有排名':'长周期首次需分段下载，已缓存日线自动复用';
    if(!r.status){if(r.saveError)hint.textContent=r.saveError;restore=false;return}
    if(r.failed&&r.canRetry===undefined)hint.textContent='旧版未记录失败名单，新任务将自动保存断点';
    if(restore){
      if(d.account.rules[r.rule])$('#batchStrategy').value=r.rule;
      $('#batchDays').innerHTML=periodOptions(r.days);
      $('#noST').checked=!!r.excludeST;$('#minCount').value=r.minCount??0;$('#maxDD').value=r.maxDD??100;
      restore=false
    }
    const expanded=host.querySelector('details')?.open;
    const total=r.retrying?r.roundTotal:r.total,done=r.retrying?r.roundDone:r.done;
    const percent=total?(100*done/total).toFixed(1)+'%':'';
    const progress=r.roundTotal&&(r.retrying||r.roundTotal!==r.total)?' · 本轮 '+r.roundDone+' / '+r.roundTotal:'';
    const issues=(r.issues||[]).map(i=>'<div>'+ (i.kind==='failed'?'失败':'跳过')+' · '+esc(i.name)+' '+esc(i.symbol)+' · '+esc(i.reason)+'</div>').join('');
    host.innerHTML='<div class="row"><b>'+esc(r.rule)+' · '+periodName(r.days)+' · '+esc(r.status)+'</b><b>'+percent+progress+'</b></div>'+
      '<progress aria-label="全市场回测进度" '+(total?'value="'+done+'" max="'+total+'"':'')+'></progress>'+
      '<div role="status">'+(r.total?r.done+' / '+r.total+' 只 · 区间完整 '+r.valid+' · 数据不足或日期不齐 '+r.short+' · 失败 '+r.failed:'')+'</div>'+
      '<p class="foot">'+[r.stopping?'等待当前请求结束':r.phase,r.active?.length?'处理中 '+r.active.slice(0,2).join('、')+(r.active.length>2?' 等 '+r.active.length+' 只':''):busy&&r.latest?'最近完成 '+r.latest:'',r.elapsed?'本轮 '+Math.floor(r.elapsed/60)+' 分 '+r.elapsed%60+' 秒':'',r.savedAt?'断点 '+r.savedAt+(r.savedDone!=null?'（'+r.savedDone+' 只）':''):'',r.autoRetries?'网络自动重试 '+r.autoRetries+' 次':''].filter(Boolean).map(esc).join(' · ')+'</p>'+
      [r.error,r.saveError].filter(Boolean).map(t=>'<p role="alert">'+esc(t)+'</p>').join('')+
      (issues?'<details class="scanIssues" '+(expanded?'open':'')+'><summary>近期异常 · '+esc((r.issues[0].name||'')+' '+r.issues[0].reason)+'</summary>'+issues+'</details>':'');
    if(r.end)host.insertAdjacentHTML('beforeend','<small>'+(r.cachedIndex?'沿用本地基准日线 · ':'')+esc(r.begin)+' 至 '+esc(r.end)+' · '+(r.effectiveDays?'有效交易日 '+r.effectiveDays+' 天 · 另用 '+r.warmup+' 日预热':'旧版结果包含预热时间，请重新回测后比较')+' · '+(r.status==='已完成'?'已完成样本排名':'部分排名')+'</small>');
    const list=r[screenMode]||[];
    host.insertAdjacentHTML('beforeend','<p class="foot">'+(r.excludeST?'排除 ST · ':'')+'平仓 ≥ '+(r.minCount||0)+' 轮 · 回撤 ≤ '+(r.maxDD??100)+'%</p>');
    if(list.length)host.append(ranking(list,r.rule,r.days,true));
    else if(!busy)host.insertAdjacentHTML('beforeend','<p>暂无符合条件的股票</p>');
  }
  async function refresh(action){
    if(!host.isConnected)return;
    if(pending){if(action==='stop')stopRequested=true;return}
    clearTimeout(screenTimer);pending=true;
    if(action!=='status'||restore)start.disabled=resume.disabled=retry.disabled=stop.disabled=true;
    if(action==='start')hint.textContent='正在启动…';
    try{
      const r=await api('screen/'+action,action==='start'?screenFilters():{});
      if(!host.isConnected)return;
      if(action==='resume'||action==='retry')restore=true;
      paint(r);
      if(r.status==='扫描中')screenTimer=setTimeout(()=>refresh('status'),2500);
    }catch(e){
      if(!host.isConnected)return;
      hint.textContent=e.message+' · 正在重新读取进度';
      screenTimer=setTimeout(()=>refresh('status'),3000);
    }finally{
      pending=false;resume.disabled=retry.disabled=false;
      if(stopRequested){stopRequested=false;refresh('stop')}
    }
  }
  $('#screenMode').value=screenMode;
  $('#screenMode').onchange=()=>{screenMode=$('#screenMode').value;if(host.scan)paint(host.scan)};
  start.onclick=()=>refresh('start');stop.onclick=()=>refresh('stop');
  resume.onclick=()=>refresh('resume');retry.onclick=()=>refresh('retry');refresh('status')
}

async function dailyCachePanel(box,group){
 const size=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':Math.ceil(n/1024)+' KB';
 box.textContent=group?'正在清理…':'正在统计…';
 try{
  const r=await api(group?'cache/clear':'cache/status',group?{group}:{});
  if(!box.isConnected||!r.groups)return;
  box.innerHTML=Object.entries({recent:'近期日线',history:'长期历史'}).map(([key,title])=>{
    const g=r.groups[key];
    return '<div class="tools"><b>'+title+'</b><span>'+size(g.bytes)+' · '+g.files+' 个文件</span><button class="mini" data-clear="'+key+'" '+(!g.removable?'disabled':'')+'>清理闲置 '+size(g.removable)+'</button></div>'
  }).join('')+(group?'<small>已释放 '+size(r.removed)+'</small>':'');
  box.querySelectorAll('[data-clear]').forEach(b=>b.onclick=()=>dailyCachePanel(box,b.dataset.clear));
 }catch(e){box.textContent=e.message}
}

let indexWindow=120,selectedIndexCode='sh000001',indexData={};
let overviewFailed=false;
let lastMarketInsight=null;
function renderMarketInsight(data,host){
 host.dataset.snapshotAt=data.snapshot_at||'';
 host.innerHTML='<div class="compactHead"><b>'+esc(data.mode)+'</b><small>'+esc(data.generated_at.slice(0,16).replace('T',' '))+(data.cached?' · 已复用':'')+'</small></div>'+
  '<p class="foot">快照 '+esc(data.snapshot_at||'时间未核实')+(data.reference_at?' · 基准交易时间 '+esc(data.reference_at.slice(0,16).replace('T',' ')):'')+'</p>'+
  (data.answer?'<div class="marketInsightAnswer"></div>':'<p class="section">'+esc(data.local.facts)+'</p><p>'+esc(data.local.style)+'</p><p>'+esc(data.local.reason)+'</p><div class="marketScenarios">'+data.local.scenarios.map(s=>'<p><b>'+esc(s.title)+'</b> · '+esc(s.text)+'</p>').join('')+'</div>')+
  (data.warnings.length?'<p class="financialWarnings">'+data.warnings.map(esc).join(' ')+'</p>':'')+
  '<details class="marketEvidence"><summary>依据与消息时点 · '+data.news.length+' 条</summary><p class="foot">'+esc(data.time_note)+'</p>'+data.news.map(n=>'<p><a href="'+esc(n.url)+'" target="_blank" rel="noopener noreferrer">['+n.id+'] '+esc(n.title)+'</a><small>'+esc(n.at.slice(0,16).replace('T',' '))+' · '+esc(n.source)+' · '+esc(n.timing)+'</small></p>').join('')+'</details>';
 if(data.answer)host.querySelector('.marketInsightAnswer').textContent=data.answer
}
function attachMarketInsight(){
 const button=$('#marketInsightButton'),host=$('#marketInsightBody'),panel=$('#marketInsightPanel');
 if(lastMarketInsight&&lastMarketInsight.snapshot_at===overview?.at){panel.hidden=false;renderMarketInsight(lastMarketInsight,host)}
 button.onclick=async()=>{
  button.disabled=true;panel.hidden=false;panel.open=true;
  host.textContent='正在整理行情和近期消息；已配置模型时会发送这些市场资料进行解读…';
  try{
   const data=await api('market/insight',{use_model:true});lastMarketInsight=data;
   if(host.isConnected)renderMarketInsight(data,host)
  }catch(error){if(host.isConnected)host.textContent='深入解读未完成：'+error.message}
  finally{if(button.isConnected)button.disabled=false}
 }
}
function marketSummary(m,indices={}){
 const valid=v=>typeof v==='number'&&Number.isFinite(v);
 if(!m||![m.up,m.down,m.flat].every(v=>valid(v)&&v>=0)||m.up+m.down+m.flat<=0)return '暂无足够的市场数据，更新后生成摘要。';
 const share=m.up/(m.up+m.down+m.flat),parts=[];
 const breadth=share>=.65?'个股多数上涨':m.down/(m.up+m.down+m.flat)>=.65?'个股多数下跌':m.up>m.down?'上涨家数多于下跌':m.up<m.down?'下跌家数多于上涨':'涨跌家数接近';
 parts.push(breadth+'（上涨占 '+(share*100).toFixed(0)+'%）');
 const date=String(m.at||'').slice(0,10),rows=indices.sh000300;
 if(rows?.length>1&&rows.at(-1).date===date&&valid(rows.at(-1).close)&&valid(rows.at(-2).close)&&rows.at(-2).close>0){
  const change=(rows.at(-1).close/rows.at(-2).close-1)*100;
  parts.push('沪深300'+(change>0?'上涨 ':change<0?'下跌 ':'持平 ')+Math.abs(change).toFixed(2)+'%')
 }
 const sizes=m.sizes||[],large=sizes.find(s=>s.name==='大盘'),small=sizes.find(s=>s.name==='小盘');
 if(valid(large?.day)&&valid(small?.day)&&Math.abs(small.day-large.day)>=.1)parts.push((small.day>large.day?'小盘':'大盘')+'股平均表现相对更强');
 const boards=(m.boards||[]).filter(b=>valid(b.day)&&b.day>0).sort((a,b)=>b.day-a.day);
 if(boards.length)parts.push(String(boards[0].name).replace(/行业$/,'')+'行业领涨');
 return parts.join('，')+'。'
}
function renderMarketSummary(){
 const text=$('#marketSummaryText'),meta=$('#marketSummaryMeta');if(!text)return;
 text.textContent=marketSummary(overview,indexData);
 meta.textContent=(overviewFailed?'更新失败，沿用缓存 · ':'')+(overview?.at?'市场快照 '+overview.at.slice(0,16).replace('T',' '):'等待市场快照');
 meta.title='涨跌分布、大小盘和行业取自市场快照；仅在日期一致时合并指数表现。不预测后续涨跌。'
 const insight=$('#marketInsightBody');
 if(insight?.dataset.snapshotAt&&insight.dataset.snapshotAt!==overview?.at){insight.textContent='市场快照已更新，点击“深入解读”可基于新数据重新生成。';delete insight.dataset.snapshotAt}
}
const indexNames={sh000001:'上证指数',sz399001:'深证成指',sz399006:'创业板指',sh000300:'沪深300',sh000905:'中证500',sh000852:'中证1000'};
function market(){
 $('#content').innerHTML='<section class="marketSummary" aria-label="市场概览摘要"><div class="compactHead"><p id="marketSummaryText" role="status">正在生成市场摘要…</p><button class="mini" id="marketInsightButton" title="点击后调用已配置的大模型；仅发送市场快照与公开消息">深入解读 · AI</button></div><small id="marketSummaryMeta"></small><details id="marketInsightPanel" hidden><summary>深入解读结果</summary><div id="marketInsightBody" role="status"></div></details></section><div id="indices"></div><section class="card" id="indexChart"></section><div class="marketLayout"><section class="card" id="overview"></section><div id="industries"></div></div>';
 for(const i of d.indices)if(i.history?.length&&(!indexData[i.symbol]?.length||indexData[i.symbol].at(-1).date<i.date))indexData[i.symbol]=i.history;
 renderIndices();renderMarketSummary();attachMarketInsight();loadIndices();loadOverview()
}
function renderIndices(){
 stopIndexLive();
 const host=$('#indices');if(!host)return;
 host.innerHTML=Object.entries(indexNames).map(([code,name])=>{
  const rows=indexData[code],last=rows?.at(-1),live=latestIndexQuotes.get(code),day=live?live.pct:rows?.length>1?(last.close/rows.at(-2).close-1)*100:null;
  return '<button class="indexCard" data-index="'+code+'" aria-pressed="'+(code===selectedIndexCode)+'">'+name+' <small>'+code.slice(2)+'</small><strong class="'+tint(day)+'">'+(live?live.price.toFixed(2):last?last.close.toFixed(2):'—')+'</strong><span class="'+tint(day)+'">'+pct(day)+'</span> <small class="indexQuoteTime">'+(live?live.at.slice(5,10)+' '+live.at.slice(11,16):last?last.date.slice(5):'暂无日线')+'</small></button>'
 }).join('');
 host.querySelectorAll('button').forEach(b=>b.onclick=()=>{selectedIndexCode=b.dataset.index;renderIndices()});
 const rows=indexData[selectedIndexCode];
 $('#indexChart').innerHTML='<h2>'+indexNames[selectedIndexCode]+' · '+selectedIndexCode.toUpperCase()+'</h2><small id="indexLiveStatus">正在同步指数动态行情…</small>'+(rows?chart('idx','<select id="indexWindow" aria-label="指数日 K 区间">'+periodOptions(indexWindow,true)+'</select>'):'日线暂不可用，请更新全市场。');
 if(rows){attachHistory($('#indexWindow'),'idx',selectedIndexCode,rows,null,n=>indexWindow=n);attachIndexLive(selectedIndexCode)}
 renderMarketSummary()
}
async function loadIndices(refresh=false){
 const host=$('#indices');
 try{
  const data=await api('indices',{refresh});
  if(!host?.isConnected)return;
  const changed=Object.keys(data).some(code=>indexData[code]!==data[code]&&(!indexData[code]?.length||data[code]?.at(-1)?.date>=indexData[code].at(-1).date));
  if(changed){
   for(const [code,rows] of Object.entries(data))if(rows?.length&&(!indexData[code]?.length||rows.at(-1).date>=indexData[code].at(-1).date))indexData[code]=rows;
   renderIndices()
  }
  if(refresh&&indexRefresh)await indexRefresh()
 }
 catch(e){if(host?.isConnected)toast('指数更新失败，显示本地日线')}
}
function renderOverview(m,host){
 const active=m.up+m.down+m.flat;
 const distribution=m.distribution||[m.down,m.flat,m.up],labels=m.distribution?['≤−5%','−5~−2','−2~0','平','0~2','2~5','≥5%']:['跌','平','涨'];
 const maximum=Math.max(1,...distribution);
 host.innerHTML='<div class="cardhead"><h2>市场宽度</h2><small>沪深北 · '+m.coverage+' 只</small></div>'+
 '<div class="tools"><b class="up">涨 '+m.up+'</b> 平 '+m.flat+' <b class="down">跌 '+m.down+'</b></div>'+
 '<div class="distribution">'+distribution.map((n,i)=>'<div>'+n+'<i style="height:'+Math.round(n/maximum*48)+'px;background:'+(i<(distribution.length-1)/2?'#12836d':i===(distribution.length-1)/2?'#98a6a4':'#cd4d49')+'"></i>'+labels[i]+'</div>').join('')+'</div>'+
 '<div class="breadthStats"><span>上涨 '+(active?(100*m.up/active).toFixed(1)+'%':'—')+'</span><span>中位数 '+pct(m.median)+'</span><span>成交 '+money(m.amount)+' 亿</span></div>'+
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
  if(overview&&!force){renderOverview(overview,host);renderMarketSummary();return}
  host.textContent='正在获取沪深北市场数据…';
  try{
    if(!overview||force)overviewFailed=false;
    overview=overview&&!force?overview:await api('overview',{refresh:force});
    if(host.isConnected){renderOverview(overview,host);renderMarketSummary()}
  }catch(err){
    if(!host.isConnected)return;
    overviewFailed=true;renderMarketSummary();
    if(overview)renderOverview(overview,host);
    else host.textContent='市场数据暂不可用，请点击更新全市场重试。';
    toast(err.message);
  }
}
