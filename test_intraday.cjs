const {JSDOM}=require('jsdom'),fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const input=JSON.parse(fs.readFileSync(0,'utf8')),dom=new JSDOM(fs.readFileSync('static/index.html','utf8'),{url:'http://stock.test',runScripts:'outside-only'}),w=dom.window,doc=w.document,labels=[],errors=[];
w.addEventListener('error',e=>errors.push(e.message));w.ResizeObserver=class{observe(){}disconnect(){}};
w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false};
w.HTMLCanvasElement.prototype.getContext=()=>new Proxy({},{get:(o,k)=>k==='fillText'?v=>labels.push(v):()=>{},set:()=>true});
Object.defineProperty(w.HTMLCanvasElement.prototype,'clientWidth',{get:()=>900});Object.defineProperty(w.HTMLCanvasElement.prototype,'clientHeight',{get:()=>410});
const find=s=>doc.querySelector(s),tick=()=>new Promise(r=>setImmediate(r));
let scan={},saved,stockSaved;
const name='拉里波幅突破',rule=input.dashboard.account.intraday[name];
w.fetch=async(path,options)=>{
 const b=JSON.parse(options?.body||'{}');let data;
 if(path==='/api/dashboard')data=input.dashboard;
 else if(path==='/api/wave/test'){
  assert.equal(b.rule,name);assert.equal(b.step,5);assert.equal(b.symbol,'sh600000');
  const bars=input.live.history.slice(-5);
  data={...b,bars,begin:bars[0].date,end:bars.at(-1).date,days:5,total:1.1,drawdown:0.3,count:1,win:100,fees:12,capital:100000,open_qty:0,source:'测试',filters:{},trades:[
    {date:bars[0].date,time:'10:20',qty:100,price:10,fee:5,signal:'10:20',reason:'上穿'},
    {date:bars[1].date,time:'09:30',qty:-100,price:11,fee:7,signal:'09:30',reason:'开盘盈利退出',pnl:88}]}
 }
 else if(path==='/api/batch/status')data={};
 else if(path==='/api/batch/start'){
   assert.equal(b.step,1);
   data={id:'wave',status:'已完成',days:b.days,step:1,symbols:b.symbols,total:1,success:1,done:1,skipped:0,failed:0,
    rows:[{symbol:'sh600000',name:'测试',rule:name,total:1,drawdown:2,count:1,win:100,step:1,days:6,begin:'2026-12-04',end:'2026-12-11',date:'2026-12-11',signalLabel:'空仓'}]}
 }
 else if(path==='/api/compare')data={reports:[],bars:[]};
 else if(path==='/api/live')data=input.live;
 else if(path==='/api/quotes')data={quotes:[]};
 else if(path==='/api/settings')data={enabled:false};
 else if(path==='/api/cache/status')data={};
 else if(path==='/api/rule'){saved=b;data={}}
 else if(path==='/api/account'){stockSaved=b;data={}}
 else if(path==='/api/screen/status')data=scan;
 else if(path==='/api/screen/start'){
  scan=data={wave:true,rule:b.rule,days:20,end:input.base.base,done:1,total:1,failed:0,matched:1,status:'已完成'}
 }else if(path==='/api/screen/monitor')data={base:input.base.base,rows:[{symbol:'sh600000',name:'测试',...input.base,action:'已突破',lines:{'突破':10.6}}]};
 else throw Error('unexpected '+path);
 return {ok:true,json:async()=>data}
};
input.dashboard.account.intraday['另一波幅']={...rule,factor:.7};
for(const file of ['charts','market','financials','live','app'])vm.runInContext(fs.readFileSync('static/'+file+'.js','utf8'),dom.getInternalVMContext());
(async()=>{
 await tick();await tick();
 assert.match(find('#closingPlan').textContent,/突破.*10.6/);
 assert.match(find('#quoteAction').textContent,/买入/);
 assert.ok(labels.includes('突破 10.600'));
 find('#showIntraday').click();assert.ok(labels.filter(x=>x==='突破 10.600').length>=2);
 find('#tryReplay').click();await tick();
 const waves=doc.querySelectorAll('#trialWave .trialWaveRow');
 assert.equal(waves.length,2);
 assert.match(waves[0].textContent,/拉里波幅突破.*已绑定.*分钟回测/);
 waves[0].querySelector('.runMinute').click();await tick();
 assert.ok(find('#dailyOutput').hidden);
 assert.match(find('#minuteBody').textContent,/扣费收益.*1.10%/);
 assert.match(find('#waveTrade').textContent,/开盘盈利退出.*88/);
 find('#wavePick').selectedIndex=1;find('#wavePick').onchange();
 assert.match(find('#waveTrade').textContent,/上穿/);
 find('#backDaily').click();assert.ok(!find('#dailyOutput').hidden);
 waves[1].querySelector('summary').click();
 assert.match(waves[1].querySelector('p').textContent,/0.7/);
 waves[1].querySelector('.waveBind').click();
 assert.equal(find('#editor [name=rule]').value,'另一波幅');
 find('#close').click();
 waves[0].querySelector('.waveBind').click();await tick();
 assert.ok(find('#closingPlan'));
 w.batchReplay('测试',['sh600000']);await tick();
 assert.equal(find('#boundStep').closest('label').hidden,false);
 assert.equal(find('#boundDays').closest('label').hidden,true);
 find('#boundStep').value='1';find('#startBatch').click();await tick();
 assert.match(find('#batchResult').textContent,/波幅回测.*1 分钟.*6 日/);
 find('#close').click();await tick();
 find('#edit').click();
 assert.equal(find('#editor [name=rule]').value,name);
 find('#editor [name=buyDate]').value='2024-12-24';
 find('#editor').dispatchEvent(new w.Event('submit',{cancelable:true}));await tick();
 assert.equal(stockSaved.buyDate,'2024-12-24');
 find('[data-page=settings]').click();await tick();
 find('#ruleBase').value=name;find('#ruleBase').onchange();find('#copyRule').click();
 find('#waveForm [name=name]').value='自定义';
 find('#waveForm [name=factor]').value='0.7';
 find('#waveForm').dispatchEvent(new w.Event('submit',{cancelable:true}));await tick();
 assert.equal(saved.factor,.7);assert.equal(saved.start,rule.start);
 w.reviewStrategyDraft({name:'AI波幅',rule,executable:true,assumptions:[],missing:[],unsupported:[]},'测试');
 assert.equal(find('#testDraft'),null);find('#editDraft').click();assert.ok(find('#waveForm'));find('#close').click();
 find('[data-page=screen]').click();await tick();
 find('#batchStrategy').value=name;find('#batchStrategy').onchange();
 assert.equal(find('#batchDays').closest('label').hidden,true);
 assert.match(find('#startScreen').textContent,/波幅/);
 find('#startScreen').click();await tick();await tick();
 assert.match(find('#screenState').textContent,/入选 1/);
 assert.match(find('.waveTable').textContent,/已突破/);
 assert.deepEqual(errors,[]);
})().catch(e=>{console.error(e,errors);process.exitCode=1}).finally(()=>w.close());
