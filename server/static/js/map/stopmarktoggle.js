// 止まった施設の印（12-05 本人が選んだ案 1「朱の丸札」）の表示の切り替え（12-05 本人「これ表示非表示
// 選べるようにしてね」）。出すかどうかはブラウザに覚える（島によらず1つ。覚えられない窓では毎回出す）。

export const STOP_MARKS_KEY = "hakoniwa:map-stop-marks";

/** 止まった印を出すか。覚えていなければ出す（今までも止まった施設には印を出していた）。 */
export function readStopMarksShown(storage) {
  try {
    return storage?.getItem(STOP_MARKS_KEY) !== "off";
  } catch {
    return true;
  }
}

/** 止まった印を出すかどうかを覚える。覚えられなくても表示は切り替える。 */
export function writeStopMarksShown(storage, shown) {
  try {
    storage?.setItem(STOP_MARKS_KEY, shown ? "on" : "off");
  } catch {
    // プライベートの窓など
  }
}
