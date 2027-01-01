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
