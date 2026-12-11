const sessionFields=['input','output','promptId','started','ended','states','log','runSettings','phase','verification'];
const textStages=['01 Read','02 Model','03 Review','04 Meaning','05 Save','06 Verify','07 Report'];
const imageStages=['01 Prepare','02 Load models','03 Reconstruct','04 Detect regions','05 Refine','06 Save'];
export const isPdf = filename => /\.pdf$/i.test(filename || '');

export function createTextMode(api) {
  const {state,$,request,persist,notice,log,renderLog,renderGraph,layoutGraph,showTool,followNode,updateButtons,setStatus,finish,syncVerificationGraph,updateGraphProgress,configureInputGraph}=api;
  let polling=false, loadingOutput=null, restoredInput=null, cancelPending=false;
  state.sessions ||= {};
  state.textOptions ||= {model:null,edit_limit:.12};

  function renderDevice() {
    const device=state.running && state.states['text-model']?.device;
    $('deviceName').textContent=device?`Local text engine · ${device}`:'Local text engine';
  }

  function render() {
    if(state.media!=='text')return;
    $('textInputPreview').value=state.input?.text?.slice(0,50000) || '';
    $('textInputName').textContent=state.input?.filename || 'No text file selected';
    $('textInputSize').textContent=state.input ? `${state.input.words} words · ${state.input.characters} characters`:'—';
    $('textUploadHint').hidden=!!state.input;
    $('textInputPreview').hidden=!state.input;
    const pdf=isPdf(state.input?.filename);
    $('workspaceTitle').textContent=pdf?'PDF revision':'Writing review';
    $('workflowName').textContent=pdf?'PDF revision':'Writing review';
    $('workflowDescription').textContent=pdf?'Revise wording → check meaning and layout → score PDF':'Flag passages → check suggestions → save feedback';
    $('textResultLabel').textContent=pdf?'PDF result':'Review file';
    $('downloadText').textContent=pdf?'↓ Download PDF':'↓ Download review';
    const score=$('textDetectorScore');
    score.hidden=true;
    const count=state.output?.flagged_passages;
    $('textOutputTitle').textContent=count===undefined?'Download your feedback':count===0?'No passages flagged':`${count} ${count===1?'passage':'passages'} flagged`;
    const word=state.output?.format==='word-review' || (!state.output && /\.docx$/i.test(state.input?.filename || ''));
    $('textOutputFormat').textContent=word?'Open the .docx and view Review → Show Comments.':
      state.output?.format_note?'Download the plain-text report for this Word file.':'The report includes flagged excerpts and suggestions.';
    $('textOutputName').textContent=state.output?.filename || (state.running?'Reviewing your text':'Waiting for a review');
    $('textOutputSize').textContent=state.output?.format==='word-review'?'Word document':state.output?.format==='text-review'?'Text report':'—';
    if(pdf) {
      const revised=state.output?.revised_passages;
      $('textOutputTitle').textContent=revised===undefined?'Revise the PDF':
        revised===0?(state.output.credentials_removed?'Content Credentials removed':'Original PDF retained'):`${revised} ${revised===1?'passage':'passages'} revised`;
      $('textOutputFormat').textContent=state.output?.format_note || 'Revisions must fit the original lines and pass the meaning check.';
      $('textOutputName').textContent=state.output?.filename || (state.running?'Revising your PDF':'Waiting for a run');
      $('textOutputSize').textContent=state.output?'PDF document':'—';
      if(state.output) {
        const percent=value=>typeof value==='number'?`${(100*value).toFixed(1)}%`:'unavailable';
        score.textContent=`Desklib AI estimate · original ${percent(state.output.source_probability)} · download ${percent(state.output.probability)} · 50% cutoff`;
        score.hidden=false;
      }
    }
    $('downloadText').hidden=!state.output;
    if(state.output){$('downloadText').href=`/api/text/jobs/${state.promptId}/output`;$('downloadText').download=state.output.filename;}
    $('textPreviewNote').hidden=(state.input?.text?.length || state.input?.characters || 0)<=50000;
  }

  function applyWorkspace() {
    const text=state.media==='text';
    $('imageWorkspace').hidden=text;$('textWorkspace').hidden=!text;
    $('settings').hidden=text;$('settingsButton').hidden=text;
    $('textSettings').hidden=!text;
    $('workspaceEyebrow').textContent=text?'TEXT WORKSPACE':'IMAGE WORKSPACE';
    $('graphTitle').textContent='Processing status';
    $('graphEmptyTitle').textContent='No active run';
    $('graphEmptyDescription').textContent='Choose a file and start processing.';
    $('workspaceTitle').textContent=text?'Writing review':'Image reconstruction';
    $('workspaceDescription').textContent='';
    $('workspaceDescription').hidden=true;
    $('locationDescription').textContent=text?'Ollama uses available local hardware for the review.':'The Run image button uses your local engine.';
    $('workflowName').textContent=text?'Writing review':'Image reconstruction';
    $('workflowDescription').textContent=text?'Flag passages → check suggestions → save feedback':'Reconstruction → final image';
    $('engineBanner').hidden=true;
    $('footerProcessing').textContent=text?'Text processing and Desklib scoring run locally':'Image processing runs on this device';
    for(const media of ['image','text']) {
      $(media+'Mode').classList.toggle('selected',media===state.media);
      $(media+'Mode').setAttribute('aria-pressed',String(media===state.media));
    }
    const stages=text?textStages:imageStages;
    document.querySelectorAll('.stages span').forEach((span,index)=>{span.hidden=index>=stages.length;span.textContent=stages[index] || '';span.classList.toggle('active',false);});
    if(text)render();else api.renderImages();
    renderLog();updateButtons();
  }

  async function health() {
    if(state.media!=='text')return;
    const info=await request('/api/text/health');
    if(state.media!=='text')return;
    state.ready=info.ready;state.cpuMode=false;
    $('connectionText').textContent=info.message;$('connectionDot').classList.toggle('ready',info.ready);
    renderDevice();
    const select=$('textModel'), selected=state.textOptions.model || info.default_model;
    if([...select.options].map(option=>option.value).join('|')!==(info.models || []).join('|')) {
      select.replaceChildren();
      for(const model of info.models || []){const option=document.createElement('option');option.value=model;option.textContent=model;select.append(option);}
    }
    select.value=(info.models || []).includes(selected)?selected:info.default_model || '';
    state.textOptions.model=select.value;
    $('textEditLimit').value=100*state.textOptions.edit_limit;
    if(!state.graph) {
      const graph=await request('/api/text/graph');
      if(state.media!=='text')return;
      state.graph=graph;layoutGraph();renderGraph();syncVerificationGraph();
    }
    if(state.input && restoredInput!==state.input.id) {
      restoredInput=state.input.id;
      try {state.input=await request(`/api/text/uploads/${state.input.id}`);render();persist();}
      catch(error){notice(error.message);}
    }
    if(state.promptId && (state.running || (state.output && loadingOutput!==state.promptId))) await poll();
    updateButtons();
  }

  async function switchTo(media) {
    if(state.running || !['text','image'].includes(media) || media===state.media)return;
    state.sessions[state.media]=Object.fromEntries(sessionFields.map(field=>[field,state[field]]));
    const session=state.sessions[media] || {input:null,output:null,promptId:null,started:null,ended:null,states:{},log:[],phase:'generation',verification:null};
    for(const field of sessionFields)state[field]=session[field] ?? (field==='states'?{}:field==='log'?[]:null);
    state.media=media;state.graph=null;state.current=null;state.ready=false;state.cpuMode=false;
    loadingOutput=null;restoredInput=null;
    notice();$('graph').replaceChildren();$('graphEmpty').hidden=true;
    $('overallProgress').style.width='0%';$('elapsed').textContent='00:00';
    applyWorkspace();persist();
    setStatus(state.output ? (media==='text'?'Text complete':'Image complete'):'Ready when you are',state.input?.filename || 'Choose a file to begin');
    await api.health();
  }

  async function upload(file) {
    if(!file || state.running)return;
    if(!/\.(txt|md|text|docx|pdf)$/i.test(file.name))return notice('Choose a .txt, .md, .text, .docx, or .pdf file.');
    const maximum=isPdf(file.name)?25:2;
    if(file.size>maximum*1024**2)return notice(`Choose a file no larger than ${maximum} MB.`);
    notice();setStatus('Reading text file',file.name);
    try {
      const body=new FormData();body.append('file',file);
      const input=await request('/api/text/upload',{method:'POST',body});
      if(state.media!=='text')return;
      state.input=input;state.output=null;state.promptId=null;state.states={};state.log=[];state.verification=null;
      state.started=null;state.ended=null;state.current=null;loadingOutput=null;restoredInput=input.id;
      render();renderGraph();renderLog();updateButtons();
      setStatus('Ready to run',input.filename);log('Text file uploaded',`${input.words} words · ${input.encoding}`);persist();
    } catch(error){notice(error.message);setStatus('Upload failed','Choose a supported text file.');}
  }

  async function run() {
    if(state.running || !state.input || !state.ready)return;
    const edit_limit=Number($('textEditLimit').value)/100, model=$('textModel').value;
    if(!Number.isFinite(edit_limit) || edit_limit<0 || edit_limit>1 || !model)return notice('Select a model and a wording-change limit from 0 to 100%.');
    state.textOptions={model,edit_limit};state.running=true;state.started=Date.now();state.ended=null;
    cancelPending=false;state.current=null;
    state.output=null;state.promptId=null;state.states={};state.log=[];state.verification=null;state.phase='text';
    render();renderGraph();updateButtons();notice();setStatus('Queued','Waiting for the local text engine');persist();
    $('nodeActions').hidden=true;$('toolDetails').hidden=true;
    $('toolTitle').textContent='Waiting for the text engine';$('toolDescription').textContent=isPdf(state.input.filename)?'Preparing to revise the PDF.':'Preparing a review of your text file.';
    try {
      const report=await request('/api/text/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({input_id:state.input.id,model,edit_limit})});
      state.promptId=report.id;persist();if(cancelPending)await stop();else await poll();
    }catch(error){finish('Text processing failed',error.message,true);}
  }

  async function poll() {
    if(polling || state.media!=='text' || !state.promptId)return;
    polling=true;
    const identifier=state.promptId;
    try {
      const report=await request(`/api/text/jobs/${identifier}`);
      if(state.media!=='text' || state.promptId!==identifier)return;
      for(const [id,node]of Object.entries(report.nodes)) {
        if(state.states[id]?.status!==node.status && node.status!=='running')log(`${state.graph?.nodes.find(n=>n.id===id)?.label || id} · ${node.status==='finished'?'done':node.status}`,'Select the node for details.');
        state.states[id]={status:node.status,message:node.message,value:node.details?.value,max:node.details?.max,outcome:node.details?.outcome,device:node.details?.device};
        const description=state.graph?.nodes.find(n=>n.id===id);
        if(description)description.details={...description.details,...node.details};
      }
      state.verification=report.verification || null;
      if(report.verification)syncVerificationGraph();else {renderGraph();updateGraphProgress();}
      if(state.running && report.current) {
        const changed=state.current!==report.current;state.current=report.current;showTool(report.current,true);
        if(changed)followNode(report.current);
        const node=state.graph?.nodes.find(n=>n.id===report.current);
        document.querySelectorAll('.stages span').forEach((span,index)=>span.classList.toggle('active',index===node?.stage));
        setStatus(report.status==='checking'?'Checking text':'Processing text',node?.label || 'Working');
      }
      if(report.output && loadingOutput!==identifier) {
        loadingOutput=identifier;
        state.output=report.output;render();
      }
      if(state.media!=='text' || state.promptId!==identifier)return;
      if(state.running && ['complete','error','cancelled'].includes(report.status)) {
        finish(report.status==='complete'?'Text complete':report.status==='cancelled'?'Run stopped':'Text processing failed',report.message,report.status==='error');
      }
      renderDevice();
      persist();
    } catch(error){if(state.promptId===identifier){loadingOutput=null;notice(error.message);}}
    finally{polling=false;}
  }

  async function stop() {
    if(!state.promptId){cancelPending=true;setStatus('Stopping run','Cancelling the text job as soon as it is queued.');return;}
    await request(`/api/text/jobs/${state.promptId}/cancel`,{method:'POST'});await poll();
  }

  $('imageMode').onclick=()=>switchTo('image').catch(error=>notice(error.message));
  $('textMode').onclick=()=>switchTo('text').catch(error=>notice(error.message));
  $('chooseText').onclick=()=>$('textFileInput').click();
  $('textFileInput').onchange=event=>upload(event.target.files[0]);
  $('textDropZone').ondragover=event=>{event.preventDefault();};
  $('textDropZone').ondrop=event=>{event.preventDefault();upload(event.dataTransfer.files[0]);};
  $('textEditLimit').oninput=()=>{state.textOptions.edit_limit=Number($('textEditLimit').value)/100;persist();};
  $('textModel').onchange=()=>{state.textOptions.model=$('textModel').value;persist();};
  applyWorkspace();
  return {health,render,run,poll,stop,switchTo};
}
