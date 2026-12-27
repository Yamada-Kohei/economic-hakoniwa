// 額の欄の下の注意（UI-131）。契約の値段・援助や賠償の額・固定相場のレートは、入れた時の通貨のつもりの数
// なので、入れた後に通貨が替わったら（相手の国や払う国を替えた時も、通貨を選び直した時も）、見直すよう知らせる。
// 上から順に入れる間に知らせないよう、通貨の欄は額の欄より前に置く。画面のほかの部分を読み込まずに試せるよう、
// ここに分ける。通貨は [見分けの値（国の番号など）, 名前] で表し、まだ決まっていなければ null。

const watched = new WeakMap(); // 入力欄 → 見張っている額の欄

export class AmountNote {
  /**
   * 入力欄 form の、額の欄 amount を見張る。入れた額は、その時の通貨 now() のつもりの数と見る。注意は、額の欄と同じ
   * 見出しの中の .amount-note に出す（文は data-changed と、通貨の選びが外れうる欄では data-lost・data-lost-changed。
   * {was}・{now} は通貨の名前に替える）。
   */
  constructor(form, amount, now) {
    this.input = form.elements[amount];
    this.now = now;
    this.note = this.input.parentElement.querySelector(".amount-note");
    this.entered = null; // 額を入れた時の通貨
    this.lost = null; // 選んであったのに、相手を替えて選べなくなり、外した通貨
    this.input.addEventListener("input", () => this.settle());
    form.addEventListener("change", () => this.refresh());
    watched.set(form, [...(watched.get(form) ?? []), this]);
    this.refresh();
  }

  /** 額を今の通貨のつもりの数にする（額を入れたか、今の額のままでよいと答えた）。 */
  settle() {
    this.entered = this.now();
    this.lost = null;
    this.refresh();
  }

  /** 注意を出し直す。額がまだ無いか 0 の間と、通貨が決まる前に入れた額は、今の通貨のつもりの数と見る。 */
  refresh() {
    if (!Number(this.input.value) || !this.entered) this.entered = this.now();
    const text = this.text();
    if (this.note.textContent !== text) this.note.textContent = text; // 同じ文を読み上げ直させない
  }

  /** 額を入れた後に通貨が替わったままで、見直しが要るか（額がまだ無いか 0 の欄と、使っていない欄は要らない）。 */
  stale() {
    const now = this.now();
    return Boolean(Number(this.input.value) && now && this.entered) && this.entered[0] !== now[0] && !this.input.matches(":disabled");
  }

  /** 欄の下に出す文。選んであった通貨を外したときは、見直す額が無くても、外したことは知らせる。 */
  text() {
    const { changed, lost, lostChanged } = this.note.dataset;
    const now = this.now();
    if (!now || this.input.matches(":disabled")) return "";
    const text = this.stale() ? (this.lost ? lostChanged : changed) : this.lost ? lost : "";
    if (!text) return "";
    const names = { was: (this.lost ?? this.entered)[1], now: now[1] };
    return text.replace(/{(was|now)}/g, (_m, key) => names[key]);
  }
}

/**
 * 入力欄 form に見直していない額があれば、このまま命令に足すかを聞く。足さないなら、額の欄へ移って false を返す。
 * 足す額は今の通貨のつもりの数になり、外した通貨へも、次の命令では戻さない。
 */
export function confirmAmounts(form) {
  const notes = (watched.get(form) ?? []).filter((n) => !n.input.matches(":disabled")); // 選んでいない条項の額は足さない
  for (const note of notes) note.refresh(); // 欄を離れずに Enter で送ると、change がまだ届いていないことがある
  const stale = notes.filter((n) => n.stale());
  if (stale.length && !confirm([...stale.map((n) => n.text()), gettext("このまま命令に追加しますか？")].join("\n\n"))) {
    stale[0].input.focus();
    return false;
  }
  for (const note of notes) note.settle();
  return true;
}

/** 国の番号から、その国の通貨 [番号, 名前] を引く関数を作る（名前は、額の欄のある画面でサーバーが #currency-names に渡す）。 */
export function currencies() {
  const names = JSON.parse(document.getElementById("currency-names")?.textContent ?? "{}");
  return (id) => [Number(id), names[Number(id)] ?? interpolate(gettext("国 %(id)s 番の通貨"), { id }, true)];
}
