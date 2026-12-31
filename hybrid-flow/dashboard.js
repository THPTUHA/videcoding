"use strict";
const $ = s => document.querySelector(s), $$ = s => Array.from(document.querySelectorAll(s));
const token = location.hash.slice(1) || sessionStorage.getItem("session");
if (location.hash) {
  history.replaceState(null, "", "/");
  sessionStorage.setItem("session",token);
}
const paths = {
  sliders:"M3 7h5m4 0h9M3 17h10m4 0h4M8 5h4v4H8zM13 15h4v4h-4z",
  grid:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  folder:"M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z",
  branch:"M6 3v12m0 0a3 3 0 1 1-.1 0M9 17q9 0 9-9m0 0a3 3 0 1 1 .1 0",
  monitor:"M2 4h20v13H2z M12 17v4m-4 0h8", plus:"M5 12h14M12 5v14",
  terminal:"M3 4h18v16H3z M7 9l3 3-3 3m6 0h4", search:"M10 3a7 7 0 1 1-.1 0M15 15l6 6",
  edit:"M14 5 5 14l-1 5 5-1L21 6l-4-4-3 3 4 4M13 21h8",
  chevron:"m6 9 6 6 6-6", arrow:"M3 12h17m-6-6 6 6-6 6",
  shield:"M12 2 3 6v5q0 7 9 11 9-4 9-11V6ZM8 12l3 3 5-6",
  send:"m2 10 20-8-8 20-3-9-9-3M11 13 22 2",clock:"M12 2a10 10 0 1 1-.1 0M12 6v6l4 2",
  pulse:"M2 12h5l3-9 4 18 3-9h5",refresh:"M21 4v6h-6M3 20v-6h6M21 10A9 9 0 0 0 4 7m-1 7a9 9 0 0 0 17 3",
  x:"M6 6l12 12M18 6 6 18", inbox:"M2 13 6 4h12l4 9v7H2zm0 0h6l2 3h4l2-3h6",
  codex:"M3 5h18v14H3ZM7 9l3 3-3 3m6 0h4",
  claude:"M12 2v20M7 3l10 18M3 7l18 10M2 12h20M3 17 21 7M7 21 17 3",
  deepseek:"M2 9q7-2 12 2l6-6v5l3 1-5 3q-5 8-13 1zM8 11h.1"
};
function el(tag,text,cls) {
  const node=document.createElement(tag);
  if (cls) node.className=cls;
  if (text!==undefined) node.textContent=text;
  return node;
}
function icon(name) {
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");
  const p=document.createElementNS(svg.namespaceURI,"path");
  Object.entries({d:paths[name]||paths.terminal,stroke:({claude:"#d07047",deepseek:"#3268df"})[name]||"currentColor",
    fill:"none","stroke-width":1.8,"stroke-linejoin":"round","stroke-linecap":"round"}).forEach(([k,v])=>p.setAttribute(k,v));
  svg.append(p);return svg;
}
$$("[data-i]").forEach(i=>i.append(icon(i.dataset.i)));
let state,provider,selected=[],names=[],kind="review",filter="all",view="home",timer,busy=false,fileRequest=0,seenAlertSeq=0;
const modal=$("#modal"), body=$("#body"), actions=$("#actions"), project=$("#project");
const labels={ready:"Chờ duyệt",approved:"Đã tạo nhánh",rejected:"Đã từ chối",failed:"Test lỗi"};
async function api(path,data={}) {
  const res=await fetch("/api/"+path,{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+token},body:JSON.stringify(data)});
  const obj=await res.json();
  if(!res.ok) throw Error(obj.error||"Không thể xử lý yêu cầu.");
  return obj;
}
function toast(message) {
  clearTimeout(timer);$("#toast").textContent=message;$("#toast").hidden=false;
  timer=setTimeout(()=>$("#toast").hidden=true,4500);
}
function bind(btn,fn) {
  btn.onclick=async()=>{
    if(busy){toast("Đang xử lý thao tác trước. Hãy đợi một chút.");return;}
    busy=true;btn.disabled=true;$("#error").hidden=true;
    try {await fn();}
    catch(err) {
      if(modal.open){$("#error").textContent=err.message;$("#error").hidden=false;}
      else toast(err.message);
    } finally {busy=false;btn.disabled=false;}
  };
  return btn;
}
function button(text,fn,cls="secondary"){return bind(el("button",text,cls),fn);}
function openDialog(title,large=false) {
  $("#modalTitle").textContent=title;modal.classList.toggle("large",large);
  body.replaceChildren();actions.replaceChildren();$("#error").hidden=true;
  if(!modal.open)modal.showModal();
  modal.scrollTop=0;
}
function buttons(text,fn,cls="primary") {
  actions.append(button("Hủy",()=>modal.close(),"plain"),button(text,fn,cls));
}
function field(label,placeholder="",tag="input") {
  const input=el(tag);input.placeholder=placeholder;
  const line=el("label",label);line.append(input);body.append(line);return input;
}
$("#close").onclick=()=>modal.close();
function navigate(page) {
  view=page;
  const pages={home:"Không gian làm việc",projects:"Quản lý dự án",changes:"Duyệt thay đổi"};
  $("#title").textContent=pages[page];
  for(const k of Object.keys(pages)) $("#"+k).hidden=k!==page;
  $$("[data-page]").forEach(b=>b.classList.toggle("active",b.dataset.page===page));
  window.scrollTo(0,0);
}
$$("[data-page]").forEach(b=>b.onclick=()=>navigate(b.dataset.page));
function choice() {return state.projects.find(p=>p.name===project.value);}
function renderSelection() {
  const s=selected.length===1?selected[0]:selected.length?selected.length+" file đã chọn":"Chưa chọn file";
  $("#selection").textContent=s;$("#selection").title=selected.join("\n");
  $("#scopeNote").hidden=kind!=="code"||!!choice()?.coding;
  $("#scopeNote").textContent=choice()?"Bật quyền sửa Python trong mục Dự án.":"Để xem bản sửa mẫu, chọn Thử Git diff.";
  $$("[data-kind]").forEach(b=>b.classList.toggle("selected",b.dataset.kind===kind));
}
async function loadFiles() {
  const id=++fileRequest;
  selected=[];names=[];renderSelection();
  const result=await api("files",{project:project.value});
  if(id!==fileRequest)return;
  names=result.names;if(names.length===1)selected=[names[0]];
  renderSelection();
}
project.onchange=()=>loadFiles().catch(err=>toast(err.message));
$$("[data-kind]").forEach(b=>b.onclick=()=>{kind=b.dataset.kind;renderSelection();});
$("#prompt").oninput=e=>$("#counter").textContent=e.target.value.length+" / 1.200";
function filesDialog() {
  if(!names.length)throw Error("Chưa có danh sách file. Hãy chọn lại dự án.");
  openDialog("Chọn file · "+project.value);
  const set=new Set(selected), search=field("Tìm theo tên","Lọc file…"),total=el("p"), list=el("div");
  list.id="list";body.append(total,list);
  function show(){
    list.replaceChildren();
    const filtered=names.filter(n=>n.toLowerCase().includes(search.value.toLowerCase()));
    total.textContent=set.size+" / 12 file đã chọn · "+filtered.length+" kết quả";
    filtered.slice(0,250).forEach(n=>{
      const line=el("label"),check=el("input");check.type="checkbox";check.checked=set.has(n);
      check.onchange=()=>{
        if(check.checked&&set.size>=12){check.checked=false;return;}
        check.checked?set.add(n):set.delete(n);
        total.textContent=set.size+" / 12 file đã chọn · "+filtered.length+" kết quả";
      };
      line.append(check,el("span",n));list.append(line);
    });
    if(filtered.length>250)list.append(el("p","Nhập tên để lọc thêm file."));
  }
  search.oninput=show;show();search.focus();
  buttons("Áp dụng",()=>{selected=[...set];renderSelection();modal.close();});
}
bind($("#choose"),filesDialog);
function renderModels() {
  const box=$("#models");box.replaceChildren();
  if(!state.models[provider])provider=Object.keys(state.models)[0];
  for(const [key,title] of Object.entries(state.models)){
    const b=button(title,()=>{provider=key;renderModels();},"model"+(key===provider?" selected":""));
    b.setAttribute("aria-pressed",String(key===provider));b.prepend(icon(key));box.append(b);
  }
}
async function done(result,preferred) {
  // Keep the dialog in front until its replacement controls are ready.
  // A refresh error must never invite a second submission of a completed action.
  try {await sync(preferred);}
  finally {modal.close();toast(result.message);}
}
bind($("#preview"),async()=>{
  if(kind==="code"&&!choice()?.coding)throw Error($("#scopeNote").textContent);
  if(!selected.length)return filesDialog();
  const task=$("#prompt").value.trim();
  if(!task){$("#prompt").focus();throw Error("Hãy nhập yêu cầu trước khi tiếp tục.");}
  const x=await api("preview",{project:project.value,files:selected,kind,provider,task});
  confirmTask(x,kind==="code"?"Xác nhận đề xuất sửa":"Xác nhận review");
});
function confirmTask(x,title){
  openDialog(title);
  body.append(el("b",x.project+" · "+x.provider),el("p",x.task),el("pre",x.files.join("\n")),
    el("p",x.size+" byte · #"+x.hash+(x.commit?" · Git "+x.commit:"")));
  let input;
  if(x.live) {
    body.append(el("p","Toàn bộ nội dung các file trên sẽ được gửi cho "+x.provider+". Tác vụ dùng hạn mức AI hôm nay.","warning"));
    input=field("Gõ LIVE để xác nhận gửi","LIVE");
  } else body.append(el("p","Mô phỏng quy trình duyệt và xếp hàng. Không gọi AI, không sửa file."));
  buttons(x.live?"Gửi cho AI":"Chạy mô phỏng",async()=>{
    if(x.live && input.value!=="LIVE")throw Error("Gõ LIVE để xác nhận gửi.");
    const res=await api("submit",{key:x.key,confirm:input?.value});
    await done(res);filter="all";navigate("home");renderTasks();
  });
}
function empty(title,subtitle) {
  const div=el("div",undefined,"empty"),i=el("i");i.append(icon("inbox"));
  div.append(i,el("b",title),el("span",subtitle));return div;
}
function stamp(seconds) {
  return new Date(seconds*1000).toLocaleString("vi-VN",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"});
}
async function taskDialog(t) {
  openDialog(t.kind+" · "+t.project);
  body.append(el("b",t.label+" · "+t.providers),el("p",[t.source,t.id,stamp(t.created),t.stage].filter(Boolean).join(" · ")));
  if(t.result) body.append(el("pre",t.result));
  if(t.state==="waiting"&&t.source==="Mac")
    buttons("Hủy tác vụ",async()=>done(await api("drop",{id:t.id})),"danger");
  if(t.artifact&&t.kind==="Sửa")
    actions.append(button("Xem Git diff",async()=>diffDialog(await api("diff",{id:t.artifact})),"primary"));
  if(t.artifact&&t.kind==="Review"){
    modal.classList.add("large");
    body.append(el("pre",(await api("report",{name:t.artifact})).text));
  }
}
function renderTasks() {
  const active=state.tasks.filter(t=>!t.finished);
  $("#count").textContent=active.length;
  $$("[data-filter]").forEach(b=>b.classList.toggle("selected",b.dataset.filter===filter));
  const box=$("#tasks"),rows=filter==="all"?state.tasks:active;
  box.replaceChildren();
  if(!rows.length)box.append(empty(filter==="all"?"Chưa có tác vụ nào":"Hàng đợi trống",filter==="all"?"Tạo tác vụ đầu tiên để theo dõi tiến độ và xem kết quả tại đây.":"Các tác vụ đang chờ hoặc đang chạy sẽ hiện ở đây."));
  for(const t of rows) {
    const btn=button("",()=>taskDialog(t),"task"),name=el("span",t.project+" · "+t.kind+" · "+t.providers);
    name.append(el("span",t.source+" · "+(t.finished?stamp(t.created):(t.stage||t.label)+" · "+Math.max(0,Math.floor(Date.now()/1000)-t.created)+"s"),"sub"));
    btn.append(name,el("span",t.label,"status "+t.state));box.append(btn);
  }
}
$$("[data-filter]").forEach(b=>b.onclick=()=>{filter=b.dataset.filter;renderTasks();});
function projectNote() {
  if(state.bot==="Đang chạy")body.append(el("p","Thay đổi cấu hình sẽ khởi động lại bot và xóa yêu cầu chưa duyệt.","warning"));
}
bind($("#add"),()=>{
  openDialog("Thêm dự án Git");
  const name=field("Tên dự án","ví dụ, my-app"),root=field("Thư mục gốc Git","/Users/…/my-app");
  const files=field("File được phép review, mỗi dòng một đường dẫn","src/main.py","textarea");
  body.append(el("p","Để trống danh sách để chọn các file nguồn được Git theo dõi trong cả repo. Chỉ thêm dự án đáng tin cậy."));projectNote();
  buttons("Thêm dự án",async()=>{
    const id=name.value.trim();
    await done(await api("add",{name:id,root:root.value.trim(),files:files.value}),id);
  });name.focus();
});
function projectAction(p,act,label) {
  openDialog(label+" · "+p.name);
  body.append(el("pre",p.root),el("p",({remove:"Gỡ đăng ký và giữ nguyên các file trên Mac.",
    enable:"Cho phép tạo bản sửa Python trên Git worktree sau khi duyệt. Test chạy trong Docker, cần chuẩn bị image bằng lệnh code prepare.",
    disable:"Tắt đề xuất sửa Python và giữ quyền review."})[act]));projectNote();
  buttons(label,async()=>done(await api(act,p)),act==="remove"?"danger":"primary");
}
function row(target,title,sub,...controls) {
  const div=el("div",undefined,"row"),info=el("div"),tags=el("div",undefined,"tags");
  info.append(el("b",title),el("span",sub,"sub"));tags.append(...controls);div.append(info,tags);target.append(div);
}
function registry() {
  const box=$("#registry");box.replaceChildren();
  if(!state.projects.length)box.append(empty("Chưa đăng ký dự án","Dùng nút Thêm dự án để chọn repo trên Mac."));
  state.projects.forEach(p=>{
    const label=p.coding?"Tắt sửa Python":"Bật sửa Python";
    row(box,p.name+" · "+p.scope,p.root,
      button("Chọn",async()=>{navigate("home");project.value=p.name;await loadFiles();},"primary"),
      button(label,()=>projectAction(p,p.coding?"disable":"enable",label)),
      button("Gỡ",()=>projectAction(p,"remove","Gỡ dự án"),"danger"));
  });
}
function diffDialog(job) {
  openDialog("Git diff · "+job.project,true);
  body.append(el("b",labels[job.state]+" · "+job.base.slice(0,12)+" · "+job.id));
  if(job.demo)body.append(el("p","Đề xuất mô phỏng, Git và Docker thật. Repo tạm được xóa khi dừng dashboard.","warning"));
  const output=el("pre",undefined,"diff");
  let patch=false;
  job.detail.split("\n").forEach(line=>{
    if(line.startsWith("diff --git "))patch=true;
    output.append(el("span",line||" ",patch?({"+":"insert","-":"delete","@":"hunk"})[line[0]]:""));
  });
  body.append(output);
  function decide(action){
    const approve=action==="approve";
    openDialog(approve?"Tạo nhánh riêng?":"Từ chối bản sửa?");
    body.append(el("p",job.project+" · "+job.base.slice(0,12)),el("pre","hybrid-ai/"+job.id));
    body.append(el("p",approve?"Tạo commit trên nhánh cục bộ, giữ nguyên nhánh hiện tại. Không merge hoặc push.":"Sau khi từ chối, bản sửa này không thể được duyệt."));
    if(job.demo)body.append(el("p","Đây là repo mẫu tạm thời.","warning"));
    buttons(approve?"Tạo nhánh":"Từ chối",async()=>done(await api(action,{id:job.id,base:job.base,digest:job.digest,ticket:job.ticket})),approve?"primary":"danger");
  }
  if(["ready","failed"].includes(job.state))actions.append(button("Từ chối",()=>decide("reject"),"danger"));
  if(job.state==="ready")actions.append(button("Duyệt bản sửa",()=>decide("approve"),"primary"));
}
$$("[data-demo]").forEach(b=>bind(b,async()=>{
  openDialog("Thử Git diff");
  body.append(el("p","Dùng đề xuất mẫu sửa average([]) trong repo Git tạm. Chạy hai test bằng Docker cục bộ. Không gọi AI và không sửa dự án của bạn."));
  buttons("Chạy hai test",async()=>{
    body.append(el("p","Đang chạy test trong Docker…"));
    const result=await api("demo");diffDialog(result);await sync();
  });
}));
async function pullDialog(id){
  const x=await api("pr",{id});
  openDialog("Xem trước PR / MR",true);
  body.append(el("b",x.title),el("pre",x.summary),el("p",x.files.join("\n")));
  if(x.demo){
    body.append(el("p","Repo và địa chỉ mẫu. Không thể đăng bản sửa mẫu.","warning"));
  }else if(x.link){
    body.append(el("b","Đã tạo yêu cầu"),el("pre",x.link));
  }else{
    body.append(el("b","Đăng nháp từ Terminal trên Mac"),
      el("p","Lệnh này yêu cầu xác nhận riêng. Để duyệt thêm qua Telegram, thêm --telegram khi bot riêng đang chạy ở chế độ thật."),
      el("pre",'./hybrid-ai-setup.sh pr publish '+id+' --live'));
  }
  body.append(el("b","Review Git diff"),el("p","Chỉ gửi diff đã duyệt. Báo cáo lưu trên Mac, không đưa lên PR/MR."));
  const ai=el("select");ai.setAttribute("aria-label","AI review Git diff");
  for(const [key,label] of Object.entries(state.models))ai.add(new Option(label,key));
  ai.value=provider;body.append(ai);
  buttons("Xem lại yêu cầu review",async()=>{
    const review=await api("prreview",{id,provider:ai.value,commit:x.commit,digest:x.digest});
    confirmTask(review,"Xác nhận review Git diff");
  });
}
function jobs() {
  const box=$("#jobs"),badge=$("#badge"),count=state.jobs.filter(j=>j.state==="ready").length;
  box.replaceChildren();badge.hidden=!count;badge.textContent=count;
  if(!state.jobs.length)box.append(empty("Chưa có bản sửa","Thử Git diff để kiểm tra luồng duyệt trên repo mẫu."));
  state.jobs.forEach(j=>row(box,j.project+" · "+j.base.slice(0,12),stamp(j.updated)+" · "+j.id,
    el("span",labels[j.state],"status "+j.state),button("Xem diff",async()=>diffDialog(await api("diff",{id:j.id}))),
    ...(j.state==="approved"?[button("PR / MR",()=>pullDialog(j.id),"primary")]:[])));
}
async function sync(preferred){
  const prev=state;
  state=await api("state");$("#offline").hidden=true;$("#connection").textContent="Trên Mac";
  $("#sync").textContent="Cập nhật "+new Date().toLocaleTimeString("vi-VN");
  $("#running").textContent="Đang chạy "+state.workers.active.length+"/"+state.workers.limit;
  if(modal.open && $("#poolInfo"))renderPool();
  $("#remaining").textContent=Math.max(0,state.daily-state.used);
  $("#daily").textContent="/ "+state.daily+" lượt còn lại";
  $("#ticks").replaceChildren(...Array.from({length:5},(_,i)=>el("span","",i<5*(state.daily-state.used)/state.daily?"unused":"")));
  $("#bot").textContent=state.bot;$("#mode").textContent=state.live?"AI thật":"Mô phỏng";
  $("#mode").classList.toggle("live",state.live);
  $("#consent span").textContent=state.live?"Cần xác nhận LIVE trước khi gửi file.":"Mô phỏng không gửi dữ liệu cho AI.";
  if(!prev||JSON.stringify(prev.projects)!==JSON.stringify(state.projects)){
    const old=preferred||project.value;
    project.replaceChildren(...[...state.projects,{name:"sample"}].map(p=>new Option(p.name==="sample"?"sample · Dự án mẫu":p.name,p.name)));
    if([...project.options].some(o=>o.value===old))project.value=old;
    registry();await loadFiles();
  }
  if(!prev)renderModels();
  const seq=Number.isInteger(state.alert_seq)?state.alert_seq:(Array.isArray(state.alerts)?state.alerts.length:0);
  if(Array.isArray(state.alerts)&&seq>seenAlertSeq){
    const count=Math.min(seq-seenAlertSeq,state.alerts.length);
    toast(state.alerts.slice(-count).join(" · "));
    seenAlertSeq=seq;
  }
  renderTasks();jobs();
}
function renderPool(){
  const box=$("#poolInfo"),pool=state.workers;
  box.replaceChildren(el("b",pool.active.length+" tác vụ đang chạy · Giới hạn "+pool.limit));
  for(const slot of pool.active){
    const age=Math.max(0,Math.floor(Date.now()/1000)-slot.since);
    box.append(el("p","#"+slot.number+" · "+slot.source+" · "+slot.kind+" · "+slot.key+" · "+age+"s"));
  }
}
bind($("#workers"),async()=>{
  await sync();
  openDialog("Chạy song song trên Mac");
  let limit=state.workers.limit;
  const info=el("div",undefined,"pool-info");info.id="poolInfo";
  const choices=el("div",undefined,"segments parallel");
  choices.setAttribute("role","group");
  choices.setAttribute("aria-label","Số tác vụ tối đa");
  function choose(n){
    limit=n;
    Array.from(choices.children).forEach((b,i)=>{
      b.classList.toggle("selected",i+1===limit);
      b.setAttribute("aria-pressed",String(i+1===limit));
    });
  }
  for(let i=1;i<=3;i++)choices.append(button(String(i),()=>choose(i),""));
  choose(limit);
  body.append(info,el("label","Số tác vụ tối đa chạy cùng lúc"),choices,
    el("p","Dashboard, Telegram và các lệnh gọi AI thật trong Terminal dùng chung giới hạn này. Hạn mức hiện tại là "+state.daily+" lượt AI mỗi ngày."),
    el("p","Giảm giới hạn sẽ để các tác vụ đang chạy hoàn tất. Hai yêu cầu sửa cùng thư mục Git luôn chạy lần lượt."));
  renderPool();
  buttons("Lưu giới hạn",async()=>{
    await api("workers",{limit});
    await done({message:"Đã đặt giới hạn "+limit+" tác vụ trên Mac."});
  });
});
bind($("#refresh"),sync);
async function refresh(){
  try {if(!busy)await sync();}
  catch(err){$("#offline").hidden=false;$("#offline").textContent=err.message;$("#connection").textContent="Mất kết nối";}
  finally{setTimeout(refresh,3500);}
}
refresh();
