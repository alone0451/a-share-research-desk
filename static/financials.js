'use strict';
const financialResults=new Map(),financialViews=new Map();
function financialPanel(name){
 return '<section class="financial section" aria-label="财报与经营解读"><div class="cardhead compactHead"><h2>'+(name?esc(name)+' · ':'')+'财报与经营解读</h2><div class="compactActions"><small id="financialStatus" role="status">正在读取…</small><button class="mini" id="refreshFinancial" aria-label="更新财报" title="只更新当前股票的财报">↻</button></div></div><div id="financialBody"></div></section>'
}
function financialAmount(value){
 if(value==null)return '—';
 return Math.abs(value)>=1e8?money(value/1e8)+' 亿':Math.abs(value)>=1e4?money(value/1e4)+' 万':money(value)+' 元'
}
function financialRate(value,suffix='%'){
 return value==null?'—':money(value)+suffix
}
function renderFinancial(data,body){
 const latest=data.latest,analysis=data.analysis;
 body.innerHTML='<div class="financialSummary"><b>'+esc(analysis.summary||analysis.headline)+'</b><p>'+esc(analysis.outlook||'后续观察盈利变化，暂不足以判断股价方向。')+'</p></div>'+
  '<p class="financialMeta">'+esc(data.name)+' · '+esc(latest.label)+'（累计） · 公告 '+esc(latest.notice_date||'日期暂缺')+'</p>'+
  '<div class="financialCards">'+analysis.cards.map(c=>'<article class="financialMetric '+esc(c.tone)+'"><div class="financialMetricHead"><small>'+esc(c.title)+'</small><details class="financialHelp"><summary aria-label="'+esc(c.title)+'的指标说明">?</summary><div><p>'+esc(c.meaning)+'</p><p>'+esc(c.watch)+'</p></div></details></div><strong>'+esc(c.value)+'</strong><p>'+esc(c.detail)+'</p></article>').join('')+'</div>'+
  '<section class="financialHistory"><div class="compactHead"><h4>历史对比</h4><details class="basisHelp financialHelp"><summary aria-label="财报口径说明">?</summary><div>'+esc(data.methodology)+'</div></details><div class="compactActions"><select id="financialBasis" aria-label="财报历史口径"><option value="cumulative">累计 · 8期</option><option value="quarters">单季度 · 8季</option><option value="annual">年报 · 3年</option></select><button class="mini" id="toggleFinancialHistory" aria-expanded="false" aria-controls="financialHistoryContent">展开</button></div></div><div id="financialHistoryContent" hidden><p id="financialBasisNote" class="foot"></p><div id="financialHistoryTable"></div></div></section>'+
  (data.warnings.length?'<div class="financialWarnings">'+data.warnings.map(t=>'<p>'+esc(t)+'</p>').join('')+'</div>':'');
 body.querySelector('.financialMeta').title='获取于 '+data.fetched_at.replace('T',' ').slice(0,19);
 const help=body.querySelector('.basisHelp');
 help.ontoggle=()=>{
  if(!help.open)return;
  const pane=body.closest('#stockPane'),top=pane?.getBoundingClientRect().top||0;
  const space=help.closest('.compactHead').getBoundingClientRect().top-Math.max(0,top);
  help.classList.toggle('below',space<help.querySelector('div').offsetHeight+6)
 };
 const view=financialViews.get(data.symbol),table=body.querySelector('#financialHistoryTable');
 const groups=['营收与利润','扣非与现金流'];
 if(data.kind==='general')groups.push('利润率与资产');
 let group=groups.includes(view?.group)?view.group:groups[0];
 const basis=body.querySelector('#financialBasis');
 function history(){
  const rows=data[basis.value],quarter=basis.value==='quarters';
  body.querySelector('#financialBasisNote').textContent=quarter?'下表为单季度，上方解读保持最新累计口径。':'';
  const columns=[['报告期',r=>esc(r.label)],['公告日期',r=>esc(r.notice_date||'—')],['营业总收入',r=>financialAmount(r.revenue)],['收入同比',r=>financialRate(r.yoy.revenue)],['归母净利润',r=>financialAmount(r.profit)],['扣非归母净利润',r=>financialAmount(r.deducted_profit)],['扣非同比',r=>financialRate(r.yoy.deducted_profit)],['经营现金流',r=>financialAmount(r.cash_flow)]];
  if(data.kind==='general')columns.push(['毛利率',r=>financialRate(r.gross_margin)],['净利率',r=>financialRate(r.net_margin)],['应收账款',r=>financialAmount(r.receivables)],['存货',r=>financialAmount(r.inventory)]);
  if(!rows.length){table.innerHTML='<p class="foot">尚无可用的完整年报记录。</p>';return}
  const attr=i=>i<2?'':' data-metric="'+(i<5?0:i<8?1:2)+'"';
  table.classList.toggle('extended',groups.length===3);
  table.innerHTML='<div class="financialGroups" role="group" aria-label="对比指标">'+
    groups.map(label=>'<button class="mini">'+label+'</button>').join('')+'</div>'+
    '<table><thead><tr>'+columns.map(([name],i)=>'<th scope="col"'+attr(i)+'>'+name+'</th>').join('')+'</tr></thead><tbody>'+
    [...rows].reverse().map(r=>'<tr>'+columns.map(([name,value],i)=>'<td data-field="'+name+'"'+attr(i)+'>'+value(r)+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
  const buttons=table.querySelectorAll('button');
  function choose(label){
   group=label;table.dataset.group=groups.indexOf(label);
   buttons.forEach(button=>button.setAttribute('aria-pressed',String(button.textContent===label)))
  }
  buttons.forEach(button=>button.onclick=()=>{choose(button.textContent);remember()});
  choose(group)
 }
 const toggle=body.querySelector('#toggleFinancialHistory'),content=body.querySelector('#financialHistoryContent');
 function expand(open){content.hidden=!open;toggle.textContent=open?'收起':'展开';toggle.setAttribute('aria-expanded',String(open))}
 function remember(){financialViews.set(data.symbol,{basis:basis.value,group,open:!content.hidden})}
 function reveal(){
  const pane=body.closest('#stockPane');
  if(!pane||content.hidden||pane.scrollHeight<=pane.clientHeight)return;
  const top=content.parentElement.getBoundingClientRect().top-pane.getBoundingClientRect().top;
  pane.scrollTop+=Math.max(0,Math.min(top,content.getBoundingClientRect().bottom-pane.getBoundingClientRect().bottom))
 }
 if(view){basis.value=view.basis;expand(view.open)}
 toggle.onclick=()=>{expand(content.hidden);remember();reveal()};
 basis.onchange=()=>{history();expand(true);remember();reveal()};history()
}
function attachFinancial(stock){
 const body=$('#financialBody'),status=$('#financialStatus'),button=$('#refreshFinancial');
 if(!body)return;
 const previous=financialResults.get(stock.symbol);

 async function load(refresh=false){
  button.disabled=true;status.textContent=refresh?'正在更新财报…':'正在核对财报缓存…';
  try{
   const params={symbol:stock.symbol,refresh};
   const entry=typeof viewRead==='function'?viewRead('fundamentals',params,refresh):null;
   if(!entry?.value&&previous&&!refresh)renderFinancial(previous,body);
   const data=entry?(entry.value||await entry.promise):await api('fundamentals',params);
   financialResults.set(stock.symbol,data);
   if(!body.isConnected)return;
   renderFinancial(data,body);
   status.textContent=data.stale?(data.fetch_message||'缓存已超过一天，尚未核验最新财报。'):data.warnings.length?'财报已加载，部分数据不完整，见下方说明。':'财报已更新';
   status.classList.toggle('financialStale',!!data.stale)
  }catch(error){
   if(!body.isConnected)return;
   const retained=financialResults.get(stock.symbol);
   status.textContent=error.message+(retained?' 当前仍为上次读取的财报。':'');
   status.classList.add('financialStale');
   if(retained)financialResults.set(stock.symbol,{...retained,stale:true});
   else body.innerHTML='<p class="foot">暂不生成经营结论。可点击“更新财报”重试；财报获取失败不影响行情与技术策略功能。</p>'
  }finally{if(button.isConnected)button.disabled=false}
 }
 button.onclick=()=>load(true);load()
}
