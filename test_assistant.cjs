// Render the real navigation and dialog with local fixtures. No model calls.
const {JSDOM}=require('jsdom'),fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const dom=new JSDOM(fs.readFileSync('static/index.html','utf8'),{url:'http://stock.test',runScripts:'outside-only'});
const w=dom.window,doc=w.document,find=s=>doc.querySelector(s);
w.HTMLDialogElement.prototype.showModal=function(){this.open=true};
w.HTMLDialogElement.prototype.close=function(){this.open=false};
let sent,enabled=true,failMarket=false;
const scanActions=[];
const scan={begin:'2016-12-15',end:'2026-12-14',effectiveDays:2420,warmup:30,days:'10y',rule:'test',done:1,total:2,failed:0,valid:1,short:0,leaders:[],entries:[],maxDD:100};

const errors=[],calls=[];
let hidden=false;
Object.defineProperty(doc,'hidden',{get:()=>hidden});
w.addEventListener('error',event=>errors.push(event.message));
const dashboard={items:[],account:{rules:{test:{fast:5,slow:10,weight:15,stop:8}},capital:100000},indices:[{symbol:'sh000300',history:[],price:null,day:null,date:'暂无行情'}],sectorDate:'暂无行情',cash:100000,mv:0};
w.fetch=async(path,opts)=>{
 calls.push(path);let data={};
 if(path.startsWith('/api/screen/')){
   const action=path.split('/').pop();scanActions.push(action);
   if(action==='start'){assert.equal(JSON.parse(opts.body).days,'10y');data={...scan,status:'扫描中',active:['测试股票']}}
   if(action==='stop')data={...scan,status:'已停止',canResume:true,savedAt:'12-14 12:30'};
   if(action==='resume')data={...scan,status:'已完成',done:2,failed:1,canRetry:true,issues:[{name:'测试',symbol:'sh600000',reason:'请求超时',kind:'failed'}]};
   if(action==='retry')data={...scan,status:'已完成',done:2,valid:2,canRetry:false};
 }
 if(path==='/api/cache/status')data={groups:{recent:{files:1,bytes:1024,removable:1024},history:{files:1,bytes:2048,removable:0}}};
 if(path==='/api/dashboard')data=dashboard;
 if(path==='/api/settings')data={enabled,model:'test',base:''};
 if(path==='/api/market/history')data=[{date:'2026-12-15',answer:'<img src=x>收盘总结',portfolio:{summary:'集中',notes:{sh600000:'关注均线'}}},{date:'2026-12-14',answer:'昨日回顾'}];
 if(path==='/api/overview'&&failMarket)throw Error('timeout');
 if(path==='/api/overview')data={modelEnabled:enabled,hasHistory:enabled,up:1,down:1,flat:0,at:'2026-01-01',boards:[],sizes:[]};
 if(path==='/api/ask'){sent=JSON.parse(opts.body);data={answer:'success',conversation:'dialog-1'}}
 return {ok:true,json:()=>data}
};
for(const script of ['charts','market','financials','live','app'])vm.runInContext(fs.readFileSync('static/'+script+'.js','utf8'),dom.getInternalVMContext());
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 await tick();
 assert.ok(find('#content').textContent.includes('当前列表为空'));
 assert.equal(find('#refresh'),null);
 assert.ok(find('#retryStocks').hidden);
 w.stockButton({missing:['sh000300']});
 find('#retryStocks').click();find('#retryStocks').click();await tick();
 assert.ok(find('#retryStocks').hidden);
 assert.equal(calls.filter(x=>x==='/api/refresh').length,1);
 assert.ok(!calls.includes('/api/overview'));
 for(const button of doc.querySelectorAll('nav [data-page]')){
   const page=button.dataset.page;
   assert.equal(button.textContent,{stocks:'我的股票',market:'市场行情',screen:'策略选股',settings:'系统设置'}[page]);
   button.click();await tick();
   assert.equal(find('.heading > h1').textContent,button.textContent);
   assert.equal(find('.heading').children.length,2);
   assert.equal(find('.heading > #actions')!==null,true);
   assert.equal(find('#dateline'),null);
   if(page==='market'){
     assert.equal(find('#allRefresh'),null);
     assert.equal(find('#idxRefresh'),null);
     assert.equal(find('#marketInsightButton').textContent,'AI 深度解读');
     assert.ok(!find('#historyClose').hidden);
     find('#historyClose').click();await tick();
     assert.match(find('#closeHistory').textContent,/关注均线/);
     assert.equal(find('#closeHistory img'),null);
     const dates=find('#closeHistory select');dates.selectedIndex=1;dates.onchange();
     assert.match(find('#closeHistory').textContent,/昨日回顾/);find('#close').click();
     const board={name:'测试行业',day:1.25,flow:3.72,up:5,down:1};
     w.drawIndustries({boards:[board],flows:[board],flowTotal:2,flowAt:'2026-12-15T15:00:00'});
     assert.equal(find('#industryDay').textContent,'行业涨跌');
     assert.equal(find('#industryFlow').textContent,'资金流向');
     find('#industryFlow').click();
     assert.match(find('#industryRanks').textContent,/暂不排名/);
     assert.doesNotMatch(find('#industryRanks').textContent,/3.72亿/);
     w.drawIndustries({boards:[board],flows:[board],flowTotal:1,flowAt:'2026-12-15T15:00:00'});
     assert.equal(find('#industryFlow').getAttribute('aria-selected'),'true');
     assert.match(find('#industries').textContent,/3.72亿/);
     assert.match(find('#industryTabs small').textContent,/2026-12-15 15:00/);
     find('#industryFlow').dispatchEvent(new w.KeyboardEvent('keydown',{key:'ArrowLeft'}));
     assert.equal(doc.activeElement,find('#industryDay'));
     assert.equal(find('#industryDay').getAttribute('aria-selected'),'true');
     assert.match(find('#industries').textContent,/1.25%/);
     const before=calls.length;
     failMarket=true;await w.loadOverview();
     const retry=find('#marketSummaryMeta button');
     assert.equal(retry.textContent,'重新获取');
     failMarket=false;retry.click();retry.click();await tick();
     assert.equal(find('#marketSummaryMeta button'),null);
     assert.deepEqual(calls.slice(before),['/api/overview','/api/overview']);
     const ctx=dom.getInternalVMContext();
     vm.runInContext("tradingHours=()=>true;quoteSession=()=> '2026-12-15/morning';overviewPeriod=quoteSession();overviewNext=Date.now()+180000",ctx);
     w.checkOverview();assert.equal(calls.length,before+2);
     hidden=true;vm.runInContext('overviewNext=Date.now()-1',ctx);w.checkOverview();
     assert.equal(calls.length,before+2);
     hidden=false;w.checkOverview();w.checkOverview();await tick();
     assert.deepEqual(calls.slice(before),['/api/overview','/api/overview','/api/overview']);
     assert.ok(!calls.includes('/api/market/insight'));
     assert.ok(find('#indexLiveStatus'));
     assert.ok(find('#idxMinute'));
     assert.match(find('#indexChart').textContent,/日线暂不可用/);
     assert.equal(find('#content').textContent.includes('undefined'),false);
     assert.equal(find('#content').textContent.split('2026-01-01').length,2);
   }
   if(page==='screen'){
     dashboard.indices[0].date='2026-12-15';
     find('#batchDays').value='10y';
     find('#startScreen').click();await tick();
     assert.match(find('#screenState').textContent,/测试股票/);
     assert.match(find('.scanCutoff').textContent,/扫描截至 2026-12-14.*历史结果.*2026-12-15/);
     assert.equal(find('#screenState progress').value,1);
     find('#stopScreen').click();await tick();
     assert.equal(find('#resumeScreen').hidden,false);
     find('#resumeScreen').click();await tick();
     assert.match(find('#screenState').textContent,/请求超时/);
     assert.equal(find('#retryScreen').hidden,false);
     find('#retryScreen').click();await tick();
     assert.equal(find('#retryScreen').hidden,true);
     assert.deepEqual(scanActions,['status','start','stop','resume','retry']);
   }
   if(page==='settings'){assert.equal(find('[data-clear=history]').disabled,true);assert.ok(!find('#modelForm').elements.autoInsight);assert.ok(find('#forceStocks'));assert.ok(find('#checkStocks'));assert.equal(find('#modelForm').elements.holdingInsight.checked,false)}
   if(page==='settings')find('#modelForm').elements.key.value='unsaved';
   find('#ask').click();await tick();
   assert.ok(find('#modal').open&&find('#askform textarea'),page);
   find('#askform textarea').value='test';
   find('#askform button').click();await tick();
   assert.equal(sent.page,page);
   assert.ok(find('#answer').textContent.includes('success'));
   if(page==='settings')assert.deepEqual(sent,{page,question:'test'});
   assert.doesNotMatch(find('#mb').textContent,/已配置|点击提问时核验|本地数据摘要/);
   assert.equal(find('#askform textarea').value,'');
   find('#askform textarea').value='那明天呢？';
   find('#askform button').click();await tick();
   assert.equal(sent.conversation,'dialog-1');
   assert.equal(doc.querySelectorAll('#answer .assistantAnswer').length,2);
   find('#newChat').click();
   assert.equal(find('#answer').textContent,'');
   find('#askform textarea').value='新问题';
   find('#askform button').click();await tick();
   assert.equal(sent.conversation,undefined);
   find('#close').click();
 }
 enabled=false;
 find('[data-page=settings]').click();await tick();
 const f=find('#modelForm').elements;
 f.model.value='draft';
 find('#aiStrategy').click();await tick();
 assert.ok(find('#configureModel')&&!find('#draftSource'));
 assert.match(find('#mb').textContent,/LLM/);
 find('#configureModel').click();
 assert.equal(doc.activeElement,f.model);
 f.key.value='';f.base.value='https://example.org/v1';
 find('#checkModel').click();await tick();
 assert.match(find('#modelMessage').textContent,/密钥/);
 assert.ok(!calls.includes('/api/settings/check'));
 assert.ok(!calls.includes('/api/strategy/draft'));
 find('#ask').click();await tick();
 find('#configureModel').click();
 assert.equal(find('#modelForm').elements.model.value,'draft');
 w.resetInsight();
 find('[data-page=market]').click();await tick();
 assert.equal(find('#marketInsightButton').hidden,false);
 find('#marketInsightButton').click();await tick();
 assert.ok(find('#configureModel'));
 assert.ok(!calls.includes('/api/market/insight'));
 find('#configureModel').click();await tick();
 assert.equal(doc.activeElement,find('#modelForm').elements.model);
 doc.body.style.fontFamily='"Segoe UI", "Microsoft YaHei UI", sans-serif';
 assert.equal(w.chartLabelFont(),'12px '+w.getComputedStyle(doc.body).fontFamily);
 assert.deepEqual(errors,[]);
})().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>w.close());
