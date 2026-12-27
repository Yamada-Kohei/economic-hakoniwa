// 契約の申し込みの、通貨の欄（FX-112）。どちらの国の通貨でもない、貿易圏の決済通貨は、選べる物が相手の国
// ごとに違う。画面のほかの部分を読み込まずに試せるよう、ここに分ける。

/**
 * 通貨の欄 currency_of に、選んだ相手との契約で選べる貿易圏の決済通貨を並べ直す。選びは、サーバーが
 * 相手ごとに <template data-currencies-of="国の番号"> で渡す（切り替えが切なら無く、欄は変わらない）。
 * 選んでいた決済通貨が新しい相手では選べなければ、自国の通貨に戻し、外した通貨を値段の欄の見張り note
 * （amount-note.js）に残して知らせる（前の通貨のつもりで入れた値段のまま申し込まないように）。値段を入れ直すか、
 * 通貨を選び直すか、命令に足すまでに、また選べる相手に戻れば、選び直す。
 */
export function fillBlocCurrencies(form, note, currencyOf) {
  const select = form.elements.currency_of;
  const partner = form.elements.partner.value;
  const chosen = note.lost ? String(note.lost[0]) : select.value;
  for (const option of select.querySelectorAll("option[data-bloc]")) option.remove();
  const found = form.querySelector(`template[data-currencies-of="${partner}"]`);
  if (found) select.append(found.content.cloneNode(true));
  select.value = chosen === partner ? "partner" : chosen; // 決済通貨を発行した国が相手になった
  note.lost = null;
  if (select.selectedIndex < 0) {
    select.value = "self";
    note.lost = currencyOf(chosen);
  }
}

/** 通貨の欄の値から、命令に書く通貨（国の番号）。自国の通貨なら undefined（省くとこちらの通貨）。 */
export function currencyNumber(chosen, partner) {
  if (chosen === "partner") return partner;
  return /^\d+$/.test(chosen ?? "") ? Number(chosen) : undefined;
}
