export const browserTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

export function zonedInput(date, timeZone = browserTimeZone) {
  if (Number.isNaN(date.getTime())) return "";
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(date).map(({type, value}) => [type, value]));
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

const zoneNames = {
  "Asia/Shanghai": "北京时间", "Asia/Tokyo": "东京", "Asia/Singapore": "新加坡",
  "Asia/Kolkata": "印度", "Europe/London": "伦敦", "Europe/Paris": "巴黎",
  "America/New_York": "纽约", "America/Los_Angeles": "洛杉矶",
  "Australia/Sydney": "悉尼", UTC: "协调世界时",
};

export const timeZoneOptions = Object.entries(zoneNames);

export function timeZoneLabel(timeZone = browserTimeZone, date = new Date()) {
  const parts = new Intl.DateTimeFormat("en", {timeZone, timeZoneName: "shortOffset"}).formatToParts(date);
  const offset = parts.find(({type}) => type === "timeZoneName")?.value.replace("GMT", "UTC") || "";
  const name = zoneNames[timeZone] || timeZone.split("/").at(-1).replaceAll("_", " ");
  return `${name} ${offset}`.trim();
}
