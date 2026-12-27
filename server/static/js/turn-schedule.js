// 予定の時刻を過ぎたら、読み直すと今の様子が出ることを知らせる。更新が済んだのか遅れているのかは、
// 開いたままの画面からは分からないので、どちらとも書かない（検索エンジンが後から画面を描くときにも
// 出るので、不具合のように見える書き方もしない）。
function refreshSchedules() {
  for (const el of document.querySelectorAll(".turn-schedule[data-next]")) {
    if (el.dataset.paused === "1" || el.dataset.updating || !el.dataset.next) continue;
    const next = Date.parse(el.dataset.next);
    if (!Number.isFinite(next) || Date.now() <= next) continue;
    const time = new Date(next).toLocaleString(document.documentElement.lang || "ja");
    el.textContent = interpolate(gettext("更新の予定の時刻（%(time)s）を過ぎました。画面を読み直すと、今の様子が出ます。"), { time }, true);
  }
}
refreshSchedules();
setInterval(refreshSchedules, 30000);
