// 契約の申し込みの、通貨の欄（FX-112）。どちらの国の通貨でもない、貿易圏の決済通貨は、選べる物が相手の国
// ごとに違う。画面のほかの部分を読み込まずに試せるよう、ここに分ける。

/**
 * 通貨の欄 currency_of に、選んだ相手との契約で選べる貿易圏の決済通貨を並べ直す。選びは、サーバーが
 * 相手ごとに <template data-currencies-of="国の番号"> で渡す（切り替えが切なら無く、欄は変わらない）。
 * 選んでいた通貨が新しい相手では選べなければ、自国の通貨に戻す。
 */
export function fillBlocCurrencies(form) {
  const select = form.elements.currency_of;
  const chosen = select.value;
  for (const option of select.querySelectorAll("option[data-bloc]")) option.remove();
  const partner = form.elements.partner.value;
  const found = form.querySelector(`template[data-currencies-of="${partner}"]`);
  if (found) select.append(found.content.cloneNode(true));
  select.value = chosen;
  if (select.selectedIndex < 0) select.value = "self";
}

/** 通貨の欄の値から、命令に書く通貨（国の番号）。自国の通貨なら undefined（省くとこちらの通貨）。 */
export function currencyNumber(chosen, partner) {
  if (chosen === "partner") return partner;
  return /^\d+$/.test(chosen ?? "") ? Number(chosen) : undefined;
}
