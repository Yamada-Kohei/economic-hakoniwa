// 国の公開ページの「国旗を作る」欄: 選んだ模様・色・紋章の下見の絵を、その場で入れ替える。
// 絵は本体の /api/flags/maker.png が描く（Steam 版の国の窓と同じ口）。
const form = document.getElementById("make-flag");
if (form) {
  const img = form.querySelector(".flag-preview");
  const base = form.dataset.preview;
  const update = () => {
    const f = new FormData(form);
    const q = new URLSearchParams({
      pattern: f.get("pattern"),
      colors: [f.get("color1"), f.get("color2"), f.get("color3")].join(","),
      emblem: f.get("emblem"),
      emblem_color: f.get("emblem_color"),
      emblem_at: f.get("emblem_at"),
    });
    img.src = `${base}?${q}`;
  };
  form.addEventListener("input", update);
  form.addEventListener("change", update);
}
