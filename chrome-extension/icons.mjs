export const states = {
  inactive: {mark: "–", color: "#526477", label: "対象外"},
  checking: {mark: "…", color: "#526477", label: "照会中"},
  imported: {mark: "✓", color: "#16734b", label: "取得済み"},
  missing: {mark: "+", color: "#994019", label: "未取得"},
  queued: {mark: "≡", color: "#195aa8", label: "取得候補に登録済み"},
  update_available: {mark: "↑", color: "#984d06", label: "取得済み・新しい更新あり"},
  update_queued: {mark: "↻", color: "#6940a6", label: "更新の再取得待ち"},
  update_unknown: {mark: "?", color: "#66552f", label: "取得済み・更新日時を比較できません"},
  error: {mark: "!", color: "#a32237", label: "照会または追記に失敗"},
};

export function drawIcon(state, size) {
  const {mark, color} = states[state] || states.error;
  const canvas = new OffscreenCanvas(size, size);
  const ctx = canvas.getContext("2d");
  ctx.scale(size / 32, size / 32);
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.moveTo(5, 1);
  ctx.lineTo(21, 1);
  ctx.lineTo(29, 9);
  ctx.lineTo(29, 29);
  ctx.quadraticCurveTo(29, 31, 27, 31);
  ctx.lineTo(5, 31);
  ctx.quadraticCurveTo(3, 31, 3, 29);
  ctx.lineTo(3, 3);
  ctx.quadraticCurveTo(3, 1, 5, 1);
  ctx.fill();
  ctx.fillStyle = "#ffffff";
  ctx.globalAlpha = 0.55;
  ctx.beginPath();
  ctx.moveTo(21, 2);
  ctx.lineTo(21, 9);
  ctx.lineTo(28, 9);
  ctx.fill();
  ctx.globalAlpha = 1;
  ctx.font = "bold 20px sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(mark, 16, 19);
  return ctx.getImageData(0, 0, size, size);
}
