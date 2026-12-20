// 推移のグラフを折りたたむ（W-344・UI-117）。見出しの横の「グラフをたたむ」で、同じ箱にある .charts
// （グラフだけ）と期間の切り替えを隠す。表や注意の文は隠さない。たたんだかどうかは画面ごと（URL の名前と、
// 箱か .charts の id。どちらにも id が無ければ画面の中で何番目のボタンか）にこの端末に覚え、次に開いたときも
// そのままにする。既定は開いたまま。id で覚えるのは、持ち主にだけ出る箱があると、持ち主とほかの国の人で
// 何番目かがずれるため（施設の一覧の帳簿。ネオンの見直し #9524）。

const STORE = "chart-fold:";

function remembered(key) {
  try {
    return window.localStorage.getItem(STORE + key) === "1";
  } catch {
    return false;
  }
}

function remember(key, folded) {
  try {
    if (folded) window.localStorage.setItem(STORE + key, "1");
    else window.localStorage.removeItem(STORE + key);
  } catch {
    // 覚えられない端末では、その場だけたたむ
  }
}

/** ボタンの見出しの箱（.section-head）と同じ親にある .charts と、期間の切り替え。 */
export function foldTargets(button) {
  const head = button.closest(".section-head");
  const box = head?.parentElement;
  if (!box) return { charts: [], range: null };
  const charts = [...box.children].filter((el) => el.classList.contains("charts"));
  return { charts, range: head.querySelector(".chart-range") };
}

/** たたんだかを覚える名前（URL の名前 name と、箱か .charts の id。無ければ index 番目）。 */
export function foldKey(button, name, index) {
  const box = button.closest(".section-head")?.parentElement;
  const id = box?.id || foldTargets(button).charts.find((el) => el.id)?.id;
  return `${name}:${id || index}`;
}

export function setFolded(button, folded) {
  const { charts, range } = foldTargets(button);
  for (const el of charts) el.hidden = folded;
  if (range) range.hidden = folded;
  button.setAttribute("aria-expanded", String(!folded));
  button.textContent = folded ? button.dataset.openLabel : button.dataset.foldLabel;
}

export function setup(root = document) {
  const seen = new Map();
  for (const button of root.querySelectorAll("button.chart-fold")) {
    if (button.dataset.ready) continue;
    button.dataset.ready = "1";
    const name = button.dataset.foldKey || "page";
    const index = seen.get(name) || 0;
    seen.set(name, index + 1);
    const key = foldKey(button, name, index);
    const { charts } = foldTargets(button);
    if (!charts.length) continue;
    const ids = charts.map((el) => el.id).filter(Boolean);
    if (ids.length) button.setAttribute("aria-controls", ids.join(" "));
    setFolded(button, remembered(key));
    button.hidden = false;
    button.addEventListener("click", () => {
      const folded = button.getAttribute("aria-expanded") === "true";
      setFolded(button, folded);
      remember(key, folded);
    });
  }
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => setup());
  else setup();
}
