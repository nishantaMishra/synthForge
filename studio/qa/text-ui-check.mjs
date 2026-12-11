import assert from 'node:assert/strict';
import {createTextMode} from '../static/text-mode.mjs';

function element(){return {children:[],hidden:false,value:'',textContent:'',style:{},classList:{toggle(){}},
  setAttribute(){},append(...children){this.children.push(...children);},replaceChildren(){this.children=[];},
  get options(){return this.children;},click(){}};}
const elements=new Map(), stages=Array.from({length:8},element);
const $=id=>{if(!elements.has(id))elements.set(id,element());return elements.get(id);};
globalThis.document={createElement:element,querySelectorAll:()=>stages};
const image={filename:'original.png'}, imageOutput={filename:'processed.png'};
const state={media:'image',input:image,output:imageOutput,promptId:'image-job',states:{},log:[],started:1,ended:2,
  running:false,phase:'generation',sessions:{},textOptions:{model:null,edit_limit:.12}};
let model, requestCount=0;
const report={id:'text-job',status:'complete',message:'Your text is ready.',current:'verify-report',
  nodes:{'text-save':{status:'finished',details:{}},'verify-desklib':{status:'finished',details:{outcome:'not_detected'}}},
  output:{filename:'source-review.docx',format:'word-review',flagged_passages:1},
  verification:{providers:[{id:'desklib',outcome:'not_detected',message:'Fixture estimate'}]}};
const request=async path=>{
  requestCount++;
  if(path==='/api/text/health')return{ready:true,models:['qwen2.5:7b'],default_model:'qwen2.5:7b',message:'Local text engine ready'};
  if(path==='/api/text/graph')return{nodes:[{id:'text-save',label:'Save text',stage:4,details:{}},{id:'verify-desklib',label:'Check Desklib',stage:5,details:{}},{id:'verify-report',label:'Save report',stage:6,details:{}}],edges:[]};
  if(path==='/api/text/uploads/text-input')return{id:'text-input',filename:'source.docx',text:'Original wording.',words:2,characters:17};
  if(path==='/api/text/jobs/text-job')return report;
  if(path==='/api/text/upload')return{id:'pdf-input',filename:'Source.PDF',text:'Original wording.',words:2,characters:17,pages:1};
  if(path==='/api/text/jobs/pdf-job')return{...report,id:'pdf-job',
    output:{filename:'Source-revised.pdf',format:'pdf-revision',revised_passages:2,source_probability:.65,probability:.25}};
  throw new Error('Unexpected route: '+path);
};
const api={state,$,request,persist(){},notice(){},log(){},renderLog(){},renderGraph(){},layoutGraph(){},showTool(){},followNode(){},updateButtons(){},setStatus(){},syncVerificationGraph(){},updateGraphProgress(){},configureInputGraph(){},renderImages(){},
  finish(title,message){state.running=false;model.render();},async health(){if(state.media==='text')await model.health();}};
model=createTextMode(api);
await model.switchTo('text');
assert.equal($('imageWorkspace').hidden,true);
assert.equal($('textWorkspace').hidden,false);
assert.equal($('textSettings').hidden,false);
assert.equal($('textModel').value,'qwen2.5:7b');
state.input={id:'text-input',filename:'source.docx'};state.promptId='text-job';state.output={filename:'source-review.docx'};
await model.health();
assert.equal($('textInputPreview').value,'Original wording.');
assert.equal($('textOutputTitle').textContent,'1 passage flagged');
assert.equal($('downloadText').href,'/api/text/jobs/text-job/output');
assert.equal($('downloadText').download,'source-review.docx');
assert.match($('textOutputFormat').textContent,/Show Comments/);
assert.equal(state.verification.providers[0].outcome,'not_detected');
const count=requestCount;
await model.health();
assert.equal(requestCount,count+1,'A completed output should not be re-polled every health check');
await model.switchTo('image');
assert.equal(state.input,image);
assert.equal(state.output,imageOutput);
assert.equal(state.promptId,'image-job');
assert.equal($('textWorkspace').hidden,true);
await model.switchTo('text');
assert.equal(state.input.id,'text-input');
state.running=true;
await model.switchTo('image');
assert.equal(state.media,'text','Workspace switching must be locked during a run');
state.running=false;
await $('textFileInput').onchange({target:{files:[new File(['%PDF-'], 'Source.PDF', {type:'application/pdf'})]}});
assert.equal($('textResultLabel').textContent,'PDF result');
assert.equal($('textInputPreview').value,'Original wording.');
state.promptId='pdf-job';
await model.poll();
assert.equal($('downloadText').download,'Source-revised.pdf');
assert.equal($('downloadText').href,'/api/text/jobs/pdf-job/output');
assert.equal($('textOutputTitle').textContent,'2 passages revised');
assert.match($('textDetectorScore').textContent,/original 65\.0% · download 25\.0%/);
state.output={...state.output,filename:'Source-cleaned.pdf',revised_passages:0,credentials_removed:true};
model.render();
assert.equal($('textOutputTitle').textContent,'Content Credentials removed');
assert.equal($('downloadText').download,'Source-cleaned.pdf');
console.log('Text workspace, Word and PDF downloads, restoration, and image-session isolation passed.');
