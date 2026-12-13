// Render the real navigation and dialog with local fixtures. No model calls.
const {JSDOM}=require('jsdom'),fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const dom=new JSDOM(fs.readFileSync('static/index.html','utf8'),{url:'http://stock.test',runScripts:'outside-only'});
const w=dom.window,doc=w.document,find=s=>doc.querySelector(s);
w.HTMLDialogElement.prototype.showModal=function(){this.open=true};
w.HTMLDialogElement.prototype.close=function(){this.open=false};
let sent,enabled=true;
const errors=[];
w.addEventListener('error',event=>errors.push(event.message));
const dashboard={items:[],account:{rules:{test:{fast:5,slow:10,weight:15,stop:8}},capital:100000},indices:[{symbol:'sh000300',history:[],price:null,day:null,date:'暂无行情'}],sectorDate:'暂无行情',cash:100000,mv:0};
w.fetch=async(path,opts)=>{
 let data={};
 if(path==='/api/dashboard')data=dashboard;
 if(path==='/api/settings')data={enabled,model:'test',base:''};
 if(path==='/api/overview')data={up:1,down:1,flat:0,at:'2026-01-01',boards:[],sizes:[]};
 if(path==='/api/ask'){sent=JSON.parse(opts.body);data={answer:'success'}}
 return {ok:true,json:()=>data}
};
for(const script of ['charts','market','app'])vm.runInContext(fs.readFileSync('static/'+script+'.js','utf8'),dom.getInternalVMContext());
const tick=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 await tick();
 assert.ok(find('#content').textContent.includes('当前列表为空'));
 for(const button of doc.querySelectorAll('nav [data-page]')){
   const page=button.dataset.page;
   button.click();await tick();
   if(page==='settings')find('#modelForm').elements.key.value='unsaved';
   find('#ask').click();await tick();
   assert.ok(find('#modal').open&&find('#askform textarea'),page);
   find('#askform textarea').value='test';
   find('#askform button').click();await tick();
   assert.equal(sent.page,page);
   assert.ok(find('#answer').textContent.includes('success'));
   if(page==='settings')assert.deepEqual(sent,{page,question:'test'});
   find('#close').click();
 }
 enabled=false;
 find('[data-page=settings]').click();await tick();
 find('#modelForm').elements.model.value='draft';
 find('#ask').click();await tick();
 find('#configureModel').click();
 assert.equal(find('#modelForm').elements.model.value,'draft');
 assert.deepEqual(errors,[]);
})().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>w.close());
