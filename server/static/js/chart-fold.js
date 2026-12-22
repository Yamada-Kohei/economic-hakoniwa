// 推移のグラフを折りたたむ（W-344・UI-117）。見出しの横の「グラフをたたむ」で、同じ箱にある .charts
// （グラフだけ）と期間の切り替えを隠す。表や注意の文は隠さない。たたんだかどうかは画面ごと（URL の名前と、
// .charts か箱の id。どちらにも id が無ければ、画面の中で id の無いボタンの何番目か）にこの端末に覚え、
// 次に開いたときもそのままにする。既定は開いたまま。id で覚えるのは、持ち主にだけ出る箱があると、持ち主と
// ほかの国の人で何番目かがずれるため（施設の一覧の帳簿。ネオンの見直し #9524）。.charts の id を先に見る
// のは、id の付いた 1 つの箱に見出しと .charts の組を 2 つ並べても組ごとに覚えるため。番号を id の無い
// ボタンだけで数えるのは、条件で出る id の付いた箱があっても、後ろの id の無い箱の番号がずれないため
// （ネオンの見直し #9638）。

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

/** ボタンの見出しの箱（.section-head）と同じ親にあり、その見出しの後ろ（次の見出しの前まで）にある
 * .charts と、期間の切り替え。1 つの箱に見出しと .charts の組を並べても、組ごとにたたむ。 */
export function foldTargets(button) {
  const head = button.closest(".section-head");
  const box = head?.parentElement;
  if (!box) return { charts: [], range: null };
  const charts = [];
  for (const el of [...box.children].slice([...box.children].indexOf(head) + 1)) {
    if (el.classList.contains("section-head")) break;
    if (el.classList.contains("charts")) charts.push(el);
  }
  return { charts, range: head.querySelector(".chart-range") };
}

/** ボタンの組を指す id（.charts の id、無ければ箱の id。どちらも無ければ ""）。 */
export function foldId(button) {
  const box = button.closest(".section-head")?.parentElement;
  return foldTargets(button).charts.find((el) => el.id)?.id || box?.id || "";
}

/** たたんだかを覚える名前（URL の名前 name と foldId。無ければ id の無いボタンの index 番目）。 */
export function foldKey(button, name, index) {
  return `${name}:${foldId(button) || index}`;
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
    let index = 0;
    if (!foldId(button)) {
      index = seen.get(name) || 0;
      seen.set(name, index + 1);
    }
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
