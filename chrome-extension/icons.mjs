export const states = {
  inactive: {mark: "", color: "#626b79", label: "非アクティブ"},
  checking: {mark: "…", color: "#526477", label: "照会中"},
  imported: {mark: "✓", color: "#16734b", label: "取得済み"},
  missing: {mark: "+", color: "#a63723", label: "未取得"},
  queued: {mark: "◷", color: "#195aa8", label: "取得候補に登録済み"},
  update_available: {mark: "↑", color: "#984d06", label: "取得済み・新しい更新あり"},
  update_queued: {mark: "↻", color: "#6940a6", label: "更新の再取得待ち"},
  update_unknown: {mark: "?", color: "#66552f", label: "取得済み・更新日時を比較できません"},
  error: {mark: "!", color: "#a32237", label: "照会または追記に失敗"},
};

export function drawIcon(state, size) {
  const {mark, color} = state === "brand" ? states.inactive : (states[state] || states.error);
  const canvas = new OffscreenCanvas(size, size);
  const ctx = canvas.getContext("2d");
  ctx.scale(size / 32, size / 32);
  ctx.fillStyle = state === "inactive" ? "#777d87" : "#7665cf";
  ctx.beginPath();
  ctx.moveTo(3, 11);
  ctx.quadraticCurveTo(3, 1, 5, 2);
  ctx.lineTo(12, 7);
  ctx.quadraticCurveTo(15, 6, 18, 7);
  ctx.lineTo(25, 2);
  ctx.quadraticCurveTo(28, 1, 28, 12);
  ctx.quadraticCurveTo(32, 27, 18, 29);
  ctx.quadraticCurveTo(0, 30, 2, 16);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = state === "inactive" ? "#ebedf0" : "#fff4dd";
  ctx.beginPath();
  ctx.moveTo(15, 13);
  ctx.bezierCurveTo(9, 5, 2, 14, 5, 21);
  ctx.bezierCurveTo(7, 27, 24, 27, 26, 20);
  ctx.bezierCurveTo(28, 12, 21, 6, 15, 13);
  ctx.fill();
  ctx.fillStyle = state === "inactive" ? "#3d424b" : "#281e38";
  for (const x of [10, 20]) {
    ctx.beginPath();
    ctx.ellipse(x, 17, 1.9, 2.6, 0, 0, 2 * Math.PI);
    ctx.fill();
  }
  if (mark) {
    ctx.beginPath();
    if (state === "error") {
      ctx.moveTo(24, 16.5);
      ctx.lineTo(31.5, 24);
      ctx.lineTo(24, 31.5);
      ctx.lineTo(16.5, 24);
      ctx.closePath();
      ctx.lineJoin = "round";
    } else {
      ctx.arc(24, 24, 7.5, 0, 2 * Math.PI);
    }
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 1.75;
    ctx.stroke();
    ctx.fillStyle = "#fff";
    ctx.font = "bold 12px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(mark, 24, 24.5);
  }
  return ctx.getImageData(0, 0, size, size);
}
