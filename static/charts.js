'use strict';
// Match the actual page font on Windows, macOS and embedded WebViews.
function chartLabelFont(){
 return '12px '+(getComputedStyle(document.body).fontFamily||'sans-serif')
}
const shareFormat=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:0});
function quantity(v){return Number.isFinite(v)?shareFormat.format(v):'—'}
const chartDefaults={main:'MA',sub:'MACD',vol:true,ma:[5,10,20,60],boll:[20,2],macd:[12,26,9],kdj:9,rsi:14,bias:6,atr:14};
const chartHelp={
 MACD:'橙色 DIF 快线是短、长 EMA 的差，蓝色 DEA 慢线是快线的平滑值。动能柱是两线之差的两倍，红正绿负。快线上穿慢线叫金叉，下穿叫死叉。',
 KDJ:'K 快线和 D 慢线反映收盘在近期高低区间的位置，J 敏感线放大两者差异。20、80 是常用观察线，强趋势时可长期停留在极值区。',
 RSI:'衡量上涨幅度在涨跌总幅度中的占比。常用 30 和 70 观察强弱，不代表必然反转。',
 BIAS:'乖离率为收盘价偏离同周期均价的百分比，正值在均线上方。',
 ATR:'真实波幅取高低差、最高或最低与昨收之差的绝对值中的最大值。这里展示它的简单平均（元），仅反映波动大小。'
};
function chartSettings(){
 try{
  const a=JSON.parse(localStorage.getItem('dailyChart5'));
  if(a&&typeof a.vol==='boolean'&&Array.isArray(a.ma)&&Array.isArray(a.macd)&&Array.isArray(a.boll)&&['MA','EMA','BOLL','纯K'].includes(a.main)&&Object.hasOwn(chartHelp,a.sub)&&
    a.ma?.length===4&&a.macd?.length===3&&a.boll?.length===2&&
    [...a.ma,...a.macd,a.boll[0],a.kdj,a.rsi,a.bias,a.atr].every(n=>Number.isInteger(n)&&n>=2&&n<=200)&&typeof a.boll[1]==='number'&&a.boll[1]>=.1&&a.boll[1]<=10&&a.macd[0]<a.macd[1]&&a.macd[2]<=60)return a
 }catch{}
 return {...chartDefaults}
}
function chart(id,controls=''){
 const select=(name,values)=>'<select class="mini" aria-label="'+name+'">'+values.map(v=>'<option>'+v+'</option>').join('')+'</select>';
 return '<div class="technical"><div class="tools">'+controls+select('主图',['MA','EMA','BOLL','纯K'])+
 '<button class="mini" data-vol>成交量</button>'+select('副图',Object.keys(chartHelp))+
 '<button class="mini" data-params title="指标参数与说明" aria-label="指标参数与说明">⚙</button><button class="mini" data-bs>'+(id==='stockChart'?'动作':id==='replayChart'?'模拟B/S':'B/S')+'</button><button class="mini" data-reset>还原区间</button><button class="mini" data-expand>放大</button></div><div class="legend"></div><canvas id="'+id+'"></canvas><small class="spanDates"></small></div>'
}
function editChart(settings,apply,rule,replay){
 const desc=chartHelp[settings.sub];
 const fields=[...settings.ma.map((v,i)=>['ma'+i,'均线 '+(i+1),v]),['boll0','布林周期',settings.boll[0]],['boll1','标准差倍数',settings.boll[1]],
 ...settings.macd.map((v,i)=>['macd'+i,['MACD 短周期','MACD 长周期','信号周期'][i],v]),
 ...['kdj','rsi','bias','atr'].map(k=>[k,k.toUpperCase()+' 周期',settings[k]])];
 modal('指标参数与说明','<p>'+settings.sub+' · '+desc+'</p><p class="foot">MA 是简单均线，EMA 更重视近期价格，布林带展示均价及上下波动范围。成交量上的两条线是 5 日和 10 日均量。图表偏好不改变策略和交易信号。</p><form class="form" id="chartConfig">'+
 fields.map(([k,label,v])=>'<label>'+label+'<input name="'+k+'" type="number" required '+(k==='boll1'?'min="0.1" max="10" step="any"':'min="2" max="'+(k==='macd2'?60:200)+'"')+' value="'+v+'"></label>').join('')+
 '<div class="full compactActions"><button type="button" data-default>恢复默认</button>'+(rule?'<button type="button" data-follow title="按入场、减仓、清仓顺序取首个匹配的主副图参数">'+(replay?'临时显示策略指标':'显示策略指标')+'</button>':'')+'<button class="primary">保存图表设置</button></div></form>');
 const form=document.getElementById('chartConfig');
 function done(next,temporary=false){document.getElementById('modal').close();apply(next,temporary)}
 form.querySelector('[data-default]').onclick=()=>done({...chartDefaults});
 if(rule)form.querySelector('[data-follow]').onclick=()=>{
   const next={...settings},ma=new Set();
   if(rule.fast){ma.add(rule.fast);ma.add(rule.slow)}
   let main='',sub='';
   function visit(c){
     if(c.conditions){c.conditions.forEach(visit);return}
     const type=c.metric.split('_')[0].toUpperCase();
     if(['MA','EMA','BOLL','ABOVE','BELOW','RISING','FALLING','RECLAIM','LOSE'].includes(type)){
       const name=['EMA','BOLL'].includes(type)?type:'MA';
       if(main&&main!==name)return;
       main=name;
       if(main==='BOLL'){if(next.boll===settings.boll)next.boll=[c.days,c.width];next.main=main}
       else{ma.add(c.days);if(c.slow)ma.add(c.slow)}
     }
     if(!sub&&Object.hasOwn(chartHelp,type)){
       sub=type;next.sub=type;next[type.toLowerCase()]=type==='MACD'?[c.days,c.slow,c.signal]:c.days
     }
   }
   for(const k of ['entry','reduce','exit'])if(rule[k])visit(rule[k]);
   if(ma.size){next.ma=[...new Set([...ma,...settings.ma,5,10,20,60])].slice(0,4);next.main=main||'MA'}
   done(next,replay)
 };
 form.onsubmit=e=>{
   e.preventDefault();const a=Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,Number(v)]));
   if(a.macd0>=a.macd1)return toast('MACD 长周期应大于短周期');
   done({...settings,ma:[a.ma0,a.ma1,a.ma2,a.ma3],boll:[a.boll0,a.boll1],macd:[a.macd0,a.macd1,a.macd2],kdj:a.kdj,rsi:a.rsi,bias:a.bias,atr:a.atr})
 }
}
// Keep the finite initialization and signal dates identical to combinations.Series.
function indicators(rows,s=chartSettings()){
 const p=rows.map(r=>r.close),vol=rows.map(r=>r.volume);
 const sma=(a,n)=>a.map((v,i)=>i<n-1?null:a.slice(i+1-n,i+1).reduce((t,x)=>t+x,0)/n);
 function smooth(a,alpha,len,seed){
   let acc=0;const q=1-alpha,tail=q**len;
   return a.map((x,i)=>{
     acc=q*acc+alpha*x;
     if(i>=len)acc-=alpha*tail*a[i-len];
     return acc+q**Math.min(i+1,len)*(seed??a[Math.max(0,i-len+1)])
   })
 }
 const ema=(a,n)=>smooth(a,2/(n+1),4*n);
 const mask=(a,n)=>a.map((v,i)=>i<n-1?null:v);
 let averages=[],lines=[],hist=[],warm=1;
 if(s.main==='BOLL'){
   const [n,k]=s.boll,mid=sma(p,n),dev=mid.map((m,i)=>m==null?null:k*Math.sqrt(p.slice(i-n+1,i+1).reduce((t,x)=>t+(x-m)**2,0)/n));
   averages=[['中轨',mid],['上轨',mid.map((v,i)=>v==null?null:v+dev[i])],['下轨',mid.map((v,i)=>v==null?null:v-dev[i])]]
 }else if(s.main!=='纯K')averages=[...new Set(s.ma)].map(n=>[s.main+n,s.main==='EMA'?mask(ema(p,n),4*n):sma(p,n)]);
 let n=s[s.sub.toLowerCase()],params=String(n);
 if(s.sub==='MACD'){
   const [a,b,c]=s.macd,slow=ema(p,b),dif=ema(p,a).map((v,i)=>v-slow[i]),dea=ema(dif,c);
   warm=4*(b+c)+1;hist=mask(dif.map((v,i)=>2*(v-dea[i])),warm);
   lines=[['快线 DIF',dif],['慢线 DEA',dea]]
 }else if(s.sub==='KDJ'){
   params=n+',3,3';warm=n+31;
   const rsv=p.map((v,i)=>{
     if(i<n-1)return 0;
     const group=rows.slice(i+1-n,i+1),lo=Math.min(...group.map(r=>r.low)),hi=Math.max(...group.map(r=>r.high));
     return hi>lo?100*(v-lo)/(hi-lo):50
   });
   const k=smooth(rsv,1/3,15,50),d=smooth(k,1/3,15,50);
   lines=[['K',k],['D',d],['J',k.map((v,i)=>3*v-2*d[i])]]
 }else if(s.sub==='RSI'){
   warm=4*n+2;
   const delta=p.map((v,i)=>i?v-p[i-1]:0),up=smooth(delta.map(x=>Math.max(0,x)),1/n,4*n,0),total=smooth(delta.map(Math.abs),1/n,4*n,0);
   lines=[['强弱',up.map((v,i)=>total[i]>1e-10?100*v/total[i]:50)]]
 }else if(s.sub==='ATR'){
   warm=n+1;
   lines=[['波幅',sma(rows.map((r,i)=>i?Math.max(r.high-r.low,Math.abs(r.high-p[i-1]),Math.abs(r.low-p[i-1])):0),n)]]
 }else{
   warm=n;lines=[['偏离 %',sma(p,n).map((m,i)=>m?100*(p[i]/m-1):null)]]
 }
 return {averages,lines:lines.map(([k,a])=>[k,mask(a,warm)]),hist,params,v5:sma(vol,5),v10:sma(vol,10)}
}
function drawLevels(ctx,levels,y,left,right){
 const colors={'突破':'#985c0f','止损':'#ad4037','回落观察':'#3864a6','开盘止盈':'#087462'};
 ctx.save();ctx.setLineDash([5,4]);
 for(const [key,price] of Object.entries(levels)){
  const py=y(price);ctx.strokeStyle=ctx.fillStyle=colors[key]||'#63746f';
  ctx.beginPath();ctx.moveTo(left,py);ctx.lineTo(right,py);ctx.stroke();
  ctx.fillText(key+' '+price.toFixed(3),left+6,py-3)
 }
 ctx.restore()
}
function candleChart(id,rows,trades=[],date=null,onPick=null,initial=rows.length,rule,seed=[],liveMarker=null,viewport=null,levels={}){
 const c=document.getElementById(id);
 if(!c||!rows.length)return;
 if(onPick&&c.focusTrade&&c.source===rows){c.focusTrade(date);return}
 c.source=rows;
 c.setAttribute('aria-description','滚轮缩放，拖动平移');
 c.parentNode.querySelector('[data-reset]').title='滚轮缩放，拖动平移，点击还原显示范围';
 const box=c.parentNode,find=s=>box.querySelector(s),ctx=c.getContext('2d');
 let settings=chartSettings(),series;
 const main=find('[aria-label="主图"]'),sub=find('[aria-label="副图"]'),volume=find('[data-vol]');
 function refresh(next){
   settings=next;
   main.value=next.main;sub.value=next.sub;sub.title=chartHelp[next.sub];
   volume.setAttribute('aria-pressed',String(next.vol));volume.title='显示或隐藏成交量';
   c.setAttribute('aria-label','日线 · '+next.main+(next.vol?' · 成交量':'')+' · '+next.sub);
   series=indicators([...seed,...rows],next);
   for(const key of ['hist','v5','v10'])series[key]=series[key].slice(seed.length);
   for(const key of ['averages','lines'])series[key]=series[key].map(([k,a])=>[k,a.slice(seed.length)])
 }
 let preview=false;
 function save(next,temporary=false){
   preview=temporary;
   if(!temporary)try{localStorage.setItem('dailyChart5',JSON.stringify(next))}catch{}
   refresh(next);draw()
 }
 main.onchange=()=>save({...settings,main:main.value},preview);
 sub.onchange=()=>save({...settings,sub:sub.value},preview);
 volume.onclick=()=>save({...settings,vol:!settings.vol},preview);
 find('[data-params]').onclick=()=>editChart(settings,save,rule,id==='replayChart');
 refresh(settings);
 const colors=['#a35c00','#3c64ad','#923994','#087872','#617426','#6747b9','#b24b42'];
 const signals=new Map(trades.map(t=>[t.date,t.qty>0?'B':'S']));
 let count=initial,start=rows.length-count,hover=-1,drag=null,markers=c.showSignals??true,step;
 let focused=-1;
 const fmt=v=>v==null?'—':v.toFixed(2),vol=v=>v==null?'—':v>=1e8?fmt(v/1e8)+'亿':v>=1e4?fmt(v/1e4)+'万':quantity(v);
 const clamp=(v,l,h)=>Math.max(l,Math.min(h,v));
 if(viewport){count=clamp(viewport.count,1,rows.length);const at=rows.findIndex(r=>r.date===viewport.startDate);start=viewport.atEnd?rows.length-count:clamp(at<0?0:at,0,rows.length-count)}
 function draw(){
   c.viewState={startDate:rows[start].date,count,atEnd:start+count>=rows.length};
   const w=c.clientWidth,h=c.clientHeight,k=window.devicePixelRatio||1;
   if(!w||!h)return;
   c.width=w*k;c.height=h*k;ctx.scale(k,k);ctx.font=chartLabelFont();
   const end=start+count,view=rows.slice(start,end),last=end-1;
   const j=hover>=0?hover:focused>=start&&focused<end?focused:last,r=rows[j];
   const x=i=>56+(i-start+.5)*step;
   step=(w-65)/count;
   const line=(a,b,u,v,color)=>{ctx.beginPath();ctx.strokeStyle=color;ctx.moveTo(a,b);ctx.lineTo(u,v);ctx.stroke()};
   function scale(min,max,top,bottom,n,format=fmt){
     if(min===max){max+=.01;min-=.01}
     const range=max-min,y=v=>bottom-(v-min)/range*(bottom-top);
     for(let i=0;i<=n;i++){
       const v=min+i*range/n;
       line(54,y(v),w-4,y(v),'#e3ebe7');ctx.fillStyle='#526761';ctx.fillText(format(v),0,y(v)+4,51)
     }
     return y
   }
   function plot(a,y,color){
     ctx.beginPath();ctx.strokeStyle=color;
     for(let i=start;i<end;i++)if(a[i]!=null)ctx.lineTo(x(i),y(a[i]));
     ctx.stroke()
   }
   const {averages,v5,v10,lines,hist,params}=series,ma=averages.length>0;
   const data=a=>a.slice(start,end).filter(v=>v!=null);
   const prices=view.flatMap(r=>[r.low,r.high]).concat(ma?averages.flatMap(a=>data(a[1])):[]);
   if(markers&&end===rows.length)prices.push(...Object.values(levels));
   const top=h*(settings.vol ? .52 : .67),lower=h*(settings.vol ? .72 : .67);
   const y=scale(Math.min(...prices),Math.max(...prices),17,top-12,4);
   const vy=settings.vol?scale(0,Math.max(...view.map(r=>r.volume),...data(v5),...data(v10)),top+28,lower-10,1,vol):null;
   const refs={KDJ:[20,80],RSI:[30,70],MACD:[0],BIAS:[0],ATR:[]}[settings.sub];
   const bounds=[...refs,...lines.flatMap(a=>data(a[1])),...data(hist)];
   const my=scale(Math.min(...bounds,0),Math.max(...bounds,0),lower+29,h-25,1);
   for(const v of refs)line(54,my(v),w-4,my(v),'#b2bfb8');
   const width=Math.max(1,step*.68);
   let lastMarker=-Infinity;
   for(let i=start;i<end;i++){
     const b=rows[i],cx=x(i),col=b.close>=b.open?'#ce4747':'#11846b';
     line(cx,y(b.high),cx,y(b.low),col);
     ctx.fillStyle=col;ctx.fillRect(cx-width/2,y(Math.max(b.open,b.close)),width,Math.max(1,Math.abs(y(b.open)-y(b.close))));
     if(vy)ctx.fillRect(cx-width/2,vy(b.volume),width,vy(0)-vy(b.volume));
     if(hist[i]!=null){ctx.fillStyle=hist[i]>=0?'#ce4747':'#11846b';ctx.fillRect(cx-width/2,my(0),width,my(hist[i])-my(0))}
     const signal=signals.get(b.date);
     if(markers&&signal&&(cx-lastMarker>12||b.date===date||i===hover)){
       lastMarker=cx;
       ctx.fillStyle=signal==='B'?'#bc3333':'#007b58';ctx.fillText(signal,cx-4,signal==='B'?Math.min(top-3,y(b.low)+12):y(b.high)-6)
     }
   }
   if(ma)averages.forEach((a,i)=>plot(a[1],y,colors[i]));
   if(markers&&end===rows.length&&Object.keys(levels).length)drawLevels(ctx,levels,y,54,w-4);
   if(markers&&liveMarker&&rows[last].date===liveMarker.date){
     // Place the label clear of all visible wicks and averages beneath its width.
     const width=(ctx.measureText?.(liveMarker.label)?.width||60)+10;
     const from=Math.max(start,last-Math.ceil(width/step));
     const band=rows.slice(from,end).flatMap(b=>[b.high,b.low]);
     if(ma)for(const [,a] of averages)band.push(...a.slice(from,end).filter(v=>v!=null));
     const high=y(Math.max(...band)),low=y(Math.min(...band));
     const below=liveMarker.side==='B'?low+26<top:high<24&&low+26<top;
     const baseline=below?low+18:Math.max(14,high-8);
     ctx.fillStyle=liveMarker.temporary?'#fff2d7':'#e5efea';
     ctx.fillRect(w-width-2,baseline-13,width,18);
     ctx.fillStyle=liveMarker.temporary?'#86510a':'#12675b';ctx.textAlign='right';
     ctx.fillText(liveMarker.label,w-7,baseline);ctx.textAlign='left'
   }
   function strip(at,items){
     ctx.fillStyle='#f1f6f3';ctx.fillRect(0,at,w,20);
     line(0,at,w,at,'#d2e0d9');
     let left=4;
     for(const [txt,color] of items){
       ctx.fillStyle=color||'#294d46';
       const size=ctx.measureText?.(txt)?.width??txt.length*8;
       if(left+size>w)break;
       ctx.fillText(txt,left,at+14);left+=size+(w>490?16:7)
     }
   }
   if(vy){
     plot(v5,vy,colors[0]);plot(v10,vy,colors[1]);
     strip(top,[['成交量 '+vol(r.volume)],['5日均量 '+vol(v5[j]),colors[0]],['10日均量 '+vol(v10[j]),colors[1]]])
   }
   lines.forEach((a,i)=>plot(a[1],my,colors[i]));
   const a=lines[0][1][j],b=lines[1]?.[1][j],prior=lines[0][1][j-1];
   const state=a==null?'预热不足':settings.sub==='MACD'?(a>b?'快线在上':a<b?'慢线在上':'两线重合')+(hist[j-1]!=null?' · '+(Math.abs(hist[j])>Math.abs(hist[j-1])?'柱体扩大':'柱体收窄'):''):
     settings.sub==='KDJ'?(a>b?'K 在 D 上方':'K 未高于 D')+(a>80?' · 高位':a<20?' · 低位':''):
     settings.sub==='RSI'?(a>70?'高位':a<30?'低位':'中间区域'):settings.sub==='BIAS'?(a>0?'高于均线':a<0?'低于均线':'贴近均线'):
     prior==null?'':a>prior?'波动增大':'波动未增大';
   const parts=[[settings.sub+(w>440?' ('+params+')':'')],...lines.map(([k,arr],i)=>[(w<440?k.split(' ').at(-1):k)+' '+fmt(arr[j]),colors[i]])];
   if(hist.length)parts.push([(w<440?'柱 ':'动能柱 ')+fmt(hist[j]),hist[j]>=0?'#b33c34':'#11846b']);
   parts.push([state,'#526761']);
   strip(lower,a==null?[parts[0],parts.at(-1)]:parts);
   c.setAttribute('aria-description',parts.map(p=>p[0]).join(' · ')+'。滚轮缩放，拖动平移');
   sub.title=chartHelp[settings.sub]+' '+parts.map(p=>p[0]).join(' · ');
   ctx.fillStyle='#526761';ctx.fillText(rows[start].date,54,h-4);ctx.textAlign='right';ctx.fillText(rows[last].date,w-4,h-4);ctx.textAlign='left';
   if(hover>=0||(focused>=start&&focused<end)){
     ctx.setLineDash([3,3]);line(x(j),5,x(j),h-19,'#34574e');line(54,y(r.close),w-4,y(r.close),'#78968d');ctx.setLineDash([])
   }
   const pricesText=['日 K'+(preview?' · 临时':''),(end<rows.length?'历史 · ':'')+r.date,'开 '+fmt(r.open),'高 '+fmt(r.high),'低 '+fmt(r.low),'收 '+fmt(r.close)];
   find('.legend').innerHTML=pricesText.map(t=>'<span>'+t+'</span>').join('')+
     (ma?'<br>'+averages.map(([label,a],i)=>'<span style="color:'+colors[i]+'">'+label+' '+fmt(a[j])+'</span>').join(''):'');
   const note=find('.spanDates');
   find('[data-reset]').textContent=end<rows.length?(id==='replayChart'?'回到末日':'回到最新'):'还原区间';
   if(end<rows.length)note.textContent='历史区间 · '+count+' 个交易日';
   else note.textContent=step<3&&markers&&trades.length?'放大查看密集买卖点':count!==initial?count+' 个交易日':'';

 }
 function pan(v){start=clamp(Math.round(v),0,rows.length-count);hover=-1;draw()}
 c.focusTrade=value=>{date=value;focused=rows.findIndex(b=>b.date===date);const i=focused;if(i>=0&&(i<start||i>=start+count))pan(i-count/2);else draw()};
 const index=e=>clamp(start+Math.floor((e.offsetX-56)/step),start,start+count-1);
 c.onwheel=e=>{e.preventDefault();const i=index(e),f=(i-start)/count;count=clamp(Math.round(count*(e.deltaY>0?1.2:.8)),Math.min(15,rows.length),rows.length);pan(i-count*f)};
 c.onpointerdown=e=>{drag=[e.clientX,start];c.setPointerCapture(e.pointerId)};
 c.onpointermove=e=>{if(drag)pan(drag[1]+(drag[0]-e.clientX)/step);else{hover=index(e);draw()}};
 c.onpointerup=e=>{
   const click=drag&&Math.abs(e.clientX-drag[0])<4;drag=null;
   if(click&&markers&&onPick){
     const near=rows.slice(start,start+count).filter(b=>signals.has(b.date)).map(b=>[b.date,Math.abs(rows.indexOf(b)-index(e))]).sort((a,b)=>a[1]-b[1])[0];
     if(near&&near[1]*step<=9)onPick(near[0])
   }
 };
 c.onpointercancel=()=>drag=null;c.onpointerleave=()=>{hover=-1;draw()};
 find('[data-bs]').hidden=!trades.length&&!liveMarker;
 const bs=find('[data-bs]');
 bs.setAttribute('aria-pressed',String(markers));
 bs.onclick=()=>{markers=!markers;c.showSignals=markers;bs.setAttribute('aria-pressed',String(markers));draw()};
 find('[data-reset]').onclick=()=>{focused=-1;count=initial;pan(rows.length-count)};
 find('[data-expand]').onclick=e=>{e.target.textContent=box.classList.toggle('large')?'收起':'放大';draw()};
 c.observer?.disconnect();c.observer=new ResizeObserver(draw);c.observer.observe(c);draw()
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')document.querySelector('.technical.large [data-expand]')?.click()});
