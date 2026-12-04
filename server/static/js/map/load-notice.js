// 地図のモジュールそのものを読み込めない場合も、待ち続けずに知らせる（island.html）。
// インラインのスクリプトは CSP（server/web/csp.py）で止まるので、外のファイルにしてある。
(() => {
  const canvas = document.getElementById("island-map");
  const notice = document.getElementById("map-load-notice");
  document.getElementById("map-reload").addEventListener("click", () => location.reload());
  setTimeout(() => {
    if (canvas.dataset.ready !== "1") notice.hidden = false;
  }, 15000);
})();
