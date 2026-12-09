/** 五个固定区域与卡片详情页的哈希路由。地址是唯一的导航状态：刷新、前进后退都能回到同一处。 */
export const regions = ["board", "calendar", "inbox", "dispatch", "settings"] as const;
export type Region = typeof regions[number];

export type Route =
  | { region: "board"; cardId?: string; dispatch?: boolean }
  | { region: "calendar" | "inbox" }
  | { region: "dispatch"; cardId?: string; sessionId?: string }
  | { region: "settings"; tab?: string };

function decode(value?: string) {
  try { return value ? decodeURIComponent(value) : ""; } catch { return ""; }
}

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#/, "");
  const card = /^\/card\/([^/?]+)(\?dispatch)?$/.exec(path);
  if (card) return { region: "board", cardId: decode(card[1]), dispatch: !!card[2] };
  // `/workspace` 是旧的派单工作台地址，保留为别名。
  const desk = /^\/(?:dispatch|workspace)(?:\/([^/?]+)(?:\/([^/?]+))?)?$/.exec(path);
  if (desk) return { region: "dispatch", cardId: decode(desk[1]), sessionId: decode(desk[2]) };
  const settings = /^\/settings(?:\/([^/?]+))?$/.exec(path);
  if (settings) return { region: "settings", tab: decode(settings[1]) || undefined };
  if (path === "/calendar") return { region: "calendar" };
  if (path === "/inbox") return { region: "inbox" };
  return { region: "board" };
}

export function routeHash(route: Route): string {
  const part = (value?: string) => value ? `/${encodeURIComponent(value)}` : "";
  switch (route.region) {
    case "board": return route.cardId ? `#/card/${encodeURIComponent(route.cardId)}${route.dispatch ? "?dispatch" : ""}` : "#/";
    case "dispatch": return `#/dispatch${part(route.cardId)}${route.cardId ? part(route.sessionId) : ""}`;
    case "settings": return `#/settings${part(route.tab)}`;
    default: return `#/${route.region}`;
  }
}
