// 不具合・要望の報告: 画面のどこからでも開ける。書くのは「何が起きたか・どうしてほしいか」だけで、
// 開いていた画面・ブラウザ・画面の大きさ・直近の JavaScript のエラーは自動で添える（サーバーが島・
// ターン・版・直前の命令を添える）。エラーはページを移っても残るよう sessionStorage に直近の数件を持つ。
// 画面の写真は 1 枚だけ付けられる。選ぶか内容の欄に貼り付けると、送れる大きさに収まるよう、
// 必要なときだけ縮めて JPEG にして base64 で送る（PNG・JPEG は収まれば元のまま）。
// 送れる大きさはサーバーの上限（3MB・縦横 4096）より小さい: 公開サーバーの前段（Caddy）が本文を
// 2MB で断るので、base64 で 4/3 倍になっても 2MB に収まる 1.2MB までにする。

const KEY = "hk-js-errors";
const KEEP = 5;
const SHOT_MAX_BYTES = 1200 * 1000; // 前段の本文の上限 2MB（tools/deploy/prod/caddy/Caddyfile）に base64 で収まる大きさ
const SHOT_SIDES = [2048, 1600, 1280]; // 縮めるときの長い辺（収まらなければ順に小さくする）
const SHOT_SIDE = SHOT_SIDES[0];
const KEEP_AS_IS = 1024 * 1024; // これ以下の PNG・JPEG は縦横が収まれば元のまま送る

function readErrors() {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) || "[]");
  } catch {
    return [];
  }
}

function remember(entry) {
  try {
    const rows = [...readErrors(), entry].slice(-KEEP);
    sessionStorage.setItem(KEY, JSON.stringify(rows));
  } catch {
    // 保存できなくても、報告そのものは送れる
  }
}

const here = () => location.pathname + location.search;

window.addEventListener("error", (e) => {
  remember({
    message: e.message || "error",
    source: e.filename || "",
    line: e.lineno ? `${e.lineno}:${e.colno || 0}` : "",
    page: here(),
    at: new Date().toISOString(),
  });
});

window.addEventListener("unhandledrejection", (e) => {
  const reason = e.reason;
  remember({
    message: interpolate(gettext("未処理の失敗: %(reason)s"), { reason: reason?.message || String(reason) }, true),
    source: "",
    line: "",
    page: here(),
    at: new Date().toISOString(),
  });
});

function csrfToken() {
  const input = document.querySelector("input[name=csrfmiddlewaretoken]");
  if (input) return input.value;
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

function loadImage(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("decode"));
    };
    img.src = url;
  });
}

function readAsDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

// 画面の写真を、サーバーが受ける形（base64 の文字）にする。読めなければ例外。
async function prepareShot(file) {
  const img = await loadImage(file);
  const w = img.naturalWidth;
  const h = img.naturalHeight;
  const plain = file.type === "image/png" || file.type === "image/jpeg";
  if (plain && file.size <= KEEP_AS_IS && Math.max(w, h) <= SHOT_SIDE) {
    return (await readAsDataUrl(file)).split(",")[1];
  }
  for (const side of SHOT_SIDES) {
    const scale = Math.min(1, side / Math.max(w, h));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(w * scale));
    canvas.height = Math.max(1, Math.round(h * scale));
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    for (const quality of [0.85, 0.7, 0.5]) {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
      if (blob && blob.size <= SHOT_MAX_BYTES) return (await readAsDataUrl(blob)).split(",")[1];
    }
  }
  throw new Error("size");
}

const dialog = document.getElementById("bug-report");
if (dialog) {
  const form = dialog.querySelector("form");
  const status = dialog.querySelector(".bug-report-status");
  const send = form.querySelector('button[type="submit"]');
  const history = dialog.querySelector("[data-bug-history]");
  const picker = form.elements.shot;
  const preview = dialog.querySelector(".bug-report-shot-preview");
  let previewUrl = "";

  const clearShot = () => {
    picker.value = "";
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = "";
    preview.hidden = true;
  };
  const setShot = (file) => {
    if (!file || !file.type.startsWith("image/")) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    picker.files = transfer.files;
    showPreview();
  };
  const showPreview = () => {
    const file = picker.files && picker.files[0];
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = file ? URL.createObjectURL(file) : "";
    preview.hidden = !file;
    if (file) preview.querySelector("img").src = previewUrl;
  };
  picker.addEventListener("change", showPreview);
  dialog.querySelector("[data-bug-shot-clear]").addEventListener("click", clearShot);
  form.elements.what.addEventListener("paste", (e) => {
    const item = [...(e.clipboardData ? e.clipboardData.items : [])].find((i) =>
      i.type.startsWith("image/"),
    );
    if (!item) return;
    e.preventDefault();
    setShot(item.getAsFile());
  });

  const loadReports = async () => {
    history.textContent = gettext("読み込んでいます…");
    try {
      const res = await fetch(dialog.dataset.url, { credentials: "same-origin" });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      const rows = data.reports.slice(0, 10);
      history.replaceChildren();
      if (!rows.length) {
        history.textContent = gettext("送った報告はありません");
        return;
      }
      const list = document.createElement("ul");
      for (const report of rows) {
        const item = document.createElement("li");
        const heading = document.createElement("p");
        const date = new Date(report.created_at).toLocaleDateString(document.documentElement?.lang || "ja-JP");
        heading.textContent = interpolate(
          gettext("#%(id)s ・ %(date)s ・ %(status)s"),
          { id: report.id, date, status: report.status_name }, true,
        );
        item.append(heading);
        if (report.reply) {
          const reply = document.createElement("p");
          reply.textContent = report.reply;
          reply.style.whiteSpace = "pre-wrap";
          item.append(reply);
        }
        list.append(item);
      }
      history.append(list);
    } catch {
      history.textContent = gettext("送った報告を読み込めませんでした。通信を確かめて、もう一度開いてください。");
    }
  };

  const close = () => (dialog.close ? dialog.close() : dialog.removeAttribute("open"));
  const open = () => {
    status.textContent = "";
    clearShot();
    if (dialog.showModal) dialog.showModal();
    else dialog.setAttribute("open", "");
    form.elements.what.focus();
    loadReports();
  };
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-bug-open]")) open();
    if (e.target.closest("[data-bug-close]")) close();
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!form.reportValidity()) return;
    send.disabled = true;
    status.textContent = gettext("送っています…");
    const body = {
      text: form.elements.what.value,
      kind: form.elements.kind.value,
      url: here(),
      client: {
        viewport: interpolate(
          gettext("%(viewport)s (画面 %(screen)s, 倍率 %(ratio)s)"),
          { viewport: `${innerWidth}x${innerHeight}`, screen: `${screen.width}x${screen.height}`, ratio: devicePixelRatio }, true,
        ),
        user_agent: navigator.userAgent,
        language: navigator.language,
        js_errors: readErrors(),
      },
    };
    const file = picker.files && picker.files[0];
    if (file) {
      try {
        body.screenshot = await prepareShot(file);
      } catch {
        status.textContent = gettext(
          "画面の写真を読めませんでした。「外す」を押すか、別の写真を選んでください。",
        );
        send.disabled = false;
        return;
      }
    }
    try {
      const res = await fetch(dialog.dataset.url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        status.textContent = data.error || interpolate(gettext("送れませんでした（%(status)s）"), { status: res.status }, true);
        return;
      }
      status.textContent = data.message || gettext("ありがとうございます。");
      form.reset();
      clearShot();
      loadReports();
      setTimeout(close, 1800);
    } catch {
      status.textContent = gettext("送れませんでした。通信を確かめてください。");
    } finally {
      send.disabled = false;
    }
  });
}
