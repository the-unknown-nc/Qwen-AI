/* ================= Qwen-AI frontend ================= */
const $ = (s) => document.querySelector(s);
let currentChat = null;
let busy = false;
let es = null;
let logsVisible = false;

const messagesEl = $("#messages");
const inputEl = $("#input");
const sendBtn = $("#btn-send");
const stopBtn = $("#btn-stop");
const statusBar = $("#status-bar");

/* ---------------- utils ---------------- */
function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), ms);
}
function esc(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function isImgUrl(u) {
  const p = (u || "").split("?")[0].split("#")[0];
  return /\.(jpe?g|png|gif|webp|bmp|svg|avif|jfif)$/i.test(p);
}
function logLine(level, text) {
  const body = $("#logs-body");
  const div = document.createElement("div");
  div.className = `log-line ${level}`;
  const ts = new Date().toLocaleTimeString();
  div.innerHTML = `<span class="ts">${ts}</span>${esc(text)}`;
  body.appendChild(div);
  body.scrollTop = body.scrollHeight;
}
async function api(path, opts = {}) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  return r.json();
}

/* ---------------- markdown renderer ---------------- */
function renderInline(s) {
  s = s.replace(/`([^`]+)`/g, (_, c) => `<code class="inline">${c}</code>`);
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return s;
}

function parseBlocks(md) {
  const blocks = [];
  const lines = md.split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      let code = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) { code.push(lines[i]); i++; }
      i++;
      blocks.push({ type: "code", lang, code: code.join("\n") });
      continue;
    }
    const img = line.trim().match(/^!\[([^\]]*)\]\(([^)]+)\)$/);
    if (img) { blocks.push({ type: "image", alt: img[1], url: img[2] }); i++; continue; }
    const mdImgLink = line.trim().match(/^(?:[-*]\s*)?(?:\d+[.)]\s*)?\[([^\]]*)\]\((https?:\/\/[^)\s]+)\)\s*:?\s*$/);
    if (mdImgLink && isImgUrl(mdImgLink[2])) { blocks.push({ type: "image", alt: mdImgLink[1], url: mdImgLink[2] }); i++; continue; }
    const titleUrl = line.trim().match(/^(?:[-*]\s*)?(?:\d+[.)]\s*)?(.{0,150}?)\s*[:\u2013-]\s*<(https?:\/\/[^\s<>]+)>\s*$/);
    if (titleUrl && isImgUrl(titleUrl[2])) { blocks.push({ type: "image", alt: titleUrl[1], url: titleUrl[2] }); i++; continue; }
    const titleUrl2 = line.trim().match(/^(?:[-*]\s*)?(?:\d+[.)]\s*)?(.{0,150}?)\s*[:\u2013-]\s*(https?:\/\/\S+?)\s*$/);
    if (titleUrl2 && isImgUrl(titleUrl2[2])) { blocks.push({ type: "image", alt: titleUrl2[1], url: titleUrl2[2].replace(/[.,;)]$/, "") }); i++; continue; }
    const bareImg = line.trim().match(/^(?:[-*]\s*)?(https?:\/\/\S+?)\s*$/);
    if (bareImg && isImgUrl(bareImg[1])) { blocks.push({ type: "image", alt: "", url: bareImg[1] }); i++; continue; }
    const yt = line.trim().match(/https?:\/\/(?:www\.)?(?:youtube\.com\/(?:watch\?v=|shorts\/)|youtu\.be\/)([\w-]{11})\S*/);
    if (yt && line.trim().startsWith("http")) { blocks.push({ type: "youtube", vid: yt[1] }); i++; continue; }
    if (/^#{1,3}\s/.test(line)) { blocks.push({ type: "h", level: line.match(/^#+/)[0].length, text: line.replace(/^#+\s*/, "") }); i++; continue; }
    if (/^\s*[-*]\s/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*]\s/.test(lines[i])) { items.push(lines[i].replace(/^\s*[-*]\s*/, "")); i++; }
      blocks.push({ type: "ul", items });
      continue;
    }
    if (/^\s*\d+\.\s/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s/.test(lines[i])) { items.push(lines[i].replace(/^\s*\d+\.\s*/, "")); i++; }
      blocks.push({ type: "ol", items });
      continue;
    }
    if (line.startsWith(">")) { blocks.push({ type: "quote", text: line.replace(/^>\s*/, "") }); i++; continue; }
    if (line.trim() === "") { i++; continue; }
    let para = [line];
    i++;
    while (i < lines.length && lines[i].trim() !== "" && !/^(#{1,3}\s|```|\s*[-*]\s|\s*\d+\.\s|>)/.test(lines[i])) {
      para.push(lines[i]); i++;
    }
    const text = para.join("\n");
    if (/!\[[^\]]*\]\(\s*[^)]*?\s*\)/.test(text)) {
      for (const ln of text.split("\n")) {
        const parts = ln.split(/(!\[[^\]]*\]\(\s*[^)]*?\s*\))/);
        let buf = [];
        for (const part of parts) {
          const im = part.match(/^!\[([^\]]*)\]\(\s*([^)]*?)\s*\)$/);
          if (im && im[2]) {
            if (buf.join("").trim()) blocks.push({ type: "p", text: buf.join("\n") });
            buf = [];
            blocks.push({ type: "image", alt: im[1], url: im[2] });
          } else {
            buf.push(part);
          }
        }
        if (buf.join("").trim()) blocks.push({ type: "p", text: buf.join("\n") });
      }
    } else {
      blocks.push({ type: "p", text });
    }
  }
  return blocks;
}

function mediaCardHTML(b) {
  return `<div class="media-card"><img src="/api/img?url=${encodeURIComponent(b.url)}" loading="lazy" alt="${esc(b.alt)}" onclick="window.open(this.dataset.full,'_blank')" data-full="/api/img?url=${encodeURIComponent(b.url)}">${b.alt ? `<div class="cap">${esc(b.alt)}</div>` : ""}</div>`;
}

function ytCardHTML(b) {
  return `<a class="media-card yt-card" href="https://www.youtube.com/watch?v=${b.vid}" target="_blank" rel="noopener">
    <div class="yt-play"><img src="https://img.youtube.com/vi/${b.vid}/hqdefault.jpg" loading="lazy" alt="miniature"></div>
    <div class="yt-info">
      <div class="yt-title" data-vid="${b.vid}">Chargement du titre…</div>
      <span class="yt-topic">YouTube</span>
      <div class="yt-author" data-vid-author="${b.vid}"></div>
    </div></a>`;
}

function normalizeHtmlImages(md) {
  md = md.replace(/<img[^>]*>/gi, (tag) => {
    const src = tag.match(/src\s*=\s*['"]([^'"]+)['"]/i);
    if (!src) return "";
    const alt = tag.match(/alt\s*=\s*['"]([^'"]*)['"]/i);
    return `\n![${alt ? alt[1] : ""}](${src[1]})\n`;
  });
  return md.replace(/<br\s*\/?>/gi, "\n");
}

function renderMarkdown(mdRaw) {
  const md = normalizeHtmlImages(mdRaw);
  const blocks = parseBlocks(md);
  let html = "";
  const media = [];
  const seen = new Set();
  const addMedia = (cardHtml, key) => {
    if (seen.has(key)) return;
    seen.add(key);
    media.push(cardHtml);
  };
  const extractImgs = (text) => {
    const imgs = [];
    let t = text.replace(/!\[([^\]]*)\]\(\s*([^)]*?)\s*\)/g, (m, alt, url) => {
      if (url) { imgs.push({ alt, url }); return ""; }
      return m;
    });
    if (imgs.length) {
      const s = t.trim();
      if (!s || /[:\u2013-]\s*$/.test(s)) t = "";
    }
    return { t, imgs };
  };
  for (const b of blocks) {
    if (b.type === "image") { addMedia(mediaCardHTML(b), b.url); continue; }
    if (b.type === "youtube") { addMedia(ytCardHTML(b), "yt:" + b.vid); continue; }
    if (b.type === "code") {
      html += `<pre><code data-lang="${esc(b.lang)}">${esc(b.code)}</code></pre>`;
    } else if (b.type === "h") {
      html += `<h${b.level + 1}>${renderInline(esc(b.text))}</h${b.level + 1}>`;
    } else if (b.type === "ul") {
      const lis = b.items.map((it) => {
        const { t, imgs } = extractImgs(it);
        imgs.forEach((im) => addMedia(mediaCardHTML(im), im.url));
        return t.trim() ? `<li>${renderInline(esc(t))}</li>` : "";
      }).join("");
      if (lis) html += `<ul>${lis}</ul>`;
    } else if (b.type === "ol") {
      const lis = b.items.map((it) => {
        const { t, imgs } = extractImgs(it);
        imgs.forEach((im) => addMedia(mediaCardHTML(im), im.url));
        return t.trim() ? `<li>${renderInline(esc(t))}</li>` : "";
      }).join("");
      if (lis) html += `<ol>${lis}</ol>`;
    } else if (b.type === "quote") {
      const { t, imgs } = extractImgs(b.text);
      imgs.forEach((im) => addMedia(mediaCardHTML(im), im.url));
      if (t.trim()) html += `<blockquote>${renderInline(esc(t))}</blockquote>`;
    } else {
      for (const l of b.text.split("\n")) {
        const { t, imgs } = extractImgs(l);
        imgs.forEach((im) => addMedia(mediaCardHTML(im), im.url));
        if (t.trim()) html += `<p>${renderInline(esc(t))}</p>`;
      }
    }
  }
  if (media.length) html += `<div class="media-row">${media.join("")}</div>`;
  return html;
}

function hydrateYouTubeTitles(root) {
  root.querySelectorAll(".yt-title[data-vid]").forEach(async (el) => {
    const vid = el.dataset.vid;
    try {
      const r = await fetch(`/api/yt?v=${vid}`);
      const d = await r.json();
      el.textContent = d.title || "Vidéo YouTube";
      const a = root.querySelector(`[data-vid-author="${vid}"]`);
      if (a && d.author_name) a.textContent = d.author_name;
    } catch { el.textContent = "Vidéo YouTube"; }
  });
}

function addMessage(role, content, save = true) {
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "ai"}`;
  const who = role === "user" ? "Toi" : "Qwen";
  div.innerHTML = `<div class="who">${who}</div><div class="bubble"></div>`;
  const bubble = div.querySelector(".bubble");
  if (role === "user") { bubble.innerHTML = `<p>${renderInline(esc(content))}</p>`; }
  else { bubble.innerHTML = renderMarkdown(content); hydrateYouTubeTitles(bubble); }
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return div;
}

function addAiPlaceholder() {
  const div = document.createElement("div");
  div.className = "msg ai";
  div.innerHTML = `<div class="who">Qwen</div><div class="bubble"><p>⏳ Travail en cours…</p></div>`;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return div;
}

/* ---------------- SSE ---------------- */
function subscribe(cid) {
  if (es) es.close();
  es = new EventSource(`/api/events/${cid}`);
  es.onmessage = (e) => {
    const d = JSON.parse(e.data);
    if (d.type === "busy") setBusy(d.busy);
    else if (d.type === "status") { statusBar.textContent = d.text; statusBar.classList.remove("hidden"); }
    else if (d.type === "log") logLine(d.level || "out", d.text);
    else if (d.type === "think") logLine("think", "💭 " + d.text);
    else if (d.type === "images_found") logLine("out", `🖼 ${d.images.length} images trouvées`);
    else if (d.type === "sudo_required") openSudo(d.reason || "");
    else if (d.type === "chat_updated") { if (d.chat.id === currentChat) { $("#chat-title").textContent = d.chat.title; loadChatList(); } }
    else if (d.type === "answer") {
      document.querySelectorAll(".msg.ai").forEach((m) => {
        if (m.querySelector(".bubble").innerHTML.includes("Travail en cours")) m.remove();
      });
      addMessage("assistant", d.content);
      statusBar.classList.add("hidden");
    }
    else if (d.type === "stopped" || d.type === "error") {
      if (d.type === "error") { logLine("error", d.message); toast("Erreur : " + d.message); }
      statusBar.classList.add("hidden");
      document.querySelectorAll(".msg.ai .bubble").forEach((b) => {
        if (b.innerHTML.includes("Travail en cours")) b.innerHTML = "<p>⏹ Arrêté.</p>";
      });
    }
  };
}

function setBusy(b) {
  busy = b;
  sendBtn.classList.toggle("hidden", b);
  stopBtn.classList.toggle("hidden", !b);
  inputEl.disabled = b;
}

/* ---------------- chats ---------------- */
async function loadChatList() {
  const chats = await api("/api/chats");
  const list = $("#chat-list");
  list.innerHTML = "";
  for (const c of chats) {
    const div = document.createElement("div");
    div.className = "chat-item" + (c.id === currentChat ? " active" : "");
    div.textContent = c.title;
    div.onclick = () => openChat(c.id);
    div.oncontextmenu = (e) => { e.preventDefault(); showChatMenu(e, c); };
    list.appendChild(div);
  }
}

async function openChat(cid) {
  currentChat = cid;
  const chat = await api(`/api/chats/${cid}`);
  $("#chat-title").textContent = chat.title;
  messagesEl.innerHTML = "";
  for (const m of chat.messages) addMessage(m.role, m.content, false);
  loadChatList();
  subscribe(cid);
  if (window.innerWidth < 800) $("#sidebar").classList.add("collapsed");
}

async function newChat() {
  const c = await api("/api/chats", { method: "POST", body: {} });
  await loadChatList();
  openChat(c.id);
}

function showChatMenu(e, chat) {
  const menu = $("#context-menu");
  menu.innerHTML = "";
  const mk = (label, fn, cls = "") => {
    const b = document.createElement("button");
    b.textContent = label; b.className = cls;
    b.onclick = () => { menu.classList.add("hidden"); fn(); };
    menu.appendChild(b);
  };
  mk("🧠 Modifier le prompt système", () => editSystemPrompt(chat));
  mk("✏️ Renommer", () => renameChat(chat));
  mk("🗑 Supprimer", async () => {
    await api(`/api/chats/${chat.id}`, { method: "DELETE" });
    if (currentChat === chat.id) { currentChat = null; messagesEl.innerHTML = ""; $("#chat-title").textContent = "Nouvelle session"; }
    loadChatList();
  }, "danger");
  menu.classList.remove("hidden");
  menu.style.left = Math.min(e.clientX, window.innerWidth - 230) + "px";
  menu.style.top = e.clientY + "px";
}
document.addEventListener("click", (e) => {
  if (!e.target.closest("#context-menu")) $("#context-menu").classList.add("hidden");
});

let syspromptChatId = null;
function editSystemPrompt(chat) {
  syspromptChatId = chat.id;
  $("#sysprompt-text").value = chat.system_prompt || "";
  $("#modal-sysprompt").classList.remove("hidden");
}
async function renameChat(chat) {
  const t = prompt("Nouveau titre :", chat.title);
  if (t) { await api(`/api/chats/${chat.id}`, { method: "PUT", body: { title: t } }); loadChatList(); }
}

/* ---------------- send / stop ---------------- */
async function send() {
  const text = inputEl.value.trim();
  if (!text || busy) return;
  if (!currentChat) await newChat();
  inputEl.value = "";
  inputEl.style.height = "auto";
  addMessage("user", text);
  addAiPlaceholder();
  const r = await fetch(`/api/chats/${currentChat}/send`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: text }),
  });
  if (r.status === 409) {
    toast("Une génération est déjà en cours ⏳ (bouton Stop pour interrompre)");
    document.querySelectorAll(".msg.ai .bubble").forEach((b) => {
      if (b.innerHTML.includes("Travail en cours")) b.parentElement.remove();
    });
  }
}

stopBtn.onclick = async () => {
  if (currentChat) await api(`/api/chats/${currentChat}/stop`, { method: "POST" });
  logLine("warn", "⏹ Stop demandé");
};

inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
inputEl.addEventListener("input", () => {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 180) + "px";
});
sendBtn.onclick = send;

/* ---------------- sudo modal ---------------- */
function openSudo(reason) {
  $("#sudo-cmd").textContent = reason || "commande sudo";
  $("#sudo-password").value = "";
  $("#modal-sudo").classList.remove("hidden");
  $("#sudo-password").focus();
}
$("#btn-sudo-ok").onclick = async () => {
  const pwd = $("#sudo-password").value;
  await api("/api/sudo", { method: "POST", body: { password: pwd } });
  $("#modal-sudo").classList.add("hidden");
  logLine("cmd", "🔐 Mot de passe sudo transmis");
};
$("#btn-sudo-cancel").onclick = async () => {
  await api("/api/sudo", { method: "POST", body: { password: "" } });
  $("#modal-sudo").classList.add("hidden");
};
$("#sudo-password").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#btn-sudo-ok").click(); });

/* ---------------- settings ---------------- */
async function openSettings() {
  const s = await api("/api/settings");
  $("#s-model").value = s.model;
  $("#s-host").value = s.ollama_host;
  $("#s-temp").value = s.temperature;
  $("#s-num-predict").value = s.num_predict;
  $("#s-num-ctx").value = s.num_ctx;
  $("#s-max-steps").value = s.max_steps;
  $("#s-verify").value = s.verify_attempts;
  $("#s-timeout").value = s.command_timeout;
  $("#s-allow-commands").checked = s.allow_commands;
  $("#s-allow-write").checked = s.allow_write_files;
  $("#s-allow-net").checked = s.allow_internet;
  $("#s-think").checked = s.think_mode;
  $("#s-auto-continue").checked = s.auto_continue;
  $("#s-workdir").value = s.workdir;
  $("#s-chats-dir").value = s.chats_dir;
  $("#s-theme").value = s.theme;
  $("#s-font").value = s.font;
  $("#s-font-size").value = s.font_size;
  $("#modal-settings").classList.remove("hidden");
}

$("#btn-save-settings").onclick = async () => {
  const body = {
    model: $("#s-model").value, ollama_host: $("#s-host").value,
    temperature: parseFloat($("#s-temp").value), num_predict: parseInt($("#s-num-predict").value),
    num_ctx: parseInt($("#s-num-ctx").value), max_steps: parseInt($("#s-max-steps").value),
    verify_attempts: parseInt($("#s-verify").value), command_timeout: parseInt($("#s-timeout").value),
    allow_commands: $("#s-allow-commands").checked, allow_write_files: $("#s-allow-write").checked,
    allow_internet: $("#s-allow-net").checked, think_mode: $("#s-think").checked,
    auto_continue: $("#s-auto-continue").checked,
    workdir: $("#s-workdir").value, chats_dir: $("#s-chats-dir").value,
    theme: $("#s-theme").value, font: $("#s-font").value, font_size: parseInt($("#s-font-size").value),
  };
  const s = await api("/api/settings", { method: "POST", body });
  applyDisplay(s);
  $("#modal-settings").classList.add("hidden");
  toast("Paramètres enregistrés ✅");
};

function applyDisplay(s = {}) {
  fetch("/api/settings").then((r) => r.json()).then((st) => {
    const theme = s.theme || st.theme, font = s.font || st.font, fs = s.font_size || st.font_size;
    document.body.className = `theme-${theme} font-${font}`;
    document.body.style.setProperty("--fs", fs + "px");
  });
}

/* ---------------- misc UI ---------------- */
$("#btn-new-chat").onclick = newChat;
$("#btn-settings").onclick = openSettings;
$("#btn-toggle-sidebar").onclick = () => $("#sidebar").classList.toggle("collapsed");
$("#btn-logs").onclick = () => {
  logsVisible = !logsVisible;
  $("#logs-panel").classList.toggle("hidden", !logsVisible);
};
$("#btn-close-logs").onclick = () => { logsVisible = false; $("#logs-panel").classList.add("hidden"); };
$("#btn-clear-logs").onclick = () => ($("#logs-body").innerHTML = "");
document.querySelectorAll(".close-modal").forEach((b) =>
  b.onclick = () => $("#" + b.dataset.target).classList.add("hidden"));
document.querySelectorAll(".modal").forEach((m) =>
  m.addEventListener("click", (e) => { if (e.target === m && m.id !== "modal-sudo") m.classList.add("hidden"); }));
$("#btn-save-sysprompt").onclick = async () => {
  await api(`/api/chats/${syspromptChatId}`, { method: "PUT", body: { system_prompt: $("#sysprompt-text").value } });
  $("#modal-sysprompt").classList.add("hidden");
  toast("Prompt système enregistré 🧠");
};

/* ---------------- init ---------------- */
applyDisplay();
loadChatList();
