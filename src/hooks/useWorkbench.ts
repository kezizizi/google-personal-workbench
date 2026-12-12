import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { Overview, Setup } from "@/lib/model";
import { notifyRun, type RunNotice } from "@/lib/runNotice";

export function useWorkbench() {
  const [overview, setOverview] = useState<Overview>();
  const [setup, setSetup] = useState<Setup>();
  const [error, setError] = useState("");
  const [calendarRevision, setCalendarRevision] = useState(0);
  const [dispatchRevision, setDispatchRevision] = useState(0);
  const revision = useRef(0);
  /** quiet：导航触发的刷新，失败时不弹全局错误条。 */
  const refresh = useCallback(async (options?: { quiet?: boolean }) => {
    const id = ++revision.current;
    const entries = await Promise.allSettled([
      api.overview(), api.setup(),
    ]);
    if (revision.current !== id) return;
    const [board, preferences] = entries;
    if (board.status === "fulfilled") { setOverview(board.value); setError(""); }
    else if (!options?.quiet) setError(board.reason.message);
    if (preferences.status === "fulfilled") setSetup(preferences.value);
  }, []);
  // 派单相关的界面（历史、动态）靠 dispatchRevision 重新读取；运行本身由派单页的 useRuns 订阅。
  const refreshDispatch = useCallback(async () => { setDispatchRevision(value => value + 1); }, []);
  useEffect(() => {
    void refresh();
    const onFocus = () => { void refresh(); };
    const polling = window.setInterval(() => {
      if (document.visibilityState === "visible") void refresh();
    }, 15_000);
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(polling);
      window.removeEventListener("focus", onFocus);
    };
  }, [refresh]);
  useEffect(() => {
    let socket: WebSocket;
    let reconnect: ReturnType<typeof setTimeout>;
    let pendingStore: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    // Store writes (cards, steps, categories, calendar entries, candidates) arrive as store_change.
    const readStore = () => {
      if (pendingStore) return;
      pendingStore = setTimeout(() => { pendingStore = undefined; void refresh(); }, 250);
    };
    const receive = (message: MessageEvent) => {
      let event: { type?: string; scope?: string; entity?: string } = {};
      try { event = JSON.parse(String(message.data)) as typeof event; } catch { return; }
      // 内置执行器的事件由派单页自己的订阅处理；结束与提问在任何页面都弹浏览器通知。
      if (event.type === "run_notice") { notifyRun(event as unknown as RunNotice); return; }
      if (event.type === "run_state" || event.type === "agent_event") return;
      if (event.type === "store_change" || (event.type === "resync" && event.scope === "store")) {
        if (event.entity === "dispatch" || event.type === "resync") setDispatchRevision(value => value + 1);
        if (event.entity === "calendar_entry" || event.entity === "card" || event.entity === "verification" || event.type === "resync") setCalendarRevision(value => value + 1);
        readStore();
      }
    };
    const connect = () => {
      socket = api.eventsSocket();
      socket.onopen = () => {
        setCalendarRevision(value => value + 1);
        setDispatchRevision(value => value + 1);
      };
      socket.onmessage = receive;
      socket.onclose = () => {
        if (stopped) return;
        reconnect = setTimeout(connect, 3000);
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(reconnect);
      clearTimeout(pendingStore);
      socket?.close();
    };
  }, [refresh]);
  return { overview, setup, error, refresh, refreshDispatch, calendarRevision, dispatchRevision };
}
