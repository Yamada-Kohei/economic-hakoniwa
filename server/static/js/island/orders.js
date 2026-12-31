// 命令の列: 次のターンに上から実行する命令を並べる。行政力（1ターンに実行できる命令の数）を
// 超えた所から下は次のターンに回る。名前の変更は行政力を使わない。
// 保存は 1 件ずつ（足す・消す・並べ替える。UI-74）。サーバーが列の最後に足し、消すのも番号で 1 つ
// だけなので、2 つの画面で開いても片方で足した命令は消えない。各ページの右の欄は命令を足す入力欄
// だけで、列の並べ替え・取り消し・前のターンの結果は命令のページ（/islands/<島>/orders/）1 か所。
// 足した命令が打ち間違いに見えるか戻せない命令なら、サーバーが確かめの文を返すので、聞いてから
// confirm を付けて送り直す（UI-75。どの画面から足しても、この add を通る）。
// 島の画面では政策と金融の命令の入力欄をすべて出し、財政・金融の画面では options.forms で選んだ
// 入力欄だけを出す。
// 文言は多言語の形（gettext）で書き、訳は base.html が先に読み込む /jsi18n/ の
// カタログから来る（docs/i18n.md の JS の節）。埋め込みは %(名前)s の置き場と interpolate。

import { turnDate } from "../calendar.js";
import { confirmOrders, escapeHtml, getJson, sendJson } from "./api.js";

// 政策の命令の入力欄の値の形（ほかの欄は数）
const TEXT_FIELDS = new Set(["good", "side", "kind", "unsold", "issue_term", "underwrite_term", "entry", "large_store"]);
const FLAG_FIELDS = new Set(["independent", "stop", "approve", "auto", "revoke"]); // "true" / "false"
// 指値と値段は見せる単位で小数も書ける（W-30。サーバーが計算の単位に直して丸める）
const INT_FIELDS = ["minimum_wage", "bond_trade", "issue", "underwrite", "deposit_insurance", "turns"];
// 中身のない命令（項目を入れなくても足せる）
const EMPTY_OK = new Set(["grant_bank_license", "open_stock_exchange", "grant_exchange_license"]);
// 1 度だけ出せばよい命令（同じ向きの同じ命令が命令の列に待っている間は、もう 1 つ足さない。
// 向き: 許可を出すか取り消すか）
const ONCE = new Set(["open_stock_exchange", "grant_exchange_license", "grant_bank_license"]);
const sameWay = (a, b) => Boolean(a?.revoke) === Boolean(b?.revoke);
// 知らせに出す命令の名前。許可の取り消しは、命令の列の文（display.describe_order）と同じく
// 「名前: 取り消し」にして、許す命令と見分けられるようにする
const orderName = (defs, kind, payload) => {
  const name = defs.orders[kind]?.name || kind;
  return kind === "grant_exchange_license" && payload?.revoke ? `${name}: ${pgettext("証券取引所の許可", "取り消し")}` : name;
};

/** 解雇の決まり（LB-43）の選ぶ欄: 今の段（決めていなければ経済体制の既定）と、段ごとの決まり。 */
function dismissalField(p) {
  if (!p.dismissal_choices) return "";
  const now = p.dismissal || p.dismissal_default;
  const name = `${p.dismissal_choices[now] || now}${p.dismissal ? "" : gettext("・経済体制の既定")}`;
  const choices = Object.entries(p.dismissal_choices)
    .map(([k, label]) => {
      const t = p.dismissal_terms[k];
      return `<option value="${escapeHtml(k)}">${interpolate(gettext("%(label)s（月 %(rate)s% まで・手当 %(months)s か月分）"), { label: escapeHtml(label), rate: t.rate, months: t.months }, true)}</option>`;
    })
    .join("");
  return `<label>${interpolate(gettext("解雇の決まり（今: %(name)s）"), { name: escapeHtml(name) }, true)} <select name="dismissal"><option value="">${gettext("変えない")}</option>${choices}</select></label>
          <p class="hint">${interpolate(gettext("売れ行きが落ちても、施設が1か月に減らせる人は前の月の決まった割合と、自然に辞める人（月 %(attrition)s%）まで。余った人は雇ったまま賃金を払い、作る量だけ落とします。強いほど不況で失業が増えにくい代わりに、余った人の賃金と解雇手当で会社の採算が悪くなります。計画経済の国営施設、運送業・港・海運業・商社・銀行・店、畑の農場は外です。次のターンの雇用から効きます。"), { attrition: p.dismissal_attrition }, true)}</p>`;
}

/** 子育ての手当（PO-77）の入力欄と、上限まで払った時の 1 年の額。切り替えが切の世界では、今の政策に
 * 手当の値がないので出さない。 */
function allowanceField(p) {
  if (p.child_allowance == null) return "";
  const cost = p.child_allowance_text ? `
          <p class="hint">${escapeHtml(p.child_allowance_text)}</p>` : "";
  return `<label>${gettext("子育ての手当（子ども 1 人に平均賃金の %）")} <input name="child_allowance" type="number" min="0" max="${p.child_allowance_max}" step="0.1" placeholder="${p.child_allowance}"></label>${cost}`;
}

/** 予算の入力欄に添える目安（去年に使った額・いちばん使った月の年換算・使い切れない額の目安）。 */
function budgetHint(guide) {
  if (!guide) return "";
  const limit = guide.limit === "—" ? "" : interpolate(gettext("・使い切れない額の目安 %(limit)s"), { limit: guide.limit }, true);
  const title = guide.note ? ` title="${escapeHtml(guide.note)}"` : "";
  return `<small class="budget-hint"${title}>${interpolate(gettext("去年 %(last)s・最大の月の年換算 %(peak)s"), { last: escapeHtml(guide.last_year), peak: escapeHtml(guide.peak_year) }, true)}${escapeHtml(limit)}${guide.standing_year ? interpolate(gettext("・決まった買い（1年）%(standing)s・穀物の買い足し（去年）%(refill)s"), { standing: escapeHtml(guide.standing_year), refill: escapeHtml(guide.food_refill_year) }, true) : ""}</small>`;
}

/** 書き換えが断られたときの文（形の誤り・数の上限・更新中など）。 */
function failure(res) {
  const details = res.data.details?.length ? interpolate(gettext("（%(details)s）"), { details: res.data.details.join(gettext("、")) }, true) : "";
  return `${res.data.error || gettext("保存に失敗しました。")}${details}`;
}

/**
 * 命令の列の数と行政力の短い文（帯と右の欄の 1 行。サーバーの帯 web/orders_bar.html と同じ数え方）。
 * 先頭の命令は、1 ターンの行政力を超えてもそのターンの行政力をすべて使って実行される。
 */
export function queueSummary(items, adminPower) {
  let used = 0;
  let late = 0;
  for (const o of items) {
    used += used === 0 ? Math.min(o.cost, adminPower) : o.cost;
    if (used > adminPower) late++;
  }
  const total = items.reduce((s, o) => s + o.cost, 0);
  const rest = late ? interpolate(gettext("・%(late)s 件は次のターン以降に回ります"), { late }, true) : "";
  return interpolate(gettext("次のターンの命令 %(count)s 件（行政力 %(total)s／%(admin_power)s）%(rest)s"), { count: items.length, total, admin_power: adminPower, rest }, true);
}

/**
 * 命令のページに出す、並べておける数の 1 行（OV-30）。上限は次のターンの行政力の決めた月数分
 * （少なくとも決めた件数）で、サーバーの答えの max_queue。行政力が下がって列が上限を超えても、
 * 並べてある命令は消えず、上限を下回るまで新しく足せないだけ。
 */
export function queueRoom(count, limit) {
  if (!limit) return "";
  if (count < limit) return interpolate(gettext("並べておけるのは %(limit)s 件までです（行政力に合わせて変わります）。"), { limit }, true);
  return interpolate(gettext("並べておけるのは %(limit)s 件までで、いまは列がいっぱいです。並べてある命令は消えませんが、%(limit)s 件を下回るまで新しく足せません（行政力が上がると増えます）。"), { limit }, true);
}

/** ページの上の帯（data-orders-bar-text）の数を、今の列に合わせる。 */
export function updateBar(items, adminPower) {
  const text = queueSummary(items, adminPower);
  for (const el of globalThis.document?.querySelectorAll?.("[data-orders-bar-text]") || []) el.textContent = text;
}

export class OrderQueue {
  /**
   * el: 欄の要素（data-url に命令の列の API の URL、data-page に命令のページの URL）
   * options: forms（出す入力欄の命令の種類の並び。なければ島の画面の並び）、heading（見出し）、
   *   good（資源を選ぶ欄で初めに選んでおく資源。市場の画面で選んだ資源）、
   *   page（true なら命令のページ: 列の全部・並べ替え・取り消し・前のターンの結果を出し、入力欄は
   *   出さない。省けば各ページの右の欄: 入力欄と列の数の 1 行だけ。UI-74）
   */
  constructor(el, defs, map, options = {}) {
    this.el = el;
    this.defs = defs;
    this.map = map;
    this.url = el.dataset.url;
    this.itemsUrl = `${this.url}/items`;
    this.sequenceUrl = `${this.url}/sequence`;
    this.pageUrl = el.dataset.page || `${this.url.replace("/api/islands/", "/islands/")}/`;
    this.page = Boolean(options.page);
    this.forms = options.forms || null;
    this.heading = options.heading || gettext("命令");
    this.good = options.good || "";
    this.items = [];
    this.recent = [];
    this.adminPower = 0;
    this.maxQueue = 0;
    this.mine = true;
    this.warnings = new Map(); // 命令の番号 → 文
    this.message = "";
    this.saving = Promise.resolve();
    el.addEventListener("click", (e) => this.handleClick(e));
    el.addEventListener("submit", (e) => this.handleSubmit(e));
    el.addEventListener("change", (e) => {
      if (e.target.form?.dataset.form === "set_warehouse_standing") this.standingQuantityLabel(e.target.form);
    });
    // 政策の欄を開いたままにする（列を描き直しても閉じないように）
    el.addEventListener("toggle", (e) => {
      const key = e.target.dataset?.policy;
      if (key) this.open[key] = e.target.open;
    }, true);
    this.policy = null;
    this.powerGood = "";
    this.open = {}; // 欄（data-policy）→ 開いているか
    this.load();
  }

  async load() {
    try {
      this.apply(await getJson(this.page ? `${this.url}?check=1` : this.url));
    } catch {
      this.message = gettext("命令一覧を取得できませんでした。");
    }
    this.render();
  }

  apply(data) {
    this.policy = data.policy || this.policy;
    this.powerGood = data.power_good || this.powerGood;
    this.items = data.orders.map((o) => ({ id: o.id, kind: o.kind, payload: o.payload, cost: o.cost, text: o.text }));
    this.mine = this.items.every((o) => o.id != null);
    this.recent = data.recent || this.recent;
    this.adminPower = data.admin_power;
    this.maxQueue = data.max_queue ?? this.maxQueue; // 前もって並べておける命令の数（OV-30）
    if (data.warnings) this.warnings = new Map(data.warnings.map((w) => [w.id, w.text]));
    updateBar(this.items, this.adminPower);
  }

  /**
   * 命令を 1 つ、列の最後に足して保存する（POST .../orders/items。UI-74）。保存が済むと解決する
   * Promise を返す（結果は this.message）。サーバーが最後に足すので、ほかの画面で足した命令は消えない。
   * 打ち間違いに見えるか戻せない命令なら、サーバーが返す確かめの文で聞き、はいなら confirm を付けて
   * 送り直す（UI-75）。今の島で実行できなければ、そのわけも this.message に入れる。
   */
  add(kind, payload) {
    const name = orderName(this.defs, kind, payload);
    this.message = interpolate(gettext("「%(name)s」を保存中です。"), { name }, true);
    this.render();
    return this.send(async () => {
      // 先に押した分の答えが届いてから確かめる（続けて 2 回押しても、足すのは 1 つ）
      if (ONCE.has(kind) && this.items.some((o) => o.kind === kind && sameWay(o.payload, payload))) {
        return { message: interpolate(gettext("「%(name)s」は、もう命令の列に入っています。"), { name }, true) };
      }
      let res = await sendJson(this.itemsUrl, "POST", { kind, payload });
      if (!res.ok && res.data.confirm) {
        if (!confirmOrders(res.data.confirm)) return { message: gettext("命令を追加しませんでした。") };
        res = await sendJson(this.itemsUrl, "POST", { kind, payload, confirm: true });
      }
      if (!res.ok) return { message: failure(res), reload: true };
      const warning = res.data.warning ? interpolate(gettext("（現状では実行できません: %(warning)s）"), { warning: res.data.warning }, true) : "";
      // 通るが思った通りに動かないと分かっている命令への注意（港も船もない島の契約など）
      const notes = (res.data.notes || []).map((n) => interpolate(gettext("（注意: %(note)s）"), { note: n }, true)).join("");
      return { data: res.data, message: interpolate(gettext("「%(name)s」を命令に追加しました。%(warning)s"), { name, warning: warning + notes }, true) };
    });
  }

  /** 列の i 番目の命令を消す（DELETE .../orders/items/<番号>）。 */
  remove(i) {
    const order = this.items[i];
    if (!order) return this.saving;
    return this.send(async () => {
      const res = await sendJson(`${this.itemsUrl}/${order.id}`, "DELETE");
      if (res.ok) return { data: res.data, message: gettext("命令を消しました。") };
      return { data: res.data.orders ? res.data : null, message: failure(res), reload: !res.data.orders };
    });
  }

  /** 列の i 番目と j 番目を入れ替える（POST .../orders/sequence に上からの命令の番号を送る）。 */
  move(i, j) {
    if (j < 0 || j >= this.items.length) return this.saving;
    const ids = this.items.map((o) => o.id);
    [ids[i], ids[j]] = [ids[j], ids[i]];
    return this.sequence(ids, gettext("順番を変えました。"));
  }

  /** 列の i 番目を一番上へ動かし、ほかは順のまま 1 つずつ下げる（掲示板 t/25 #64・#73、倭国さん）。 */
  toTop(i) {
    if (i <= 0 || i >= this.items.length) return this.saving;
    const ids = this.items.map((o) => o.id);
    ids.unshift(...ids.splice(i, 1));
    return this.sequence(ids, gettext("一番上へ動かしました。"));
  }

  /** 並べ替えた列（上からの命令の番号）を POST .../orders/sequence で送る。 */
  sequence(ids, message) {
    return this.send(async () => {
      const res = await sendJson(this.sequenceUrl, "POST", { ids });
      if (res.ok) return { data: res.data, message };
      return { message: failure(res), reload: true };
    });
  }

  /** 書き換えを 1 つずつ順に送る（先に押した操作の答えが後から来て上書きしないように）。 */
  send(task) {
    this.saving = this.saving
      .then(async () => {
        const { data, message, reload } = await task();
        if (data) this.apply(data);
        this.message = message;
        if (reload) await this.load();
        this.render();
      })
      .catch(() => {
        this.message = gettext("保存に失敗しました。通信を確かめてください。");
        this.render();
      });
    return this.saving;
  }

  render() {
    const summary = escapeHtml(queueSummary(this.items, this.adminPower));
    if (!this.page) {
      // 各ページの右の欄: 命令を足す入力欄と、列の数の 1 行だけ（並べ替え・取り消しは命令のページ）
      this.el.innerHTML = `
        <h2>${escapeHtml(this.heading)}</h2>
        <p class="orders-brief">${summary} <a href="${escapeHtml(this.pageUrl)}">${gettext("命令のページで並べ替え・取り消し・前のターンの結果を見る")}</a></p>
        <p class="message" aria-live="polite">${escapeHtml(this.message)}</p>
        ${this.forms ? this.chosenForms() : this.islandForms()}`;
      const standing = this.el.querySelector('[data-form="set_warehouse_standing"]');
      if (standing) this.standingQuantityLabel(standing);
      return;
    }
    let used = 0;
    let cut = false;
    const rows = this.items.map((o, i) => {
      // 1ターンの行政力を超える命令も、先頭ならそのターンの行政力をすべて使って実行される
      const cost = used === 0 ? Math.min(o.cost, this.adminPower) : o.cost;
      used += cost;
      const late = used > this.adminPower;
      const divider = late && !cut ? `<li class="divider">${gettext("以下は行政力が不足するため、次のターン以降に実行されます")}</li>` : "";
      if (late) cut = true;
      const warning = this.warnings.get(o.id);
      const buttons = this.mine ? `
          <span class="order-buttons">
            <button type="button" data-top="${i}" aria-label="${gettext("一番上へ")}" title="${gettext("一番上へ")}"${i === 0 ? " disabled" : ""}>⤒</button>
            <button type="button" data-move="-1" data-index="${i}" aria-label="${gettext("上へ")}"${i === 0 ? " disabled" : ""}>↑</button>
            <button type="button" data-move="1" data-index="${i}" aria-label="${gettext("下へ")}"${i === this.items.length - 1 ? " disabled" : ""}>↓</button>
            <button type="button" data-remove="${i}" aria-label="${gettext("消す")}">×</button>
          </span>` : "";
      return `${divider}
        <li class="${late ? "late" : ""}">
          <span class="order-text">${i + 1}. ${escapeHtml(o.text)} <small>${interpolate(gettext("（行政力 %(cost)s）"), { cost: o.cost }, true)}</small></span>
          ${warning ? `<span class="warning">${interpolate(gettext("現状では実行できません: %(warning)s"), { warning: escapeHtml(warning) }, true)}</span>` : ""}${buttons}
        </li>`;
    });
    const recent = this.recent.map((o) => {
      const mark = o.status === "done" ? gettext("実行") : gettext("失敗");
      const reason = o.reason ? `: ${escapeHtml(o.reason)}` : "";
      const when = o.turn != null ? escapeHtml(turnDate(o.turn)) : "-";
      return `<li class="${o.status}">${when} ${mark} ${escapeHtml(o.text)}${reason}</li>`;
    });
    const empty = gettext("命令はありません。命令は地図・市場・財政などの各ページの右の欄から足します。");
    this.el.innerHTML = `
      <h2>${escapeHtml(this.heading)}</h2>
      <p>${summary}</p>
      ${this.mine && this.maxQueue ? `<p class="hint">${escapeHtml(queueRoom(this.items.length, this.maxQueue))}</p>` : ""}
      <ol class="order-list">${rows.join("") || `<li class="muted">${empty}</li>`}</ol>
      <p class="message" aria-live="polite">${escapeHtml(this.message)}</p>
      <h3>${gettext("前のターンまでの命令の結果")}</h3>
      <ul class="recent">${recent.join("") || `<li class="muted">${gettext("なし")}</li>`}</ul>`;
  }

  standingQuantityLabel(form) {
    const labels = { buy: gettext("1ターンに買う量"), sell: gettext("1ターンに売る量"), reserve: gettext("備蓄の目標量") };
    form.querySelector("[data-standing-quantity]").textContent = labels[form.elements.kind.value] || gettext("1ターンの売り買いの量／備蓄の目標量");
  }

  handleClick(e) {
    const button = e.target.closest("button");
    if (!button) return;
    if (button.dataset.move) {
      const i = Number(button.dataset.index);
      this.move(i, i + Number(button.dataset.move));
    } else if (button.dataset.top) {
      this.toTop(Number(button.dataset.top));
    } else if (button.dataset.remove) {
      this.remove(Number(button.dataset.remove));
    } else if (button.dataset.stopSubsidy) {
      const s = this.policy?.subsidies?.[Number(button.dataset.stopSubsidy)];
      if (s) this.add("set_subsidy", s.stop);
    } else if (button.dataset.stopStanding) {
      const payload = { good: button.dataset.stopStanding };
      payload.kind = "stop";
      this.add("set_warehouse_standing", payload);
    } else if (button.dataset.editStanding) {
      const item = this.policy?.warehouse_standing?.[button.dataset.editStanding];
      const form = this.el.querySelector('[data-form="set_warehouse_standing"]');
      if (item && form) {
        for (const key of ["good", "kind", "quantity", "limit", "release"]) form.elements[key].value = item[key] ?? "";
        form.elements.turns.value = item.remaining ?? "";
        this.standingQuantityLabel(form);
      }
    }
  }

  /** 島の画面の入力欄: 国名の変更と、政策の命令・金融の命令（それぞれ開け閉めできる欄）。 */
  islandForms() {
    // 取引所の欄は、この島で意味のあるものだけ（計画経済の島・もう取引所のある島には出さない。
    // 許可の欄は許可制の混合経済だけ。市場経済は許可が要らない。設計書 16 SM-04）
    const forms = this.financeForms();
    const show = this.policy?.exchange_forms || { open: true, license: true };
    if (!show.open) delete forms.open_stock_exchange;
    if (!show.license) delete forms.grant_exchange_license;
    const finance = Object.values(forms).join("");
    return `
      <form class="actions" data-form="rename-island">
        <label>${gettext("国名の変更")} <input name="name" maxlength="32" required></label>
        <button type="submit">${gettext("命令に追加")}</button>
      </form>
      ${this.section("policy", gettext("国の政策の命令"), Object.values(this.policyForms()).join(""))}
      ${finance ? this.section("finance", gettext("金融の命令"), finance) : ""}`;
  }

  /** 資源を選ぶ欄で初めに選んでおく資源を変える（市場の画面で資源を切り替えたとき）。 */
  setGood(good) {
    this.good = good;
    this.render();
  }

  /** 資源の選択肢。選んでいる資源（this.good）に印を付ける。 */
  /** 軽く動かすと戻らない命令の注意（W-255。/api/defs の orders の caution）。ない命令は空。 */
  caution(kind) {
    const text = this.defs.orders?.[kind]?.caution;
    return text ? `<p class="hint order-caution">${interpolate(gettext("注意: %(text)s"), { text: escapeHtml(text) }, true)}</p>` : "";
  }

  goodOptions(entries, label) {
    return entries
      .map(([g, d]) => `<option value="${g}"${g === this.good ? " selected" : ""}>${escapeHtml(label(d))}</option>`)
      .join("");
  }

  section(key, title, body) {
    if (!body) return "";
    return `
      <details data-policy="${key}" ${this.open[key] ? "open" : ""}>
        <summary>${title}</summary>
        <p class="muted">${gettext("空欄の項目は変えません。欄の薄い数字が今の値です。")}</p>
        ${body}
      </details>`;
  }

  /** 財政・金融の画面の入力欄: options.forms で選んだ命令の入力欄だけを、その順に。 */
  chosenForms() {
    const all = { ...this.policyForms(), ...this.financeForms() };
    const body = this.forms.map((kind) => all[kind] || "").join("");
    if (!body) return "";
    return `<p class="muted">${gettext("空欄の項目は変えません。欄の薄い数字が今の値です。")}</p>${body}`;
  }

  /**
   * 国の政策の命令（税率・予算・最低賃金と失業手当・国の倉庫の売り買い・公共料金の上限）の入力欄。
   * 命令の種類 → 入力欄の HTML。
   */
  policyForms() {
    const p = this.policy;
    if (!p) return {};
    const num = (name, value, attrs = "") =>
      `<input name="${name}" type="number" min="0" ${attrs} placeholder="${value}">`;
    const budget = Object.entries(p.budget)
      .map(([item, b]) => `<label>${escapeHtml(b.name)} ${num(item, b.amount, 'step="1"')}${budgetHint(b.guide)}</label>`)
      .join("");
    const goods = this.goodOptions(
      Object.entries(this.defs.goods).filter(([g]) => g !== this.powerGood),
      (d) => interpolate(gettext("%(name)s（%(unit)s）"), { name: d.name, unit: d.unit }, true),
    );
    const power = this.defs.goods[this.powerGood];
    const cap = p.price_cap[this.powerGood] || 0;
    const standing = Object.values(p.warehouse_standing || {})
      .filter((s) => !this.good || s.good === this.good)
      .map((s) => {
        const last = s.last;
        const result = last ? `<p>${interpolate(gettext("前のターン: 出した量 %(offered)s・約定 %(filled)s・使ったお金 %(spent)s"), { offered: escapeHtml(last.offered), filled: escapeHtml(last.filled), spent: escapeHtml(last.spent) }, true)}${last.reason_name ? interpolate(gettext("・減らした理由 %(reason)s"), { reason: escapeHtml(last.reason_name) }, true) : ""}${last.paused ? interpolate(gettext("・休止（%(why)s）"), { why: escapeHtml(last.paused_name || (last.paused === "manual" ? gettext("同じ品目の命令") : gettext("逆の向きの注文"))) }, true) : ""}</p>` : "";
        return `<div><p>${escapeHtml(s.text)}</p>${result}<button type="button" data-edit-standing="${escapeHtml(s.good)}">${gettext("変更する")}</button><button type="button" data-stop-standing="${escapeHtml(s.good)}">${gettext("止める命令")}</button></div>`;
      }).join("");
    return {
      set_taxes: `
        <form class="actions" data-form="set_taxes">
          <strong>${gettext("税率（%）")}</strong>
          <label>${gettext("所得税")} ${num("income_tax", p.income_tax, 'max="100" step="0.1"')}</label>
          <label>${gettext("法人税")} ${num("corporate_tax", p.corporate_tax, 'max="100" step="0.1"')}</label>
          <label>${gettext("消費税")} ${num("consumption_tax", p.consumption_tax, 'max="100" step="0.1"')}</label>
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`,
      set_budget: `
        <form class="actions" data-form="set_budget">
          <strong>${gettext("年の予算")}</strong>${budget}
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`,
      set_public_works: `
        <form class="actions" data-form="set_public_works">
          <strong>${interpolate(gettext("役所の決まった事業（今: %(state)s）"), { state: p.public_works_auto ? gettext("動いている") : gettext("止めている") }, true)}</strong>
          <p class="hint">${gettext("命令の工事がなくても、役所が公共事業費の月割りの残りで、上下水道の足りない町と、施設と町のまわりの道路の工事を1ターンに1か所分ずつ並べます。資材は国の倉庫から使わずに市場で買い、命令で並べた工事の後に進めます。止めると、命令で並べた工事と手入れだけになります。")}</p>
          <label><select name="auto"><option value="true">${gettext("始める")}</option><option value="false">${gettext("止める")}</option></select></label>
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`,
      set_labor_policy: `
        <form class="actions" data-form="set_labor_policy">
          <strong>${gettext("賃金と失業手当")}</strong>
          ${this.caution("set_labor_policy")}
          <label>${gettext("最低賃金（0 で決めない）")} ${num("minimum_wage", p.minimum_wage, 'step="1"')}</label>
          <label>${gettext("失業手当（平均賃金の %）")} ${num("unemployment_benefit", p.unemployment_benefit, 'max="100" step="1"')}</label>
          ${allowanceField(p)}
          ${dismissalField(p)}
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`,
      warehouse_trade: `
        <form class="actions" data-form="warehouse_trade">
          <strong>${gettext("国の倉庫のこのターンの売り買い")}</strong>
          <p class="hint">${gettext("このターンの市場に、指値で売り・買いの注文を出します。売れるのは、国の工事・インフラの維持・設備の直しが倉庫の物を先に使った残りまでです。買いは年の予算の「国の倉庫の買い入れ費」の範囲で注文します。")}</p>
          <label>${gettext("資源")} <select name="good">${goods}</select></label>
          <label><select name="side"><option value="sell">${gettext("売る")}</option><option value="buy">${gettext("買う")}</option></select></label>
          <label>${gettext("量")} <input name="quantity" type="number" min="0.1" step="0.1" required></label>
          <label>${gettext("指値（1単位、買いは必須）")} <input name="limit" type="number" min="0" step="any"></label>
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`,
      set_warehouse_standing: `
        <form class="actions" data-form="set_warehouse_standing">
          <strong>${gettext("国の倉庫の決まった売り買い")}</strong>
          ${standing || `<p class="muted">${gettext("設定はありません。")}</p>`}
          <p class="hint">${gettext("品目ごとに1つ。置き直すと入れ替わります。置いた次のターンから動き、結果は市場の画面に出ます。買いは穀物の備蓄の後に予算の残りを使い、足りなければ比例で減らします。備蓄は安いときに目安まで買い、高いときに放出します。")}</p>
          <label>${gettext("資源")} <select name="good">${goods}</select></label>
          <label>${gettext("種類")} <select name="kind"><option value="buy">${gettext("買う")}</option><option value="sell">${gettext("売る")}</option><option value="reserve">${gettext("備蓄")}</option><option value="stop">${gettext("やめる")}</option></select></label>
          <label><span data-standing-quantity>${gettext("1ターンの売り買いの量／備蓄の目標量")}</span> <input name="quantity" type="number" min="0" step="any"></label>
          <label>${gettext("指値（買い・備蓄は必須）")} <input name="limit" type="number" min="0" step="any"></label>
          <label>${gettext("放出の値段（備蓄は指値より高く）")} <input name="release" type="number" min="0" step="any"></label>
          <label>${gettext("続けるターン数（空欄なら止めるまで）")} <input name="turns" type="number" min="1" step="1"></label>
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`,
      set_warehouse_release: `
        <form class="actions" data-form="set_warehouse_release">
          <strong>${interpolate(gettext("備蓄の放出の決まり（今: %(state)s）"), { state: p.warehouse_release ? gettext("動いている") : gettext("止めている") }, true)}</strong>
          <p class="hint">${gettext("島のどの施設も作っていない物（石炭の出ない島の石炭など）を、施設が市場で買えなかったら、国の倉庫の余りを施設が要る量まで通常の市場価格で売りに出します。工事の資材・軍の備蓄・穀物の備蓄は出しません。止めると、倉庫の物は「国の倉庫のこのターンの売り買い」か「国の倉庫の決まった売り買い」で売るときだけ市場に出ます。")}</p>
          <label><select name="auto"><option value="true">${gettext("始める")}</option><option value="false">${gettext("止める")}</option></select></label>
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`,
      set_price_cap: power ? `
        <form class="actions" data-form="set_price_cap">
          <strong>${gettext("公共料金の上限")}</strong>
          ${this.caution("set_price_cap")}
          <label>${interpolate(gettext("%(name)s（1%(unit)sあたり、0 で上限なし）"), { name: escapeHtml(power.name), unit: escapeHtml(power.unit) }, true)}
            <input name="price" type="number" min="0" step="any" placeholder="${cap}" required></label>
          <button type="submit">${gettext("命令に追加")}</button>
        </form>` : "",
    };
  }

  /**
   * 金融の命令（金融政策・中央銀行・国債・銀行・資源ごとの補助金）の入力欄。命令の種類 → HTML。
   * お金の経済が始まる前の島では出さない。命令が通らない島でも、サーバーが警告を返す。
   */
  financeForms() {
    const p = this.policy;
    if (!p?.has_economy) return {};
    const num = (name, value, attrs = "") => `<input name="${name}" type="number" ${attrs} placeholder="${value}">`;
    const options = (choices, blank = "") =>
      (blank ? `<option value="">${escapeHtml(blank)}</option>` : "") +
      Object.entries(choices).map(([id, name]) => `<option value="${id}">${escapeHtml(name)}</option>`).join("");
    const independent = p.cb_independent;
    const terms = Object.fromEntries(Object.entries(p.bond_terms).map(([id, t]) => [id, t.name]));
    const forms = {};

    if (independent) {
      forms.set_monetary_policy = `<p class="hint">${interpolate(gettext("中央銀行が独立しているため、政策金利（今 %(rate)s%）は中央銀行が物価と失業率を見て決めます。国債の売買・直接の引き受け・銀行への緊急の貸し出しも政府は決められません。"), { rate: p.policy_rate }, true)}</p>`;
    } else {
      forms.set_monetary_policy = `<form class="actions" data-form="set_monetary_policy">
          <strong>${gettext("金融政策")}</strong>
          <label>${gettext("政策金利（%）")} ${num("policy_rate", p.policy_rate, 'min="0" max="20" step="0.05"')}</label>
          <label>${interpolate(gettext("中央銀行が毎ターン国債を買う額（マイナスで売る。今: %(text)s）"), { text: escapeHtml(p.cb_bond_trade_text) }, true)} ${num("bond_trade", p.cb_bond_trade, 'step="1"')}</label>
          <button type="submit">${gettext("命令に追加")}</button>
        </form>`;
    }
    const lock = p.cb_unlock_turn != null ? interpolate(gettext("%(date)sまでは切り替えられません。"), { date: escapeHtml(turnDate(p.cb_unlock_turn)) }, true) : interpolate(gettext("切り替えた後 %(turns)s ターンは戻せません。"), { turns: p.cb_lock_turns }, true);
    // 計画経済では国立銀行が政府の一部なので独立させられない。押して初めて断られていたので、
    // 欄の代わりにそう書く（12-06 ChatGPT の画面の試し遊び）
    if (p.planned && !independent) {
      forms.set_central_bank_independence = `<p class="hint"><strong>${gettext("中央銀行の独立")}</strong> ${gettext("計画経済では国立銀行が政府の一部なので、中央銀行を独立させられません。")}</p>`;
    } else forms.set_central_bank_independence = `<form class="actions" data-form="set_central_bank_independence">
        <strong>${interpolate(gettext("中央銀行の独立（今: %(state)s）"), { state: independent ? gettext("独立") : gettext("政府の下") }, true)}</strong>
        <p class="hint">${independent ? gettext("政府の下に戻すと、政策金利と国債の売買を命令で決められます。") : gettext("独立させると、中央銀行が物価と失業率を見て政策金利を決め、国債の売買と売れ残りの引き受けをやめます。")}${lock}</p>
        <input type="hidden" name="independent" value="${independent ? "false" : "true"}">
        <button type="submit">${independent ? gettext("政府の下に戻す") : gettext("独立させる")}${gettext("（命令に追加）")}</button>
      </form>`;

    const unsold = Object.fromEntries(Object.entries(p.bond_unsold_choices).filter(([id]) => !(independent && id === "underwrite")));
    const shares = Object.entries(p.bond_terms)
      .map(([id, t]) => `<label>${interpolate(gettext("%(name)s（%(turns)sターン）"), { name: escapeHtml(t.name), turns: t.turns }, true)} ${num(`term:${id}`, t.share, 'min="0" step="1"')}</label>`)
      .join("");
    forms.set_bond_policy = `<form class="actions" data-form="set_bond_policy">
        <strong>${interpolate(gettext("国債（%(bonds)s）"), { bonds: p.bonds ? interpolate(gettext("%(count)s 銘柄"), { count: p.bonds }, true) : gettext("まだ発行していません") }, true)}</strong>
        <p class="hint">${gettext("国庫が足りなくなる分は、毎ターン入札で発行して銀行に買ってもらいます。")}</p>
        <label>${interpolate(gettext("入札の売れ残り（今: %(name)s）"), { name: escapeHtml(p.bond_unsold_choices[p.bond_unsold] || p.bond_unsold) }, true)} <select name="unsold">${options(unsold, gettext("変えない"))}</select></label>
        <p class="hint">${gettext("自動で発行する期間の割合（%）です。何も決めていなければ、自動の発行は1年国債だけです。5年・10年も自動で出したいときは、ここに期間ごとの割合を入れてください（入れた期間だけで割合を決め直します）。")}</p>
        ${shares}
        <label>${gettext("このターンに追加で入札に出す額")} ${num("issue", "", 'min="0" step="1"')}</label>
        <label>${gettext("その期間")} <select name="issue_term">${options(terms)}</select></label>
        ${independent ? "" : `<label>${gettext("このターンに中央銀行に直接引き受けさせる額")} ${num("underwrite", "", 'min="0" step="1"')}</label>
        <label>${gettext("その期間")} <select name="underwrite_term">${options(terms)}</select></label>`}
        <button type="submit">${gettext("命令に追加")}</button>
      </form>`;
    forms.set_bond_payment = `<form class="actions" data-form="set_bond_payment">
        <strong>${gettext("国債の利払いと償還")}</strong>
        ${p.default_turn != null ? `<p class="warning">${interpolate(gettext("%(date)sに債務不履行になりました。"), { date: escapeHtml(turnDate(p.default_turn)) }, true)}${p.bonds_closed_until != null ? interpolate(gettext("%(date)sまでは銀行が国債を買わず、入札では売れません。"), { date: escapeHtml(turnDate(p.bonds_closed_until)) }, true) : ""}</p>` : ""}
        <p class="hint">${interpolate(gettext("止めると、そのターンにすべての国債が債務不履行になります。額面が切り下がって持っている銀行が損をし、国債の利回りに %(premium)s% が上乗せされます（%(decay)s ターンかけて減ります）。%(exclusion)s ターンは銀行が国債を買わず、入札では売れません（売れ残りは中央銀行が引き受けるか、その分の支出を減らします）。損をした銀行は %(crunch)s ターン新しい融資を止めるので、民営工場の参入と新しい運転資金の借り入れが止まります。"), { premium: p.default_premium, decay: p.default_decay, exclusion: p.default_exclusion, crunch: p.default_crunch }, true)}</p>
        <label><select name="stop"><option value="true">${gettext("止める（債務不履行）")}</option><option value="false">${gettext("止める命令を取り消す")}</option></select></label>
        <button type="submit">${gettext("命令に追加")}</button>
      </form>`;

    const entryNow = p.bank_entry || p.bank_entry_default;
    const entryName = `${p.bank_entry_choices[entryNow] || entryNow}${p.bank_entry ? "" : gettext("・経済体制の既定")}`;
    const entryChoices = p.planned ? { closed: p.bank_entry_choices.closed } : p.bank_entry_choices;
    forms.set_bank_policy = `<form class="actions" data-form="set_bank_policy">
        <strong>${gettext("銀行")}</strong>
        <label>${interpolate(gettext("民間銀行の参入（今: %(name)s）"), { name: escapeHtml(entryName) }, true)} <select name="entry">${options(entryChoices, gettext("変えない"))}</select></label>
        <label>${interpolate(gettext("預金保護の上限（1人あたり、-1 で無制限。今: %(text)s）"), { text: escapeHtml(p.deposit_insurance_text) }, true)} ${num("deposit_insurance", p.deposit_insurance, 'min="-1" step="1"')}</label>
        <button type="submit">${gettext("命令に追加")}</button>
      </form>`;
    if (!p.planned && entryNow === "license") {
      forms.grant_bank_license = `<form class="actions" data-form="grant_bank_license">
          <strong>${gettext("民間銀行の免許")}</strong>
          <p class="hint">${p.bank_license ? gettext("免許を出して、開業を待っています。") : gettext("免許を出すと、空いたオフィス街のマスがあれば民間銀行が開業します。")}</p>
          <button type="submit">${gettext("免許を出す（命令に追加）")}</button>
        </form>`;
    }

    // 証券取引所（設計書 16 SM-04）: 国営の取引所を開く・混合経済で民間の取引所を許す。出せるかと
    // 出せないわけは株式市場の画面に出す（欄を並べるかは画面が決める。島の画面は islandForms が
    // policy.exchange_forms で絞る）
    forms.open_stock_exchange = `<form class="actions" data-form="open_stock_exchange">
        <strong>${gettext("国営の証券取引所を開く")}</strong>
        <p class="hint">${gettext("首都に近い空いたオフィス街（なければ区画のない平地）に、国営の証券取引所を開きます。運転資金は国庫から出資します。条件を満たす民営の企業が上場し、月に 1 回、株が売り買いされます。")}</p>
        <button type="submit">${gettext("取引所を開く（命令に追加）")}</button>
      </form>`;
    forms.grant_exchange_license = p.exchange_license
      ? `<form class="actions" data-form="grant_exchange_license">
        <strong>${gettext("民間の証券取引所の許可の取り消し")}</strong>
        <p class="hint">${gettext("民間の証券取引所を許しています。取り消すと、まだ開業していない民間の取引所は開きません。")}</p>
        <input type="hidden" name="revoke" value="true">
        <button type="submit">${gettext("許可を取り消す（命令に追加）")}</button>
      </form>`
      : `<form class="actions" data-form="grant_exchange_license">
        <strong>${gettext("民間の証券取引所の許可")}</strong>
        <p class="hint">${gettext("許すと、上場できる企業と空いたオフィス街がそろった月に、資本家階級の出資で民間の証券取引所が開業します。")}</p>
        <button type="submit">${gettext("許す（命令に追加）")}</button>
      </form>`;

    // 小売りの政策（回7）: 百貨店の出店の規制と、許可制のときの申請を許す
    const app = p.store_application;
    const waiting = app && !app.approved
      ? `<label><input type="checkbox" name="approve" value="true"> ${interpolate(gettext("%(date)sに出た申請（(%(x)s, %(y)s) の%(name)s）を許す"), { date: escapeHtml(turnDate(app.turn)), x: app.x, y: app.y, name: escapeHtml(app.name) }, true)}</label>`
      : app?.approved ? `<p class="hint">${interpolate(gettext("(%(x)s, %(y)s) の%(name)sの申請を許しました。企業の建設待ちです。"), { x: app.x, y: app.y, name: escapeHtml(app.name) }, true)}</p>` : "";
    forms.set_retail_policy = `<form class="actions" data-form="set_retail_policy">
        <strong>${gettext("小売り（大きな店の出店）")}</strong>
        <p class="hint">${gettext("百貨店は商業地のマスに企業が採算を見て建てます。許可制にすると企業が申請を出し、許すまで建ちません。禁止すると建ちません（町の商店はどれでも建ちます）。")}</p>
        <label>${interpolate(gettext("百貨店の出店（今: %(name)s）"), { name: escapeHtml(p.large_store_choices[p.large_store] || p.large_store) }, true)} <select name="large_store">${options(p.large_store_choices, gettext("変えない"))}</select></label>
        ${waiting}
        <button type="submit">${gettext("命令に追加")}</button>
      </form>`;

    const goods = this.goodOptions(Object.entries(this.defs.goods), (d) => d.name);
    const current = p.subsidies
      .map((s, i) => `<li>${escapeHtml(s.text)} <button type="button" data-stop-subsidy="${i}">${gettext("やめる（命令に追加）")}</button></li>`)
      .join("");
    forms.set_subsidy = `<form class="actions" data-form="set_subsidy">
        <strong>${gettext("資源ごとの補助金")}</strong>
        <p class="hint">${gettext("生産補助はその資源を作る施設に売上の割合を、設備投資補助はその資源を作る民営工場が新しく建つときに建設費の割合を、補助金の予算から出します。施設ごとの補助金は、施設のページ（地図の施設のマスの窓や施設の一覧から開きます）で出します。")}</p>
        ${current ? `<ul>${current}</ul>` : ""}
        <label>${gettext("種類")} <select name="kind">${options(p.subsidy_kinds)}</select></label>
        <label>${gettext("資源")} <select name="good">${goods}</select></label>
        <label>${gettext("割合（%、0 でやめる）")} <input name="rate" type="number" min="0" max="100" step="0.1" required></label>
        <label>${gettext("期間（ターン）")} <input name="turns" type="number" min="1" max="1200" step="1" value="12" required></label>
        <button type="submit">${gettext("命令に追加")}</button>
      </form>`;

    return forms;
  }

  handleSubmit(e) {
    const kind = e.target.dataset.form;
    if (!kind) return;
    e.preventDefault();
    const data = new FormData(e.target);
    if (kind === "rename-island") {
      const name = data.get("name").trim();
      if (name) this.add("rename_island", { name });
      return;
    }
    const payload = {};
    for (const [key, value] of data.entries()) {
      if (value === "") continue;
      if (key.startsWith("term:")) {
        // 国債の期間ごとの割合はまとめて terms に入れる
        payload.terms = { ...payload.terms, [key.slice(5)]: Number(value) };
      } else if (TEXT_FIELDS.has(key)) {
        payload[key] = value;
      } else if (FLAG_FIELDS.has(key)) {
        payload[key] = value === "true";
      } else {
        payload[key] = Number(value);
      }
    }
    if (kind === "set_price_cap") payload.good = this.powerGood;
    if (kind === "set_bond_policy") {
      // 期間は額を入れたときだけ送る
      for (const key of ["issue", "underwrite"]) {
        if (!payload[key]) {
          delete payload[key];
          delete payload[`${key}_term`];
        }
      }
      if (payload.terms && !Object.values(payload.terms).some((v) => v > 0)) {
        this.message = gettext("期間の割合は、どれか1つを 0 より大きくしてください。");
        this.render();
        return;
      }
    }
    if (kind === "warehouse_trade" && payload.side === "buy" && !payload.limit) {
      this.message = gettext("買うときは指値を入れてください。");
      this.render();
      return;
    }
    if (Object.keys(payload).length === 0 && !EMPTY_OK.has(kind)) {
      this.message = gettext("変える項目を入れてください。");
      this.render();
      return;
    }
    for (const key of [...INT_FIELDS, ...Object.keys(this.policy?.budget || {})]) {
      if (key in payload) payload[key] = Math.round(payload[key]);
    }
    this.add(kind, payload);
  }
}
