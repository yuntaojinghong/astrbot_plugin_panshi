(() => {
 const scenes = [
  [
    "查看公告",
    "你看得见群公告吗？",
    "本群公告　·　周五八点集合，请带水。",
    "只读群公告。读不到时说明原因，发布接口不会被调用。"
  ],
  [
    "发布公告",
    "请帮我发布群公告：周五八点集合",
    "公告预览　·　周五八点集合",
    "等待管理员本人在同一群用一次性确认码确认。60 秒内未确认，草稿失效。"
  ],
  [
    "讨论公告",
    "你觉得公告该怎么写？",
    "仅讨论写法，不执行群管理操作",
    "即便模型尝试发公告，工具也会核对用户原话和正文。"
  ]
];
 const guide = document.querySelector(".walkthrough");
 const buttons = [...guide.querySelectorAll(".paths button")];
 function change(idx) {
   buttons.forEach((button,j)=>button.setAttribute("aria-pressed",String(j===idx)));
   const [,incoming,outgoing,reason] = scenes[idx];
   guide.querySelector(".incoming").textContent=incoming;
   guide.querySelector(".outgoing").textContent=outgoing;
   guide.querySelector(".reason").textContent=reason;
   if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
     guide.querySelector(".exchange").animate?.([{opacity:.4,transform:"translateY(4px)"},{opacity:1,transform:"none"}],{duration:240});
 }
 buttons.forEach((button,j)=>button.onclick=()=>change(j));
 change(0);
 const cover = document.querySelector(".signal, .hero");
 cover.onpointermove = e => {
   const box=cover.getBoundingClientRect();
   cover.style.setProperty("--drift", ((e.clientX-box.left)/box.width-.5)*18+"px");
 };
 cover.onpointerleave = ()=>cover.style.setProperty("--drift","0px");

 const tour=document.getElementById("tour");
 const guideBtn=document.getElementById("runGuide");
 guideBtn.onclick=()=>{
   tour.hidden=!tour.hidden;
   guideBtn.setAttribute("aria-expanded", String(!tour.hidden));
   guideBtn.textContent=tour.hidden?"试一试　↗":"收起演示　↑";
 };
 const read = selector=>document.querySelector(selector)?.textContent.trim()||"";
 function measure(){
  const n=read("#overview .stat-value"), ready=read("#overview .stat-card:nth-child(2) .stat-value");
  return n&&ready?[ready+" / "+n+" 群可执行管理", Number(n)>Number(ready)?"检查其余群的管理员身份和协议连接。":"公告先预览，确认后才发布。"]:null;
 }
 function refresh(){
   const values=measure();
   if(!values)return;
   document.querySelector("#liveTitle").textContent=values[0];
   document.querySelector("#liveNote").textContent=values[1];
 }
 const host=document.querySelector("#overview");
 if(host)new MutationObserver(refresh).observe(host,{childList:true,subtree:true,characterData:true});
 refresh();
})();
