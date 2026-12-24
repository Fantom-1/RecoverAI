"use strict";
const $=id=>document.getElementById(id);
let owner="",project="",execution="",cursor=null,epoch=0;
const el=(tag,text="",className="")=>{const node=document.createElement(tag);node.textContent=text;node.className=className;return node;};
const status=value=>el("span",value,"status "+value);
const button=(text,fn,primary=false)=>{const b=el("button",text,primary?"primary":"");b.type="button";b.onclick=()=>guard(fn);return b;};
function notice(message=""){ $("notice").textContent=message; }
async function guard(fn){try{notice();await fn();}catch(e){notice(e.message);}}
async function api(path,options={}){
 const response=await fetch(path,{...options,headers:{"Authorization":"Bearer "+owner,"Content-Type":"application/json",...options.headers}});
 if(!response.ok){let detail;try{detail=(await response.json()).detail;}catch{}throw new Error(typeof detail==="string"?detail:"Request failed ("+response.status+")");}
 return response.status===204?null:response.json();
}
const enc=encodeURIComponent;
const scope=()=>"?project_id="+enc(project);
const post=(path,body)=>api(path,{method:"POST",body:body===undefined?undefined:JSON.stringify(body)});
function displaySecret(target,title,secret){
 target.replaceChildren(el("p",title),el("pre",secret),button("Hide",()=>target.replaceChildren()));
}
async function projects(){
 const rows=await api("/api/projects");
 $("projects").replaceChildren(new Option("Select a project",""),...rows.map(r=>new Option(r.name,r.id)));
 if(rows.some(r=>r.id===project))$("projects").value=project;
 else if(rows.length){project=rows[0].id;$("projects").value=project;}
 else project="";
 await selectProject();
}
async function selectProject(){
 const seq=++epoch;
 execution="";cursor=null;$("detail").hidden=true;$("empty").hidden=false;$("runs").replaceChildren();
 $("tokenOutput").replaceChildren();$("workerOutput").replaceChildren();$("more").hidden=true;$("issueToken").disabled=!project;
 if(!project)return;
 const result=await api("/api/executions"+scope());
 if(seq!==epoch)return;
 showRuns(result);
}
function showRuns(result){
 cursor=result.next_cursor;$("more").hidden=!cursor;
 for(const id of result.items){const item=el("li");const b=button(id,()=>choose(id));b.dataset.id=id;item.append(b);$("runs").append(item);}
}
async function choose(id){
 $("workerOutput").replaceChildren();execution=id;await loadRun();
}
async function loadRun(){
 if(!execution)return;
 const seq=++epoch, id=execution, suffix=scope();
 const base="/api/executions/"+enc(id);
 const [data,diagnosis,plans]=await Promise.all([api(base+suffix),post(base+"/diagnose"+suffix),api(base+"/recoveries"+suffix)]);
 if(seq!==epoch)return;
 $("empty").hidden=true;$("detail").hidden=false;
 $("runTitle").textContent=id;$("runStatus").replaceWith(Object.assign(status(data.graph.status),{id:"runStatus"}));
 $("count").textContent=data.graph.nodes.length;
 $("integrity").textContent=data.graph.complete?"Complete":"Incomplete";
 $("checkpoint").textContent=data.graph.checkpoints.length?"Available":"Unavailable";
 $("issues").textContent=data.graph.issues.join(" · ");
 const lineage=$("lineage");
 lineage.replaceChildren();
 if(data.lineage?.parent){
   lineage.append(button("Original failed run",()=>choose(data.lineage.parent.execution)));
 }
 $("nodes").replaceChildren();
 for(const n of data.graph.nodes){const li=el("li");const line=el("div","","nodeLine");
 line.append(el("strong",n.node_name),status(n.status));li.append(line,el("small",n.attempt_id,"muted"));
 if(n.depends_on.length)li.append(el("p","From "+n.depends_on.join(", "),"muted"));$("nodes").append(li);}
 if(!data.graph.nodes.length)$("nodes").append(el("li","No node attempts recorded","muted"));
 $("events").replaceChildren(...data.events.map(e=>el("pre",JSON.stringify(e,null,2))));
 $("diagnosis").replaceChildren(el("strong",diagnosis.failure_type),el("p",diagnosis.explanation),
 el("p",diagnosis.suggested_action,"muted"),el("small","Evidence: "+(diagnosis.evidence.join(", ")||"none"),"muted"));
 $("register").hidden=plans.length>0||!data.graph.complete||data.graph.status!=="failed"||!data.graph.checkpoints.length;
 const cp=data.graph.checkpoints.at(-1);
 if(cp){$("thread").value=cp.thread_ref;$("build").value=data.events[0].workflow_version;}
 $("recovery").replaceChildren();
 if(!plans.length)$("recovery").append(el("p","No recovery proposal. Native checkpoint validation is required.","muted"));
 else{
   const plan=await api("/api/recoveries/"+enc(plans[0].id));
   if(seq!==epoch)return;
   $("recovery").append(status(plan.state));
   const dl=el("dl","","evidence");
   for(const [label,value] of Object.entries({"Thread":plan.thread,"Build":plan.build,
     "Checkpoint":plan.evidence?.checkpoint||"Awaiting worker","Pending":plan.evidence?.pending?.join(", ")||"—",
     "Effects":plan.evidence?.effects?.join(", ")||"—"})){dl.append(el("dt",label),el("dd",value));}
   $("recovery").append(dl);
   if(plan.state==="review"&&plan.expires_at*1000>Date.now()){
     const actions=el("div","","actions");
     actions.append(button("Approve recovery",async()=>{
       if(!window.confirm("Approve exactly this read-only recovery plan? The registered worker may then resume."))return;
       await post("/api/recoveries/"+enc(plan.id)+"/approve");await loadRun();
     },true),button("Reject",async()=>{await post("/api/recoveries/"+enc(plan.id)+"/reject");await loadRun();}));
     $("recovery").append(actions);
   }else if(plan.state==="approved"){
     $("recovery").append(el("p","Approved. Waiting for the registered worker to validate and claim.","muted"),
       button("Reject before dispatch",async()=>{await post("/api/recoveries/"+enc(plan.id)+"/reject");await loadRun();}));
   }else if(plan.state==="dispatched")$("recovery").append(el("p","Dispatch recorded. If the worker disappears, reconcile manually. Do not retry.","muted"));
   if(plan.child_execution){
     const trace=plan.child_trace;
     $("recovery").append(el("p",trace?"Child trace: "+trace.status+(trace.complete?" · complete":" · incomplete"):"Child trace not received. Worker verification is shown separately.","muted"));
     if(trace)$("recovery").append(button("Inspect recovered execution",()=>choose(plan.child_execution)));
   }
   $("recovery").append(el("h3","Audit history"));
   for(const entry of plan.audit)$("recovery").append(el("p",new Date(entry.at_ms).toLocaleString()+" · "+entry.state,"muted"));
 }
 document.querySelectorAll("#runs button").forEach(b=>b.classList.toggle("selected",b.dataset.id===id));
}
$("loginForm").onsubmit=async e=>{e.preventDefault();owner=$("key").value.trim();$("key").value="";
 try{await projects();$("login").hidden=true;$("workspace").hidden=false;$("logout").hidden=false;$("loginError").textContent="";}
 catch(err){owner="";$("loginError").textContent=err.message;}};
$("logout").onclick=()=>location.reload();
$("projects").onchange=()=>guard(async()=>{project=$("projects").value;await selectProject();});
$("createProject").onsubmit=e=>{e.preventDefault();guard(async()=>{const row=await post("/api/projects",{name:$("projectName").value,framework:"langgraph"});project=row.id;$("projectName").value="";await projects();});};
$("issueToken").onclick=()=>guard(async()=>{const p=project;const row=await post("/api/projects/"+enc(p)+"/tokens");
 if(p===project)displaySecret($("tokenOutput"),"Ingestion token — copy now. ID "+row.id,row.token);});
$("more").onclick=()=>guard(async()=>{if(!cursor)return;const p=project,result=await api("/api/executions"+scope()+"&cursor="+enc(cursor));if(p===project)showRuns(result);});
$("refresh").onclick=()=>guard(async()=>{const id=execution;await projects();if(id&&project)await choose(id);});
$("register").onsubmit=e=>{e.preventDefault();guard(async()=>{const id=execution,p=project;
 const row=await post("/api/executions/"+enc(id)+"/recovery-proposals"+scope(),{thread:$("thread").value,build:$("build").value});
 if(id===execution&&p===project){displaySecret($("workerOutput"),"Recovery ID "+row.id+" — copy worker token now",row.worker_token);await loadRun();}
 });};
