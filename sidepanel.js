const $ = (id) => document.getElementById(id);
const els = {
  messages: $("messages"), empty: $("empty"), input: $("input"), send: $("sendBtn"),
  status: $("status"), startBtn: $("startBtn"), stopBtn: $("stopBtn"),
  settings: $("settings"), serverUrl: $("serverUrl"),
  serverPassword: $("serverPassword"),
  modelSelect: $("modelSelect"), modelManual: $("modelManual"),
  chip: $("contextChip"), chipLabel: $("contextLabel"),
};

let cfg = { server: "http://127.0.0.1:4096", sessionId: null, model: "", password: "" };
let pendingContext = null, pendingImage = null, busy = false;
let lastElements = [];

async function loadCfg() {
  const s = await chrome.storage.local.get(["server", "sessionId", "model", "password"]);
  cfg = { ...cfg, ...Object.fromEntries(Object.entries(s).filter(([, v]) => v != null)) };
  els.serverUrl.value = cfg.server;
  els.serverPassword.value = cfg.password || "";
  els.modelManual.value = cfg.model || "";
}
async function saveCfg(patch) {
  cfg = { ...cfg, ...patch };
  await chrome.storage.local.set(patch);
}

function setStatus(text, cls = "") { els.status.textContent = text; els.status.className = "status " + cls; }
function updateServerButtons(running) {
  els.startBtn.hidden = running; els.stopBtn.hidden = !running;
}

// Bicara ke native host (helper lokal) yang bisa menyalakan/mematikan `opencode serve`.
let nativePort = null, nativeSeq = 0; const nativeWaiters = {};
function nativeSend(payload) {
  return new Promise((resolve, reject) => {
    try {
      if (!nativePort) {
        nativePort = chrome.runtime.connectNative("com.opencode.starter");
        nativePort.onMessage.addListener((m) => {
          const w = nativeWaiters[m.id];
          if (w) { delete nativeWaiters[m.id]; w.resolve(m); }
        });
        nativePort.onDisconnect.addListener(() => {
          const msg = chrome.runtime.lastError?.message || "host terputus";
          nativePort = null;
          Object.values(nativeWaiters).forEach((w) => w.reject(new Error(msg)));
          for (const k of Object.keys(nativeWaiters)) delete nativeWaiters[k];
        });
      }
      const id = ++nativeSeq;
      nativeWaiters[id] = { resolve, reject };
      nativePort.postMessage({ ...payload, id });
      setTimeout(() => {
        if (nativeWaiters[id]) { delete nativeWaiters[id]; reject(new Error("timeout dari helper lokal")); }
      }, 20000);
    } catch (e) { reject(e); }
  });
}
async function serverAction(action) {
  setStatus(action === "start" ? "Menyalakan server OpenCode…" : "Mematikan server…");
  try {
    const r = await nativeSend({ action, origin: "chrome-extension://" + chrome.runtime.id });
    if (r.ok && r.password && r.password !== cfg.password) await saveCfg({ password: r.password });
    if (r.ok) { await connect(); }
    else setStatus("Gagal " + (action === "start" ? "menyalakan" : "mematikan") + " server: " + (r.error || "?"), "err");
  } catch (e) {
    setStatus("Helper lokal gagal dihubungi — jalankan sekali: python native-host/install.py (Windows) / python3 native-host/install.py (Linux/macOS), lalu restart Chrome. Detail: " + e.message, "err");
  }
}
function addMsg(role, text) {
  els.empty?.remove();
  const d = document.createElement("div");
  d.className = "msg " + role; d.textContent = text;
  els.messages.appendChild(d);
  els.messages.scrollTop = els.messages.scrollHeight;
  return d;
}

// Coba beberapa bentuk path API (server v2 "/api/..." dulu, lalu v1).
// Server v2 butuh Basic auth: user "opencode", password = OPENCODE_SERVER_PASSWORD.
async function req(paths, method, body) {
  let lastErr;
  const headers = { "Content-Type": "application/json" };
  if (cfg.password) headers.Authorization = "Basic " + btoa("opencode:" + cfg.password);
  for (const p of paths) {
    try {
      const r = await fetch(cfg.server.replace(/\/$/, "") + "/" + p, {
        method, headers,
        body: body ? JSON.stringify(body) : undefined,
      });
      if (r.status === 404) continue;
      if (r.status === 204) return {};
      // Root server v2 menyajikan halaman web (HTML) untuk path tak dikenal — bukan API.
      if (!(r.headers.get("content-type") || "").includes("json")) continue;
      const data = await r.json().catch(() => ({}));
      if (r.status === 401 || r.status === 403)
        throw new Error("Server menolak login (401). Klik ■ Berhenti lalu ▶ Mulai server, atau isi password di ⚙.");
      if (!r.ok) throw new Error(data?.error?.message || data?.message || "HTTP " + r.status);
      return data;
    } catch (e) { lastErr = e; if (e.message.startsWith("HTTP 4") || e.message.startsWith("Server menolak")) throw e; }
  }
  throw lastErr || new Error("Server tidak merespons");
}

async function ensureSession() {
  if (cfg.sessionId) return cfg.sessionId;
  const s = await req(["api/session", "session"], "POST", { title: "Chrome extension" });
  const id = s.id || s.sessionID || s.data?.id;
  if (!id) throw new Error("Respons server tidak berisi ID sesi: " + JSON.stringify(s).slice(0, 200));
  await saveCfg({ sessionId: id, server: cfg.server });
  return id;
}

function extractText(data) {
  const parts = data?.parts || data?.data?.parts || [];
  const t = parts.filter((p) => p.type === "text" && p.text).map((p) => p.text).join("\n");
  if (t) return t;
  const info = data?.info || data?.data?.info || {};
  if (Array.isArray(info.content)) return info.content.filter((c) => c.type === "text").map((c) => c.text).join("\n");
  return JSON.stringify(data, null, 2);
}

async function refreshModels() {
  try {
    const d = await req(["api/model", "api/provider", "api/providers", "api/config/providers", "config/providers", "provider"], "GET");
    const providers = d.data || d.providers || d || [];
    const list = Array.isArray(providers) ? providers : Object.values(providers);
    const cur = cfg.model || els.modelSelect.value;
    els.modelSelect.innerHTML = '<option value="">Model default server</option>';
    for (const p of list) {
      // Item datar /api/model: {providerID, id/modelID} = satu model, jangan
      // tertukar — providerID itu providernya, id/modelID itu modelnya.
      const flat = !p.models && p.providerID && (p.modelID || p.id);
      const pid = flat ? p.providerID : (p.id || p.providerID); if (!pid) continue;
      const models = Array.isArray(p.models) ? p.models.map((m) => m.id || m.modelID).filter(Boolean)
        : p.models ? Object.keys(p.models)
        : (flat ? [p.modelID || p.id] : []);
      for (const mid of models) {
        const o = document.createElement("option");
        o.value = `${pid}/${mid}`; o.textContent = `${pid} · ${mid}`;
        if (o.value === cur) o.selected = true;
        els.modelSelect.appendChild(o);
      }
    }
  } catch { /* daftar model gagal -> pakai input manual */ }
}

async function connect() {
  setStatus("Menghubungi server OpenCode…");
  try {
    await req(["api/session", "global/health", "api/health"], "GET");
    setStatus("● Terhubung ke " + cfg.server, "ok");
    updateServerButtons(true);
    await refreshModels();
  } catch (e) {
    setStatus("● Server tidak terhubung — klik ▶ Mulai server" +
      (/login|401/.test(e.message) ? " · " + e.message : ""), "err");
    updateServerButtons(false);
    // Sekali saja: mungkin host tahu password servernya (dibuat saat tombol Mulai).
    if (/401|login/.test(e.message) && !connect._triedNativePw) {
      connect._triedNativePw = true;
      nativeSend({ action: "status" }).then(async (r) => {
        if (r.password && r.password !== cfg.password) {
          await saveCfg({ password: r.password });
          connect();
        }
      }).catch(() => {});
    }
  }
}

// Kendali tab dengan konfirmasi: model hanya boleh mengusulkan aksi dari
// allowlist ini lewat blok ```tab-action JSON; panel meminta izin user untuk
// SETIAP aksi sebelum menjalankannya. Tidak ada JS bebas dari model yang
// pernah dieksekusi di halaman.
const TAB_ACTION_INSTRUCTIONS = "Instruksi panel Chrome: kamu bisa mengendalikan tab browser aktif HANYA dengan membalas satu blok ```tab-action berisi JSON: {\"action\":\"click\",\"selector\":\"...\"} atau {\"action\":\"fill\",\"selector\":\"...\",\"value\":\"...\"} atau {\"action\":\"scroll\",\"selector\":\"...\"} atau {\"action\":\"navigate\",\"url\":\"https://...\"}. Pakai selector PERSIS dari daftar elemen interaktif pada konteks. Boleh ada teks penjelasan sebelum blok. Maksimal satu aksi per balasan; panel akan meminta izin user sebelum menjalankan aksi apa pun. Bila tidak perlu aksi, jawab biasa tanpa blok tab-action.";

function parseTabAction(text) {
  const matches = [...String(text).matchAll(/```tab-action\s*([\s\S]*?)```/g)];
  if (!matches.length) return null;
  try {
    const a = JSON.parse(matches[matches.length - 1][1].trim());
    if (!a || typeof a !== "object" || !["click", "fill", "scroll", "navigate"].includes(a.action)) return null;
    if (a.action === "navigate") {
      const u = new URL(a.url);
      if (!["http:", "https:"].includes(u.protocol)) return null;
      a.url = u.href;
    } else {
      if (typeof a.selector !== "string" || !a.selector || a.selector.length > 300) return null;
      if (a.action === "fill" && typeof a.value !== "string") return null;
    }
    return a;
  } catch { return null; }
}

function describeTabAction(a) {
  const sel = a.selector ? (a.selector.length > 120 ? a.selector.slice(0, 120) + "…" : a.selector) : "";
  if (a.action === "click") return `Klik elemen ${sel}`;
  if (a.action === "scroll") return `Scroll ke elemen ${sel}`;
  if (a.action === "navigate") return `Buka halaman ${a.url}`;
  const meta = lastElements.find((e) => e.selector === a.selector);
  const shown = meta?.type === "password" ? "••••••" : (a.value.length > 60 ? a.value.slice(0, 60) + "…" : a.value);
  return `Isi ${sel} dengan "${shown}"`;
}

async function executeTabAction(a) {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) throw new Error("Tab aktif tidak ditemukan");
  if (a.action === "navigate") {
    await chrome.tabs.update(tab.id, { url: a.url });
    return;
  }
  const [res] = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    args: [a],
    func: (act) => {
      const el = document.querySelector(act.selector);
      if (!el) return { ok: false, error: "Elemen tidak ditemukan: " + act.selector };
      el.scrollIntoView({ block: "center" });
      if (act.action === "click") { el.click(); return { ok: true }; }
      if (act.action === "fill") {
        if (!("value" in el)) return { ok: false, error: "Elemen tidak bisa diisi: " + act.selector };
        el.focus();
        const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value")?.set;
        if (setter) setter.call(el, act.value); else el.value = act.value;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      }
      return { ok: true };
    },
  });
  if (!res?.result?.ok) throw new Error(res?.result?.error || "Aksi gagal dijalankan");
}

function offerTabAction(action) {
  (async () => {
    let tabInfo = "";
    try {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tab) tabInfo = `\nTab: ${tab.title || ""} — ${tab.url || ""}`;
    } catch { /* info tab hanya pelengkap kartu konfirmasi */ }
    const desc = describeTabAction(action);
    const card = document.createElement("div");
    card.className = "msg assistant tab-action-card";
    const label = document.createElement("div");
    label.textContent = `🎮 Model mau menjalankan aksi di tab aktif (menunggu izinmu):\n${desc}${tabInfo}`;
    const btns = document.createElement("div");
    btns.className = "tab-action-btns";
    const runBtn = document.createElement("button");
    runBtn.className = "tab-action-run"; runBtn.textContent = "Jalankan";
    const rejectBtn = document.createElement("button");
    rejectBtn.className = "tab-action-reject"; rejectBtn.textContent = "Tolak";
    btns.append(runBtn, rejectBtn);
    card.append(label, btns);
    els.messages.appendChild(card);
    els.messages.scrollTop = els.messages.scrollHeight;
    const settle = (text) => {
      runBtn.disabled = true; rejectBtn.disabled = true;
      label.textContent = text;
      btns.remove();
    };
    rejectBtn.onclick = () => settle(`Aksi ditolak: ${desc}`);
    runBtn.onclick = async () => {
      settle(`Menjalankan: ${desc} …`);
      try {
        await executeTabAction(action);
      } catch (e) {
        label.textContent = `Aksi gagal: ${desc}\n${e.message}`;
        return;
      }
      label.textContent = `Aksi dijalankan: ${desc}`;
      // Prompt lanjutan otomatis dengan konteks+screenshot terbaru; aksi
      // berikutnya dari model tetap harus dikonfirmasi user lagi.
      try {
        const ctx = await captureTabContext();
        pendingContext = ctx.contextText; pendingImage = ctx.image;
        els.chipLabel.textContent = ctx.label; els.chip.hidden = false;
      } catch { /* tanpa konteks baru, model tetap dapat teks hasil aksi */ }
      send(`Aksi panel sebelumnya berhasil: ${desc}. Konteks halaman terbaru terlampir di pesan ini. Bila tujuan sudah tercapai, jawab selesai tanpa blok tab-action; bila masih perlu aksi, usulkan SATU aksi berikutnya dengan blok tab-action.`, { quiet: true });
    };
  })().catch((e) => addMsg("assistant error", "Tidak bisa menawarkan aksi tab: " + e.message));
}

async function send(text, opts = {}) {
  if (busy || !text.trim()) return;
  busy = true; els.send.disabled = true;
  if (!opts.quiet) addMsg("user", text);
  // Otomatis lampirkan konteks tab aktif terbaru bila user belum klik ＋
  // manual — model tidak bisa tahu isi tab dari teks chat saja. Gagal baca
  // tab (chrome://, PDF, dll) -> kirim teks saja seperti sebelumnya.
  if (!pendingContext && !pendingImage) {
    try {
      const ctx = await captureTabContext();
      pendingContext = ctx.contextText; pendingImage = ctx.image;
    } catch { /* abaikan: tanpa konteks tambahan */ }
  }
  const hadContext = !!(pendingContext || pendingImage);
  const full = (pendingContext ? pendingContext + "\n\n---\n\n" + text : text) +
    (hadContext ? "\n\n---\n\n" + TAB_ACTION_INSTRUCTIONS : "");
  const image = pendingImage;
  pendingContext = null; pendingImage = null; els.chip.hidden = true;
  const typing = addMsg("assistant typing", "OpenCode sedang berpikir…");
  try {
    await connect().catch(() => {});
    const id = await ensureSession();
    const [providerID, ...rest] = (els.modelManual.value.trim() || els.modelSelect.value || cfg.model || "").split("/");
    const modelID = rest.join("/");
    typing.className = "msg assistant";
    try {
      // Alur API v2: prompt itu async — antre, tunggu selesai, lalu baca balasan terakhir.
      if (providerID && modelID) {
        await req([`api/session/${id}/model`], "POST", { model: { providerID, id: modelID } })
          .catch(() => req([`api/session/${id}/model`], "POST", { model: { providerID, modelID } }).catch(() => {}));
      }
      const promptBody = image
        ? { text: full, files: [{ uri: image, name: "screenshot-tab.jpg", description: "Screenshot tab browser yang sedang aktif (tampilan visual halaman)." }] }
        : { text: full };
      await req([`api/session/${id}/prompt`], "POST", promptBody);
      await req([`api/experimental/session/${id}/wait`], "POST", {});
      const msgs = await req([`api/session/${id}/message`], "GET");
      const arr = msgs.data || msgs || [];
      // v2 mengembalikan pesan terbaru-dulu: ambil giliran terakhir (sebelum
      // pesan user terakhir), lalu gabungkan teksnya urut kronologis. Kegagalan
      // server tampil sebagai pesan berfield error — jangan ditelan diam-diam.
      const userIdx = arr.findIndex((m) => m.type === "user");
      const turn = (userIdx >= 0 ? arr.slice(0, userIdx) : arr).slice().reverse();
      const texts = [];
      for (const m of turn) {
        if (m.type !== "assistant") continue;
        for (const c of [...(m.content || []), ...(m.parts || [])])
          if (c.type === "text" && c.text) texts.push(c.text);
      }
      const errRaw = (turn.find((m) => m.error) || arr.find((m) => m.error))?.error;
      const errMsg = typeof errRaw === "string" ? errRaw : errRaw?.message;
      typing.textContent = texts.join("\n") ||
        (errMsg ? "Gagal di server: " + errMsg + "\n\nPilih model yang valid lewat ⚙ bila model tidak tersedia." : "Balasan kosong dari server.");
      const tabAction = parseTabAction(typing.textContent);
      if (tabAction) offerTabAction(tabAction);
    } catch (e2) {
      // Cadangan server lama (v1): POST message langsung membalas.
      const body = { parts: [{ type: "text", text: full }] };
      if (providerID && rest.length) body.model = { providerID, modelID };
      const data = await req([`session/${id}/message`], "POST", body);
      typing.textContent = extractText(data);
      const tabAction = parseTabAction(typing.textContent);
      if (tabAction) offerTabAction(tabAction);
    }
  } catch (e) {
    typing.className = "msg assistant error";
    typing.textContent = "Gagal: " + e.message + "\n\nPastikan server jalan dengan `opencode serve --port 4096`, lalu coba lagi.";
  } finally {
    busy = false; els.send.disabled = false; els.input.focus();
    els.messages.scrollTop = els.messages.scrollHeight;
  }
}

$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = els.input.value; els.input.value = ""; els.input.style.height = "auto";
  send(t.trim());
});
els.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); }
});
els.input.addEventListener("input", () => {
  els.input.style.height = "auto"; els.input.style.height = Math.min(140, els.input.scrollHeight) + "px";
});
$("newChat").addEventListener("click", async () => {
  await saveCfg({ sessionId: null });
  els.messages.innerHTML = '<div class="empty"><div class="big-sparkle">✦</div><h1>Chat baru</h1><p>Mulai percakapan baru.</p></div>';
  els.empty = els.messages.querySelector(".empty");
  els.input.focus();
});
$("toggleSettings").addEventListener("click", () => { els.settings.hidden = !els.settings.hidden; });
$("saveSettings").addEventListener("click", async () => {
  await saveCfg({
    server: els.serverUrl.value.trim().replace(/\/$/, "") || cfg.server,
    password: els.serverPassword.value,
    sessionId: null,
    model: els.modelManual.value.trim() || els.modelSelect.value || "",
  });
  await connect();
});
async function captureTabContext() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) throw new Error("Tab aktif tidak ditemukan");
  const [res] = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    func: () => {
      const selOf = (el) => {
        if (el.id) return "#" + CSS.escape(el.id);
        const parts = [];
        let node = el;
        while (node && node.nodeType === 1 && node !== document.body) {
          if (node.id) { parts.unshift("#" + CSS.escape(node.id)); break; }
          let s = node.tagName.toLowerCase();
          const parent = node.parentElement;
          if (parent) {
            const sibs = [...parent.children].filter((c) => c.tagName === node.tagName);
            if (sibs.length > 1) s += `:nth-of-type(${sibs.indexOf(node) + 1})`;
          }
          parts.unshift(s);
          node = parent;
        }
        return parts.join(" > ");
      };
      const visible = (el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && !el.disabled;
      };
      const elements = [...document.querySelectorAll('a[href],button,input,select,textarea,[role="button"]')]
        .filter(visible)
        .slice(0, 80)
        .map((el) => ({
          selector: selOf(el),
          tag: el.tagName.toLowerCase(),
          type: el.getAttribute("type") || "",
          label: (el.getAttribute("aria-label") || el.innerText || el.placeholder || el.value || el.title || "")
            .replace(/\s+/g, " ").trim().slice(0, 60),
        }));
      return {
        title: document.title, url: location.href,
        selection: (window.getSelection()?.toString() || "").slice(0, 4000),
        text: (document.body?.innerText || "").slice(0, 6000),
        elements,
      };
    },
  });
  const v = res.result;
  lastElements = v.elements || [];
  // Screenshot viewport tab aktif supaya model bisa "melihat" tampilannya,
  // bukan hanya teksnya. Gagal (chrome://, PDF, dll) -> konteks teks saja.
  let image = null;
  try {
    image = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 70 });
  } catch { image = null; }
  const elLines = lastElements.length
    ? lastElements.map((e) => `- ${e.selector} | ${e.tag}${e.type ? " tipe=" + e.type : ""} | "${e.label}"`).join("\n")
    : "(tidak ada elemen interaktif terdeteksi)";
  const contextText = `Konteks halaman web:\nJudul: ${v.title}\nURL: ${v.url}\n\n${v.selection ? "Teks terpilih:\n" + v.selection + "\n\n" : ""}Isi halaman:\n${v.text}\n\nElemen interaktif di halaman (selector untuk aksi tab-action):\n${elLines}`;
  const label = (v.title || v.url).slice(0, 50) + (image ? " · 📷 screenshot" : "");
  return { contextText, image, label };
}

$("attachBtn").addEventListener("click", async () => {
  try {
    const ctx = await captureTabContext();
    pendingContext = ctx.contextText; pendingImage = ctx.image;
    els.chipLabel.textContent = ctx.label;
    els.chip.hidden = false; els.input.focus();
  } catch (e) { addMsg("assistant error", "Tidak bisa membaca halaman: " + e.message); }
});
$("clearContext").addEventListener("click", () => { pendingContext = null; pendingImage = null; lastElements = []; els.chip.hidden = true; });
els.startBtn.addEventListener("click", () => serverAction("start"));
els.stopBtn.addEventListener("click", () => serverAction("stop"));

loadCfg().then(connect);
els.input.focus();
