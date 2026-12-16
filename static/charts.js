'use strict';
// Match the actual page font on Windows, macOS and embedded WebViews.
function chartLabelFont(){
 return '12px '+(getComputedStyle(document.body).fontFamily||'sans-serif')
}
const shareFormat=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:0});
function quantity(v){return Number.isFinite(v)?shareFormat.format(v):'—'}
function chart(id,controls=''){
 return '<div class="technical"><div class="tools"><b>日 K</b>'+controls+'<button class="mini" data-ma>均线</button><button class="mini" data-bs>'+(id==='stockChart'?'动作':id==='replayChart'?'模拟B/S':'B/S')+'</button><button class="mini" data-reset>还原区间</button><button class="mini" data-expand>放大</button></div><div class="legend"></div><canvas id="'+id+'" aria-label="日线、成交量和 MACD"></canvas><small class="spanDates"></small></div>'
}
function indicators(rows,rule){
 const prices=rows.map(r=>r.close), volumes=rows.map(r=>r.volume);
 function sma(a,n){
   let total=0;
   return a.map((v,i)=>{total+=v-(i>=n?a[i-n]:0);return i>=n-1?total/n:null});
 }
 function ema(a,n){
   let e=a[0];return a.map(v=>e+=2*(v-e)/(n+1))
 }
 const slow=ema(prices,26),dif=ema(prices,12).map((v,i)=>v-slow[i]),dea=ema(dif,9);
 const periods=new Set([5,10,20,60]);
 if(rule?.fast){periods.add(rule.fast);periods.add(rule.slow)}
 const averages=[...periods].map(n=>['MA'+n,sma(prices,n)]);
 if(rule?.slow)averages.push(['退出线',prices.map((v,i)=>i+1<rule.slow?null:Math.max(...prices.slice(i+1-rule.slow,i+1))*(1-rule.stop/100))]);
 return {averages,dif,dea,hist:dif.map((v,i)=>2*(v-dea[i])),v5:sma(volumes,5),v10:sma(volumes,10)}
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
 const box=c.parentNode,find=s=>box.querySelector(s),ctx=c.getContext('2d'),series=indicators([...seed,...rows],rule);
 if(seed.length){
   for(const key of ['dif','dea','hist','v5','v10'])series[key]=series[key].slice(seed.length);
   series.averages=series.averages.map(([k,a])=>[k,a.slice(seed.length)])
 }
 const colors=['#a35c00','#3c64ad','#923994','#087872','#617426','#6747b9','#b24b42'];
 const signals=new Map(trades.map(t=>[t.date,t.qty>0?'B':'S']));
 let count=initial,start=rows.length-count,hover=-1,drag=null,markers=true,ma=true,step;
 const fmt=v=>v==null?'—':v.toFixed(2),vol=v=>v==null?'—':v>=1e8?fmt(v/1e8)+'亿':v>=1e4?fmt(v/1e4)+'万':quantity(v);
 const clamp=(v,l,h)=>Math.max(l,Math.min(h,v));
 if(viewport){count=clamp(viewport.count,1,rows.length);const at=rows.findIndex(r=>r.date===viewport.startDate);start=viewport.atEnd?rows.length-count:clamp(at<0?0:at,0,rows.length-count)}
 function draw(){
   c.viewState={startDate:rows[start].date,count,atEnd:start+count>=rows.length};
   const w=c.clientWidth,h=c.clientHeight,k=window.devicePixelRatio||1;
   if(!w||!h)return;
   c.width=w*k;c.height=h*k;ctx.scale(k,k);ctx.font=chartLabelFont();
   const end=start+count,view=rows.slice(start,end),last=end-1,j=hover<0?last:hover,r=rows[j];
   const x=i=>56+(i-start+.5)*step;
   step=(w-65)/count;
   const line=(a,b,u,v,color)=>{ctx.beginPath();ctx.strokeStyle=color;ctx.moveTo(a,b);ctx.lineTo(u,v);ctx.stroke()};
   function scale(min,max,top,bottom,n,format=fmt){
     const range=(max-min)||1,y=v=>bottom-(v-min)/range*(bottom-top);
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
   const {averages,v5,v10,dif,dea,hist}=series;
   const data=a=>a.slice(start,end).filter(v=>v!=null);
   const prices=view.flatMap(r=>[r.low,r.high]).concat(ma?averages.flatMap(a=>data(a[1])):[]);
   if(markers&&end===rows.length)prices.push(...Object.values(levels));
   const y=scale(Math.min(...prices),Math.max(...prices),22,h*.48,4);
   const vy=scale(0,Math.max(...view.map(r=>r.volume),...data(v5),...data(v10)),h*.58,h*.71,1,vol);
   const mac=[0,...data(dif),...data(dea),...data(hist)],my=scale(Math.min(...mac),Math.max(...mac),h*.81,h-24,1);
   line(54,my(0),w-4,my(0),'#93a8a0');
   const width=Math.max(1,step*.68);
   let lastMarker=-Infinity;
   for(let i=start;i<end;i++){
     const b=rows[i],cx=x(i),col=b.close>=b.open?'#ce4747':'#11846b';
     line(cx,y(b.high),cx,y(b.low),col);
     ctx.fillStyle=col;ctx.fillRect(cx-width/2,y(Math.max(b.open,b.close)),width,Math.max(1,Math.abs(y(b.open)-y(b.close))));
     ctx.fillRect(cx-width/2,vy(b.volume),width,vy(0)-vy(b.volume));
     ctx.fillStyle=hist[i]>=0?'#ce4747':'#11846b';ctx.fillRect(cx-width/2,my(0),width,my(hist[i])-my(0));
     const signal=signals.get(b.date);
     if(markers&&signal&&(cx-lastMarker>12||b.date===date||i===hover)){
       lastMarker=cx;
       ctx.fillStyle=signal==='B'?'#bc3333':'#007b58';ctx.fillText(signal,cx-4,signal==='B'?y(b.low)+14:y(b.high)-6)
     }
     if(markers&&liveMarker&&b.date===liveMarker.date){
       ctx.fillStyle=liveMarker.temporary?'#a56713':'#12675b';ctx.textAlign='right';
       ctx.fillText(liveMarker.label,Math.min(w-3,cx+24),liveMarker.side==='B'?Math.min(h*.54-8,y(b.low)+20):Math.max(13,y(b.high)-9));
       ctx.textAlign='left'
     }
   }
   if(ma)averages.forEach((a,i)=>plot(a[1],y,colors[i]));
   if(markers&&end===rows.length&&Object.keys(levels).length)drawLevels(ctx,levels,y,54,w-4);
   plot(v5,vy,colors[0]);plot(v10,vy,colors[1]);plot(dif,my,colors[0]);plot(dea,my,colors[1]);
   ctx.fillStyle='#294d46';
   ctx.fillText('成交量 '+vol(r.volume)+'    MA5 '+vol(v5[j])+'    MA10 '+vol(v10[j]),2,h*.55,w-4);
   ctx.fillText('MACD (12,26,9)    DIF '+fmt(dif[j])+'    DEA '+fmt(dea[j])+'    柱 '+fmt(hist[j]),2,h*.78,w-4);
   ctx.fillText(rows[start].date,54,h-4);ctx.textAlign='right';ctx.fillText(rows[last].date,w-4,h-4);ctx.textAlign='left';
   if(hover>=0||date){
     let index=hover>=0?hover:rows.findIndex(b=>b.date===date);
     if(index>=start&&index<end){ctx.setLineDash([3,3]);line(x(index),5,x(index),h-19,'#34574e');line(54,y(rows[index].close),w-4,y(rows[index].close),'#78968d')}
   }
   const pricesText=[r.date,'开 '+fmt(r.open),'高 '+fmt(r.high),'低 '+fmt(r.low),'收 '+fmt(r.close)];
   find('.legend').innerHTML=pricesText.map(t=>'<span>'+t+'</span>').join('')+
     (ma?'<br>'+averages.map(([label,a],i)=>'<span style="color:'+colors[i]+'">'+label+' '+fmt(a[j])+'</span>').join(''):'');
   const note=find('.spanDates');
   note.textContent=step<3&&markers&&trades.length?'放大查看密集买卖点':count!==initial?count+' 个交易日':'';

 }
 function pan(v){start=clamp(Math.round(v),0,rows.length-count);hover=-1;draw()}
 c.focusTrade=value=>{date=value;let i=rows.findIndex(b=>b.date===date);if(i>=0&&(i<start||i>=start+count))pan(i-count/2);else draw()};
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
 for(const key of ['ma','bs']){
   const btn=find('[data-'+key+']');btn.setAttribute('aria-pressed','true');
   btn.onclick=()=>{const v=key==='ma'?(ma=!ma):(markers=!markers);btn.setAttribute('aria-pressed',String(v));draw()}
 }
 find('[data-reset]').onclick=()=>{count=initial;pan(rows.length-count)};
 find('[data-expand]').onclick=e=>{e.target.textContent=box.classList.toggle('large')?'收起':'放大';draw()};
 c.observer?.disconnect();c.observer=new ResizeObserver(draw);c.observer.observe(c);draw()
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')document.querySelector('.technical.large [data-expand]')?.click()});
