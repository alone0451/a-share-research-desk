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
  return '<div class="form">'+field('策略','<select id="batchStrategy">'+ruleOptions(testRule)+'</select>')+
    field('回测周期','<select id="batchDays">'+periodOptions('2y')+'</select>')+'</div>';
}

let lastBatch=null,batchDays=periodValue(localStorage.getItem('stockPeriod')||'2y');
const returnTip='全区间收益率，已扣除交易税费并计入滑点。';
function holdoutValue(r){
  if(r.holdoutTrades===0||r.holdoutTrades==null&&r.holdout===0)return null;
  return r.holdout??null
}
function holdoutText(r){
  return r.holdoutTrades===0?'无成交':holdoutValue(r)==null?'—':pct(r.holdout)
}
function holdoutTip(r){
  const range=r?.holdoutBegin?r.holdoutBegin+' 至 '+r.end+'，'+r.holdoutDays+' 个交易日。':'';
  return range+'取最后约 30% 交易日，从现金独立回测，保留指标预热，已计税费和滑点。'
}
function holdoutCell(r){
  const tip=r.holdoutTrades==null&&r.holdout===0?'旧记录未区分无成交和零收益':holdoutTip(r);
  return '<span title="'+esc(tip)+'" class="'+(holdoutValue(r)==null?'':tint(r.holdout))+'">'+holdoutText(r)+'</span>'
}
function commonSignalDate(rows){
  const valid=rows.filter(r=>!r.reason);
  const day=valid[0]?.date;
  return day&&valid.every(r=>r.date===day&&(!r.end||r.end===day))?day:''
}
function ranking(rows,rule,windowDays,marketWide,batchId=null,scanId=null,shownDate=''){
  const date=commonSignalDate(rows);
  const minute=!!rows[0]?.step;
  const node=document.createElement('div');node.className='scroll section ranking';
  const columns={name:'股票',...(marketWide?{}:{rule:'绑定策略'}),total:'收益',holdout:minute?'实际区间':'末段收益',...(minute?{}:{fees:'费用（元）'}),drawdown:'最大回撤',win:'平仓胜率',count:'平仓轮数',signalLabel:minute?'期末状态':'收盘信号'};
  function draw(key,desc){
    const ordered=[...rows].sort((a,b)=>{
      if(a.reason||b.reason)return Number(!!a.reason)-Number(!!b.reason);
      if(minute&&key==='holdout')return (desc?-1:1)*(a.days-b.days);
      if(key==='holdout'&&(holdoutValue(a)==null||holdoutValue(b)==null))return Number(holdoutValue(a)==null)-Number(holdoutValue(b)==null);
      if(a[key]==null||b[key]==null)return Number(a[key]==null)-Number(b[key]==null);
      return (desc?-1:1)*(typeof a[key]==='number'?a[key]-b[key]:a[key].localeCompare(b[key],'zh-CN'))
    });
    node.innerHTML='<table><thead><tr>'+Object.entries(columns).map(([k,v])=>'<th><button class="text-action" data-key="'+k+'"'+(k==='total'?' title="'+returnTip+'"':k==='holdout'&&!minute?' title="'+esc(holdoutTip(rows.find(r=>r.holdoutBegin)))+'"':'')+'>'+v+(k===key?(desc?' ↓':' ↑'):' ↕')+'</button></th>').join('')+(marketWide?'<th>自选</th>':'')+'</tr></thead><tbody>'+ordered.map((r,i)=>{
      const name='<span>'+esc(r.name)+'</span> <small>'+esc(r.symbol.slice(2))+(r.sector?' · '+esc(r.sector):'')+'</small>';
      if(r.reason){
        const state=r.skipped?'跳过':r.retryable===false?'无需重试':'可重试';
        const notes=r.sourceNotes?.length?'<details><summary>补取记录</summary>'+esc(r.sourceNotes.join('。'))+'</details>':'';
        return '<tr><td>'+name+'</td><td class="batchReason" colspan="'+(Object.keys(columns).length-1+Number(!!marketWide))+'"><b>'+state+'</b> · '+esc(r.reason)+notes+'</td></tr>'
      }
      const tail=minute?'<span title="'+esc(r.warning)+'">起始日 '+esc(r.begin)+' · '+r.days+' 日</span>':holdoutCell(r);
      const fees=minute?'':'<td title="扣费前 '+pct(r.gross)+' · 滑点成本 '+(r.slippage==null?'—':'¥'+money(r.slippage))+'">'+(r.fees==null?'—':money(r.fees))+'</td>';
      return '<tr><td><button class="text-action" data-review="'+i+'">'+name+'</button></td>'+(marketWide?'':'<td>'+esc(r.rule)+'</td>')+
        '<td class="'+tint(r.total)+'">'+pct(r.total)+'</td><td>'+tail+'</td>'+fees+'<td>'+pct(-r.drawdown)+'</td><td>'+pct(r.win)+'</td><td>'+r.count+'</td>'+
        '<td class="signalCell"><span>'+esc(r.signalLabel)+'</span>'+(!date&&r.date?' <small>'+esc(r.date)+'</small>':'')+'</td>'+(marketWide?'<td>'+(d.items.some(x=>x.symbol===r.symbol)?'已添加':'<button class="mini" data-watch="'+i+'">＋ 自选</button>')+'</td>':'')+'</tr>'
    }).join('')+'</tbody></table>';
    const previous=rows.find(r=>r.feeRates)?.feeRates;
    if(!minute&&rows.some(r=>!r.reason&&r.fees==null)){
      const legacy=document.createElement('small');
      legacy.textContent='旧版结果未记录费用明细，缺失项以横线表示。';
      node.prepend(legacy)
    }
    if(previous){
      const note=document.createElement('small'),current=d.account.feeRates||d.feeDefaults;
      const changed=current&&Object.keys(previous).some(k=>previous[k]!==current[k]);
      note.textContent=(scanId?'原选股费率 · ':batchId?'批量快照 · ':changed?'该任务沿用旧费率，点开个股将按当前费率重新回测。':'本次回测 · ')+rateText(previous);
      node.prepend(note)
    }
    if(date&&date!==shownDate){
      const stamp=document.createElement('small');
      stamp.className='rankDate';stamp.textContent='截至 '+date;
      node.prepend(stamp)
    }
    node.querySelectorAll('[data-key]').forEach(b=>b.onclick=()=>draw(b.dataset.key,b.dataset.key===key?!desc:true));
    node.querySelectorAll('[data-review]').forEach(b=>b.onclick=()=>{
      const stock=ordered[b.dataset.review];$('#modal').close();
      if(!marketWide&&!picked.has(stock.symbol))filter='全部';
      openReplay(stock,stock.rule||rule,windowDays,marketWide,minute?null:batchId,stock.canReplay===false?null:scanId);
      if(minute){
        const action=[...document.querySelectorAll('.runMinute')].find(b=>b.dataset.waveName===stock.rule);
        if(action){action.closest('.trialWaveRow').querySelector('.minuteStep').value=String(stock.step);action.click()}
      }
    });
    node.querySelectorAll('[data-watch]').forEach(b=>b.onclick=async()=>{
      b.disabled=true;
      try{await api('watch',{symbol:ordered[b.dataset.watch].symbol});d=await api('dashboard');b.textContent='已添加'}catch(e){toast(e.message);b.disabled=false}
    })
  }
  draw(marketWide&&screenMode==='tails'?'holdout':'total',true);return node
}

function batchReplay(source,symbols,saved=null){
 symbols=[...new Set(symbols)];
 modal('批量回测 · '+source+'（'+symbols.length+' 只）',
  '<p id="batchSetup" class="foot"></p><div class="tools"><label>日线周期 <select id="boundDays">'+periodOptions(batchDays)+'</select></label><label hidden>波幅粒度 <select id="boundStep"><option value="5">5 分钟</option><option value="1">1 分钟</option></select></label><button id="startBatch" class="primary" disabled>开始回测</button><button id="stopBatch" disabled>停止</button><button id="retryBatch" hidden>重试可恢复项和未完成项</button></div><p class="foot">按绑定策略计算，日线与沪深300交易日严格对齐。关闭弹窗任务仍继续，服务重启后需重新开始。</p><progress id="batchProgress" value="0" max="1" hidden></progress><p id="batchStatus" role="status">正在检查后台任务…</p><small id="batchPhase"></small><div id="batchResult"></div><p class="foot">日线末段取最后30%独立回测。停止会等待当前请求结束，保留已完成结果。本轮使用开始时的策略与资金设置。</p>');
 const resolution=$('#boundStep'),period=$('#boundDays'),host=$('#batchResult'),status=$('#batchStatus'),phase=$('#batchPhase'),progress=$('#batchProgress'),start=$('#startBatch'),stop=$('#stopBatch'),retry=$('#retryBatch'),setup=$('#batchSetup');
 let job=null,timer,busy=false,revision='',disposed=false,unbound=false;
 const active=()=>!disposed&&host.isConnected&&$('#modal').open;
 const sameSymbols=s=>s.length===symbols.length&&s.every(v=>symbols.includes(v));
 const running=s=>s&&['计算中','停止中'].includes(s.status);
 function summary(){
  const daily=symbols.filter(s=>d.account.rules[d.account.stocks[s]?.rule]).length;
  const waves=symbols.filter(s=>waveRules()[d.account.stocks[s]?.rule]).length;
  if(!Object.keys(waveRules()).length)resolution.closest('label')?.remove();
  else resolution.closest('label').hidden=!waves;
  period.closest('label').hidden=!daily&&!!waves;
  unbound=!daily&&!waves;
  setup.textContent=unbound?'已选 '+symbols.length+' 只，尚未绑定日线策略。请先在股票列表点击「设置策略」并选择「应用并回测」。':'已选 '+symbols.length+' 只 · 日线策略 '+daily+' 只'+(waves?' · 波幅策略 '+waves+' 只':'')+' · 未绑定 '+(symbols.length-daily-waves)+' 只将跳过'+(waves?'。波幅策略使用全部连续分钟数据，区间按实际覆盖显示。':'')
 }
 function controls(){const run=running(job);resolution.disabled=period.disabled=busy||run;start.disabled=busy||run||unbound;stop.disabled=busy||!run||job?.status==='停止中';retry.hidden=!job||run||periodValue(period.value)!==job.days||Number(resolution.value)!==(job.step||5)||!((job.retryable??job.failed)||job.done<job.total);retry.disabled=busy}
 function paint(next){
  if(!active())return;
  job=next;const run=running(job);
  progress.hidden=false;progress.max=job.total||1;progress.value=job.done;
  status.textContent=job.status+' · 已处理 '+job.done+'/'+job.total+' 只 · 成功 '+job.success+' · 跳过 '+job.skipped+' · 可重试 '+(job.retryable??job.failed)+' · 无需重试 '+(job.excluded||0)+' · 耗时 '+Math.floor(job.elapsed||0)+' 秒';
  phase.textContent=(job.current?job.current+' · ':'')+(job.phase||'')+(job.error?' · '+job.error:'');
  const key=job.id+':'+job.done;
  if(key!==revision){revision=key;host.replaceChildren();for(const minute of [true,false]){
    const rows=job.rows.filter(row=>!!row.step===minute);
    if(!rows.length)continue;
    const title=document.createElement('b');
    const date=commonSignalDate(rows);
    title.textContent=minute?'波幅回测 · '+job.step+' 分钟 · 各股实际区间可能不同':'日线回测 · 严格对齐交易日 · '+periodName(job.days)+(date?' · 截至 '+date:'');
    host.append(title,ranking(rows,null,job.days,false,job.id,null,minute?'':date))
  }}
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
   const next=await api('batch/'+name,name==='start'?{symbols,days:periodValue(period.value),step:Number(resolution.value)}:{id:job.id});
   if(!active())return;
   batchDays=next.days;localStorage.setItem('stockPeriod',batchDays);period.value=String(next.days);paint(next)
  }catch(err){if(active()){phase.textContent=err.message;if(running(job))schedule()}}
  finally{busy=false;if(active())controls()}
 }
 resolution.onchange=()=>{status.textContent='波幅粒度已选 '+resolution.value+' 分钟，点击开始回测。';controls()};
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
    resolution.value=String(previous.step||5);period.value=String(previous.days);batchDays=previous.days;paint(previous)
   }else {status.textContent=unbound?'':'尚未开始，请选择周期后点击开始回测。';controls()}
  }catch(err){if(active()){phase.textContent=err.message;status.textContent='请点击开始回测创建新任务。';controls()}}
 })();
 // Closing the dialog stops polling; reopening restores the server task.
 const observer=new MutationObserver(()=>{if(!active()){disposed=true;clearTimeout(timer);observer.disconnect()}});
 observer.observe(document.querySelector('#modal'),{attributes:true,attributeFilter:['open'],childList:true,subtree:true});
}

function screenFilters(){return {rule:$('#batchStrategy').value,days:periodValue($('#batchDays').value),minHoldout:$('#minHoldout').value===''?null:+$('#minHoldout').value,minCount:+$('#minCount').value,maxDD:+$('#maxDD').value,excludeST:$('#noST').checked}}
function screenPage(){
  $('#content').innerHTML='<section class="card" aria-label="策略筛选">'+backtestControls()+
    '<div class="tools scanFilters"><label><input type="checkbox" id="noST" checked> 排除 ST</label><label>至少平仓 <input type="number" id="minCount" value="0" min="0" max="3000"> 轮</label><label>最大回撤 ≤ <input type="number" id="maxDD" value="100" min="0" max="100"> %</label><label title="留空不限，设置后排除末段无成交的股票">末段收益 ≥ <input type="number" id="minHoldout" placeholder="不限" min="-100" step="any"> %</label><select id="screenMode" aria-label="排名方式"><option value="leaders">历史收益 Top 10</option><option value="tails">末段收益 Top 10</option><option value="entries">最新收盘新增入场 Top 10</option></select></div>'+
    '<div class="tools"><button class="primary" id="startScreen">开始全市场回测</button><button id="resumeScreen" hidden>继续上次任务</button><button id="retryScreen" hidden>重试失败项</button><button id="stopScreen" hidden disabled>停止</button><small id="scanHint"></small></div>'+
    '<div id="screenState"></div><details class="foot"><summary>排名口径与数据范围</summary>按沪深北 A 股当前上市名单回测，不含已退市股票。只排名交易日与沪深300逐日一致、预热完整的样本。历史榜要求有模拟成交。新增入场指上个交易日未满足、本次收盘满足入场条件，按同区间收益排序。末段收益取最后约 30% 交易日从现金独立回测，计入税费和滑点。末段榜或设置末段门槛时均排除末段无成交的股票。平仓轮数少时排名容易受单次交易影响。</details></section>';
  const host=$('#screenState'),start=$('#startScreen'),stop=$('#stopScreen'),resume=$('#resumeScreen'),retry=$('#retryScreen'),hint=$('#scanHint');
  const controls=['#batchStrategy','#batchDays','#noST','#minCount','#maxDD','#minHoldout'].map($);
  let restore=true,pending=false,stopRequested=false;
  const strategy=$('#batchStrategy'),periodBox=$('#batchDays').closest('label'),filters=$('#screenMode').parentElement;
  function mode(){
    const wave=waveRules()[strategy.value];
    periodBox.hidden=!!wave;filters.hidden=!!wave;
    host.nextElementSibling.hidden=!!wave;
    if(wave){
      start.textContent='筛选波幅候选';
      hint.textContent='按最近收盘日筛选，监测下一交易日 '+wave.start+' 至 '+wave.end+' 的量价突破。新任务替换上次断点。'
    }else if(!host.scan?.canResume){
      start.textContent='开始全市场回测';
      if(host.scan?.wave)hint.textContent='使用日线策略进行历史回测'
    }
    if(host.scan?.status)host.hidden=!!host.scan.wave!==!!wave||!!wave&&strategy.value!==host.scan.rule
  }
  strategy.onchange=mode;mode();
  function paint(r){
    host.scan=r;
    const busy=r.status==='扫描中';
    start.disabled=busy;stop.hidden=!busy;stop.disabled=!busy||r.stopping;
    stop.textContent=r.stopping?'正在停止…':'停止';
    controls.forEach(el=>el.disabled=busy);
    resume.hidden=!r.canResume;retry.hidden=!r.canRetry;
    retry.textContent='重试失败项（'+(r.failed||0)+'）';
    start.textContent=r.canResume?'开始新任务':'开始全市场回测';
    hint.textContent=r.canResume?'继续沿用原参数和日期，开始新任务将替换断点':busy?'可切换页面，停止后保留进度':r.canRetry?'仅重试获取失败的股票，保留已有排名':'';
    if(!r.status){mode();if(r.saveError)hint.textContent=r.saveError;restore=false;return}
    if(r.failed&&r.canRetry===undefined)hint.textContent='旧版未记录失败名单，新任务将自动保存断点';
    if(restore){
      if(d.account.rules[r.rule]||waveRules()[r.rule])$('#batchStrategy').value=r.rule;
      if(!r.wave)$('#batchDays').innerHTML=periodOptions(r.days);
      $('#noST').checked=!!r.excludeST;$('#minHoldout').value=r.minHoldout??'';$('#minCount').value=r.minCount??0;$('#maxDD').value=r.maxDD??100;
      restore=false
    }
    mode();
    const expanded=host.querySelector('details')?.open;
    const total=r.retrying?r.roundTotal:r.total,done=r.retrying?r.roundDone:r.done;
    const percent=total?(100*done/total).toFixed(1)+'%':'';
    const progress=r.roundTotal&&(r.retrying||r.roundTotal!==r.total)?' · 本轮 '+r.roundDone+' / '+r.roundTotal:'';
    const benchmark=d.indices?.find(x=>x.symbol==='sh000300')?.date;
    const behind=r.end&&/^\d{4}-\d{2}-\d{2}$/.test(benchmark)&&benchmark>r.end;
    const cutoff=r.end&&!r.wave&&(behind||r.status!=='已完成')?'<p class="scanCutoff"><b>扫描截至 '+esc(r.end)+'</b>'+(behind?' · 历史结果，沪深300日线已更新至 '+esc(benchmark):'')+'</p>':'';
    const gaps=Object.entries(r.gapCounts||{}).map(([label,n])=>esc(label)+' '+n+' 只');
    const issues=(r.issues||[]).map(i=>'<div>'+ (i.kind==='failed'?'失败':'跳过')+' · '+esc(i.name)+' '+esc(i.symbol)+' · '+esc(i.reason)+'</div>').join('');
    host.innerHTML='<div class="row"><b>'+esc(r.rule)+' · '+(r.wave?'盘中候选':periodName(r.days))+' · '+esc(r.status)+'</b><b>'+percent+progress+'</b></div>'+cutoff+
      '<progress '+(r.filterNote?'hidden ':'')+'aria-label="全市场回测进度" '+(total||!busy?'value="'+done+'" max="'+(total||1)+'"':'')+'></progress>'+
      '<div role="status">'+(r.total?r.done+' / '+r.total+' 只 · '+(r.wave?'入选 '+r.matched:'严格对齐交易日 · 区间完整 '+r.valid+' · 数据不足或日期不齐 '+r.short)+' · 失败 '+r.failed:'')+'</div>'+
      (gaps.length?'<div class="foot">'+'已分类 · '+gaps.join(' · ')+'（可重叠）</div>':'')+
      '<p class="foot">'+[r.stopping?'等待当前请求结束':r.phase,r.active?.length?'处理中 '+r.active.slice(0,2).join('、')+(r.active.length>2?' 等 '+r.active.length+' 只':''):busy&&r.latest?'最近完成 '+r.latest:'',r.elapsed?'本轮 '+Math.floor(r.elapsed/60)+' 分 '+r.elapsed%60+' 秒':'',r.savedAt?'断点 '+r.savedAt+(r.savedDone!=null?'（'+r.savedDone+' 只）':''):'',r.autoRetries?'网络自动重试 '+r.autoRetries+' 次':''].filter(Boolean).map(esc).join(' · ')+'</p>'+
      [r.error,r.saveError].filter(Boolean).map(t=>'<p role="alert">'+esc(t)+'</p>').join('')+
      (issues?'<details class="scanIssues" '+(expanded?'open':'')+'><summary>近期异常 · '+esc((r.issues[0].name||'')+' '+r.issues[0].reason)+'</summary>'+issues+'</details>':'');
    if(r.wave){
      host.insertAdjacentHTML('beforeend','<small>'+esc(r.end?'基准收盘 '+r.end+' · ':'')+esc(r.filterNote||'仅作盘中提示，不计入历史回测')+'</small>');
      if(!busy&&r.matched){const box=document.createElement('div');host.append(box);monitorWave(box,r)}
      return
    }
    if(r.end)host.insertAdjacentHTML('beforeend','<small>'+(r.cachedIndex?'沿用本地基准日线 · ':'')+esc(r.begin)+' 至 '+esc(r.end)+' · '+(r.effectiveDays?'有效交易日 '+r.effectiveDays+' 天 · 另用 '+r.warmup+' 日预热':'旧版结果包含预热时间，请重新回测后比较')+' · '+(r.status==='已完成'?'已完成样本排名':'部分排名')+'</small>');
    if(r.status==='已完成'){
      const details=document.createElement('details');
      details.className='scanDetails';details.open=!!expanded;
      details.innerHTML='<summary>查看详情</summary>';
      for(const el of host.querySelectorAll('progress,.foot,.scanIssues,small'))details.append(el);
      const issuesBox=details.querySelector('.scanIssues');
      if(issuesBox)issuesBox.open=true;
      host.querySelector('[role=status]').textContent='共 '+r.total+' 只 · 有效 '+r.valid+' · 跳过 '+r.short+' · 失败 '+r.failed;
      const header=host.querySelector('.row');
      header.lastElementChild.textContent=r.begin&&r.end?r.begin+' 至 '+r.end:'';
      host.append(details)
    }
    const list=r[screenMode]||[];
    (host.querySelector('.scanDetails')||host).insertAdjacentHTML('beforeend','<p class="foot">'+(r.excludeST?'排除 ST · ':'')+'平仓 ≥ '+(r.minCount||0)+' 轮 · 回撤 ≤ '+(r.maxDD??100)+'%'+(r.minHoldout==null?'':' · 末段收益 ≥ '+r.minHoldout+'%')+'</p>');
    if(list.some(row=>row.canReplay===false))
      host.insertAdjacentHTML('beforeend','<small>旧榜中无法复核的股票将按最新数据回测。</small>');
    if(screenMode==='tails'&&!Array.isArray(r.tails))host.insertAdjacentHTML('beforeend','<p>旧任务未记录末段收益榜，请开始新任务。</p>');
    else if(list.length)host.append(ranking(list,r.rule,r.days,true,null,r.scanId,r.end));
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
      if(action==='resume'||action==='retry'||action==='start')restore=true;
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
  start.onclick=()=>{if($('#minHoldout').reportValidity())refresh('start')};stop.onclick=()=>refresh('stop');
  resume.onclick=()=>refresh('resume');retry.onclick=()=>refresh('retry');refresh('status')
}

async function dailyCachePanel(box,group){
 const size=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':Math.ceil(n/1024)+' KB';
 box.textContent=group?'正在清理…':'正在统计…';
 try{
  const r=await api(group?'cache/clear':'cache/status',group?{group}:{});
  if(!box.isConnected||!r.groups)return;
  box.innerHTML=Object.entries({recent:'近期行情',history:'长期历史'}).map(([key,title])=>{
    const g=r.groups[key];
    return '<div class="tools"><b>'+title+'</b><span>'+size(g.bytes)+' · '+g.files+' 个文件</span><button class="mini" data-clear="'+key+'" '+(!g.removable?'disabled':'')+'>清理闲置 '+size(g.removable)+'</button></div>'
  }).join('')+(group?'<small>已释放 '+size(r.removed)+'</small>':'');
  box.querySelectorAll('[data-clear]').forEach(b=>b.onclick=()=>dailyCachePanel(box,b.dataset.clear));
 }catch(e){box.textContent=e.message}
}

let indexWindow=120,selectedIndexCode='sh000001',indexData={};
let overviewFailed=false;
let lastMarketInsight=null,insightOpen=true,insightBusy=false,insightFailed=false;
let insightVersion=0;
try{insightOpen=sessionStorage.getItem('stockLab.insightOpen')!=='false'}catch{}
function resetInsight(){
 insightVersion++;
 lastMarketInsight=null;insightBusy=false;insightFailed=false;
 overviewPeriod='';
 if(overview)overview.modelEnabled=false;
 paintInsight()
}
function localHoldingNote(r){
 const stock=typeof d==='undefined'?null:d?.items?.find(x=>x.symbol===r.symbol&&x.qty>0);
 if(!stock)return '';
 const sig=stock.sig?.reason;
 const trend=stock.history?.slice(-20).map(h=>h.close);
 const ma=trend?.length===20?trend.reduce((a,b)=>a+b,0)/20:null;
 const lines=[];
 if(sig)lines.push('策略'+stock.action+'，'+sig);
 if(ma&&Number.isFinite(stock.price))lines.push('收盘价'+(stock.price>ma?'高于':stock.price<ma?'低于':'持平于')+'20日均线 '+ma.toFixed(2));
 return lines.length?esc(stock.date+' 收盘 · '+lines.join('。')):''
}
function paintHoldings(){
 const box=$('#holdingInsight'),rows=overview?.holdings||[];
 if(!box)return;
 box.hidden=!rows.length;
 if(!rows.length){box.replaceChildren();return}
 const stamp=overview.at||'';
 const personal=overview.holdingInsight?lastMarketInsight?.portfolio:null;
 const analysedAt=lastMarketInsight?.generated_at?.slice(5,16).replace('T',' ');
 const styles=lastMarketInsight?.snapshot_at?.slice(0,10)===stamp.slice(0,10)?lastMarketInsight.styles||{}:{};
 const groups=new Set();
 const lines=rows.map(r=>{
  const name='<b>'+esc(r.name)+'</b>';
  const ai=personal?.notes?.[r.symbol];
  if(!ai&&r.size&&styles[r.size])groups.add(r.size);
  const gap=r.gap;
  const comparison=!Number.isFinite(gap)?'':gap===0?'与'+r.label+'持平':(gap>0?'跑赢':'跑输')+r.label+' '+Math.abs(gap).toFixed(2)+' 个百分点';
  const price=Number.isFinite(r.day)?'<b class="'+(r.day>0?'up':r.day<0?'down':'')+'">'+(r.day>0?'+':'')+r.day.toFixed(2)+'%</b>':'暂无有效行情';
  const note=ai?esc(ai):localHoldingNote(r);
  const flow=Number.isFinite(r.flow_yi)?' · 行业净'+(r.flow_yi>=0?'流入':'流出')+Math.abs(r.flow_yi).toFixed(2)+' 亿':'';
  return '<div class="holdingLine"><p>'+name+' '+price+' <small>'+esc(comparison+flow)+'</small></p>'+
    (note?'<p>'+(!ai&&personal?'<small>本地分析 · </small>':'')+note+'</p>':'')+'</div>'
 });
 const summary=personal?.summary?'<p>'+esc(personal.summary)+'</p>':'';
 const title=personal?'持仓解读':'持仓观察';
 box.innerHTML='<div class="compactHead"><b>'+title+'</b><small>'+(personal?'AI 生成于 '+esc(analysedAt)+' · 行情':'本地对比')+' · '+esc(stamp.slice(5,16).replace('T',' '))+'</small></div>'+summary+lines.join('')+
  [...groups].map(g=>'<p><b>'+esc(g)+'观察</b>　'+esc(styles[g])+'</p>').join('')
}
function renderMarketInsight(data,host){
 host.dataset.snapshotAt=data.snapshot_at||'';
 host.innerHTML='<div class="compactHead"><b>'+esc(data.mode)+'</b><small>'+esc(data.generated_at.slice(0,16).replace('T',' '))+(data.cached?' · 已复用':'')+'</small></div>'+
  (data.basis?.length?'<p class="foot">'+data.basis.map(esc).join(' · ')+'</p>':'')+
  (data.answer?'<div class="marketInsightAnswer"></div>':'<p class="section">'+esc(data.local.facts)+'</p><p>'+esc(data.local.style)+'</p><p>'+esc(data.local.reason)+'</p><div class="marketScenarios">'+data.local.scenarios.map(s=>'<p><b>'+esc(s.title)+'</b> · '+esc(s.text)+'</p>').join('')+'</div>')+
  (data.warnings.length?'<p class="financialWarnings">'+data.warnings.map(esc).join(' ')+'</p>':'')+
  '<section id="holdingInsight" hidden></section><details class="marketEvidence"><summary>依据与消息时点 · '+data.news.length+' 条</summary><p class="foot">'+esc('行情快照 '+(data.snapshot_at||'—')+' · 基准时间 '+(data.reference_at||'—'))+'</p>'+data.news.map(n=>'<p><a href="'+esc(/^https?:\/\//i.test(n.url)?n.url:'#')+'" target="_blank" rel="noopener noreferrer">['+esc(n.id)+'] '+esc(n.title)+'</a><small>'+esc(n.at.slice(0,16).replace('T',' '))+' · '+esc(n.source)+' · '+esc(n.timing)+'</small></p>').join('')+'</details>';
 if(data.answer){
  const answer=host.querySelector('.marketInsightAnswer');
  for(const line of data.answer.split('\n')){
   if(!line.trim())continue;
   const node=document.createElement(['上次跟踪','行情归因','资金风格','后市展望'].includes(line.trim())?'b':'p');
   node.textContent=line;answer.append(node)
  }
 }
}
function paintInsight(){
 const host=$('#marketInsightBody'),panel=$('#marketInsightPanel');
 if(!host||!panel)return;
 const button=$('#marketInsightButton'),history=$('#historyClose');
 if(button){
  button.hidden=typeof overview?.modelEnabled!=='boolean';
  button.title=overview?.modelEnabled?'使用当前行情生成解读':'请先配置并保存大模型（LLM）';
  button.disabled=insightBusy;
  button.textContent=insightBusy?'解读中…':lastMarketInsight?'重新解读':'AI 深度解读';
  button.onclick=()=>overview?.modelEnabled?checkInsight():modelRequired('AI 深度解读')
 }
 if(history){
  history.hidden=!overview?.hasHistory;
  history.onclick=showCloseHistory
 }
 panel.hidden=!overview?.modelEnabled||(!lastMarketInsight&&!overview.hasHistory&&!insightBusy&&!insightFailed);
 panel.open=insightOpen&&!panel.hidden;
 const summary=panel.querySelector('summary');
 summary.textContent='AI 市场解读'+(insightBusy?' · 更新中':insightFailed?' · 更新失败':'');
 if(panel.hidden){host.replaceChildren();host.rendered=null;return}
 if(lastMarketInsight&&host.rendered!==lastMarketInsight){
  renderMarketInsight(lastMarketInsight,host);host.rendered=lastMarketInsight
 }
 paintHoldings();
 host.querySelector('#marketInsightNote')?.remove();
 if(insightFailed&&!insightBusy){
  const note=document.createElement('div');note.id='marketInsightNote';
  note.textContent=lastMarketInsight?'更新失败，保留上次解读。':'暂未取得解读，请检查模型配置或网络。';
  const retry=document.createElement('button');retry.className='mini';retry.textContent='重试';
  retry.onclick=()=>checkInsight(true);note.append(retry);host.prepend(note)
 }
}
function attachMarketInsight(){
 const panel=$('#marketInsightPanel');
 paintInsight();
 panel.ontoggle=()=>{
  if(!panel.isConnected||panel.hidden)return;
  insightOpen=panel.open;
  try{sessionStorage.setItem('stockLab.insightOpen',String(insightOpen))}catch{}
 }
}
async function checkInsight(retry=false){
 if(!overview?.modelEnabled||document.hidden||!$('#marketInsightPanel')||insightBusy)return;
 const version=insightVersion;
 insightBusy=true;insightFailed=false;insightOpen=true;paintInsight();
 try{
  const response=await api('market/insight',{manual:true,retry});
  if(version!==insightVersion)return;
  if(!response.enabled){resetInsight();if($('#marketInsightPanel'))modelRequired('AI 深度解读');return}
  if(response.data?.answer)lastMarketInsight={...response.data,cached:response.cached};
  insightFailed=response.failed;
  if(!response.failed)overview.hasHistory=true
 }catch{
  if(version!==insightVersion)return;
  insightFailed=true
 }finally{
  if(version===insightVersion){insightBusy=false;paintInsight()}
 }
}
function marketSummary(m,indices={}){
 const valid=v=>typeof v==='number'&&Number.isFinite(v);
 if(!m||![m.up,m.down,m.flat].every(v=>valid(v)&&v>=0)||m.up+m.down+m.flat<=0)return '暂无足够的市场数据，更新后生成摘要。';
 const share=m.up/(m.up+m.down+m.flat),parts=[];
 const breadth=share>=.65?'个股多数上涨':m.down/(m.up+m.down+m.flat)>=.65?'个股多数下跌':m.up>m.down?'上涨家数多于下跌':m.up<m.down?'下跌家数多于上涨':'涨跌家数接近';
 parts.push(breadth+'（上涨占 '+(share*100).toFixed(2)+'%）');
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
 meta.textContent=(overviewFailed?(overview?'更新失败，沿用缓存 · ':'更新失败 · '):'')+(overview?.at?'市场快照 '+overview.at.slice(0,16).replace('T',' '):'等待市场快照');
 if(overviewFailed){
  const retry=document.createElement('button');retry.className='mini';retry.textContent='重新获取';
  retry.onclick=()=>{retry.disabled=true;loadOverview(true)};meta.append(' ',retry)
 }
 meta.title='交易时段每 3 分钟更新涨跌分布、大小盘表现和行业排名。仅在日期一致时合并指数表现。'
}
const indexNames={sh000001:'上证指数',sz399001:'深证成指',sz399006:'创业板指',sh000300:'沪深300',sh000905:'中证500',sh000852:'中证1000'};
function market(){
 $('#content').innerHTML='<section class="marketSummary" aria-label="市场概览摘要"><div class="compactHead"><p id="marketSummaryText" role="status">正在生成市场摘要…</p></div><small id="marketSummaryMeta"></small><details id="marketInsightPanel" hidden><summary>AI 市场解读</summary><button class="mini" id="historyClose" hidden>解读历史</button><div id="marketInsightBody" role="status"></div></details></section><div id="indices"></div><section class="card" id="indexChart"></section><div class="marketLayout"><section class="card" id="overview"></section><section class="card" id="industries"></section></div>';
 for(const i of d.indices)if(i.history?.length&&(!indexData[i.symbol]?.length||indexData[i.symbol].at(-1).date<i.date))indexData[i.symbol]=i.history;
 renderIndices();renderMarketSummary();attachMarketInsight();loadIndices();attachOverview()
}
function renderIndices(){
 stopIndexLive();
 const host=$('#indices');if(!host)return;
 host.innerHTML=Object.entries(indexNames).map(([code,name])=>{
  const rows=indexData[code],last=rows?.at(-1),live=latestIndexQuotes.get(code),day=live?live.pct:rows?.length>1?(last.close/rows.at(-2).close-1)*100:null;
  return '<button class="indexCard" data-index="'+code+'" aria-pressed="'+(code===selectedIndexCode)+'">'+name+' <small>'+code.slice(2)+'</small><strong class="'+tint(day)+'">'+(live?live.price.toFixed(2):last?last.close.toFixed(2):'—')+'</strong><span class="'+tint(day)+'">'+pct(day)+'</span> <small class="indexQuoteTime">'+(live?live.at.slice(5,10)+' '+live.at.slice(11,16):last?last.date.slice(5):'暂无日线')+'</small></button>'
 }).join('');
 host.querySelectorAll('button').forEach(b=>b.onclick=()=>{selectedIndexCode=b.dataset.index;renderIndices()});
 const rows=indexData[selectedIndexCode]||[];
 $('#indexChart').innerHTML='<div class="row"><h2>'+indexNames[selectedIndexCode]+' · '+selectedIndexCode.toUpperCase()+'</h2><div class="quoteSwitch compactActions"><button class="mini" id="idxDaily" aria-pressed="true">动态日K</button><button class="mini" id="idxMinute" aria-pressed="false">分时</button></div></div><small id="indexLiveStatus">正在同步指数动态行情…</small>'+chart('idx','<select id="indexWindow" aria-label="指数日 K 区间">'+periodOptions(indexWindow,true)+'</select>')+'<div id="idxMinutePanel" class="intraday" hidden><div id="intradayLegend" class="legend">正在读取分时…</div><canvas id="idxMinuteCanvas" aria-label="指数分时与成交量"></canvas></div>';
 attachHistory($('#indexWindow'),'idx',selectedIndexCode,rows,null,n=>indexWindow=n);
 attachIndexLive(selectedIndexCode);
 renderMarketSummary()
}
async function loadIndices(){
 const host=$('#indices');
 try{
  const data=await api('indices',{});
  if(!host?.isConnected)return;
  const changed=Object.keys(data).some(code=>indexData[code]!==data[code]&&(!indexData[code]?.length||data[code]?.at(-1)?.date>=indexData[code].at(-1).date));
  if(changed){
   for(const [code,rows] of Object.entries(data))if(rows?.length&&(!indexData[code]?.length||rows.at(-1).date>=indexData[code].at(-1).date))indexData[code]=rows;
   renderIndices()
  }
 }
 catch(e){if(host?.isConnected)toast('指数更新失败，显示本地日线')}
}
function renderOverview(m,host){
 const active=m.up+m.down+m.flat;
 const distribution=m.distribution||[m.down,m.flat,m.up],labels=m.distribution?['≤−5%','−5~−2','−2~0','平','0~2','2~5','≥5%']:['跌','平','涨'];
 const maximum=Math.max(1,...distribution);
 host.innerHTML='<div class="cardhead"><h2>市场宽度</h2><small>沪深北'+(Number.isFinite(m.coverage)?' · '+m.coverage+' 只':'')+'</small></div>'+
 '<div class="tools"><b class="up">涨 '+m.up+'</b> 平 '+m.flat+' <b class="down">跌 '+m.down+'</b></div>'+
 '<div class="distribution">'+distribution.map((n,i)=>'<div>'+n+'<i style="height:'+Math.round(n/maximum*48)+'px;background:'+(i<(distribution.length-1)/2?'#12836d':i===(distribution.length-1)/2?'#98a6a4':'#cd4d49')+'"></i>'+labels[i]+'</div>').join('')+'</div>'+
 '<div class="breadthStats"><span>上涨 '+(active?(100*m.up/active).toFixed(2)+'%':'—')+'</span><span>中位数 '+pct(m.median)+'</span><span>成交 '+money(m.amount)+' 亿</span></div>'+
 '<div class="sizeStrip" title="按总市值排序，前 300 只、随后 500 只及其余个股的等权平均涨跌幅">'+m.sizes.map(x=>'<span>'+esc(x.name)+' <b class="'+tint(x.day)+'">'+pct(x.day)+'</b></span>').join('')+'</div>';
 drawIndustries(m)
}

let industryMode='day';
function drawIndustries(m){
 const host=$('#industries');
 if(!host.querySelector('#industryTabs')){
  host.innerHTML='<div class="tabs" id="industryTabs" role="tablist" aria-label="行业排行">'+
   '<button id="industryDay" role="tab" aria-controls="industryRanks">行业涨跌</button>'+
   '<button id="industryFlow" role="tab" aria-controls="industryRanks">资金流向</button>'+
   '<small></small></div><div id="industryRanks" role="tabpanel"></div>'
 }
 const tabs=host.querySelectorAll('[role="tab"]'),panel=host.querySelector('#industryRanks');
 const complete=m.flows?.length>0&&m.flows.length===m.flowTotal;
 const flow=industryMode==='flow';
 tabs.forEach((tab,i)=>{
  const selected=i===Number(flow);
  tab.tabIndex=selected?0:-1;
  tab.classList.toggle('on',selected);
  tab.setAttribute('aria-selected',String(selected));
  if(selected)panel.setAttribute('aria-labelledby',tab.id);
  tab.onclick=()=>{industryMode=i?'flow':'day';drawIndustries(m)};
  tab.onkeydown=e=>{
   if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
   e.preventDefault();
   const next=tabs[e.key==='Home'?0:e.key==='End'?1:1-i];
   next.click();next.focus()
  }
 });
 const stamp=(complete?m.flowAt:m.boards?.length?m.at:'')||'';
 const dateLabel=stamp?' · '+stamp.slice(0,16).replace('T',' '):'';
 host.querySelector('#industryTabs small').textContent=complete?'同花顺 · '+m.flowTotal+' 行业'+dateLabel:flow?'':'新浪行业'+dateLabel;
 if(flow&&!complete){
  const progress=m.flowTotal?'（'+(m.flows?.length||0)+'/'+m.flowTotal+'）':'';
  panel.innerHTML='<p role="status">'+(m.flowPending?'正在同步行业资金数据':(m.flowChecked||m.flows?.length)?'行业数据不完整，暂不排名':'暂无行业资金数据')+esc(progress)+'</p>';
  return
 }
 const rows=flow?m.flows:m.boards;
 const key=flow?'flow':'day';
 const max=Math.max(.01,...rows.map(b=>Math.abs(b[key])));
 panel.innerHTML=[1,-1].map(sign=>{
   const top=rows.filter(b=>b[key]*sign>0).sort((a,b)=>sign*(b[key]-a[key])).slice(0,5);
   const heading=flow?(sign>0?'资金净流入':'资金净流出'):(sign>0?'行业领涨':'行业领跌');
   return '<section><h2>'+heading+' Top 5</h2>'+
    (top.map(x=>'<div class="strength" title="'+esc(flow?'涨跌 '+pct(x.day)+' · 上涨 '+x.up+' 家 · 下跌 '+x.down+' 家':'')+'"><span>'+esc(x.name)+'</span><div><i style="display:block;height:8px;background:'+(sign>0?'#cd4d49':'#12836d')+';width:'+100*Math.abs(x[key])/max+'%"></i></div><b class="'+tint(x[key])+'">'+(flow?money(x.flow)+'亿':pct(x.day))+'</b></div>').join('')||'暂无符合条件的行业')+'</section>'
 }).join('');

}

async function showCloseHistory(){
 modal('解读历史','<div id="closeHistory">正在读取本地解读…</div>');
 const host=$('#closeHistory');
 try{
  const records=await api('market/history',{});
  if(!host.isConnected)return;
  if(!records.length){host.textContent='暂无记录。本机保留最近 30 个有解读记录的交易日。';return}
  host.innerHTML='<div class="compactHead"><select aria-label="解读日期">'+records.map((r,i)=>'<option value="'+i+'">'+esc(r.date+' · '+(r.phase||'收盘总结')+' '+(r.generated_at||'').slice(11,16))+'</option>').join('')+'</select><small>本地记录 · '+records.length+' 份</small></div><article></article>';
  const select=host.querySelector('select');
  select.onchange=()=>{
   const entry=records[select.selectedIndex],p=entry.portfolio;
   const article=host.querySelector('article');
   article.innerHTML=(entry.basis?.length?'<p class="foot">'+entry.basis.map(esc).join(' · ')+'</p>':'')+'<div class="marketInsightAnswer">'+esc(entry.answer)+'</div>'+
     (p?.summary?'<b>组合观察</b><p>'+esc(p.summary)+'</p>':'')+
     Object.entries(p?.notes||{}).map(([code,note])=>'<p><b>'+esc(p.names?.[code]||code)+'</b>　'+esc(note)+'</p>').join('');
   article.scrollTop=0
  };
  select.onchange()
 }catch{host.textContent='读取解读历史失败，请稍后重试。'}
}

const overviewInterval=180000;
let overviewFailures=0;
function overviewDelay(failed){
 if(!failed){overviewFailures=0;return overviewInterval}
 return [15000,30000,60000,overviewInterval][Math.min(overviewFailures++,3)]
}
let flowNext=0,overviewTimer,overviewRequest=null,overviewNext=0,overviewPeriod='';
function stopOverview(){
 clearTimeout(overviewTimer);
 document.removeEventListener('visibilitychange',checkOverview)
}
function attachOverview(){
 stopOverview();
 if(overview)renderOverview(overview,$('#overview'));
 document.addEventListener('visibilitychange',checkOverview);
 checkOverview()
}
function checkOverview(){
 clearTimeout(overviewTimer);
 if(page!=='market'||!$('#overview'))return;
 if(overviewRequest||document.hidden)return;
 const period=quoteSession(),active=tradingHours()&&!period.endsWith('/closed');
 if(period!==overviewPeriod)overviewFailures=0;
 if(!overviewPeriod||period!==overviewPeriod||(active&&Date.now()>=overviewNext)||(!overviewFailed&&overview?.flowPending&&Date.now()>=flowNext)){
  loadOverview();return
 }
 // Wake at session boundaries without fetching while the market is idle.
 const due=!overviewFailed&&overview?.flowPending?flowNext:Infinity;
 overviewTimer=setTimeout(checkOverview,Math.min(15000,due-Date.now(),active?overviewNext-Date.now():Infinity))
}
function loadOverview(manual=false){
 if(overviewRequest)return overviewRequest;
 const host=$('#overview');if(!host)return;
 if(!overview)host.textContent='正在获取沪深北市场数据…';
 const period=quoteSession();
 const weekday=new Date(period.slice(0,10)).getUTCDay();
 const auto=!manual&&(typeof isMarketDay==='function'?isMarketDay(period.slice(0,10)):weekday>0&&weekday<6)&&!period.endsWith('/before');
 overviewRequest=api('overview',{refresh:manual,auto}).then(data=>{
  if(overview&&(!data.modelEnabled&&overview.modelEnabled||data.holdingInsight!==overview.holdingInsight||
     (data.holdingInsight&&JSON.stringify(data.holdings?.map(r=>r.symbol))!==JSON.stringify(overview.holdings?.map(r=>r.symbol)))))resetInsight();
  flowNext=Date.now()+14000;overview=data;overviewFailed=!!data.stale;
  if(!lastMarketInsight&&!insightBusy&&data.modelEnabled&&data.savedInsight?.answer)
   lastMarketInsight={...data.savedInsight,cached:true};
  const at=Date.parse(data.at);
  const delay=overviewDelay(overviewFailed);
  overviewNext=overviewFailed||!Number.isFinite(at)||at>Date.now()||Date.now()-at>=overviewInterval?
    Date.now()+delay:at+overviewInterval+1000
 }).catch(err=>{
  overviewFailed=true;overviewNext=Date.now()+overviewDelay(true);
  if(manual&&page==='market')toast(err.message)
 }).finally(()=>{
  overviewRequest=null;overviewPeriod=period;
  const current=$('#overview');if(!current||page!=='market')return;
  if(overview)renderOverview(overview,current);
  else current.textContent='市场数据暂不可用。';
  renderMarketSummary();paintInsight();checkOverview()
 });
 checkOverview();
 return overviewRequest
}

async function monitorWave(box,scan){
 box.innerHTML='<div class="tools"><b>候选监测</b><button class="mini">刷新</button><small role="status">正在读取候选…</small></div><div class="scroll waveTable"></div>';
 const status=box.querySelector('small'),button=box.querySelector('button'),table=box.querySelector('.waveTable');
 let rows=[],offset=0,timer,busy=false;
 function draw(){
  table.innerHTML='<table><thead><tr><th>股票</th><th>振幅比</th><th>成交额（亿）</th><th>突破线</th><th>现价</th><th>累计量 / 昨量</th><th>状态</th><th>行情时间</th><th>自选</th></tr></thead><tbody>'+
   [...rows].sort((a,b)=>Number(b.action==='已突破')-Number(a.action==='已突破')||a.ratio-b.ratio).map(c=>
    '<tr><td>'+esc(c.name)+' '+esc(c.symbol.slice(2))+'</td><td>'+c.ratio.toFixed(2)+'</td><td>'+money(c.amount/1e8)+'</td><td>'+(c.lines?money(c.lines['突破']):'—')+'</td><td>'+(c.price?money(c.price):'—')+'</td><td>'+(c.volumePct!=null?c.volumePct.toFixed(2)+'%':'—')+'</td><td class="'+(c.action==='已突破'?'up':'')+'" title="'+esc(c.reason)+'">'+esc(c.action||'等待行情')+'</td><td>'+esc(c.at?.slice(11,19)||'—')+'</td><td>'+(d.account.stocks[c.symbol]?'已添加':'<button class="mini" data-add-wave="'+esc(c.symbol)+'">＋ 自选</button>')+'</td></tr>').join('')+'</tbody></table>'
 }
 table.onclick=async e=>{
  const symbol=e.target.dataset.addWave;if(!symbol)return;
  e.target.disabled=true;
  try{await api('watch',{symbol});d=await api('dashboard');draw();toast('已加入自选，可在持仓设置中绑定策略')}
  catch(err){e.target.disabled=false;toast(err.message)}
 };
 async function poll(manual=false){
  if(!box.isConnected||busy)return;
  clearTimeout(timer);busy=true;button.disabled=true;
  try{
   if(!rows.length){
    const data=await api('screen/monitor',{});
    rows=data.rows;draw()
   }
   if(!rows.length)return;
   if(!manual&&(document.hidden||box.closest('[hidden]')||!tradingHours())){
    status.textContent='休市或页面隐藏，暂停自动监测';
    for(const c of rows)if(c.action==='已突破')c.action='上次已突破';
    draw();return
   }
   const group=rows.slice(offset,offset+12);
   const result=await api('screen/monitor',{symbols:group.map(c=>c.symbol)});
   if(!box.isConnected)return;
   if(result.base!==scan.end)throw Error('候选已变化，请刷新页面');
   const bySymbol=new Map(result.rows.map(c=>[c.symbol,c]));
   for(let i=0;i<group.length;i++)rows[offset+i]=bySymbol.get(group[i].symbol)||group[i];
   offset=(offset+group.length)%rows.length;
   draw();
   status.textContent='已突破 '+rows.filter(c=>c.action==='已突破').length+' 只 · 本轮 '+(offset||rows.length)+' / '+rows.length+' · 可见时分组刷新，悬停状态查看原因'
  }catch(e){
   status.textContent=e.message;
   rows=rows.map(c=>({...c,action:'待核实',reason:e.message}));draw()
  }finally{
   busy=false;button.disabled=false;
   if(box.isConnected)timer=setTimeout(()=>poll(),offset?2500:15000)
  }
 }
 button.onclick=()=>poll(true);poll()
}
