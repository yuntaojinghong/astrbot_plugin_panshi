/**
 * 磐石 · 配置面板前端逻辑
 *
 * 通过 window.AstrBotPluginPage bridge 与插件后端通信。
 * 主题由 bridge 同步到 <html data-theme="light|dark">，样式表直接消费。
 */

const bridge = window.AstrBotPluginPage;
const PLUGIN = "astrbot_plugin_panshi";

/** 全局状态 */
const state = {
  schema: [],
  groups: [],
  kind: "all",
  modified: false,
  saving: false,
  global: null,
  overview: null,
  meta: {},
  connection: null, // 协议端连接诊断（后端 connection() 的返回）
  connExpanded: false, // 诊断卡是否展开
  selected: null, // 当前选中：{ group_id, ... }
  draft: {}, // 当前编辑中的配置 { 分组: { 字段: 值 } }
  followDefault: true,
  collapsed: {},
  keyword: "",
  // 快速连点群列表时的请求序号：只认最后一次点选的响应，避免切错群
  selectSeq: 0,
  selecting: false,
};

/* ==================================================================
 *  工具
 * ================================================================== */
const $ = (sel) => document.querySelector(sel);

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "html") node.innerHTML = v;
    else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (v !== undefined && v !== null && v !== false) {
      node.setAttribute(k, v === true ? "" : v);
    }
  }
  for (const c of [].concat(children)) {
    if (c == null || c === false) continue;
    node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return node;
}

function toast(text, type = "ok") {
  const box = $("#toast");
  box.textContent = text;
  box.className = `toast show ${type}`;
  clearTimeout(box._timer);
  box._timer = setTimeout(() => {
    box.className = "toast";
  }, 2400);
}

function showError(msg, hints) {
  const box = $("#alertBox");
  box.innerHTML = "";
  if (!msg) return;
  const node = el("div", { class: "alert error" });
  const head = el("div", { class: "alert-head" });
  head.appendChild(el("strong", { text: "出错了：" }));
  head.appendChild(document.createTextNode(msg));
  head.appendChild(
    el("button", {
      class: "btn tiny",
      text: "关闭",
      style: "margin-left:auto",
      onClick: () => (box.innerHTML = ""),
    })
  );
  node.appendChild(head);

  const list = hints || groupErrorHints(msg);
  if (list && list.length) {
    const ul = el("ul", { class: "alert-hints" });
    for (const h of list) ul.appendChild(el("li", { text: h }));
    node.appendChild(ul);
  }
  box.appendChild(node);
}

/** 针对「群列表拉取失败」给出可操作的排查步骤。 */
function groupErrorHints(msg) {
  const text = String(msg || "");
  if (text.includes("未找到平台适配器")) {
    return [
      "打开 AstrBot 控制台 →「平台」页，确认已添加 aiocqhttp 适配器且已启用。",
      "适配器类型需为 aiocqhttp（适用于 NapCat / OneBot v11，反向 WebSocket）。",
      "保存后重启 AstrBot，回到本页面点击「同步」重试。",
    ];
  }
  if (text.includes("尚未与协议端建立连接")) {
    return [
      "NapCat 已启动，但还没连上 AstrBot——两个程序之间是「NapCat 主动连接 AstrBot」。",
      "在 NapCat 的「网络配置」中新增一个「WebSocket 客户端」，URL 填 ws://<AstrBot 地址>:<端口>/ws。",
      "端口取 AstrBot aiocqhttp 适配器配置里的「反向 WebSocket 端口」（默认 6199）。",
      "若设置了 Token，两边必须填一致；NapCat 侧的 Access Token 与 AstrBot 的 ws_reverse_token 要相同。",
      "注意：NapCat 容器/面板内要用宿主机可达的 IP，不能用 127.0.0.1（除非同机同网络命名空间）。",
    ];
  }
  if (text.includes("事件通道")) {
    return [
      "协议端的 WS 连接只上报事件、不能调 API。请把 NapCat 的「WebSocket 客户端」连接方式改为 universal。",
      "如果用的是拆分模式（API 与 EVENT 分开两条连接），请确认两条都启用且地址、Token 一致。",
    ];
  }
  if (text.includes("超时")) {
    return [
      "协议端连接存在但响应慢：可能是 NapCar 负载高或网络抖动，稍等片刻再点「同步」。",
      "若反复出现，请重启 NapCat 并观察其日志中的接口报错。",
    ];
  }
  if (text.includes("无法识别") || text.includes("未能从协议端")) {
    return [
      "协议端返回了异常数据，可在 AstrBot 日志中查看 [磐石] 相关输出定位原因。",
      "确认 NapCat 版本支持 OneBot v11 的 get_group_list 接口。",
    ];
  }
  return [];
}

/* ==================================================================
 *  连接状态（顶栏胶囊 + 诊断卡）
 * ================================================================== */

/** 由连接诊断结果推导顶栏胶囊的视觉状态 */
function connVisual(conn) {
  const s = conn && conn.state;
  if (s === "connected") {
    const n = (conn.self_ids || []).length;
    return {
      cls: "is-ok",
      dot: "ok",
      text: n > 1 ? `已连接 · ${n} 个账号` : "已连接",
    };
  }
  if (s === "event_only") return { cls: "is-warn", dot: "warn", text: "通道异常" };
  if (s === "no_adapter") return { cls: "is-bad", dot: "bad", text: "无适配器" };
  if (s === "no_client") return { cls: "is-bad", dot: "bad", text: "客户端不可用" };
  if (s === "not_connected") return { cls: "is-bad", dot: "bad", text: "未连接" };
  return { cls: "", dot: "pulse", text: "检测中…" };
}

function setOnline(conn) {
  const pill = $("#statusPill");
  const v = connVisual(conn);
  pill.className = `status-pill ${v.cls}`;
  const dot = $("#statusDot");
  dot.className = `dot ${v.dot}`;
  $("#statusText").textContent = v.text;
}

const CONN_STATE_BADGE = {
  connected: { text: "正常", cls: "ok" },
  event_only: { text: "通道异常", cls: "warn" },
  no_adapter: { text: "无适配器", cls: "bad" },
  no_client: { text: "客户端不可用", cls: "bad" },
  not_connected: { text: "未连接", cls: "bad" },
};

/** 渲染连接诊断卡（statusPill 点击展开 / 收起） */
function renderConnection() {
  const box = $("#connBox");
  box.innerHTML = "";
  if (!state.connExpanded) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  const conn = state.connection;
  const s = conn ? conn.state : "unknown";
  const badge = CONN_STATE_BADGE[s] || { text: "检测中", cls: "off" };

  const card = el("div", { class: "conn-card" });
  const head = el("div", { class: "conn-head" }, [
    el("span", { class: "conn-title", text: "协议端连接诊断" }),
    el("span", { class: `conn-badge ${badge.cls}`, text: badge.text }),
    el("button", {
      class: "btn tiny ghost",
      text: "收起",
      onClick: () => {
        state.connExpanded = false;
        renderConnection();
      },
    }),
  ]);
  card.appendChild(head);

  const body = el("div", { class: "conn-body" });

  if (!conn) {
    body.appendChild(
      el("p", { class: "conn-msg", text: "尚未取得连接诊断数据，请先刷新面板。" })
    );
    card.appendChild(body);
    box.appendChild(card);
    return;
  }

  body.appendChild(el("p", { class: "conn-msg", text: conn.message || "—" }));

  // 事实数据条
  const facts = el("div", { class: "conn-facts" });
  facts.appendChild(
    el("span", { class: "fact-chip", text: `适配器 ${conn.adapters ?? 0} 个` })
  );
  facts.appendChild(
    el("span", { class: "fact-chip", text: `客户端 ${conn.clients ?? 0} 个` })
  );
  const ids = conn.self_ids || [];
  if (ids.length) {
    facts.appendChild(
      el("span", { class: "fact-chip ok", text: `在线账号 ${ids.join("、")}` })
    );
  }
  if (conn.event_only) {
    facts.appendChild(el("span", { class: "fact-chip", text: "仅有事件通道" }));
  }
  if (conn.groups_cached) {
    facts.appendChild(
      el("span", { class: "fact-chip", text: `缓存群 ${conn.groups_cached} 个` })
    );
  }
  body.appendChild(facts);

  // 有问题时给出排查步骤
  if (s !== "connected") {
    const hints = groupErrorHints(conn.message || "") || [];
    if (hints.length) {
      const ul = el("ul", { class: "conn-hints" });
      for (const h of hints) ul.appendChild(el("li", { text: h }));
      body.appendChild(ul);
    }
  } else if (conn.last_error) {
    body.appendChild(
      el("p", {
        class: "conn-msg",
        text: `（最近一次拉取群列表的提示：${conn.last_error}）`,
      })
    );
  }

  card.appendChild(body);
  box.appendChild(card);
}

/** 主动重新检测连接状态 */
async function checkConnection() {
  try {
    state.connection = await apiGet("connection");
  } catch {
    state.connection = null;
  }
  setOnline(state.connection);
  renderConnection();
}

/* ==================================================================
 *  API 封装
 * ================================================================== */
async function apiGet(endpoint, params) {
  return bridge.apiGet(endpoint, params || {});
}

async function apiPost(endpoint, body) {
  return bridge.apiPost(endpoint, body || {});
}

/* ==================================================================
 *  数据加载
 * ================================================================== */

/**
 * 某个分组/字段能否按群覆盖。
 *
 * 后端 OVERRIDABLE_GROUPS 允许 basic 整组覆盖，但只放行其中少数字段
 * （super_admins / enable_groups / max_ban_time 属于插件级全局设置）。
 * 这里按后端下发的白名单把那些字段显示为只读，避免「面板能改、后端静默丢弃」
 * 的假开关——用户以为改好了，实际运行时仍是全局值。
 */
function isFieldOverridable(groupKey, fieldKey) {
  const groups = state.meta.overridable_groups;
  if (Array.isArray(groups) && groups.length && !groups.includes(groupKey)) {
    return false;
  }
  const fields = state.meta.overridable_fields;
  if (fields && typeof fields === "object") {
    const allowed = fields[groupKey];
    if (Array.isArray(allowed)) return allowed.includes(fieldKey);
  }
  return true;
}

async function canLeave() {
  if (state.saving || state.selecting) return false;
  if (!state.modified) return true;
  return askConfirm({ title: "还有未保存的修改", message: "离开后会丢失本页修改。", confirmText: "放弃修改", danger: true });
}

async function loadAll(force = false) {
  if (force && !await canLeave()) return;
  if ($("#btnSync").disabled) return;
  $("#btnSync").disabled = true;
  const btn = $("#btnReload");
  btn.disabled = true;
  btn.textContent = "加载中…";
  try {
    const data = await apiGet("bootstrap");
    if (force) state.modified = false;
    state.schema = data.schema || [];
    state.groups = data.groups || [];
    state.global = data.global || null;
    state.meta = data.meta || {};
    state.connection = state.meta.connection || null;
    state.collapsed = {};
    for (const g of state.schema) state.collapsed[g.key] = true;

    // 版本徽标
    const vb = $("#versionBadge");
    if (state.meta.version) {
      vb.textContent = state.meta.version;
      vb.hidden = false;
    }

    if (state.meta.group_cache_error) {
      showError(state.meta.group_cache_error);
    } else {
      showError("");
    }

    setOnline(state.connection);
    if (state.connExpanded) renderConnection();
    await loadOverview();
    renderGroups();

    // 保持当前选择，否则默认选全局
    const keep = state.selected && state.selected.group_id;
    await selectGroup(keep && state.groups.some(g => g.group_id === keep) ? keep : state.meta.default_group_id || "__default__");
  } catch (e) {
    setOnline(null);
    showError(e && e.message ? e.message : String(e));
  } finally {
    $("#btnSync").disabled = false;
    btn.disabled = false;
    btn.innerHTML = '<span class="btn-icon">⟳</span>刷新';
  }
}

async function loadOverview() {
  try {
    state.overview = await apiGet("overview");
  } catch {
    state.overview = null;
  }
  renderOverview();
}

async function refreshGroups() {
  if (state.saving) return;
  const btn = $("#btnSync");
  $("#btnReload").disabled = true;
  btn.disabled = true;
  btn.textContent = "同步中…";
  try {
    const res = await apiPost("groups/refresh");
    if (!Array.isArray(res?.groups)) throw new Error("群列表响应无效，保留上次结果");
    state.groups = res.groups;
    state.meta.group_cache_error = res.error || "";
    if (state.selected && !state.selected.is_default) {
      const fresh = state.groups.find(g => g.group_id === state.selected.group_id);
      Object.assign(state.selected, fresh || {stale:true,bot_role:"unknown"});
      renderContent();
    }
    if (res && res.error) {
      showError(res.error);
      toast("同步未完成，请核对连接和缓存标记", "err");
    } else {
      showError("");
      toast(`已同步 ${state.groups.length} 个群`);
    }
    await loadOverview();
    await checkConnection();
    renderGroups();
  } catch (e) {
    toast("同步失败：" + (e.message || e), "err");
  } finally {
    $("#btnReload").disabled = false;
    btn.disabled = false;
    btn.innerHTML = '<span class="btn-icon">⇵</span>同步';
  }
}

/**
 * QQ 群头像地址。
 *
 * 协议端（NapCat）的 get_group_info 不返回群头像，所以用腾讯公开的群头像接口，
 * 按群号直接取：https://p.qlogo.cn/gh/<群号>/<群号>/100
 *
 * 注意这会向腾讯发起一次请求（等于把群号告诉它）。管理员可在
 * 「基础 → 面板显示群头像」里关掉，关掉后回退成首字图标。
 */
function groupAvatarUrl(groupId) {
  const gid = String(groupId || "").trim();
  if (!/^\d{5,12}$/.test(gid)) return "";
  return `https://p.qlogo.cn/gh/${gid}/${gid}/100`;
}

/**
 * 是否显示群头像。
 *
 * 目前固定开启。头像走的是腾讯公开接口（等于把群号发给它），
 * 如果以后有管理员不希望外链，再加一个配置项在这里读即可——
 * 现在不引入配置项，避免为了一个开关去动插件的配置解析链路。
 */
function showAvatarEnabled() {
  return true;
}

async function selectGroup(groupId) {
  if (state.saving) return;
  if (state.modified && !await canLeave()) return;
  if (!groupId) return;

  // 快速连点时，先发出的请求可能后返回，把后点选的群覆盖掉——
  // 表现为"点了没反应/切错群"。用一个自增序号丢弃过期响应。
  const seq = ++state.selectSeq;
  setSelectionLoading(true);
  try {
    if (groupId === (state.meta.default_group_id || "__default__")) {
      const data = state.global || (await apiGet("global"));
      if (seq !== state.selectSeq) return;
      state.global = data;
      state.selected = {
        group_id: groupId,
        group_name: "全局默认配置",
        is_default: true,
        member_count: 0,
      };
      state.followDefault = false;
      state.draft = deepClone(data.config || {});
    } else {
      const data = await apiGet("group", { group_id: groupId });
      if (seq !== state.selectSeq) return;
      state.selected = data;
      state.followDefault = !!data.follow_default;
      state.draft = deepClone(
        state.followDefault ? data.effective || {} : mergeOverride(data)
      );
    }
    state.modified = false;
    renderOverview();
    renderGroups();
    renderContent();
    if (window.innerWidth < 920 && !state.selected.is_default)
      $("#content").scrollIntoView?.({block:"start"});
  } catch (e) {
    if (seq !== state.selectSeq) return;
    renderContent();
    toast("加载配置失败：" + (e.message || e), "err");
  } finally {
    if (seq === state.selectSeq) setSelectionLoading(false);
  }
}

/** 切换群时的即时反馈：立刻高亮 + 内容区显示加载态，避免"点了没反应"。 */
function setSelectionLoading(loading) {
  state.selecting = !!loading;
  const list = $("#groupList");
  if (list) list.classList.toggle("busy", !!loading);
  if (loading) {
    const box = $("#content");
    if (!box) return;
    box.innerHTML = "";
    box.appendChild(
      el("div", { class: "placeholder" }, [
        el("div", { class: "placeholder-icon spinner" }),
        el("p", { text: "正在加载该群配置…" }),
      ])
    );
  }
}

/** 把「全局 + 群覆盖」合并成可编辑的草稿 */
function mergeOverride(data) {
  const base = deepClone(data.effective || {});
  const override = data.override || {};
  for (const [gkey, gval] of Object.entries(override)) {
    if (gkey === "follow_default") continue;
    if (gval && typeof gval === "object" && !Array.isArray(gval)) {
      base[gkey] = { ...(base[gkey] || {}), ...deepClone(gval) };
    } else {
      base[gkey] = deepClone(gval);
    }
  }
  return base;
}

function deepClone(obj) {
  return JSON.parse(JSON.stringify(obj ?? {}));
}

/**
 * 只保留「用户在本群独立配置里显式改过」的字段，其余不写进 override。
 *
 * 为什么必须这样：override 是「与全局默认的差异」，不是完整配置快照。
 * 若把界面上看到的全部生效值都存进 override，就会把当前全局值固化成该群专属值——
 * 之后管理员再改「全局默认」，这个群不会跟着变，用户会觉得「配置被写死了」。
 */
function buildOverridePayload(effective, globalCfg, followDefault) {
  const payload = { follow_default: !!followDefault };
  for (const gkey of Object.keys(effective || {})) {
    const cur = effective[gkey];
    const base = (globalCfg || {})[gkey];
    if (!cur || typeof cur !== "object" || Array.isArray(cur)) continue;

    const diff = {};
    for (const [fkey, fval] of Object.entries(cur)) {
      const bval = base && typeof base === "object" ? base[fkey] : undefined;
      if (!isSameValue(fval, bval)) diff[fkey] = fval;
    }
    if (Object.keys(diff).length) payload[gkey] = diff;
  }
  return payload;
}

function isSameValue(a, b) {
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((x, i) => String(x) === String(b[i]));
  }
  return a === b;
}

/* ==================================================================
 *  保存
 * ================================================================== */
async function save() {
  if (!state.selected || state.saving || state.selecting) return;
  state.saving = true;
  $("#content").inert = true;
  const btn = document.querySelector(".panel-actions .btn.primary");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "保存中…";
  }
  try {
    if (state.selected.is_default) {
      state.global = await apiPost("global", { config: state.draft });
      toast("全局默认配置已保存");
    } else {
      // 关键 1：必须显式带上 follow_default，否则后端会按默认值 true 处理，
      //   把该群刚保存的独立配置清空、退回跟随全局。
      // 关键 2：只提交「与全局默认不同的字段」，不要把界面上的生效值整组写回去，
      //   否则会把当前全局值固化成该群专属值（表现为「配置被写死」）。
      const payload = {
        group_id: state.selected.group_id,
        config: buildOverridePayload(
          state.draft,
          state.global && state.global.config,
          state.followDefault
        ),
      };
      const data = await apiPost("group", payload);
      state.selected = data;
      state.followDefault = !!data.follow_default;
      state.draft = deepClone(
        state.followDefault ? data.effective || {} : mergeOverride(data)
      );
      toast(state.followDefault ? "已保存（跟随全局默认）" : "该群独立配置已保存");
    }
    state.modified = false;
    updateFlags();
    await loadOverview();
    renderGroups();
    renderContent();
    // 保存成功的动效反馈
    bounceButton(btn);
  } catch (e) {
    toast("保存失败：" + (e.message || e), "err");
    showError(e && e.message ? e.message : String(e));
  } finally {
    state.saving = false;
    $("#content").inert = false;
    if (btn) {
      btn.disabled = false;
      btn.textContent = "保存配置";
    }
  }
}

async function enableOverride() {
  if (!state.selected || state.saving) return;
  state.saving = true;
  try {
    // 刚切换为独立配置时还没有任何差异，只需带上标记；
    // 否则等于把当前全局值原样固化成该群专属值。
    const data = await apiPost("group", {
      group_id: state.selected.group_id,
      config: { follow_default: false },
    });
    state.selected = data;
    state.followDefault = false;
    state.draft = deepClone(mergeOverride(data));
    updateFlags();
    toast("已改为独立配置，可自由修改");
    renderGroups();
    renderContent();
  } catch (e) {
    toast("操作失败：" + (e.message || e), "err");
  } finally {
    state.saving = false;
  }
}

/* ==================================================================
 *  页面内确认框
 * ================================================================== */

/**
 * 自绘确认框，代替原生 ``confirm()``。
 *
 * 为什么不用 confirm()：这个面板跑在 AstrBot 的 iframe 里，宿主若没给
 * ``allow-modals``，``confirm()`` 会被直接拦掉（返回 false 或抛异常）。
 * 而「恢复默认」正是靠 confirm() 兜底的——被拦掉就表现为**点了没反应、
 * 改不回默认配置**，且不报任何错，很难排查。自绘对话框不依赖该权限。
 *
 * @returns {Promise<boolean>} 用户是否确认
 */
function askConfirm({ title, message, confirmText = "确定", danger = false }) {
  return new Promise((resolve) => {
    const overlay = el("div", { class: "modal-overlay" });
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      document.removeEventListener("keydown", onKey);
      overlay.remove();
      resolve(ok);
    };
    const onKey = (e) => {
      if (e.key === "Escape") finish(false);
      if (e.key === "Enter") finish(true);
    };

    const card = el("div", { class: "modal-card" }, [
      el("h3", { class: "modal-title", text: title }),
      el("p", { class: "modal-msg", text: message }),
      el("div", { class: "modal-actions" }, [
        el("button", {
          class: "btn ghost",
          type: "button",
          text: "取消",
          onClick: () => finish(false),
        }),
        el("button", {
          class: danger ? "btn danger" : "btn primary",
          type: "button",
          text: confirmText,
          onClick: () => finish(true),
        }),
      ]),
    ]);
    overlay.appendChild(card);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) finish(false); // 点遮罩取消
    });
    document.addEventListener("keydown", onKey);
    document.body.appendChild(overlay);
    const focusTarget = card.querySelector(".btn.primary, .btn.danger");
    if (focusTarget) focusTarget.focus();
  });
}

async function resetCurrentGroup() {
  if (!state.selected || state.selected.is_default) return;
  const ok = await askConfirm({
    title: "恢复默认配置",
    message:
      `确定要清除「${state.selected.group_name || state.selected.group_id}」的独立配置，` +
      "恢复跟随全局默认吗？该群已单独改过的项会被丢弃。",
    confirmText: "恢复默认",
    danger: true,
  });
  if (!ok || state.saving) return;
  state.saving = true;
  try {
    const data = await apiPost("group/reset", {
      group_id: state.selected.group_id,
    });
    state.selected = data;
    state.followDefault = !!data.follow_default;
    state.draft = deepClone(data.effective || {});
    state.modified = false;
    updateFlags();
    toast("已恢复跟随全局默认");
    renderGroups();
    renderContent();
  } catch (e) {
    toast("重置失败：" + (e.message || e), "err");
  } finally {
    state.saving = false;
  }
}

/* ==================================================================
 *  渲染 — 概览
 * ================================================================== */
function updateFlags() {
  const raw = state.global?.config?.basic?.enable_groups;
  const ids = Array.isArray(raw) ? raw.map(x => String(x).trim()).filter(Boolean)
    : String(raw || "").split(/[,，\s]+/).filter(Boolean);
  for (const g of state.groups) {
    if (raw != null) g.enabled = !ids.length || ids.some(x => x.toLowerCase() === "all" || x === g.group_id);
    if (g.group_id === state.selected?.group_id) g.has_override = !state.followDefault;
  }
}
function managed() {
  return state.groups.filter(g => !g.stale && g.enabled !== false);
}

function renderOverview() {
  const box = $("#overview");
  box.innerHTML = "";
  const stats = state.overview || {};
  const active = managed();
  const items = [
    { label: "已启用群聊", value: active.length, tone: "" },
    { label: "可执行管理", value: active.filter(canManage).length, tone: "tone-ok" },
    { label: "记录用户", value: stats.tracked_users ?? "—", icon: "👥", tone: "tone-ok" },
    { label: "累计警告", value: stats.total_warnings ?? "—", icon: "⚠️", tone: "tone-warn", cls: "warn" },
    { label: "黑名单", value: stats.blocked_users ?? "—", icon: "🚫", tone: "tone-danger", cls: "danger" },
  ];
  // 待人工发放的订单：有就单独占一张卡，点它直接进订单页
  const pendingOrders = Number(stats.pending_orders || 0);
  if (pendingOrders > 0) {
    items.push({
      label: "待发放订单", value: pendingOrders, icon: "📮",
      tone: "tone-warn", cls: "warn", go: "orders",
    });
  }
  for (const it of items) {
    const card = el("div", {
      class: `stat-card ${it.tone || ""}`.trim() + (it.go ? " clickable" : ""),
      title: it.go ? "点开处理待发放的订单" : "",
    }, [
      el("span", { class: "stat-top" }, [

        el("span", { class: "stat-label", text: it.label }),
      ]),
      el("span", {
        class: "stat-value" + (it.cls ? " " + it.cls : ""),
        text: String(it.value ?? 0),
      }),
    ]);
    if (it.go && typeof state.onGoView === "function") {
      card.addEventListener("click", () => state.onGoView(it.go));
    }
    box.appendChild(card);
  }

  // 快捷开关状态条
  const qs = $("#quickStatus");
  qs.innerHTML = "";
  const flips = stats.quick_status || [];
  if ($("#switchTotal")) $("#switchTotal").textContent = flips.length ? flips.filter(f => f.enabled ?? f.on).length + " / " + flips.length + " 已开启" : "暂无数据";
  for (const f of flips) {
    qs.appendChild(
      el("span", { class: `qs-chip ${f.on ? "on" : "off"}` }, [
        el("i", {}),
        document.createTextNode(f.label),
      ])
    );
  }
  qs.style.display = flips.length ? "" : "none";
}

/* ==================================================================
 *  渲染 — 群列表
 * ================================================================== */
function canManage(g) {
  return ["admin", "owner"].includes(g.bot_role);
}

function filteredGroups() {
  const kw = state.keyword.trim().toLowerCase();
  const rows = state.groups.filter(g => {
    if (state.kind === "admin") return !g.stale && g.enabled !== false && canManage(g);
    if (state.kind === "custom") return g.has_override;
    if (state.kind === "off") return !g.enabled;
    return true;
  });
  if (!kw) return rows;
  return rows.filter(
    (g) =>
      (g.group_name || "").toLowerCase().includes(kw) ||
      String(g.group_id).includes(kw)
  );
}

function renderGroups() {
  const list = $("#groupList");
  list.innerHTML = "";
  const defaultId = state.meta.default_group_id || "__default__";
  const countEl = $("#groupCount");
  if (countEl) {
    const matches = filteredGroups().length;
    countEl.textContent = matches === state.groups.length ? matches + " 个群" : matches + " / " + state.groups.length;
  }
  const stale = state.groups.filter(g => g.stale).length;
  if ($("#groupNote")) $("#groupNote").textContent = stale
    ? "其中 " + stale + " 个群仅有缓存，已排除在启用统计外。"
    : "群主和管理员可执行禁言等操作。身份变更后，请点同步。";

  // 全局默认项
  list.appendChild(
    groupItem({
      group_id: defaultId,
      group_name: "全局默认配置",
      sub: managed().filter(g => !g.has_override).length + " 个启用群沿用默认",
      isDefault: true,
      active: state.selected && state.selected.group_id === defaultId,
    })
  );

  const items = filteredGroups();
  if (!items.length) {
    list.appendChild(
      el("li", {
        class: "group-empty",
        text: state.keyword || state.kind !== "all"
          ? "没有匹配的群"
          : state.meta.group_cache_error
            ? "未能获取群列表，请按上方红色提示排查后点「同步」。"
            : "未发现群聊。请确认协议端（NapCat）已连接，然后点上方「同步」。",
      })
    );
    return;
  }

  for (const g of items) {
    const tags = [];
    const rt = g.stale ? { text:"仅缓存", cls:"tag-off" } : roleTag(g.bot_role);
    if (g.accounts?.length > 1) tags.push({text: g.accounts.length + " 个账号", cls:"tag-custom"});
    if (rt) tags.push(rt);
    if (!g.enabled) tags.push({ text: "未启用", cls: "tag-off" });
    else if (g.has_override) tags.push({ text: "独立配置", cls: "tag-custom" });
    list.appendChild(
      groupItem({
        group_id: g.group_id,
        group_name: g.group_name,
        sub: `${g.group_id} · ${g.member_count} 人`,
        tags,
        active: state.selected && state.selected.group_id === g.group_id,
      })
    );
  }
}

/**
 * 机器人在本群的身份徽章。
 *
 * 为什么要显示它：机器人不是管理员时，插件照样能"看"（检测、记警告、扣分），
 * 但所有"动手"的操作（禁言、撤回、踢人、全体禁言、群公告）都会失败。
 * 以前面板上完全没有这个信息，用户只能靠"点了没反应"去猜。
 *
 * 普通成员那档特意用警示色：那是最需要用户立刻知道的状态。
 */
const ROLE_TAGS = {
  owner: { text: "群主", cls: "tag-role-owner", title: "机器人是本群群主" },
  admin: { text: "管理员", cls: "tag-role-admin", title: "机器人是本群管理员，禁言/撤回/踢人等操作可用" },
  member: {
    text: "普通成员",
    cls: "tag-role-member",
    title: "机器人只是普通成员：禁言 / 撤回 / 踢人 / 全体禁言 / 群公告都会失败。建议把它设为管理员。",
  },
  unknown: {
    text: "身份未知",
    cls: "tag-role-unknown",
    title: "还没查到机器人在本群的身份。点上方「同步」重试；若一直未知，说明协议端拿不到成员信息。",
  },
};

function roleTag(role) {
  return ROLE_TAGS[role] || ROLE_TAGS.unknown;
}

/** 面板正文标题里那句「我是 XXX」——选中某个群时一眼看清自己的身份。 */
function roleHint(role) {
  if (role === "owner") return " · 我是群主";
  if (role === "admin") return " · 我是管理员";
  if (role === "member") return " · 我只是普通成员（禁言/撤回/踢人会失败）";
  return " · 我的身份未知";
}

function groupItem({ group_id, group_name, sub, tags = [], isDefault, active }) {
  const subNode = el("span", { class: "group-sub" });
  subNode.appendChild(document.createTextNode(sub || ""));
  for (const t of tags) {
    subNode.appendChild(
      el("span", { class: `tag ${t.cls}`, text: t.text, title: t.title || "" })
    );
  }

  return el(
    "li",
    {
      class: "group-item" + (active ? " active" : ""),
      tabindex: "0", role: "button", "aria-pressed": String(!!active),
      onKeydown: e => { if (["Enter"," "].includes(e.key)) { e.preventDefault(); e.currentTarget.click(); } },
      onClick: () => {
        state.keyword = "";
        const input = $("#search");
        if (input) input.value = "";
        selectGroup(group_id);
      },
    },
    [
      buildAvatar(group_id, group_name, isDefault),
      el("div", { class: "group-meta" }, [
        el("span", { class: "group-name", text: group_name }),
        subNode,
      ]),
    ]
  );
}

/**
 * 群头像：能取到就显示真实群头像，取不到/加载失败就回退成首字图标。
 *
 * 头像走的是外链图片，可能因为网络或权限失败，所以必须挂 onerror 回退，
 * 否则会留一片空白（比首字图标更难看）。
 */
function buildAvatar(groupId, groupName, isDefault) {
  const fallbackText = isDefault ? "默" : (groupName || "?").slice(0, 1);
  const base = "avatar" + (isDefault ? " default" : "");

  const url = isDefault || !showAvatarEnabled() ? "" : groupAvatarUrl(groupId);
  if (!url) {
    return el("span", { class: base, text: fallbackText });
  }

  const img = el("img", {
    class: base + " avatar-img",
    src: url,
    alt: "",
    loading: "lazy",       // 群多时不阻塞首屏
    referrerPolicy: "no-referrer",
  });
  // 加载失败 -> 换成首字图标（把 img 替换掉，避免残留破图）
  img.addEventListener("error", () => {
    const span = el("span", { class: base, text: fallbackText });
    if (img.parentNode) img.parentNode.replaceChild(span, img);
  });
  return img;
}

/* ==================================================================
 *  渲染 — 配置表单
 * ================================================================== */
function renderContent() {
  const box = $("#content");
  box.innerHTML = "";

  if (!state.selected) {
    box.appendChild(
      el("div", { class: "placeholder" }, [
        el("div", { class: "placeholder-icon", text: "🪨" }),
        el("p", { text: "从左侧选择一个群或「全局默认配置」开始编辑。" }),
      ])
    );
    return;
  }

  const readonly = !state.selected.is_default && state.followDefault;
  // 只有「具体某个群」才有按群覆盖的概念；全局默认页不受字段白名单限制。
  const perGroup = !state.selected.is_default;
  const sel = state.selected;

  // 标题区
  const head = el("div", { class: "panel-head" }, [
    el("div", {}, [
      el("h2", { text: sel.group_name }),
      el("p", {
        class: "panel-sub",
        text: sel.is_default
          ? "这里的设置会作为所有群的默认模板"
          : `群号 ${sel.group_id}${sel.member_count ? ` · ${sel.member_count} 人` : ""}`
            + roleHint(sel.bot_role),
      }),
    ]),
  ]);

  const actions = el("div", { class: "panel-actions" });
  if (!sel.is_default && state.followDefault) {
    actions.appendChild(
      el("button", { class: "btn primary", text: "改为独立配置", onClick: enableOverride })
    );
  } else {
    if (!sel.is_default) {
      actions.appendChild(
        el("button", { class: "btn danger-ghost", text: "恢复默认", onClick: resetCurrentGroup })
      );
    }
    if (sel.is_default) {
      actions.appendChild(
        el("button", { class: "btn ghost", text: "导出配置", title: "导出全部配置为 JSON 备份", onClick: exportConfig })
      );
      actions.appendChild(
        el("button", { class: "btn ghost", text: "导入配置", title: "从 JSON 备份恢复全部配置", onClick: importConfig })
      );
    }
    actions.appendChild(
      el("button", {
        class: "btn primary",
        text: "保存配置",
        onClick: save,
      })
    );
  }
  head.appendChild(actions);
  box.appendChild(head);

  const selectedRow = state.groups.find(g => g.group_id === state.selected.group_id);
  if (perGroup && (state.selected.stale || selectedRow?.stale || !selectedRow)) {
    box.append(el("p", {class:"alert info", text:"此群不在本次在线列表中。可编辑留存的配置，同步后再确认身份。"}));
  } else if (perGroup && selectedRow?.accounts?.length) {
    box.append(el("p", {class:"account-row", text:selectedRow.accounts.map(a =>
      (a.self_id || "默认账号") + " · " + (a.stale ? "仅缓存" : roleTag(a.role)?.text || "未知")).join("　/　")}));
  }

  // 跟随默认提示
  if (readonly) {
    box.appendChild(
      el("div", { class: "alert info" }, [
        el("span", {
          html: "该群正在<b>跟随全局默认配置</b>，下面的内容仅供预览、不可编辑。点击右上角「改为独立配置」即可为本群单独设置。",
        }),
      ])
    );
  }

  const finder = el("input", {class: "search config-search", type:"search",
    placeholder:"查找设置，例如「入群」「宵禁」「签到」", "aria-label":"查找设置"});
  const result = el("span", {class:"find-result", "aria-live":"polite"});
  const shortcuts = el("div", {class:"config-quick"});
  const search = word => {
    finder.value = word;
    finder.dispatchEvent(new Event("input"));
    if(window.innerWidth < 920)finder.scrollIntoView?.({block:"center"});
  };
  for (const [text,word] of [["防重复回复","重复回复"],["节日与天气","节日、天气"],["防刷屏","刷屏"],["全部",""]]) {
    shortcuts.append(el("button",{class:"btn",text,onClick:()=>search(word)}));
  }
  if (perGroup) shortcuts.prepend(el("button",{class:"btn",text:"编辑全局设置",
    onClick:()=>selectGroup(state.meta.default_group_id||"__default__")}));
  box.append(finder, shortcuts, result);
  finder.addEventListener("input", () => {
    const word = finder.value.trim().toLowerCase();
    wrap.replaceChildren();
    for (const group of state.schema) {
      const fields = !word || group.key===word || group.title.toLowerCase().includes(word) ? group.fields :
        group.fields.filter(f => [f.title,f.label,f.hint,f.key,f.description].join(" ").toLowerCase().includes(word));
      if (fields.length) wrap.append(renderGroupSection({...group,fields},readonly,perGroup,!!word));
    }
    result.textContent = !wrap.children.length ? "没找到相关设置" : word ?
      "匹配 "+wrap.querySelectorAll(".field").length+" 项" : "";
  });
  // 配置分组
  const wrap = el("div", { class: "groups" });
  for (const group of state.schema) {
    wrap.appendChild(renderGroupSection(group, readonly, perGroup));
  }
  box.appendChild(wrap);
}

function renderGroupSection(group, readonly, perGroup = false, expand = false) {
  const collapsed = !expand && !!state.collapsed[group.key];
  const section = el("section", {
    class: "config-group" + (collapsed ? " collapsed" : ""),
  });

  section.appendChild(
    el("button", {
      class: "group-head",
      onClick: () => {
        if (expand) {
          section.classList.toggle("collapsed");
          section.querySelector(".group-body").hidden=section.classList.contains("collapsed");
          return;
        }
        state.collapsed[group.key] = !state.collapsed[group.key];
        renderContent();
      },
    }, [
      el("span", { class: "group-icon", text: String(state.schema.findIndex(x => x.key === group.key)+1).padStart(2,"0") }),
      el("span", { class: "group-title", text: group.title }),
      el("span", { class: "group-count", text: `${group.fields.length} 项` }),
      el("span", { class: "chevron", text: "›" }),
    ])
  );

  if (collapsed) return section;

  const body = el("div", { class: "group-body" });
  if (group.hint) {
    body.appendChild(el("p", { class: "group-hint", text: group.hint }));
  }

  const fields = el("div", { class: "fields" });
  for (const field of group.fields) {
    fields.appendChild(renderField(group.key, field, readonly, perGroup));
  }
  body.appendChild(fields);
  section.appendChild(body);
  return section;
}

function renderField(groupKey, field, readonly, perGroup = false) {
  const row = el("div", { class: `field field-${field.type}` });

  row.dataset.key = groupKey+"."+field.key;
  // 按群视图下，不能按群覆盖的字段必须是只读的。
  // 否则用户在面板上改了、后端静默丢弃，看起来像保存成功其实没生效。
  // 全局视图（perGroup=false）里这些字段当然可以正常编辑。
  const overridable = !perGroup || isFieldOverridable(groupKey, field.key);
  const fieldDisabled = readonly || !overridable;

  // 标签
  const label = el("label", { class: "field-label" }, [
    el("span", { class: "field-name", text: field.label }),
  ]);
  if (field.hint) {
    label.appendChild(
      el("span", { class: "hint-icon", text: "?", title: field.hint })
    );
  }
  if (!overridable) {
    label.appendChild(
      el("span", {
        class: "field-tail",
        text: "全局",
        title: "该字段属于插件级全局设置，不支持按群独立配置",
      })
    );
  }
  row.appendChild(label);

  const value = getValue(groupKey, field.key);

  // 控件
  if (field.type === "bool") {
    const input = el("input", {
      type: "checkbox",
      checked: value ? "checked" : false,
      disabled: fieldDisabled,
    });
    input.addEventListener("change", () =>
      setValue(groupKey, field.key, input.checked)
    );
    const text = el("span", { class: "switch-text", text: value ? "已开启" : "已关闭" });
    input.addEventListener("change", () => {
      text.textContent = input.checked ? "已开启" : "已关闭";
    });
    row.appendChild(
      el("label", { class: "switch" }, [input, el("span", { class: "slider" }), text])
    );
  } else if (field.type === "int" || field.type === "float") {
    const attrs = {
      class: "input",
      type: "number",
      value: value ?? 0,
      disabled: fieldDisabled,
      step: field.slider ? field.slider.step : 1,
    };
    if (field.slider) {
      attrs.min = field.slider.min;
      attrs.max = field.slider.max;
    }
    const input = el("input", attrs);
    input.addEventListener("input", () =>
      setValue(groupKey, field.key, input.value)
    );
    row.appendChild(input);
    if (field.slider) {
      row.appendChild(
        el("span", {
          class: "field-tail",
          text: `范围 ${field.slider.min} ~ ${field.slider.max}`,
        })
      );
    }
  } else if (field.type === "list") {
    const list = Array.isArray(value) ? value : [];
    const input = el("textarea", {
      class: "input textarea",
      rows: 3,
      disabled: fieldDisabled,
      placeholder: field.key==="welcome_templates"?"每行一条欢迎语":"每行一项，或用逗号分隔",
    });
    input.value = list.join("\n");
    const tail = el("span", { class: "field-tail", text: `共 ${list.length} 项` });
    input.addEventListener("input", () => {
      setValue(groupKey, field.key, input.value);
      const n = parseList(input.value,field.key).length;
      tail.textContent = `共 ${n} 项`;
    });
    row.appendChild(input);
    row.appendChild(tail);
  } else if (field.type === "text") {
    // 多行文本必须用 textarea：<input type="text"> 会在赋值时把换行去掉，
    // 像 escalation_ladder / auto_replies_text 这种「一行一条」的配置
    // 一编辑就会被压成一行，等于把阶梯和自动回复规则弄坏。
    const input = el("textarea", {
      class: "input textarea",
      rows: 4,
      disabled: fieldDisabled,
      placeholder: "每行一条",
    });
    input.value = value ?? "";
    input.addEventListener("input", () =>
      setValue(groupKey, field.key, input.value)
    );
    row.appendChild(input);
  } else if (field.options && field.options.length) {
    const select = el("select", { class: "input", disabled: fieldDisabled });
    for (const opt of field.options) {
      const o = el("option", { value: opt, text: opt });
      if (opt === value) o.selected = true;
      select.appendChild(o);
    }
    select.addEventListener("change", () =>
      setValue(groupKey, field.key, select.value)
    );
    row.appendChild(select);
  } else {
    const input = el("input", {
      class: "input",
      type: "text",
      value: value ?? "",
      disabled: fieldDisabled,
    });
    input.addEventListener("input", () =>
      setValue(groupKey, field.key, input.value)
    );
    row.appendChild(input);
  }

  // 说明文字
  if (field.hint) {
    row.appendChild(el("p", { class: "field-hint", text: field.hint }));
  }
  return row;
}

/* ==================================================================
 *  配置备份：导出 / 导入
 * ================================================================== */
async function exportConfig() {
  try {
    const data = await apiGet("export");
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: "application/json",
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `panshi_config_${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
    toast("配置已导出为 JSON 备份");
  } catch (e) {
    toast("导出失败：" + (e.message || e), "err");
  }
}

function importConfig() {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".json,application/json";
  input.onchange = async () => {
    const file = input.files && input.files[0];
    if (!file) return;
    const ok = await askConfirm({
      title: "导入配置",
      message:
        "导入会覆盖当前的全部配置与各群独立配置，且不可撤销。确定继续吗？",
      confirmText: "导入并覆盖",
      danger: true,
    });
    if (!ok) return;
    try {
      const payload = JSON.parse(await file.text());
      const res = await apiPost("import", payload);
      toast(`配置已导入（恢复 ${res && res.restored_groups ? res.restored_groups : 0} 个群的独立配置）`);
      state.modified = false;
      await loadAll(true);
    } catch (e) {
      toast("导入失败：" + (e.message || e), "err");
    }
  };
  input.click();
}

/* ==================================================================
 *  取值 / 赋值
 * ================================================================== */
function getValue(groupKey, fieldKey) {
  const grp = state.draft[groupKey];
  if (!grp || typeof grp !== "object") return undefined;
  return grp[fieldKey];
}

function setValue(groupKey, fieldKey, raw) {
  if (!state.draft[groupKey] || typeof state.draft[groupKey] !== "object") {
    state.draft[groupKey] = {};
  }
  const field = findField(groupKey, fieldKey);
  let value = raw;
  if (field) {
    if (field.type === "bool") value = !!raw;
    else if (field.type === "int" || field.type === "float") {
      const n = field.type === "float" ? Number(raw) : parseInt(raw, 10);
      value = Number.isNaN(n) ? 0 : n;
    } else if (field.type === "list") value = parseList(raw,fieldKey);
    else value = String(raw ?? "");
  }
  state.draft[groupKey][fieldKey] = value;
  state.modified = true;
}

function findField(groupKey, fieldKey) {
  const group = state.schema.find((g) => g.key === groupKey);
  return group ? group.fields.find((f) => f.key === fieldKey) : null;
}

function parseList(text,key) {
  if (Array.isArray(text)) return text.map((x) => String(x).trim()).filter(Boolean);
  return String(text || "")
    .split(key==="welcome_templates" ? /\r?\n/ : /[\n,，;；]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/* 保存成功时给按钮一个「跳一下」的反馈 */
function bounceButton(btn) {
  if (!btn) return;
  btn.classList.remove("saved");
  // 强制重排，保证连续点击也能重放动画
  void btn.offsetWidth;
  btn.classList.add("saved");
  setTimeout(() => btn.classList.remove("saved"), 600);
}

/* ==================================================================
 *  品牌图标
 * ================================================================== */

/**
 * 把品牌位的「磐」字换成插件图标。
 *
 * 为什么逐个试候选路径：这个页面由 AstrBot 的插件页面服务托管，静态资源路径
 * 与插件目录的对应关系随版本不同（可能是 ./ 也可能是 ../），写死一个路径
 * 在某些版本上就是 404。候选全部失败就保留「磐」字，不留白。
 */
/**
 * 品牌位的图标：直接用内嵌的 svg，不发网络请求。
 *
 * 以前是用 JS 把 src 换成 ./logo.png，线上会 401：
 * AstrBot 的插件页面服务只给 HTML 里**静态写死**的资源地址补 asset_token，
 * 动态换 src 拿不到那个 token，于是被拦。
 * 内嵌成 data URI 之后浏览器根本不用请求，也就没有鉴权问题。
 */
const BRAND_LOGO_SVG = "data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20viewBox%3D%220%200%20128%20128%22%20width%3D%22256%22%20height%3D%22256%22%3E%0A%3Cdefs%3E%3ClinearGradient%20id%3D%22ground%22%20x1%3D%22.22%22%20x2%3D%22.72%22%20y2%3D%221%22%3E%3Cstop%20stop-color%3D%22%234379ed%22%2F%3E%3Cstop%20offset%3D%221%22%20stop-color%3D%22%230e245b%22%2F%3E%3C%2FlinearGradient%3E%3C%2Fdefs%3E%0A%3Crect%20x%3D%221%22%20y%3D%221%22%20width%3D%22126%22%20height%3D%22126%22%20rx%3D%2232%22%20fill%3D%22url%28%23ground%29%22%2F%3E%0A%3Crect%20x%3D%223%22%20y%3D%223%22%20width%3D%22122%22%20height%3D%22122%22%20rx%3D%2230%22%20stroke%3D%22%2386bcff%22%20stroke-opacity%3D%22.35%22%20stroke-width%3D%222%22%20fill%3D%22none%22%2F%3E%0A%3Cg%20transform%3D%22translate%286.4%206.4%29%20scale%28.9%29%22%3E%3Cpath%20fill%3D%22white%22%20d%3D%22m64%2014%2043%2016v32q-3%2034-43%2052Q24%2096%2021%2062V30z%22%2F%3E%0A%3Cpath%20fill%3D%22%232e61d2%22%20d%3D%22m34%2040%2030-12%2030%2012v22Q93%2083%2064%2099%2035%2083%2034%2062Z%22%2F%3E%0A%3Cpath%20fill%3D%22%23a1deff%22%20d%3D%22m34%2071%2020-24%2014%2016%2010-12%2016%2020q-8%2017-30%2028Q42%2086%2034%2071%22%2F%3E%0A%3Cpath%20fill%3D%22%23123882%22%20d%3D%22m43%2082%2023-21%2019%2021-21%2018z%22%2F%3E%0A%3Cpath%20fill%3D%22%23fff%22%20d%3D%22m27%2079%2026-38%2030%2038-29-13Z%22%2F%3E%3Ccircle%20fill%3D%22%23fff%22%20cx%3D%2280%22%20cy%3D%2244%22%20r%3D%226%22%2F%3E%3C%2Fg%3E%3C%2Fsvg%3E";

function loadBrandLogo() {
  const host = $("#brandLogo");
  if (!host) return;
  const img = el("img", {
    class: host.className + " logo-img",
    src: BRAND_LOGO_SVG,
    alt: "磐石",
  });
  if (host.parentNode) host.parentNode.replaceChild(img, host);
}

/* ==================================================================
 *  管理中心：本机插件生态与联动状态
 * ================================================================== */
async function openEcosystem() {
  const overlay = el("div", { class: "modal-overlay" });
  const close = () => {
    document.removeEventListener("keydown", onKey);
    overlay.remove();
  };
  const onKey = (e) => {
    if (e.key === "Escape") close();
  };
  const body = el("div", { class: "eco-body" }, [
    el("p", { class: "modal-msg", text: "正在读取本机插件状态…" }),
  ]);
  const card = el("div", { class: "modal-card eco-card" }, [
    el("h3", { class: "modal-title", text: "管理中心 · 生态" }),
    body,
    el("div", { class: "modal-actions" }, [
      el("button", { class: "btn primary", type: "button", text: "关闭", onClick: close }),
    ]),
  ]);
  overlay.appendChild(card);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) close();
  });
  document.addEventListener("keydown", onKey);
  document.body.appendChild(overlay);

  const stateText = { running: "运行中", disabled: "未启用", missing: "未安装" };
  try {
    const data = await apiGet("ecosystem");
    if (!data || data.available === false || !data.snapshot) {
      body.replaceChildren(
        el("p", { class: "modal-msg", text: (data && data.text) || "管理中心尚未就绪。" })
      );
      return;
    }
    const snap = data.snapshot;
    const counts = snap.counts || {};
    const list = el("div", { class: "eco-list" });
    for (const item of snap.companions || []) {
      const dotClass =
        item.state === "running" ? "dot ok" : item.state === "disabled" ? "dot warn" : "dot";
      list.appendChild(
        el("div", { class: "eco-item" }, [
          el("div", { class: "eco-main" }, [
            el("span", { class: "eco-name", text: item.display || item.name || "" }),
            item.version
              ? el("span", { class: "eco-ver", text: "v" + String(item.version).replace(/^v/, "") })
              : null,
          ]),
          el("span", { class: "eco-state" }, [
            el("i", { class: dotClass }),
            el("span", { text: stateText[item.state] || "未知" }),
          ]),
        ])
      );
    }
    const sig = data.signals || {};
    const curfew = sig.curfew || {};
    const curfewText = curfew.enabled
      ? `宵禁 ${curfew.start || "—"}–${curfew.end || "—"}${sig.curfew_active ? "（生效中）" : "（未到时段）"}`
      : "宵禁未开启";
    const quietCount = Object.keys(sig.quiet_groups || {}).length;
    const foot = el("p", {
      class: "eco-note",
      text:
        `本机插件 ${counts.total ?? 0} 个（启用 ${counts.active ?? 0}）· 其它插件 ${counts.others ?? 0} 个（启用 ${counts.others_active ?? 0}）\n` +
        `联动信号：${curfewText} · 处置后静默群 ${quietCount} 个`,
    });
    const groups = el("div", { class: "eco-note" });
    for (const row of data.curfew_status || []) {
      const hours = row.enabled ? row.start + "–" + row.end : "关闭";
      const quiet = (sig.quiet_groups || {})[row.group];
      const parts = ["群 " + row.group, "宵禁 " + hours, row.result];
      if (row.pending_lift) parts.push("待解禁");
      if (quiet) parts.push(quiet.reason || "处置后静默");
      groups.append(el("p", { text: parts.join(" · ") }));
    }
    body.replaceChildren(list, foot, groups);
  } catch (e) {
    body.replaceChildren(el("p", { class: "modal-msg", text: "读取失败：" + (e.message || e) }));
  }
}

/* ==================================================================
 *  启动
 * ================================================================== */
async function main() {
  loadBrandLogo();

  if (!bridge) {
    showError("未检测到 AstrBot 页面桥接（bridge）。请从 AstrBot 插件详情页打开本面板。");
    setOnline(null);
    return;
  }

  try {
    await bridge.ready();
  } catch {
    /* 桥接未就绪也继续尝试 */
  }

  $("#btnReload").addEventListener("click", () => loadAll(true));
  $("#btnSync").addEventListener("click", refreshGroups);
  $("#filters")?.addEventListener("click", e => {
    if (!e.target.dataset.kind) return;
    state.kind = e.target.dataset.kind;
    for (const b of $("#filters").children) b.setAttribute("aria-pressed", String(b === e.target));
    renderGroups();
  });


  // 商品 / 抽奖：两个独立视图（用户要求分开），各自带「← 返回」
  const openShopView = (which) => async () => {
    const shop = window.PanshiShop;
    if (!shop) {
      showError("商城主页脚本未加载。请刷新页面；若仍然不行，说明插件文件不完整。");
      return;
    }
    if (!await canLeave()) return;
    state.modified = false;
    const content = $("#content");
    // 返回 = 重新加载配置页（会把当前群/全局配置再拉一遍，状态干净）
    const back = () => loadAll(true);
    try {
      if (which === "items") await shop.renderItemsView(content, back);
      else if (which === "orders") await shop.renderOrdersView(content, back);
      else await shop.renderPrizesView(content, back);
    } catch (e) {
      showError(String(e.message || e));
    }
  };
  const btnShop = $("#btnShop");
  if (btnShop) btnShop.addEventListener("click", openShopView("items"));
  const btnLottery = $("#btnLottery");
  if (btnLottery) btnLottery.addEventListener("click", openShopView("prizes"));
  const btnOrders = $("#btnOrders");
  if (btnOrders) btnOrders.addEventListener("click", openShopView("orders"));
  const btnEco = $("#btnEco");
  if (btnEco) btnEco.addEventListener("click", openEcosystem);
  // 概览里的「待发放订单」卡片：点一下直接进订单页
  state.onGoView = (which) => openShopView(which)();
  $("#statusPill").addEventListener("click", () => {
    state.connExpanded = !state.connExpanded;
    if (state.connExpanded) checkConnection();
    else renderConnection();
  });
  $("#search").addEventListener("input", (e) => {
    state.keyword = e.target.value;
    renderGroups();
  });

  await loadAll();

  // 连接状态自动轮询：每 30 秒静默刷新一次（页面可见时才请求）
  setInterval(() => {
    if (document.visibilityState !== "visible") return;
    checkConnection();
  }, 30000);
}

main();
