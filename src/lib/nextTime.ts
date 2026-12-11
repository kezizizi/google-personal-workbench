/** 新版时间选择器的纯逻辑：解析、15 分钟步进、偏移（与界面分离，便于单测）。 */

export const TIME_STEP_MINUTES = 15;
const DAY_MINUTES = 24 * 60;
const LAST_MINUTE = DAY_MINUTES - 1;

export function formatMinutes(total: number): string {
  const clamped = Math.max(0, Math.min(DAY_MINUTES, Math.round(total)));
  return `${String(Math.floor(clamped / 60)).padStart(2, "0")}:${String(clamped % 60).padStart(2, "0")}`;
}

function toMinutes(value: string): number | undefined {
  const parsed = parseTimeInput(value);
  if (!parsed) return undefined;
  const [h, m] = parsed.split(":").map(Number);
  return h * 60 + m;
}

/** 把键入内容规整成 HH:MM；无法识别时返回 undefined。接受 9:5、0930、930、14、14：30、8.15。 */
export function parseTimeInput(raw: string): string | undefined {
  const text = raw.trim().replace(/[：.．。]/g, ":");
  let hours: number;
  let minutes: number;
  if (/^\d{1,2}:\d{1,2}$/.test(text)) {
    [hours, minutes] = text.split(":").map(Number);
  } else if (/^\d{3,4}$/.test(text)) {
    hours = Number(text.slice(0, -2));
    minutes = Number(text.slice(-2));
  } else if (/^\d{1,2}$/.test(text)) {
    hours = Number(text);
    minutes = 0;
  } else {
    return undefined;
  }
  if (minutes > 59 || hours > 23) return undefined;
  return formatMinutes(hours * 60 + minutes);
}

/** 00:00 起每 15 分钟一档，共 96 档。 */
export function buildTimeOptions(): string[] {
  return Array.from({ length: DAY_MINUTES / TIME_STEP_MINUTES }, (_, index) => formatMinutes(index * TIME_STEP_MINUTES));
}

/** 按 15 分钟档位上移/下移；不在档位上时先对齐到最近的下一档/上一档；当天内封顶。 */
export function stepTime(value: string, direction: 1 | -1): string {
  const current = toMinutes(value);
  if (current === undefined) return direction === 1 ? formatMinutes(TIME_STEP_MINUTES) : "00:00";
  const slot = direction === 1
    ? (Math.floor(current / TIME_STEP_MINUTES) + 1) * TIME_STEP_MINUTES
    : (Math.ceil(current / TIME_STEP_MINUTES) - 1) * TIME_STEP_MINUTES;
  const bounded = Math.max(0, Math.min(DAY_MINUTES - TIME_STEP_MINUTES, slot));
  // 上调永不变早、下调永不变晚（例如 23:59 上调保持 23:59）。
  return formatMinutes(direction === 1 ? Math.max(current, bounded) : Math.min(current, bounded));
}

/** 在当前时间上加分钟数（「+30 分钟」「+1 小时」），不跨天；当前时间无效返回 undefined。 */
export function addMinutesToTime(value: string, delta: number): string | undefined {
  const current = toMinutes(value);
  if (current === undefined) return undefined;
  return formatMinutes(Math.min(LAST_MINUTE, current + delta));
}
