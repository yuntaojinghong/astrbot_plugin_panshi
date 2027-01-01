const dialog = document.querySelector("dialog");
document.querySelector("#zoom").onclick = () => {
  if (dialog.showModal) dialog.showModal();
  else location.href = "panel.png";
};
document.querySelector("#close").onclick = () => dialog.close();
dialog.onclick = e => { if (e.target === dialog) dialog.close(); };
document.querySelector("#copy").onclick = async e => {
  const code = document.querySelector("code");
  const button = e.currentTarget;
  try {
    await navigator.clipboard.writeText(code.textContent);
    button.textContent = "已复制";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(code);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    button.textContent = "请手动复制";
  }
  setTimeout(() => { button.textContent = "复制地址"; }, 2500);
};
// 保留旧版说明页的章节链接。
if (["#why","#feat","#demo","#config","#flow","#faq","#privacy","#support","#linkage","#center","#ecosystem","#commands","#how"].includes(location.hash))
  location.replace("guide.html" + location.hash);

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
})();
