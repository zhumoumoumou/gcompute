"use strict";
const $ = (id) => document.getElementById(id),
  esc = (x) =>
    String(x ?? "").replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
const icons = {
  access: "M12 2L3 6v6c0 5 6 9 9 10 3-1 9-5 9-10V6ZM8 12l3 3 5-6",
  data: "M3 3v18h18M6 15l5-6 4 3 6-8",
  machines: "M17 10a7 7 0 1 1-14 0a7 7 0 1 1 14 0M15 15l6 6",
  costs: "M5 3h14v18l-3-2-4 2-4-2-3 2ZM9 8h6M9 12h6M9 16h2",
  home: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  jobs: "M9 5h12M9 12h12M9 19h12 M3 5h1M3 12h1M3 19h1",
  resources: "M3 4h18v6H3zM3 14h18v6H3zM6 7h2m-2 10h2",
  pools: "M2 7l10-5 10 5-10 5z M2 12l10 5 10-5 M2 17l10 5 10-5",
  credits: "M21 8V6H5a2 2 0 0 1 0-4h13v4M3 4v15a2 2 0 0 0 2 2h16V8H6M21 12h-5a2 2 0 0 0 0 4h5",
  archives: "M3 8V3h18v5zM5 8v13h14V8M10 12h4",
  events: "M3 11a9 9 0 1 1 2 7M3 4v7h6M12 7v6l3 2",
  settings:
    "M9 3l1-1h4l1 3 2 1 3-.5 2 4-2 2v2l2 2-2 4-3-.5-2 1-1 2h-4l-1-2-2-1-3 .5-2-4 2-2v-2l-2-2 2-4 3 .5 2-1z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  activity: "M2 12h5l3-9 4 18 3-9h5",
  cloud: "M7 19h11a4.5 4.5 0 0 0 .1-9A7 7 0 0 0 4.4 9.2 5.2 5.2 0 0 0 7 19z",
  bolt: "M13 2 4 14h7l-1 8 10-13h-8z",
  refresh: "M21 4v6h-6M3 20v-6h6M4 8a9 9 0 0 1 17 2M3 14a9 9 0 0 0 17 2",
  plus: "M12 5v14M5 12h14",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  chev: "M9 6l6 6-6 6",
  x: "M6 6l12 12M18 6 6 18",
  check: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6",
  logout: "M11 3H4v18h7m-1-9h12m-5-5 5 5-5 5",
  chart: "M4 19V9m7 10V4m7 15v-7",
  box: "M12 2 2 7v10l10 5 10-5V7L12 2M2 7l10 5 10-5M12 12v10M7 5l10 5",
  pause: "M8 5v14M16 5v14",
  play: "M6 4v16l14-8z",
  menu: "M3 5h18M3 12h18M3 19h18",
};
const ico = (k) =>
  `<svg class="ico" aria-hidden="true" viewBox="0 0 24 24"><path d="${icons[k]}"/></svg>`;
const pages = {
  home: ["算力概览", "查看任务运行状态与算力使用情况"],
  jobs: ["任务队列", "跟踪执行进度、依赖关系与失败重试"],
  machines: ["机器查询", "查看实际使用记录，按需查询云端实例、机型和配额"],
  resources: ["计算实例", "查看实例占用、租约引用和保护状态"],
  pools: ["资源池", "登记已有的 GCE 实例模板与 Cloud Run 作业"],
  credits: ["额度与用量", "分别管理 Colab 计算单元和 Google Cloud 预算"],
  data: ["原始数据", "核对云端价格、账单、运行指标与同步时间"],
  costs: ["费用归因", "按批次和执行尝试核对预留、估算与实际账单"],
  archives: ["批次归档", "核对每批任务的交付文件与 Drive 回执"],
  events: ["事件日志", "按时间回溯调度决策与执行记录"],
  access: ["访问管理", "管理接入凭据、付费预算与调度权限"],
  settings: ["系统设置", "管理授权、资源限制与调度策略"],
};
const names = { colab: "Colab", run: "Cloud Run", gce: "GCE", demo: "模拟" },
  colors = { colab: "#6956ea", run: "#32b9af", gce: "#5794f8", demo: "#f6b553" };
const statuses = {
  succeeded: ["已完成", "success"],
  failed: ["失败", "bad"],
  queued: ["排队中", "waiting"],
  running: ["运行中", "live"],
  starting: ["启动中", "live"],
  ready: ["就绪", "success"],
  stopping: ["释放中", "waiting"],
  cancelled: ["已取消", ""],
  cancel_pending: ["取消中", "waiting"],
  cancel_unconfirmed: ["待确认", "bad"],
  unknown: ["待对账", "bad"],
  released: ["已释放", ""],
};
const reasons = {
  "pinned resource unavailable": "指定实例当前不可用，不替换或新建",
  "pinned hardware mismatch": "指定实例与本次硬件要求不符",
  "select a connected project": "请先通过 cloud.cmd 授权并选择已连接的项目",
  "invalid cloud location": "请检查区域或可用区名称",
  "conflicting line_id": "账单行编号与已有记录冲突",
  "Cloud disabled": "未开启 GCP 调度",
  "approved pool required": "请选择有效资源池",
  "Cloud budget": "预留预算不足",
  "reservation limit": "超过单次、当日或当月预算",
  "paid concurrency": "达到付费并发上限",
  "paid access denied": "此客户端未获付费授权",
  "client disabled": "客户端无执行权限",
  "paid dispatch stopped": "付费调度已紧急停止",
  "require job <= day <= month": "单次上限不能高于日上限，日上限不能高于月上限",
  "refresh confirmed credit": "请确认可用额度与有效期",
  "Cloud token too short": "请重新连接 Cloud 或缩短时限",
  "connect Google first": "请先授权 Google",
  "CU snapshot stale": "请刷新 Colab 余额",
  "CU reserve": "预留后 CU 不足",
  "set max_cu": "请设置 CU 上限",
  "device cooldown": "设备冷却中",
  dependency: "等待前置任务完成",
  "Colab account limit": "达到 Colab 并发上限",
  "parallel limit": "达到总并行上限",
  "reuse only or creation disabled": "没有匹配的空闲实例，或未允许新建",
  paused: "已暂停调度",
  "pool busy": "资源池仍在使用",
  "Cloud grant expired": "GCP 授权已过期，请运行 Cloud 启动器",
  "background disabled": "未开启候补任务",
  "GCS worker required": "该模板需要 GCS 计算端",
  "exclusive check": "自检期间暂缓派发",
};
const reason = (r) => reasons[r] || r || "—";
const pad = (x) => String(x).padStart(2, "0");
const date = (t, short = false) => {
  if (!t) return "—";
  let d = new Date(t * 1000);
  return (
    (short ? "" : pad(d.getMonth() + 1) + "/" + pad(d.getDate()) + " ") +
    pad(d.getHours()) +
    ":" +
    pad(d.getMinutes()) +
    (short ? "" : ":" + pad(d.getSeconds()))
  );
};
const now = () => Math.floor(Date.now() / 1000);
const duration = (j) => {
  if (!j.started) return "—";
  let t = Math.max(0, (j.ended || now()) - j.started);
  return (
    (t >= 3600 ? Math.floor(t / 3600) + "h " : "") +
    (t >= 60 ? (Math.floor(t / 60) % 60) + "m " : "") +
    (t % 60) +
    "s"
  );
};
const tag = (label, style = "") => `<span class="tag ${style}"><i class="dot"></i>${esc(label)}</span>`;
const badge = (k) => tag(...(statuses[k] || [k]));
const btn = (k, label, id = "", cls = "", icon = "") =>
  `<button type="button" class="${cls}" data-action="${k}" data-id="${esc(id)}">${icon ? ico(icon) : ""}${esc(label)}</button>`;
const link = (k, label, id = "") => btn(k, label, id, "link");
const prime = (k, label, icon) => btn(k, label, "", "primary", icon);
const empty = (t) => `<div class="empty">${ico("box")}${esc(t)}</div>`;
const table = (heads, rows, msg = "暂无记录") =>
  rows.length
    ? `<div class="scroll"><table><thead><tr>${heads.map((h) => "<th>" + h + "</th>").join("")}</tr></thead><tbody>${rows.map((r) => "<tr>" + r.map((x) => "<td>" + x + "</td>").join("") + "</tr>").join("")}</tbody></table></div>`
    : empty(msg);
const panel = (title, body, tail = "", style = "") =>
  `<section class="panel ${style}"><div class="paneltop"><h2>${title}</h2>${tail}</div>${body}</section>`;
const pair = (obj) =>
  `<div class="details">${Object.entries(obj)
    .map(([k, v]) => `<span>${esc(k)}</span><span>${esc(v ?? "—")}</span>`)
    .join("")}</div>`;
const json = (o) => `<pre>${esc(JSON.stringify(o, null, 2))}</pre>`;
const more = (obj, label = "查看原始数据") =>
  `<details><summary>${label}</summary>${json(obj)}</details>`;
const field = (id, label, value = "", type = "text", placeholder = "", cls = "") =>
  `<label class="${cls}">${label}<input id="${id}" type="${type}" value="${esc(value)}" placeholder="${esc(placeholder)}"${type === "number" ? ' step="any" min="0"' : ""}></label>`;
const opts = (values, value) =>
  Object.entries(values)
    .map(([k, t]) => `<option value="${esc(k)}" ${k === value ? "selected" : ""}>${esc(t)}</option>`)
    .join("");
const select = (id, label, values, val = "") =>
  `<label>${label}<select id="${id}">${opts(values, val)}</select></label>`;
const tick = (id, label, v) =>
  `<label class="check"><input type="checkbox" id="${id}" ${v ? "checked" : ""}>${esc(label)}</label>`;
const actions = (...a) => `<div class="actions">${a.join("")}</div>`;
const val = (k) => $(k).value.trim(),
  num = (k) => Number(val(k)),
  bool = (k) => $(k).checked;
const isFinal = (j) => ["cancelled", "failed", "succeeded"].includes(j.state);
const provider = (p) =>
  `<span class="provider" title="${esc(names[p])}"><svg viewBox="0 0 24 20" fill="none">${p === "colab" ? '<path d="M9 6a5 5 0 1 0 0 8" stroke="#ef9227" stroke-width="3"/><circle cx="16" cy="10" r="5" stroke="#fabb27" stroke-width="3"/>' : p === "gce" ? '<path d="M6 1h12l6 9-6 9H6L0 10z" fill="#448af3"/><path stroke="white" d="M8 6h8v8H8zM10 8h4v4h-4z"/>' : p === "run" ? '<path d="M6 1h12l6 9-6 9H6L0 10z" fill="#468afb"/><path d="M7 5l4 5-4 5 11-5z" fill="white"/>' : '<rect x="2" y="2" width="20" height="16" rx="4" fill="#919ab3"/><path d="m7 7 3 3-3 3m5 0h5" stroke="white" stroke-width="1.5"/>'}</svg>${esc(names[p])}</span>`;
let s,
  route = "home",
  poller,
  hours = 1,
  page = 0,
  filter = "",
  kind = "",
  query = "",
  toastTimer,
  refreshing = false;
function toast(message) {
  clearTimeout(toastTimer);
  $("notice").textContent = message;
  $("notice").hidden = false;
  toastTimer = setTimeout(() => ($("notice").hidden = true), 4600);
}
function modal(title, html) {
  $("modalTitle").textContent = title;
  $("detail").innerHTML = '<p id="err" hidden class="warning"></p>' + html;
  if (!$("modal").open) $("modal").showModal();
  $("modal").scrollTop = 0;
}
const dismiss = () => $("modal").close();
function failure(e) {
  let msg = reason(e.message);
  if ($("modal").open && $("err")) {
    $("err").textContent = msg;
    $("err").hidden = false;
  } else toast(msg);
}
async function api(path, obj = {}) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-GC": "1" },
    body: JSON.stringify(obj),
  });
  if (res.status === 403) {
    clearInterval(poller);
    dismiss();
    $("shell").hidden = true;
    $("gate").hidden = false;
    await showSignin();
    const err = Error("会话已失效");
    err.signIn = true;
    throw err;
  }
  const v = await res.json();
  if (!res.ok) throw Error(v.error || "操作失败");
  return v;
}
async function act(k, o = {}, message = "操作已完成") {
  const v = await api("/api/" + k, o);
  dismiss();
  await refresh(true);
  toast(message);
  return v;
}
function lines() {
  return (
    '<svg class="art" viewBox="0 0 130 140" preserveAspectRatio="none">' +
    Array.from(
      { length: 21 },
      (_, i) =>
        `<path d="M${5 + i * 4} 148 C ${30 + i * 4} ${91 - i * 2} ${110 + i * 3} ${139 - i * 5} 141 ${11 + i * 5}" stroke="white" stroke-width=".8" stroke-opacity=".43" fill="none"/>`,
    ).join("") +
    Array.from(
      { length: 14 },
      (_, i) =>
        `<path d="M${32 + i * 8} -7 Q ${155 - i} ${30 + i * 5} 139 ${90 + i * 4}" stroke="white" stroke-width=".75" stroke-opacity=".21" fill="none"/>`,
    ).join("") +
    "</svg>"
  );
}
function stat(icon, label, value, unit, hint, tone, tint, hot = false) {
  return `<div class="stat ${hot ? "hot" : ""}" style="--tone:${tone};--tint:${tint}">${hot ? lines() : ""}<div class="kname"><span class="square">${ico(icon)}</span>${label}</div><div class="num">${value}<em>${unit}</em></div><div class="desc">${hint}</div></div>`;
}
function availableUSD() {
  if (!s.budget) return s.credits.usd?.balance;
  return Math.max(0, Math.min(s.budget.day - s.reserved.day, s.budget.month - s.reserved.month));
}
function stats() {
  const cu = s.credits.cu,
    usd = s.credits.usd,
    active = s.jobs.filter((j) => !isFinal(j) && j.state !== "queued").length,
    queue = s.jobs.filter((j) => j.state === "queued").length,
    success = s.jobs.filter((j) => j.state === "succeeded").length;
  const done = s.jobs.filter((j) => ["succeeded", "failed"].includes(j.state)).length;
  const stale = cu && now() - cu.at > 150;
  return `<div class="stats">${stat("bolt", "Colab 余额", cu ? cu.balance.toFixed(2) : "—", "CU", cu ? (stale ? "上次读取 " + date(cu.at, true) + " · 待刷新" : cu.rate.toFixed(2) + " CU / 小时") : "等待授权", "#fff", "#fff", true)}
 ${stat("credits", "Cloud 可用预算", availableUSD() != null ? "$" + availableUSD().toFixed(2) : "—", "USD", s.budget ? (s.halt_paid ? "已紧急停止" : "今日已预留 " + rate(s.reserved.day) + " · UTC") : usd ? (now() > usd.expires || now() - usd.at > 3600 ? "需重新确认" : "已扣除预留金额") : "尚未登记预算", "#327ae6", "#eaf3ff")}
 ${stat("activity", "运行中任务", active, "项", "排队中 <strong>" + queue + "</strong> 项", "#119f8f", "#dff7f3")}
 ${stat("check", "已完成任务", success, "项", done ? "成功率 <strong>" + ((success / done) * 100).toFixed(1) + "%</strong>" : "暂无已结束任务", "#7754e5", "#f0eaff")}</div>`;
}

function charts() {
  let offset = 0;
  const count = Object.keys(names).map((k) => [k, s.jobs.filter((j) => j.provider === k).length]);
  const rings = count
    .map(([k, n]) => {
      if (!n) return "";
      const angle = (n / s.jobs.length) * 100;
      const seg = `<circle cx="70" cy="70" r="58" fill="none" stroke="${colors[k]}" stroke-width="17" pathLength="100" stroke-dasharray="${Math.max(0.1, angle - (angle === 100 ? 0 : 1))} 100" stroke-dashoffset="${-offset}" transform="rotate(-90 70 70)"><title>${names[k]} ${n}</title></circle>`;
      offset += angle;
      return seg;
    })
    .join("");
  const donut = `<div class="ringbox"><div class="ring"><svg viewBox="0 0 140 140"><circle cx="70" cy="70" r="58" fill="none" stroke="#f2f4fa" stroke-width="17"/>${rings}</svg><div class="center"><b>${s.jobs.length}</b><small>任务总数</small></div></div><div class="key">${count.map(([k, n]) => `<div><i class="dot" style="color:${colors[k]}"></i>${names[k]} <b>${n}</b></div>`).join("")}</div></div>`;
  const dropdown = `<select id="range" aria-label="趋势时间范围">${opts({ 1: "最近活跃 1 小时", 6: "最近活跃 6 小时", 24: "最近活跃 24 小时" }, String(hours))}</select>`;
  const legend = `<div class="legend"><span><i class="dot" style="color:#6756ea"></i>任务耗时（秒）</span><small id="window"></small></div><div class="plot" id="plot"></div>`;
  return `<div class="charts">${panel("运行趋势", legend, dropdown)}${panel("任务分布", donut, "<small>按执行端</small>")}</div>`;
}
function draw() {
  const el = $("plot");
  if (!el) return;
  const tasks = s.jobs.flatMap((j) => [...j.history, j]).filter((j) => j.started);
  if (!tasks.length) {
    el.innerHTML = empty("提交任务后显示运行趋势");
    return;
  }
  const N = 18,
    step = (hours * 3600) / N,
    to = Math.ceil(Math.max(...tasks.map((j) => j.ended || now())) / 60) * 60,
    from = to - N * step;
  $("window").textContent = "截至 " + date(to).slice(0, -3);
  const points = Array.from({ length: N }, (_, i) =>
    tasks.reduce(
      (sum, j) =>
        sum +
        Math.max(
          0,
          Math.min(j.ended || now(), from + (i + 1) * step) - Math.max(j.started, from + i * step),
        ),
      0,
    ),
  );
  const W = el.clientWidth,
    H = el.clientHeight,
    dx = (W - 62) / (N - 1),
    base = H - 25,
    peak = Math.max(4, Math.ceil(Math.max(...points) / 20) * 20);
  const x = (i) => 31 + i * dx,
    y = (v) => base - ((base - 10) * v) / peak;
  const line = points
    .map((v, i) =>
      i
        ? `C ${x(i - 0.52)} ${y(points[i - 1])} ${x(i - 0.48)} ${y(v)} ${x(i)} ${y(v)}`
        : `M ${x(0)} ${y(v)}`,
    )
    .join(" ");
  const timeline = (W < 500 ? [0, 6, 12, 17] : [0, 3, 6, 9, 12, 15, 17])
    .map(
      (i) =>
        `<text x="${x(i)}" y="${H - 3}" text-anchor="middle">${date(from + (i + 1) * step, true)}</text>`,
    )
    .join("");
  const grid = Array.from(
    { length: 5 },
    (_, i) =>
      `<line x1="31" x2="${W - 31}" y1="${y((i * peak) / 4)}" y2="${y((i * peak) / 4)}" stroke="#e7eaf2" stroke-dasharray="4 4"/><text x="22" y="${y((i * peak) / 4) + 4}" text-anchor="end">${(i * peak) / 4}</text>`,
  ).join("");
  el.innerHTML = `<svg role="img" aria-label="各时间段运行秒数 ${points.join(" ")}"><defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#8071fb" stop-opacity=".32"/><stop offset="100%" stop-color="#8772fe" stop-opacity=".015"/></linearGradient></defs>${grid}${timeline}<path d="${line} L${W - 31} ${base} L31 ${base}Z" fill="url(#area)"/><path d="${line}" fill="none" stroke="#6654ea" stroke-width="2.7" stroke-linejoin="round" stroke-linecap="round"/><g id="cursor"></g></svg><div class="tip" hidden></div>`;
  el.onpointermove = (e) => {
    let i = Math.max(
        0,
        Math.min(N - 1, Math.round((e.clientX - el.getBoundingClientRect().left - 31) / dx)),
      ),
      px = x(i),
      py = y(points[i]);
    $("cursor").innerHTML =
      `<path d="M${px} ${base}V${py}" stroke="#8071fb" stroke-dasharray="3 3"/><circle cx="${px}" cy="${py}" r="4.5" fill="#6654ea" stroke="#fff" stroke-width="2"/>`;
    const t = el.querySelector(".tip");
    t.hidden = false;
    t.style.left = Math.max(74, Math.min(W - 74, px)) + "px";
    t.style.top = py - 9 + "px";
    t.textContent =
      date(from + i * step, true) + " – " + date(from + (i + 1) * step, true) + " · " + points[i] + " s";
  };
  el.onpointerleave = () => {
    $("cursor").innerHTML = "";
    el.querySelector(".tip").hidden = true;
  };
}
function jobTable(home) {
  const list = home
    ? s.jobs.slice(0, 6)
    : s.jobs.filter(
        (j) =>
          (!kind || j.provider === kind) &&
          (!filter || j.state === filter) &&
          [j.key, j.batch, j.id, j.template].join(" ").toLowerCase().includes(query.toLowerCase()),
      );
  const size = 10,
    pages = Math.max(1, Math.ceil(list.length / size));
  if (!home) page = Math.min(pages - 1, page);
  const jobs = home ? list : list.slice(page * size, (page + 1) * size);
  return (
    table(
      ["任务 / 批次", "执行端", "状态", "耗时", "提交时间", "操作"],
      jobs.map((j) => [
        `<span class="name" title="${esc(j.key)}">${esc(j.key)}</span><small>${esc(j.batch)}</small>`,
        provider(j.provider),
        badge(j.state),
        duration(j),
        date(j.created),
        link("job", "详情", j.id),
      ]),
      "没有符合条件的任务",
    ) +
    (home
      ? ""
      : `<div class="pager"><small>共 ${list.length} 项</small>${page ? link("prev", "上一页") : ""}${page + 1} / ${pages}${page < pages - 1 ? link("next", "下一页") : ""}</div>`)
  );
}
const labels = {
  paused: "暂停调度",
  allow_create: "允许新建计算资源",
  cloud_enabled: "允许 GCP 调度",
  allow_background: "启用候补队列",
  max_parallel: "任务并行上限",
  max_colab: "Colab 实例上限",
  idle_seconds: "空闲释放时间（秒）",
  reserve_cu: "预留 CU",
  background_floor: "候补任务保留 CU",
};
let machineView = "used",
  machineData = [],
  machineOffset = 0,
  billPreview = null,
  reportData = null;
const views = {
  used: "使用记录",
  live: "实时实例",
  pools: "已登记池",
  types: "GCE 机型",
  accelerators: "加速器",
  zones: "可用区",
  quotas: "区域配额",
  reference: "价格参考",
};
const rate = (x) => (x == null ? "—" : "$" + Number(x).toFixed(6).replace(/0+$/, "").replace(/\.$/, ""));
const safeNum = (x) => (x == null ? "—" : esc(x));
function directory() {
  const v = machineView;
  return `<section class="panel datapanel directory"><div class="filters switches">${Object.entries(views)
    .map(([k, t]) => btn("machineView", t, k, k === v ? "selected" : "link"))
    .join("")}</div>
 <div class="filters">${v === "used" ? select("mProvider", "执行端", { "": "全部真实记录", ...names }) + select("mState", "调度记录", { "": "全部状态", ready: "就绪", starting: "启动中", released: "已释放", unknown: "待确认", stopping: "释放中" }) : v === "live" ? select("mProvider", "执行端", { colab: "Colab", gce: "GCE" }) : ""}
 ${["types", "accelerators", "quotas", "live", "zones"].includes(v) ? field("mProject", "已连接的 GCP 项目", "", "text", "默认项目") : ""}
 ${["types", "accelerators", "live"].includes(v) ? field("mZone", v !== "live" ? "可用区" : "可用区（选填）", v !== "live" ? "us-central1-a" : "", "text", "全部可用区") : v === "quotas" ? field("mRegion", "区域", "us-central1") : ""}
 ${field("mQ", "关键字", "", "search", v === "used" ? "实例、批次、任务或设备" : "名称或规格")}
 ${prime("lookup", "查询", "machines")}</div>
 <div class="queryNote" id="mNote"></div><div id="machinesTable"></div></section>
 <div class="twocol">${panel("Colab 额度", pair({ 上次读取: date(s.credits.cu?.at), 余额: s.credits.cu ? s.credits.cu.balance.toFixed(2) + " CU" : "—", 预留后可用: s.forecast.available ? s.forecast.spare.toFixed(2) + " CU" : "—", 实时性: s.credits.cu && now() - s.credits.cu.at <= 150 ? "近期读数" : "需刷新" }), link("refresh", "刷新"))}
 ${panel("Cloud 预算", pair({ 可用预算: rate(availableUSD()), 本月预留: rate(s.reserved.month), 授权状态: s.renewable ? "自动续期" : s.gcp_until > now() ? "有效" : "未连接或已过期", 创建权限: s.policy.cloud_enabled && s.policy.allow_create ? "允许申请" : "关闭" }), '<a href="#credits">管理预算</a>')}</div>`;
}
function machineArgs() {
  const view = machineView,
    args = { view, q: val("mQ"), offset: machineOffset, limit: 30 };
  if ($("mProvider")) args.provider = val("mProvider");
  if ($("mState")) args.state = val("mState");
  if ($("mZone")) args.zone = val("mZone");
  if ($("mRegion")) args.region = val("mRegion");
  if ($("mProject")) args.project = val("mProject");
  return args;
}
function sourceNote() {
  const v = machineView;
  if (v === "live") {
    const colab = val("mProvider") === "colab";
    for (const key of ["mProject", "mZone"]) $(key).parentNode.hidden = colab;
  }
  $("mNote").textContent = {
    used: "显示调度历史，包括未成功分配的尝试。当前能否复用还需核对批次与任务条件。",
    live: "仅向提供方读取实例。查询不会接管、开机或停止资源。",
    accelerators: "列出可用区支持的加速器类型，不代表可申请数量。",
    types: "按可用区查询支持的机型。目录不代表当前有库存。",
    pools: "以下配置和费率由管理员登记。",
    zones: "按项目查询可用区状态。",
    quotas: "配额余量与现货供应无关。",
    reference: "美国爱荷华州 us-central1 · 2026-12-29 参考价（USD/小时）。不含额外存储或网络费用。",
  }[v];
}
let machineSeq = 0;
async function lookup(offset = 0) {
  const seq = ++machineSeq,
    v = machineView;
  machineOffset = offset;
  const args = machineArgs();
  const op =
    {
      live: "machine_live",
      types: "machine_types",
      accelerators: "machine_accelerators",
      zones: "machine_zones",
      quotas: "machine_quotas",
    }[v] || "machines";
  $("machinesTable").innerHTML = empty("正在查询…");
  let res;
  try {
    res = await api("/api/" + op, args);
  } catch (e) {
    if (seq === machineSeq && $("machinesTable")) $("machinesTable").innerHTML = empty(reason(e.message));
    return;
  }
  if (seq !== machineSeq || v !== machineView || !$("machinesTable")) return;
  machineData = res.rows;
  const h = {
    used: ["实例 / 批次", "执行端", "设备", "尝试", "累计任务耗时", "引用", "状态", "操作"],
    pools: ["资源池", "类型", "位置", "设备", "显存 GiB", "小时价", "操作"],
    live: ["执行端", "标识", "可用区", "规格", "状态", "操作"],
    types: ["机型", "vCPU", "内存 GiB", "加速器", "每卡显存 GB", "操作"],
    accelerators: ["可用区", "加速器", "说明", "每台数量上限"],
    zones: ["区域", "可用区", "状态"],
    quotas: ["区域", "指标", "已用", "上限"],
    reference: ["机型", "vCPU", "内存 GiB", "GPU", "单设备显存 GB", "按需", "Spot"],
  }[v];
  const rows = machineData.map((r, i) => {
    const detail = link("machineDetail", "详情", i);
    switch (v) {
      case "used":
        return [
          `<span class="name">${esc(r.id)}</span><small>${esc(r.batch)}</small>`,
          provider(r.provider),
          esc(r.device) + (r.vram ? " · " + esc(r.vram) + " GiB" : ""),
          r.attempts.length,
          r.attempt_seconds + " s",
          r.refs,
          r.confirmed ? badge(r.state) : tag("未确认分配", "waiting"),
          detail + (r.accepting ? link("pin", "指定", i) : ""),
        ];
      case "live":
        return [
          provider(r.provider),
          esc(r.name || r.remote),
          esc(r.zone || "—"),
          esc(r.machine_type || r.device),
          esc(r.status || "已分配"),
          detail,
        ];
      case "pools":
        return [
          esc(r.pool),
          provider(r.provider),
          esc(r.zone),
          esc(r.device),
          esc(r.vram),
          rate(r.hourly),
          detail + link("usepool", "使用", i),
        ];
      case "types":
        return [
          esc(r.machine_type),
          esc(r.vcpu),
          esc(r.ram_gib),
          esc(r.accelerators.map((x) => x.type + " × " + x.count).join(", ") || r.gpu || "—"),
          safeNum(r.vram_per_device_gb),
          detail,
        ];
      case "accelerators":
        return [esc(r.zone), esc(r.accelerator), esc(r.description), safeNum(r.maximum_cards)];
      case "zones":
        return [esc(r.region), esc(r.zone), esc(r.status)];
      case "quotas":
        return [esc(r.region), esc(r.metric), esc(r.usage), esc(r.limit)];
      case "reference":
        return [
          esc(r.machine_type),
          r.vcpu,
          r.ram_gib,
          esc(r.gpu) + " × " + r.gpu_share,
          r.vram_per_device_gb,
          rate(r.on_demand_usd_h),
          rate(r.spot_usd_h),
        ];
    }
  });
  $("machinesTable").innerHTML =
    table(h, rows, "没有匹配的记录") +
    `<div class="pager"><small>共 ${res.total} 条 · ${date(res.observed_at)}${res.warnings?.length ? " · 部分区域不可用" : ""}</small>${machineOffset ? link("machinePrev", "上一页") : ""}${res.next_offset != null ? link("machineNext", "下一页") : ""}${v === "reference" ? '<a href="https://cloud.google.com/products/compute/pricing/accelerator-optimized" target="_blank" rel="noopener">官方价目 ↗</a>' : ""}</div>`;
}
function machineStart() {
  machineSeq++;
  sourceNote();
  if (["used", "pools", "reference"].includes(machineView)) lookup().catch(failure);
  else $("machinesTable").innerHTML = empty("选择查询范围，点击「查询」读取云端数据");
}
function chooseMachine(i, pin) {
  const r = machineData[i];
  formJob();
  $("backend").value = r.provider;
  jobOpts();
  if ($("pool")) $("pool").value = r.pool;
  if (pin) {
    $("batch").value = r.batch;
    if ($("devices")) {
      $("devices").value = r.device;
      $("high_ram").checked = r.high_ram;
    }
    if ($("pin")) $("pin").value = r.id;
    if ($("mode")) {
      $("mode").value = "reuse_only";
      $("mode").disabled = true;
    }
  }
}

const feedTabs = {
  price_rows: "价格目录",
  billing_rows: "账单明细",
  metric_rows: "运行采样",
  metric_jobs: "执行记录",
  feed_status: "数据源",
};
const feedServices = {
  compute: "Compute Engine",
  run: "Cloud Run",
  storage: "Cloud Storage",
  network: "Networking",
  bigquery: "BigQuery",
};
let feedTab = "price_rows",
  feedSeq = 0,
  feedList = [],
  feedStatus,
  feedLast;
function feedPanel() {
  const v = feedTab;
  const fields = {
    price_rows:
      select("fService", "服务", feedServices) +
      field("fRegion", "区域", "", "text", "如 us-central1") +
      field("fQ", "描述或 SKU ID", "", "search", "如 L4 Spot"),
    billing_rows:
      field("fMonth", "账单月份", "", "text", "YYYYMM") +
      field("fSku", "SKU ID") +
      field("fRegion", "区域"),
    metric_rows:
      select("fSource", "采集端", {
        "": "全部",
        controller: "调度服务",
        colab_account: "Colab 账户",
        colab: "Colab",
        gce: "GCE",
        run: "Cloud Run",
      }) +
      field("fRid", "实例 ID") +
      field("fJob", "任务 ID"),
    metric_jobs: field("fBatch", "批次") + field("fRid", "实例 ID") + field("fJob", "任务 ID"),
  };
  return `<section class="panel datapanel directory"><div class="filters switches">${Object.entries(
    feedTabs,
  )
    .map(([k, t]) => btn("feedTab", t, k, k === v ? "selected" : "link"))
    .join("")}</div>
 <div class="filters">${fields[v] || "<strong>数据同步状态</strong>"}${prime("feedRead", v === "feed_status" ? "刷新状态" : "查询", v === "feed_status" ? "refresh" : "machines")}</div>
 <div class="queryNote" id="feedNote"></div><div id="feedRows"></div></section>`;
}
function feedParams() {
  if (feedTab === "price_rows") {
    const q = val("fQ");
    return {
      service: val("fService"),
      region: val("fRegion"),
      ...(/^[0-9a-f]{4}(-[0-9a-f]{4}){2}$/i.test(q) ? { sku_id: q } : { q }),
    };
  }
  if (feedTab === "billing_rows")
    return { invoice_month: val("fMonth"), sku_id: val("fSku").toUpperCase(), region: val("fRegion") };
  if (feedTab === "feed_status") return {};
  return {
    resource_id: val("fRid"),
    job_id: val("fJob"),
    ...(feedTab === "metric_rows" ? { source: val("fSource") } : { batch: val("fBatch") }),
  };
}
function listRate(r) {
  const e = r.pricingInfo?.at(-1)?.pricingExpression,
    tiers = e?.tieredRates,
    p = tiers?.[0]?.unitPrice;
  if (tiers?.length > 1) return esc(tiers.length + " 档阶梯价");
  return p
    ? "$" +
        (Number(p.units || 0) + Number(p.nanos || 0) / 1e9).toFixed(9).replace(/\.?0+$/, "") +
        " / " +
        esc(e.usageUnit)
    : "—";
}
async function feedRead(offset = 0, params = feedParams()) {
  const v = feedTab,
    seq = ++feedSeq;
  $("feedRows").innerHTML = empty("正在读取…");
  const [st, data] = await Promise.all([
    api("/api/feed_status"),
    v === "feed_status" ? null : api("/api/" + v, { ...params, offset, limit: 25 }),
  ]).catch((e) => {
    if (seq === feedSeq && $("feedRows")) $("feedRows").innerHTML = empty(reason(e.message));
    throw e;
  });
  if (seq !== feedSeq || !$("feedRows")) return;
  feedLast = params;
  feedStatus = st;
  let heads,
    rows,
    note,
    msg = "没有匹配的记录";
  feedList = data?.rows || [];
  const detail = (i) => link("feedDetail", "原始数据", i);
  if (v === "price_rows") {
    note =
      "Google 公开目录价 · 上次同步 " +
      date(data.feed.success_at) +
      (data.stale ? " · 数据待刷新" : "") +
      " · 单项价格未包含整机其他费用。点击实时价直接查询 Google。";
    heads = ["计费项", "SKU", "计费类型", "美元单价", "查询"];
    rows = feedList.map((r, i) => [
      esc(r.description),
      esc(r.skuId),
      esc(r.category?.usageType),
      listRate(r),
      actions(link("liveRate", "实时价", i), detail(i)),
    ]);
  } else if (v === "billing_rows") {
    note =
      "BigQuery · " +
      (st.billing_paused ? "已暂停" : st.billing_configured ? "每小时同步" : "未配置") +
      " · " +
      (st.billing_rows ? "最近导出 " + st.latest_export : "尚未收到项目账单，费用未知") +
      " · 抵扣保留原始正负号";
    heads = ["开始时间", "计费项", "区域", "用量", "原价", "抵扣", ""];
    rows = feedList.map((r, i) => [
      esc(r.usage_start_time),
      esc(r.sku_name),
      esc(r.region || "—"),
      esc(r.usage_amount + " " + r.usage_unit),
      esc(r.cost + " " + r.currency),
      esc((r.credits || []).map((x) => x.amount).join(" / ") || "—"),
      detail(i),
    ]);
    if (!st.billing_rows) msg = "等待详细费用导出。可在「数据源」核对同步状态。";
  } else if (v === "metric_rows") {
    note = "保留 30 天 · 主机、网络和 GPU 可能由多个任务共享。相邻样本可计算速率，缺测项留空。";
    heads = ["采样时间", "来源", "任务 / 尝试", "读数摘要", ""];
    rows = feedList.map((r, i) => {
      const x = r.raw,
        t = r.rates;
      const bits = [
        [x.balance_cu, "CU"],
        [x.cu_per_hour, "CU/h"],
        [t.cpu_cores, "核"],
        [t.host_busy_pct, "% CPU"],
        [x.cgroup_memory_bytes != null ? (x.cgroup_memory_bytes / 1048576).toFixed(1) : null, "MiB RAM"],
        ...Object.entries(x)
          .filter(([k]) => /^gpu\d+_busy_pct$/.test(k))
          .map(([k, v]) => [v, "% " + k.split("_")[0].toUpperCase()]),
        [t.net_rx_bytes_per_s, "B/s ↓"],
        [t.net_tx_bytes_per_s, "B/s ↑"],
      ];
      return [
        date(x.time_ms / 1000),
        esc({ controller: "调度服务", colab_account: "Colab 账户", ...names }[r.source] || r.source),
        r.job_id ? esc(r.job_id + " / " + r.attempt) : "—",
        esc(
          bits
            .filter((b) => b[0] != null)
            .map((b) => b.join(" "))
            .join(" · ") || "—",
        ),
        detail(i),
      ];
    });
  } else if (v === "metric_jobs") {
    note = "调度时间和任务回执 · 点击云监控读取该资源的 Google 原始时间序列";
    heads = ["开始时间", "任务 / 尝试", "实例", "执行端", "状态", "查询"];
    rows = feedList.map((r, i) => [
      date(r.started),
      esc(r.job_id + " / " + r.attempt),
      esc(r.resource_id || "—"),
      provider(r.provider),
      badge(r.state),
      actions(["gce", "run"].includes(r.provider) ? link("cloudSeries", "云监控", i) : "", detail(i)),
    ]);
  } else {
    note =
      { dedicated: "独立只读身份", temporary: "临时授权", disconnected: "未连接" }[st.mode] +
      " · " +
      (st.project || "—") +
      " · 已收到账单 " +
      st.billing_rows +
      " 行 · 运行采样 " +
      st.samples +
      " 条" +
      (st.max_bytes_per_sync ? " · 每次账单查询上限 " + st.max_bytes_per_sync / 1048576 + " MiB" : "");
    heads = ["来源", "状态", "上次成功", "本轮读取行数", "周期", "管理"];
    rows = Object.entries(st.interval_seconds).map(([k, sec]) => {
      const b = k === "billing",
        x = st.feeds[k] || {};
      return [
        b ? "详细费用" : feedServices[k.split(".")[1]],
        b && st.billing_paused
          ? tag("暂停", "waiting")
          : x.status === "error"
            ? tag(x.error, "bad")
            : x.status === "running"
              ? tag("同步中", "live")
              : x.success_at
                ? b && !st.billing_rows
                  ? tag("等待账单", "waiting")
                  : tag("正常", "success")
                : tag("待同步"),
        date(x.success_at),
        safeNum(x.rows_read),
        sec / 3600 + " 小时",
        actions(
          b && !st.billing_configured ? "未配置" : link("feedSync", "立即同步", k),
          b && st.billing_configured
            ? link("billPause", st.billing_paused ? "恢复定时" : "暂停定时")
            : "",
        ),
      ];
    });
  }
  $("feedNote").textContent = note;
  $("feedRows").innerHTML =
    table(heads, rows, msg) +
    `<div class="pager"><small>${data ? (rows.length ? "第 " + (offset + 1) + "–" + (offset + rows.length) + " 条" : "") : "状态更新于 " + date(st.as_of)}</small>${offset ? link("feedPage", "上一页", offset - 25) : ""}${data?.next_offset != null ? link("feedPage", "下一页", data.next_offset) : ""}${link("feedInfo", "同步详情")}</div>`;
}

const catNames = {
  cpu: "CPU",
  ram: "系统内存",
  gpu: "GPU",
  network: "网络",
  storage: "存储",
  other: "其他",
};
function costPage() {
  return `<div class="panel filters">${select("billBatch", "批次", { "": "全部批次", ...Object.fromEntries([...new Set(s.jobs.map((x) => x.batch))].map((b) => [b, b])) })}${field("billRid", "实例 ID", "", "text", "可选")}${select("billSource", "账单来源", { auto: "自动 · 优先同步", bigquery: "BigQuery", manual: "手工导入" })}${btn("readCosts", "查询", "", "primary", "refresh")}</div><div id="billBody"></div>`;
}
async function loadCosts() {
  const data = await api("/api/costs", {
    source: val("billSource"),
    batch: val("billBatch"),
    resource_id: val("billRid"),
  });
  if (!$("billBody")) return;
  reportData = data;
  const t = data.totals;
  let cards = `<div class="stats">${stat("credits", "账单原价", rate(t.gross_usd), "", t.lines + " 条已导入明细", "#fff", "#fff", true)}
 ${stat("check", "已抵扣", rate(t.credit_usd), "", "按账单抵扣记录", "#119f8f", "#dff7f3")}
 ${stat("costs", "账单净额", rate(t.net_usd), "", "仅含已收到账单", "#327ae6", "#eaf3ff")}
 ${stat("bolt", "Colab 估算", data.estimated_cu == null ? "—" : Number(data.estimated_cu.toFixed(4)), "CU", data.missing_cu ? "缺少 " + data.missing_cu + " 次读数" : "单独计量，不折算为美元", "#7754e5", "#f0eaff")}</div>`;
  const groups = table(
    ["批次", "原价", "抵扣", "净额", "共享明细"],
    data.batches.map((b) => [
      esc(b.batch || "待匹配"),
      rate(b.gross_usd),
      rate(b.credit_usd),
      rate(b.net_usd),
      b.shared,
    ]),
  );
  const rows = table(
    ["任务 / 批次", "执行端", "尝试", "用时", "预留 USD", "估算 USD", "净额 USD", "估算 CU", "操作"],
    data.attempts.map((x, i) => [
      esc(x.key) + "<small>" + esc(x.batch) + "</small>",
      provider(x.provider),
      "#" + x.attempt,
      x.elapsed_s + " s",
      rate(x.reserved_usd),
      rate(x.estimate_usd),
      rate(x.net_usd),
      safeNum(x.estimated_cu),
      link("costDetail", "明细", i),
    ]),
  );
  $("billBody").innerHTML =
    `<p class="billSource">${data.source === "bigquery" ? "BigQuery 自动同步" : t.lines ? "手工导入" : "未收到账单，实际费用未知"}${data.non_usd_excluded ? " · 已排除 " + data.non_usd_excluded + " 行非美元记录" : ""} · <a href="#data">查看原始数据</a></p>` +
    cards +
    `<div class="twocol">${panel("按费用项汇总", t.lines ? pair(Object.fromEntries(Object.entries(t.category_usd).map(([k, v]) => [catNames[k], rate(v)]))) : empty("尚无对应账单，未入账金额显示为 —"))}${panel("预留与归属", pair({ 累计预留上限: rate(data.reserved_usd), 共享账单行: t.shared, 未匹配账单行: t.unassigned }) + '<p style="margin-top:14px">预留上限不代表实付。共享费用只记一次，不重复分到多个任务。</p>')}</div>` +
    panel("批次费用", groups, "", "datapanel") +
    panel("任务与重试", rows, "<small>仅含真实执行尝试</small>", "datapanel") +
    (data.pending.length
      ? panel(
          "共享与未匹配",
          table(
            ["账单行", "资源", "费用项", "归属", "净额"],
            data.pending.map((x) => [
              esc(x.line_id),
              esc(x.resource_id || "—"),
              catNames[x.category],
              esc(x.batch || "待匹配"),
              rate(x.net_usd),
            ]),
          ),
          "",
          "datapanel",
        )
      : "");
}
function importDialog() {
  billPreview = null;
  modal(
    "导入费用明细",
    `<p>仅接受 USD。每行提供唯一编号、费用项、原价和正数抵扣额。可按实例 ID 或任务 ID 与尝试号匹配。留空则计入待匹配。</p>
 <p>费用项为 cpu、ram、gpu、network、storage、other。不会改变可用额度。</p>
 <input type="file" id="csvfile" accept=".csv,text/csv">
 <textarea rows="7" id="billInput">line_id,category,cost_usd,credit_usd,resource_id,job_id,attempt
</textarea><div id="billPreview"></div>${actions(btn("billPreview", "预览"), prime("billCommit", "确认导入"))}`,
  );
  $("csvfile").onchange = async (e) => {
    const f = e.target.files[0];
    if (f) {
      if (f.size > 512000) return failure(Error("请分批导入，每批最多 500 KB"));
      $("billInput").value = await f.text();
      billPreview = null;
      $("billPreview").innerHTML = "";
    }
  };
}
async function billOp(commit) {
  const rows = val("billInput");
  if (commit && (!billPreview || billPreview.rows !== rows)) throw Error("请先预览当前文件");
  const v = await api(commit ? "/api/bill_import" : "/api/bill_preview", {
    rows,
    preview: billPreview?.token,
  });
  if (commit) {
    dismiss();
    toast("已导入 " + v.added + " 条费用明细");
    return loadCosts();
  }
  billPreview = { rows, token: v.preview };
  $("billPreview").innerHTML = pair({
    新增行: v.added,
    跳过重复: v.duplicate,
    共享行: v.shared,
    待匹配行: v.unassigned,
    新增净额: rate(v.net_usd),
  });
}

function view() {
  const cu = s.credits.cu,
    f = s.forecast,
    u = s.credits.usd,
    cloud = s.gcp_until > now();
  switch (route) {
    case "data":
      return feedPanel();
    case "machines":
      return directory();
    case "costs":
      return costPage();
    case "home":
      return (
        stats() +
        charts() +
        panel(
          "最近任务",
          jobTable(true),
          '<a class="row" href="#jobs">全部任务 ' + ico("arrow") + "</a>",
          "datapanel compact",
        )
      );
    case "jobs":
      return `<section class="panel datapanel compact"><div class="filters"><input type="search" id="q" placeholder="搜索任务、批次或 ID" value="${esc(query)}"><select aria-label="执行端" id="kind">${opts({ "": "全部执行端", ...names }, kind)}</select><select aria-label="任务状态" id="filter">${opts(
        {
          "": "全部状态",
          ...Object.fromEntries(
            Object.entries(statuses)
              .filter(([k]) => !["released", "ready", "stopping"].includes(k))
              .map(([k, v]) => [k, v[0]]),
          ),
        },
        filter,
      )}</select></div><div id="jobtable">${jobTable(false)}</div></section>`;
    case "resources": {
      const live = s.resources.filter((r) => r.state !== "released");
      const rows = (rs) =>
        table(
          ["实例 / 批次", "执行端", "设备", "状态", "引用", "操作"],
          rs.map((r) => [
            esc(r.id) + "<small>" + esc(r.batch) + "</small>",
            provider(r.provider),
            esc(r.device) + (r.vram ? " · " + esc(r.vram) + " GiB" : ""),
            badge(r.state) + (r.protected ? " · 保护中" : "") + (r.drain ? " · 排空中" : ""),
            r.refs,
            link("resource", "详情", r.id),
          ]),
          "没有正在占用的计算资源",
        );
      return (
        panel("受管实例", rows(live), tag(live.length + " 个实例", "live"), "datapanel") +
        panel(
          "发现的资源",
          table(
            ["类型", "标识", "硬件 / 状态", "操作"],
            s.inventory.map((r) => [
              provider(r.provider),
              esc(r.name || r.remote),
              esc(r.device || r.status),
              r.provider === "colab" ? link("adopt", "借用", r.remote) : "只读",
            ]),
            "刷新账户或资源池后显示可见的实例",
          ),
          "<small>外部实例默认保护</small>",
          "datapanel",
        ) +
        panel(
          "已释放",
          rows(s.resources.filter((r) => r.state === "released").reverse()),
          "",
          "datapanel",
        )
      );
    }
    case "pools":
      return (
        panel(
          "已登记资源池",
          table(
            ["名称", "执行端", "区域", "设备", "操作"],
            Object.entries(s.pools).map(([id, p]) => [
              esc(id),
              provider(p.provider),
              esc(p.zone),
              esc(p.device),
              link("pool_check", "检查", id) + link("pool", "编辑", id) + link("pool_remove", "移除", id),
            ]),
            "还没有正式资源池。登记现有模板不会申请实例。",
          ),
          tag("仅登记已有资源"),
          "datapanel",
        ) +
        panel(
          "连接说明",
          `<p>${s.renewable ? "执行身份自动续期。" : "使用 cloud.cmd 提供临时授权。"}登记已有的实例模板或 Cloud Run Job。检查操作只读取配置和当前身份的存储权限。</p><p>计算端需要同版本 worker.py、专用存储桶和运行身份。请在开启调度前核对价格、区域、身份和预算。</p><a target="_blank" rel="noopener" href="https://github.com/zhumoumoumou/gcompute#cloud-worker-contract">查看部署说明 ↗</a>`,
        )
      );
    case "credits":
      return (
        stats() +
        `<div class="twocol">${panel("Colab 计算单元", pair({ 余额采样: date(cu?.at), 活跃分配: cu?.active, 账户速率: cu ? cu.rate.toFixed(2) + " CU/h" : "—", 任务预留: f.held, 可调度额度: f.available ? f.spare.toFixed(2) + " CU" : "—", 预计可运行: f.runtime_hours ? f.runtime_hours + " 小时" : "—", 距下次发放: f.days_to_grant ? f.days_to_grant + " 天" : "—", 日均可用: f.daily_cu ? f.daily_cu + " CU" : "—" }) + actions(btn("grant", "登记发放日"), prime("refresh", "刷新余额", "refresh")), tag(f.stale ? "待刷新" : f.available ? "已采样" : "未读取", f.stale ? "waiting" : "live"))}
 ${panel("Google Cloud 预算", s.budget ? pair({ 执行身份: s.renewable ? "独立 · 自动续期" : "临时授权", 每次上限: rate(s.budget.job), 每日上限: rate(s.budget.day), 每月上限: rate(s.budget.month) }) + '<a href="#access">管理预算与紧急停止</a>' : pair({ 授权到期: cloud ? date(s.gcp_until) : "未授权", 剩余预算: u ? "$" + u.balance.toFixed(2) : "未登记", 最近确认: date(u?.at), 赠金到期: date(u?.expires) }) + '<div class="warning">预算由使用者核实并登记，有效窗口为一小时。系统按任务上限预留，实际账单可能延迟。</div>' + actions(prime("credit", "登记预算", "plus")))}</div>` +
        panel(
          "用量明细",
          "<p>按批次汇总运行时间和预留量，或按设备、模板查看历史。账户总速率不能精确分摊到单个任务。</p>" +
            btn("usage", "按批次") +
            " " +
            btn("profile", "按设备"),
        )
      );
    case "archives": {
      const batches = [...new Set(s.jobs.map((j) => j.batch))];
      return (
        panel(
          "全部批次",
          table(
            ["批次", "完成 / 总计", "状态", "已核验", "操作"],
            batches.map((b) => {
              let js = s.jobs.filter((j) => j.batch === b),
                closed = s.closed.includes(b),
                v = s.drive?.[b];
              return [
                esc(b),
                js.filter((j) => j.state === "succeeded").length + " / " + js.length,
                v ? tag("已归档", "success") : closed ? tag("已关闭") : tag("未关闭", "live"),
                v ? 1 + (v.artifacts?.length || 0) + " 个文件" : "—",
                v
                  ? link("receipt", "回执", b) + link("check_archive", "复核", b)
                  : closed
                    ? link("archive", "归档", b)
                    : js.every(isFinal)
                      ? link("close", "关闭批次", b)
                      : "等待结束",
              ];
            }),
          ),
          "<small>私人 Google Drive</small>",
          "datapanel",
        ) +
        panel(
          "Drive 配额项目",
          `<p>归档上传结果回执和任务声明的文件，按文件名、目录、大小及 SHA-256 复核。大文件经过 VPS。</p><div class="row wrap"><input id="quota" placeholder="项目 ID" value="${esc(s.quota_project)}">${btn("quota_project", "登记")}</div>`,
        )
      );
    }
    case "events":
      return panel(
        "最近事件",
        table(
          ["时间", "对象", "事件"],
          [...s.events].reverse().map((e) => [date(e.at), esc(e.subject), esc(e.message)]),
        ),
        "<small>最近 100 条</small>",
        "datapanel",
      );
    case "access":
      return '<div id="accessBody"></div>';
    case "settings":
      return `<div class="twocol">${panel(
        "调度策略",
        '<div class="formgrid">' +
          Object.entries(labels)
            .map(([k, t]) =>
              typeof s.policy[k] === "boolean"
                ? tick("p_" + k, t, s.policy[k])
                : field("p_" + k, t, s.policy[k], "number"),
            )
            .join("") +
          "</div><p>开启新建后，任务仍需明确允许申请。关闭开关不会终止已运行任务。</p>" +
          actions(prime("policy", "保存策略")),
      )}
 <div>${panel("Google 授权", pair({ "Colab 与 Drive": s.colab_connected ? "已连接" : "未连接", GCP: s.renewable ? "自动续期" : cloud ? "有效至 " + date(s.gcp_until) : "未授权" }) + actions(btn("google", s.colab_connected ? "重新授权" : "连接 Google"), btn("cloud_logout", "断开临时令牌"), btn("disconnect", "断开个人授权")) + '<p style="margin-top:15px">断开个人授权会保留独立采集和执行身份。付费任务可在访问管理页紧急停止。可在原始数据页暂停账单同步。</p>')}
 ${panel("受限实机自检", "<p>需空闲队列。单次最多 3 分钟，结束后排空自检实例并恢复调度策略。</p>" + btn("selfcolab", "Colab 自检") + " " + btn("selfrun", "Cloud Run 自检"))}</div></div>`;
  }
}

function render() {
  $("gate").hidden = true;
  $("shell").hidden = false;
  const [label, desc] = pages[route];
  $("crumb").textContent = label;
  $("title").textContent = label;
  $("desc").textContent = desc;
  document.title = label + " · gcompute";
  $("nav").innerHTML = Object.entries(pages)
    .map(
      ([k, v]) =>
        (({ home: "工作空间", credits: "管理" })[k]
          ? '<div class="section">' + (k === "home" ? "工作空间" : "管理") + "</div>"
          : "") + `<a href="#${k}" class="${k === route ? "active" : ""}">${ico(k)}${v[0]}</a>`,
    )
    .join("");
  $("top").innerHTML =
    `<div class="online ${s.policy.paused ? "off" : ""}"><i class="dot"></i>${s.policy.paused ? "调度已暂停" : "调度器在线"}</div><i class="vline"></i><small class="hideSm">${date(now()).slice(-8)} 已同步</small><button class="icon" aria-label="刷新面板" title="刷新面板" data-action="sync">${ico("refresh")}</button>`;
  $("connect").innerHTML =
    `<div class="account" role="button" tabindex="0" data-action="${s.colab_connected ? "settings" : "google"}"><div class="spread"><div class="row">${ico("cloud")}<strong>Google 账户</strong></div>${ico("chev")}</div><small>${s.colab_connected ? "Colab 与 Drive 已连接" : "点击连接 Google"}</small></div>`;
  $("tools").innerHTML =
    {
      home:
        btn(
          "toggle",
          s.policy.paused ? "恢复调度" : "暂停调度",
          "",
          "hideSm",
          s.policy.paused ? "play" : "pause",
        ) + prime("new", "新建任务", "plus"),
      machines: prime("new", "新建任务", "plus"),
      costs: prime("import", "导入账单", "plus"),
      jobs: btn("demo", "模拟运行") + prime("new", "新建任务", "plus"),
      pools: prime("pool", "登记资源池", "plus"),
      resources: btn("refresh", "刷新 Colab") + btn("cloud_inventory", "刷新 GCE"),
      credits: btn("sync", "刷新面板", "", "", "refresh"),
    }[route] || "";
  $("content").innerHTML = view();
  if (route === "access") showAccess().catch(failure);
  if (route === "data") feedRead().catch(failure);
  if (route === "machines") machineStart();
  if (route === "costs") loadCosts().catch(failure);
  draw();
}
async function refresh(force = false) {
  if (refreshing && !force) return;
  refreshing = true;
  try {
    const data = await api("/api/snapshot");
    if (!force && s && ["settings", "archives", "machines", "costs", "data", "access"].includes(route))
      return;
    if (
      !force &&
      s &&
      JSON.stringify(data) === JSON.stringify(s) &&
      s.jobs.every(isFinal) &&
      !$("offline")
    ) {
      const x = $("top").querySelector("small");
      if (x) x.textContent = date(now()).slice(-8) + " 已同步";
      return;
    }
    s = data;
    if (!force && route === "jobs" && $("jobtable")) $("jobtable").innerHTML = jobTable(false);
    else render();
  } catch (e) {
    $("top").innerHTML =
      '<div id="offline" class="online off"><i class="dot"></i>连接中断，正在重试</div>';
    if (!s) $("gate").querySelector("strong")?.replaceChildren("正在重连服务…");
    if (force) throw e;
  } finally {
    refreshing = false;
  }
}
function navigate() {
  route = Object.hasOwn(pages, location.hash.slice(1)) ? location.hash.slice(1) : "home";
  page = 0;
  query = filter = kind = "";
  dismiss();
  document.body.classList.remove("opened");
  window.scrollTo(0, 0);
  if (s) render();
}
const poolOptions = (p) => ({
  "": "选择资源池",
  ...Object.fromEntries(
    Object.entries(s.pools)
      .filter(([, v]) => p === v.provider)
      .map(([k, v]) => [k, k + " · " + v.zone]),
  ),
});
const numField = (k, t, v) => field(k, t, v, "number");
function formJob() {
  modal(
    "新建任务",
    `<div class="formgrid">${field("batch", "批次", "sample")}${field("key", "任务名称（幂等键）", "job-" + Date.now().toString().slice(-7))}${select("backend", "执行端", names, "demo")}${select("template", "已安装模板", Object.fromEntries(s.templates.map((t) => [t, t])), "health")}</div>
 <div class="formgrid" id="jobOpts"></div>
 <div class="formgrid">${numField("priority", "优先级 · 0–9", 5)}${numField("minutes", "最长运行时间（分钟）", 10)}</div>
 <label>模板参数 · JSON<textarea id="params" rows="3">{}</textarea></label>
 <details><summary>依赖与缓存</summary><div class="formgrid">${field("cache", "缓存键")}${field("minmem", "最低显存 GiB", 0, "number")}${field("deps", "同批前置任务 ID，用逗号分隔", "", "text", "", "full")}${tick("background", "候补任务", false)}${field("deadline", "截止时间（可选）", "", "datetime-local", "", "full")}</div></details><div id="estimated"></div>${actions(btn("plan", "预估"), prime("submit", "加入队列", "plus"))}`,
  );
  jobOpts();
}
function jobOpts() {
  const k = val("backend");
  $("jobOpts").innerHTML =
    k === "demo"
      ? '<small class="full">仅模拟调度流程，不执行模板或消耗云资源。</small>'
      : (k === "colab"
          ? field("devices", "设备顺序（逗号分隔）", "T4") +
            numField("max_cu", "预留 CU", 0) +
            tick("high_ram", "高系统内存", false)
          : select("pool", "资源池", poolOptions(k)) + numField("max_usd", "预留 USD", 0)) +
        select("mode", "实例策略", { reuse_only: "仅复用", reuse_or_create: "允许新建" });
  if (["colab", "gce"].includes(k))
    $("jobOpts").insertAdjacentHTML(
      "beforeend",
      field("pin", "指定实例 ID（选填，仅复用）", "", "text", "gc-…", "full"),
    );
  $("estimated").innerHTML = "";
}
function jobSpec() {
  const k = val("backend"),
    o = {
      key: val("key"),
      batch: val("batch"),
      provider: k,
      template: val("template"),
      priority: num("priority"),
      max_minutes: num("minutes"),
      params: JSON.parse(val("params")),
      background: bool("background"),
      cache_key: val("cache"),
      min_vram_gib: num("minmem"),
      depends: val("deps")
        .split(/[,，\s]+/)
        .filter(Boolean),
      resource_id: $("pin") ? val("pin") : "",
      deadline: val("deadline") ? Date.parse(val("deadline")) / 1000 : 0,
    };
  if (k !== "demo") o.mode = o.resource_id ? "reuse_only" : val("mode");
  if (k === "colab")
    Object.assign(o, {
      devices: val("devices")
        .toUpperCase()
        .split(/[,，\s]+/)
        .filter(Boolean),
      high_ram: bool("high_ram"),
      max_cu: num("max_cu"),
    });
  if (k === "run" || k === "gce") Object.assign(o, { pool: val("pool"), max_usd: num("max_usd") });
  return o;
}
const poolForm = (id) => {
  const p = s.pools[id] || {};
  modal(
    id ? "编辑资源池" : "登记资源池",
    `<p>只登记现有配置，不创建云资源。保存后可运行只读检查。</p><div class="formgrid">${field("poolid", "资源池 ID", id)}${select("type", "类型", { gce: "GCE", run: "Cloud Run" }, p.provider)}${field("project", "项目 ID", p.project || s.quota_project)}${field("zone", "区域或可用区", p.zone)}${field("name", "实例模板或 Job 名称", p.name)}${field("bucket", "专用 GCS 桶名", p.bucket)}${field("device", "设备", p.device || "CPU")}${numField("vram", "每卡显存 GiB", p.vram || 0)}${numField("hourly", "整机时价 USD", p.hourly)}${numField("overhead", "额外费用预留 USD", p.overhead)}${numField("slots", "计算槽位", p.slots || 1)}${tick("spot", "Spot（仅 GCE）", p.spot ?? true)}${field("machine_type", "机型（选填）", p.machine_type)}${numField("vcpu", "vCPU（选填）", p.vcpu ?? "")}${numField("ram_gib", "系统内存 GiB（选填）", p.ram_gib ?? "")}</div>${actions(prime("savepool", "保存资源池"))}`,
  );
  if (id) $("poolid").disabled = true;
};
let devices;
const budgetFields = (p, b = {}) =>
  ["job", "day", "month", "concurrent"]
    .map((k, i) =>
      field(
        p + k,
        ["单次上限 · USD", "每天上限 · USD", "每月上限 · USD", "付费并发上限"][i],
        b[k] ?? (i === 3 ? 1 : 0),
        "number",
      ),
    )
    .join("");
const limitsFrom = (p) =>
  Object.fromEntries(["job", "day", "month", "concurrent"].map((k) => [k, num(p + k)]));
async function showAccess() {
  const d = await api("/api/access");
  if (!$("accessBody")) return;
  devices = d;
  const who = (id) => d.clients.find((c) => c.id === id)?.label || "已移除";
  $("accessBody").innerHTML =
    `<div class="twocol">${panel("远程 MCP", pair({ "HTTPS 地址": d.origin ? d.origin + "/mcp" : "未部署", 执行身份: d.renewable ? "独立 · 自动续期" : "个人 · 短期授权", 付费调度: d.halted ? "紧急停止" : s.policy.cloud_enabled ? "已开启" : "已关闭", 当前付费并发: d.usage.concurrent }) + actions(btn("pairStart", "配对设备"), btn("entry", "一次性后台链接"), d.halted ? btn("unlock", "解除紧急停止") : btn("halt", "停止付费算力", "", "danger")) + "<p>后台链接 90 秒内有效，仅限本人在可信设备上使用。</p>")}
 ${panel("付费预算", '<div class="formgrid">' + budgetFields("cap", d.budget) + "</div><p>按 UTC 重置 · 今日预留 " + rate(d.usage.day) + " · 本月预留 " + rate(d.usage.month) + "</p><p>按每次尝试的最大费用预留，重试再次计入。实际费用以云账单为准。</p>" + actions(prime("saveBudget", "保存预算", "check")))}</div>
 ${panel(
   "客户端",
   table(
     ["客户端", "凭据", "权限", "今日 / 本月预留", "最近调用", "状态", "管理"],
     d.clients.map((c) => [
       esc(c.label),
       esc({ device: "设备", bearer: "令牌", oidc: "Cloud OIDC", oauth: "OAuth" }[c.type]),
       c.role === "read" ? "只读" : c.paid ? "执行 · 可付费" : "执行 · 禁止付费",
       rate(c.reserved.day) + " / " + rate(c.reserved.month),
       date(c.last),
       c.revoked ? tag("已撤销") : c.expires <= now() ? tag("已过期") : tag("有效", "success"),
       c.revoked
         ? "—"
         : actions(
             link("aclEdit", "设置", c.id),
             c.type === "bearer" ? link("rotate", "轮换", c.id) : "",
             link("revoke", "撤销", c.id),
           ),
     ]),
     "尚未签发客户端",
   ),
   prime("aclCreate", "新增令牌", "plus"),
   "datapanel",
 )}
 ${panel(
   "访问日志",
   table(
     ["时间", "客户端", "操作"],
     d.audit.map((x) => [date(x.at), esc(who(x.id)), esc(x.tool)]),
   ),
   "最近 40 次访问",
   "datapanel",
 )}`;
}
function clientDialog(c) {
  modal(
    c ? "客户端权限" : "创建访问令牌",
    '<div class="formgrid">' +
      (c ? "<strong>" + esc(c.label) + "</strong>" : field("aclName", "设备名称")) +
      (c?.type === "oauth"
        ? esc(c.role)
        : select("aclRole", "角色", { read: "只读", execute: "执行" }, c?.role)) +
      tick("aclPaid", "允许 GCP 付费任务", c?.paid) +
      tick("aclLimit", "同时限制此客户端预算", !!c?.budget) +
      budgetFields("dev", c?.budget || devices.budget) +
      "</div><p>只读角色可见项目费用和指标。执行角色可提交任务、管理自身任务。付费限制与全局预算同时生效。</p>" +
      actions(btn("aclSave", "保存", c?.id || "", "primary")),
  );
}
async function showSecret(action, payload) {
  const r = await api("/api/" + action, payload);
  modal(
    "仅显示一次",
    "<p>仅保存到可信设备的凭据管理器。不要发送给聊天或提交到仓库。</p>" +
      "<pre>" +
      esc(r.url || r.token) +
      "</pre>" +
      actions(btn("x", "完成")),
  );
  await showAccess();
}
async function showSignin() {
  const gate = $("gate");
  if (location.protocol !== "https:") {
    gate.innerHTML = "<h2>需要 SSH 登录</h2><p>重新打开 console.cmd 获取一次性登录凭证。</p>";
    return;
  }
  gate.innerHTML =
    '<h2>gcompute</h2><div id="ownerLogin"></div><p>使用所有者 Google 账号，或通过已登录的访问管理页获取一次性链接。</p>';
  const conf = await fetch("/identity").then((r) => r.json());
  if (conf.client) {
    const js = document.createElement("script");
    js.src = "https://accounts.google.com/gsi/client";
    js.onload = () => {
      google.accounts.id.initialize({
        client_id: conf.client,
        nonce: conf.nonce,
        callback: async (x) => {
          try {
            await api("/login", { credential: x.credential });
            location.reload();
          } catch {
            toast("请使用控制台所有者账号");
          }
        },
      });
      google.accounts.id.renderButton($("ownerLogin"), { theme: "outline", size: "large" });
    };
    document.head.append(js);
  }
}
let pairing;
function pairStart() {
  modal(
    "配对新设备",
    "<p>在新设备运行 gcompute login，输入终端显示的配对码。请勿批准陌生人发送的配对码。</p>" +
      field("pairCode", "配对码", "", "text", "XXXX-XXXX") +
      actions(btn("x", "取消"), prime("pairLookup", "核对设备", "check")),
  );
}
async function reviewPair(code) {
  const p = await api("/api/pair_device", { code });
  pairing = { code, label: p.label };
  modal(
    "核对配对码",
    pair({ 设备: p.label, 配对码: code, 过期时间: date(p.expires) }) +
      "<p>请与设备终端逐字核对。此电脑上接入的所有客户端将共享此身份，能读取机器记录、费用和指标。</p>" +
      select("pairRole", "设备权限", { read: "只读", execute: "执行任务" }) +
      tick("pairPaid", "允许 GCP 付费（仅执行权限可用）", false) +
      (p.budget
        ? pair({
            "单次 / 每日 / 每月上限": [p.budget.job, p.budget.day, p.budget.month].map(rate).join(" / "),
          })
        : "") +
      actions(btn("pairDeny", "拒绝"), prime("pairApprove", "确认配对", "check")),
  );
}
async function authorizeDevice() {
  const request = location.hash.slice(7);
  const r = await api("/api/consent", { request });
  modal(
    "授权远程 MCP 客户端",
    pair({
      客户端自报名称: r.label,
      本机回调: r.redirect,
      申请权限: r.scope === "execute" ? "执行自己的任务及读取项目数据" : "只读项目数据",
    }) +
      "<p>仅当你刚刚在本机发起登录时才批准。可在访问管理中随时撤销。</p>" +
      (r.scope === "execute" ? tick("consentPaid", "允许 GCP 付费任务", false) : "") +
      actions(btn("x", "拒绝"), prime("allowClient", "批准", "check")),
  );
}
async function handle(k, id) {
  let j = s.jobs.find((x) => x.id === id),
    r = s.resources.find((x) => x.id === id);
  switch (k) {
    case "pairStart":
      return pairStart();
    case "pairLookup":
      return reviewPair(val("pairCode").toUpperCase());
    case "pairDeny":
    case "pairApprove": {
      const a = {
        ...pairing,
        decision: k === "pairDeny" ? "deny" : val("pairRole"),
        paid: bool("pairPaid"),
      };
      if (a.paid && a.decision === "read") throw Error("允许付费需要选择执行权限");
      await api("/api/pair_device", a);
      pairing = null;
      dismiss();
      location.hash = "access";
      toast(k === "pairDeny" ? "已拒绝" : "已批准。设备领取后可在此撤销。");
      return;
    }
    case "aclCreate":
      return clientDialog();
    case "aclEdit":
      return clientDialog(devices.clients.find((c) => c.id === id));
    case "aclSave": {
      const c = devices.clients.find((x) => x.id === id);
      const a = {
        id,
        label: c ? c.label : val("aclName"),
        role: $("aclRole") ? val("aclRole") : c.role,
        paid: bool("aclPaid"),
        budget: bool("aclLimit") ? limitsFrom("dev") : null,
      };
      return id ? act("set_client", a) : showSecret("issue", a);
    }
    case "entry":
      return showSecret("login_ticket", {});
    case "rotate":
      if (confirm("立即作废旧令牌并签发新令牌？")) return showSecret("rotate", { id });
      return;
    case "revoke":
      if (confirm("撤销该客户端并取消其排队任务？正在运行的任务会保留。")) return act("revoke", { id });
      return;
    case "saveBudget":
      return act("set_budget", limitsFrom("cap"));
    case "halt":
      if (confirm("停止所有受管付费任务、释放未保护的专属资源并禁止继续派发？正在运行的工作可能丢失。")) {
        const r = await act("halt", {}, "已阻止新派发，正在核对云端停机状态");
        if (r.retained.length) modal("保留的受保护资源", json(r.retained));
      }
      return;
    case "unlock":
      return act("clear_halt", {}, "已解除锁定，请在设置中单独开启付费调度");
    case "allowClient": {
      const r = await api("/api/consent", {
        request: location.hash.slice(7),
        approve: true,
        paid: $("consentPaid") && bool("consentPaid"),
      });
      location.replace(r.redirect);
      return;
    }
    case "feedTab":
      feedTab = id;
      return render();
    case "feedRead":
      return feedRead();
    case "feedPage":
      return feedRead(Number(id), feedLast);
    case "feedInfo":
      return modal("同步详情", json(feedStatus));
    case "feedDetail":
      return modal(feedTabs[feedTab], json(feedList[id]));
    case "liveRate":
      return modal("Google 实时单价", json(await api("/api/price_live", { sku_id: feedList[id].skuId })));
    case "cloudSeries": {
      const resource_id = feedList[id].resource_id;
      const r = await api("/api/metrics_cloud", { resource_id });
      return modal(
        "Cloud Monitoring",
        select("seriesType", "指标", Object.fromEntries(r.metrics.map((m) => [m, m]))) +
          actions(btn("getSeries", "读取时间序列", resource_id, "primary")) +
          '<div id="seriesBody"></div>',
      );
    }
    case "getSeries": {
      const box = $("seriesBody");
      box.innerHTML = json(
        await api("/api/metrics_cloud", { resource_id: id, metric: val("seriesType") }),
      );
      return;
    }
    case "feedSync":
      if (id === "billing" && !confirm("从 BigQuery 读取账单可能产生查询费用。立即同步一次？")) return;
      await api("/api/feed_refresh", { feed: id });
      toast("已请求同步，稍后刷新状态查看结果");
      return feedRead();
    case "billPause":
      await api("/api/billing_pause", { paused: !feedStatus.billing_paused });
      return feedRead();
    case "machineView":
      machineView = id;
      return render();
    case "lookup":
      return lookup();
    case "machineNext":
      return lookup(machineOffset + 30);
    case "machinePrev":
      return lookup(Math.max(0, machineOffset - 30));
    case "machineDetail":
      return modal("机器记录", json(machineData[id]));
    case "pin":
    case "usepool":
      return chooseMachine(id, k === "pin");
    case "readCosts":
      return loadCosts();
    case "costDetail":
      return modal("费用明细", json(reportData.attempts[id]));
    case "import":
      return importDialog();
    case "billPreview":
    case "billCommit":
      return billOp(k === "billCommit");
    case "x":
      return dismiss();
    case "settings":
      location.hash = "settings";
      return;
    case "sync":
      if (route === "home" && s.colab_connected) return act("refresh", {}, "额度与任务已同步");
      return refresh(true);
    case "logout":
      await api("/logout");
      location.reload();
      return;
    case "google":
      if (location.protocol === "https:") return toast("Colab 初始绑定请使用本地 console.cmd");
      return location.assign((await api("/google")).url);
    case "next":
    case "prev":
      page += k === "next" ? 1 : -1;
      $("jobtable").innerHTML = jobTable(false);
      return;
    case "new":
      return formJob();
    case "plan":
    case "submit": {
      const spec = jobSpec();
      if (k === "plan") {
        const v = await api("/api/plan", spec);
        $("estimated").innerHTML = v.ready
          ? pair({ 设备: v.device, 实例: v.reuse || "新建", "估算 USD": v.usd_estimate })
          : '<p class="warning">' + esc(reason(v.reason)) + "</p>";
        return;
      }
      if (spec.provider !== "demo" && !confirm("确认将此任务加入真实算力队列？资源可用时将自动执行。"))
        return;
      return act(k, spec, "已加入队列");
    }
    case "demo":
      return act(
        "submit",
        {
          key: "demo-" + Date.now(),
          batch: "demo-" + date(now()).slice(0, 5).replace("/", ""),
          provider: "demo",
          params: { duration: 8 },
        },
        "已提交模拟任务",
      );
    case "job": {
      j = await api("/api/job", { id });
      modal(
        "任务详情",
        `<div class="spread"><strong>${esc(j.key)}</strong>${badge(j.state)}</div>` +
          pair({
            "任务 ID": j.id,
            批次: j.batch,
            执行端: names[j.provider],
            设备: j.device,
            模板: j.template,
            实例: j.resource,
            优先级: j.priority,
            已尝试: j.attempt,
            提交时间: date(j.created),
            执行耗时: duration(j),
            模型复用:
              j.result?.result?.model_cache?.hit === undefined
                ? "—"
                : j.result.result.model_cache.hit
                  ? "命中"
                  : "冷加载",
          }) +
          (j.plan && !j.plan.ready ? '<p class="warning">' + esc(reason(j.plan.reason)) + "</p>" : "") +
          (j.error || j.result?.error
            ? '<p class="warning">' + esc(j.error || j.result.error) + "</p>"
            : "") +
          more(j) +
          actions(
            ...[
              j.state === "queued" ? btn("reprioritize", "调整优先级", id) : "",
              ["queued", "starting", "running"].includes(j.state) ? btn("cancel", "取消任务", id) : "",
              j.state === "succeeded" ? btn("verify", "校验结果", id) : "",
              ["unknown", "cancel_unconfirmed"].includes(j.state) ? btn("reconcile", "对账", id) : "",
              ["cancelled", "failed"].includes(j.state) && !s.closed.includes(j.batch)
                ? btn("resume", "重新执行", id, "primary")
                : "",
            ],
          ),
      );
      return;
    }
    case "reprioritize":
      return modal(
        "调整优先级",
        numField("rank", "优先级 · 0–9", j.priority) + actions(btn("priority", "保存", id, "primary")),
      );
    case "priority":
      return act(k, { id, value: num("rank") });
    case "resource":
      return modal(
        "实例详情",
        pair({
          "资源 ID": r.id,
          批次: r.batch,
          类型: names[r.provider],
          设备: r.device,
          引用: r.refs,
          计算槽位: r.slots,
          缓存键: r.cache_key,
          所有权: r.borrowed ? "借用" : "本批管理",
        }) +
          more(r) +
          (["ready", "unknown"].includes(r.state)
            ? actions(
                btn("protect", r.protected ? "解除保护" : "保护实例", id),
                btn("drain", "排空实例", id),
              )
            : ""),
      );
    case "adopt":
      return modal(
        "借用空闲会话",
        field("bindbatch", "批次") +
          "<p>请确认会话归你管理，后台任务均已结束，允许独占执行。借用结束不会自动停机。</p>" +
          actions(btn("bind", "确认借用", id, "primary")),
      );
    case "bind":
      return act("adopt", { batch: val("bindbatch"), remote: id, confirmed: true });
    case "protect":
      return act(k, { id, enabled: !r.protected });
    case "pool":
      return poolForm(id);
    case "savepool":
      return act("pool", {
        id: val("poolid"),
        config: {
          provider: val("type"),
          project: val("project"),
          name: val("name"),
          zone: val("zone"),
          bucket: val("bucket"),
          machine_type: val("machine_type"),
          vcpu: val("vcpu") ? num("vcpu") : null,
          ram_gib: val("ram_gib") ? num("ram_gib") : null,
          device: val("device"),
          vram: num("vram"),
          slots: num("slots"),
          spot: bool("spot"),
          hourly: num("hourly"),
          overhead: num("overhead"),
        },
      });
    case "policy":
      return act(
        k,
        Object.fromEntries(
          Object.keys(labels).map((key) => [
            key,
            typeof s.policy[key] === "boolean" ? bool("p_" + key) : num("p_" + key),
          ]),
        ),
      );
    case "toggle":
      return act(
        "policy",
        { ...s.policy, paused: !s.policy.paused },
        s.policy.paused ? "已恢复调度" : "已暂停新任务派发",
      );
    case "quota_project":
      return act(k, { project: val("quota") });
    case "credit":
    case "grant":
      return modal(
        k === "credit" ? "确认可用预算" : "登记下次发放日",
        (k === "credit" ? numField("usd", "剩余预算（已扣除在途费用，USD）", "") : "") +
          field("until", k === "credit" ? "到期时间" : "下次发放时间", "", "datetime-local") +
          actions(btn("until", "保存", k, "primary")),
      );
    case "until": {
      let t = Date.parse(val("until")) / 1000;
      if (!(t > now())) throw Error("请选择未来时间");
      return id === "credit"
        ? act("credit", { balance: num("usd"), expires: t })
        : act("next_grant", { at: t });
    }
    case "receipt":
      return modal("归档回执", json(s.drive[id]));
    case "selfcolab":
      if (confirm("确认申请一张 T4 进行自检？估算上限 0.25 CU。")) {
        await api("/api/refresh");
        return act("selfcheck", { provider: "colab" }, "已提交自检");
      }
      return;
    case "selfrun":
      return modal(
        "Cloud Run 自检",
        select("pool", "使用已登记预算，预留 0.015 USD", poolOptions("run")) +
          actions(prime("testrun", "确认执行")),
      );
    case "testrun":
      return act("selfcheck", { provider: "run", pool: val("pool") }, "已提交自检");
    case "usage":
    case "profile":
    case "pool_check":
    case "verify":
    case "check_archive": {
      const info = await api("/api/" + k, k === "check_archive" ? { batch: id } : { id });
      const msg = {
        usage: "批次用量",
        profile: "设备性能记录",
        pool_check: "资源池检查",
        verify: "结果校验",
        check_archive: "Drive 复核通过",
      };
      if (k === "usage" || k === "profile")
        return modal(
          msg[k],
          table(
            [
              k === "usage" ? "批次" : "执行端 / 设备 / 模板 / 高内存",
              "成功 / 尝试",
              "耗时",
              "估算 CU",
              "预留 USD",
            ],
            Object.entries(info).map(([name, x]) => [
              esc(name),
              x.success + " / " + x.attempts,
              x.runtime_seconds + " s",
              x.cu_estimate.toFixed(4),
              "$" + x.usd_reserved.toFixed(3),
            ]),
          ),
        );
      return modal(
        msg[k],
        k === "pool_check"
          ? pair({
              模板或作业: "就绪",
              当前身份缺少权限: info.missing_permissions.join(", ") || "无",
              运行身份: "需在计算端另行确认",
            })
          : json(info),
      );
    }
    case "refresh":
    case "cloud_inventory":
      return act(k, {}, "已刷新");
    default: {
      const confirmText = {
        cancel: "取消此任务？",
        resume: "核对输入后重新执行此任务？",
        reconcile: "从提供方重新核对执行状态？",
        drain: "停止接收新任务，在引用归零后退出？",
        pool_remove: "移除此登记？不会删除云端资源。",
        archive: "将批次回执及声明文件上传至私人 Drive？大文件经 VPS 中转。",
        close: "确认关闭批次？关闭后不能追加或重试。",
        cloud_logout: "断开本服务的 GCP 短期授权？",
        disconnect: "清除个人 Google 授权并保留独立的只读采集身份？",
      };
      if (confirmText[k] && confirm(confirmText[k]))
        return act(k, ["archive", "close"].includes(k) ? { batch: id } : { id });
    }
  }
}
document.addEventListener("click", async (e) => {
  if (e.target.closest("nav a,.brand") || e.target.id === "scrim")
    document.body.classList.remove("opened");
  const b = e.target.closest("[data-action]");
  if (!b || b.disabled) return;
  b.disabled = true;
  try {
    if ($("err")) $("err").hidden = true;
    await handle(b.dataset.action, b.dataset.id || "");
  } catch (err) {
    failure(err);
  } finally {
    b.disabled = false;
  }
});
document.addEventListener("input", (e) => {
  if (["q", "kind", "filter"].includes(e.target.id)) {
    page = 0;
    query = val("q");
    kind = val("kind");
    filter = val("filter");
    $("jobtable").innerHTML = jobTable(false);
  }
  if (e.target.id === "pin") {
    $("mode").disabled = !!val("pin");
    if (val("pin")) $("mode").value = "reuse_only";
  }
  if ($("estimated")) $("estimated").innerHTML = "";
});
document.addEventListener("change", (e) => {
  if (e.target.id === "range") {
    hours = num("range");
    draw();
  }
  if (e.target.id === "backend") jobOpts();
  if (e.target.id === "mProvider") sourceNote();
});
$("hamburger").innerHTML = ico("menu");
$("hamburger").onclick = () => document.body.classList.toggle("opened");
$("x").innerHTML = ico("x");
document.querySelector(".exit").innerHTML = ico("logout") + "退出登录";
addEventListener("hashchange", navigate);
addEventListener("resize", draw);
async function start() {
  const hash = location.hash;
  if (/^#(ticket=|denied|connected)/.test(hash)) history.replaceState(null, "", "/");
  if (hash.startsWith("#ticket=")) await api("/login", { ticket: hash.slice(8) });
  if (hash === "#denied") toast("授权未完成，请重新尝试。");
  if (hash === "#connected") toast("已连接 Google");
  navigate();
  await refresh(true);
  if (hash.startsWith("#oauth=")) await authorizeDevice();
  if (hash === "#pair") pairStart();
  if (/^#pair=[A-Z2-9]{4}-[A-Z2-9]{4}$/.test(hash)) await reviewPair(hash.slice(6));
  const info = await fetch("/health").then((r) => r.json());
  $("revision").textContent = info.revision?.slice(0, 7) || "";
  poller = setInterval(() => {
    if (!document.hidden && !$("modal").open) refresh().catch(failure);
  }, 5000);
}
start().catch((e) => {
  if (!e.signIn) failure(e);
});
