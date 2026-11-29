const cards = [
  {
    title: "学期末活动统筹与场地方案",
    status: "进行中",
    steps: [
      [["消息", "场地方：“周五下午能协调，请先发预计人数和布置需求。”"]],
      [["背景", "微信群收到场地方最新档期回复，需同步更新预算表并约下周碰头。"], ["目标", "周四前确认场地与人员分工，写入日程。"], ["进展", "已自动归集 3 条微信群消息，生成初版分工清单。"], ["卡点", "待确认周五下午会议室是否空闲（已派给 codex 核对日程冲突）。"]],
      [["派给", "codex"], ["任务", "核对周五下午会议室是否空闲，并查找项目组成员的日程冲突。"], ["状态", "正在核对日程。"]],
      [["拟回写", "拟将会议室档期、日程冲突及候选时段补到进展。"], ["卡点", "场地仍待确认，确认后再写入约定日程。"]]
    ]
  },
  {
    title: "课程论文文献整理与提纲",
    status: "已回写",
    steps: [
      [["消息", "课程群提醒：“下周提交论文提纲，附主要参考文献和目前的研究问题。”"]],
      [["背景", "课程要求下周交论文提纲与参考文献。"], ["目标", "列出研究问题、章节结构与核心文献。"], ["进展", "已收集第一批候选文献。"], ["卡点", "需要剔除偏题文献，核对原始出处。"]],
      [["派给", "ds"], ["任务", "按主题与研究方法整理候选文献，标注需回读的原文。"]],
      [["结果", "已将文献初筛结果写回进展，按理论、方法和案例归类。"], ["下一步", "核对原始出处，再据此调整提纲。"]]
    ]
  },
  {
    title: "今日微信待办早报（09:00）",
    status: "定时简报",
    steps: [
      [["消息", "“请确认周三碰头时间。” “表格还差一项信息。” “书单今晚发群里。” “看到新版海报后回个意见。”"]],
      [["背景", "早上 09:00 汇总待回复消息。"], ["目标", "把当天需要回复的事项收成一份简报。"], ["进展", "已抽取 4 条待回复事项。"], ["卡点", "碰头时间待确认。"]],
      [["派给", "简报 Agent"], ["任务", "提取待回复事项与时限，保留消息出处。"]],
      [["结果", "简报已写入卡片。待确认碰头时间、补表格信息、发书单、反馈海报。"]]
    ]
  }
];

const stack = document.querySelector(".stack-buttons");
const cardButtons = [...stack.querySelectorAll("[data-card]")];
const stepButtons = [...document.querySelectorAll("[data-step]")];
const number = document.querySelector("#card-number");
const status = document.querySelector("#card-status");
const title = document.querySelector("#card-title");
const content = document.querySelector("#step-content");
let activeCard = 0;
let previewCard = 0;
let hoverTimer;


function showStep(index) {
  stepButtons.forEach((button, step) => button.setAttribute("aria-pressed", step === index));
  const list = document.createElement("dl");
  for (const [label, value] of cards[previewCard].steps[index]) {
    const row = document.createElement("div");
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = label;
    description.textContent = value;
    row.append(term, description);
    list.append(row);
  }
  content.replaceChildren(list);
}

function renderCard(index) {
  previewCard = index;
  const card = cards[index];
  number.textContent = String(index + 1).padStart(2, "0");
  status.textContent = card.status;
  status.classList.toggle("success", card.status === "已回写");
  title.textContent = card.title;
  showStep(1);
}

function commitCard(index) {
  activeCard = index;
  renderCard(index);
  arrangeStack();
}

function restoreCard() {
  renderCard(activeCard);
}

function arrangeStack() {
  let depth = 0;
  cardButtons.forEach((button, index) => {
    button.hidden = index === activeCard;
    button.classList.remove("depth-1", "depth-2");
    if (index !== activeCard) button.classList.add(depth++ === 0 ? "depth-1" : "depth-2");
  });
}

for (const button of cardButtons) {
  button.addEventListener("click", (event) => {
    clearTimeout(hoverTimer);
    commitCard(Number(button.dataset.card));
    if (event.detail === 0) title.focus({ preventScroll: true });
  });
  button.addEventListener("pointerenter", (event) => {
    if (event.pointerType !== "mouse") return;
    hoverTimer = setTimeout(() => renderCard(Number(button.dataset.card)), 220);
  });
  button.addEventListener("pointerleave", () => clearTimeout(hoverTimer));
}
stack.addEventListener("pointerleave", () => {
  clearTimeout(hoverTimer);
  restoreCard();
});
for (const button of stepButtons) {
  button.addEventListener("click", () => showStep(Number(button.dataset.step)));
}
renderCard(0);
arrangeStack();

const demoPreview = document.querySelector(".demo-preview");
const demoVideo = document.querySelector("#demo-video");
demoVideo.hidden = true;
demoPreview.hidden = false;
demoPreview.addEventListener("click", async () => {
  demoPreview.hidden = true;
  demoVideo.hidden = false;
  demoVideo.focus({ preventScroll: true });
  try {
    await demoVideo.play();
  } catch {
    // Keep native controls visible if autoplay is unavailable.
  }
});