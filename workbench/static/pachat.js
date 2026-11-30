import { showToast, submitDispatch } from "./app.js";

const channel = document.getElementById("dispatch-channel");
const label = document.createElement("label");
const caption = document.createElement("span");
caption.textContent = "派单群聊";
const groups = document.createElement("select");
groups.setAttribute("aria-label", caption.textContent);
const status = document.createElement("small");
status.setAttribute("role", "status");
label.append(caption, groups, status);
channel.closest("label").after(label);
channel.add(new Option("Pachat 群聊", "pachat"));

const send = document.createElement("button");
send.className = "btn btn-primary";
send.textContent = "发送到群聊";
document.getElementById("btn-copy-prompt").after(send);
let loadedAt = 0;
let loading = false;

async function update() {
  const active = channel.value === "pachat";
  label.classList.toggle("hidden", !active);
  send.classList.toggle("hidden", !active);
  if (!active || loading || Date.now() - loadedAt < 60000) return;
  loading = true;
  send.disabled = true;
  status.textContent = "正在读取群聊";
  try {
    const response = await fetch("/api/pachat/groups");
    if (!response.ok) throw new Error("无法读取群聊");
    const data = await response.json();
    const previous = groups.value;
    groups.replaceChildren(...data.groups.map(group => new Option(group.name, group.id)));
    if ([...groups.options].some(option => option.value === previous)) groups.value = previous;
    status.textContent = data.warning || (groups.length ? "" : "暂无可用群聊");
    loadedAt = Date.now();
  } catch (error) {
    status.textContent = error.message;
  } finally {
    loading = false;
    send.disabled = !groups.value;
  }
}

send.addEventListener("click", async () => {
  send.disabled = true;
  try {
    await submitDispatch("/api/dispatch/pachat", { group_id: groups.value });
    showToast("已发送并保存派单记录", "success");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    send.disabled = !groups.value;
  }
});
document.addEventListener("workbench:dispatch-channel", update);
update();
