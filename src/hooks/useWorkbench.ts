import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { Overview, Session, Setup } from "@/lib/model";
import { notifyRun, type RunNotice } from "@/lib/runNotice";

export function useWorkbench() {
  const [overview, setOverview] = useState<Overview>();
  const [setup, setSetup] = useState<Setup>();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [error, setError] = useState("");
  const [live, setLive] = useState(false);
  const [liveError, setLiveError] = useState("");
  const [calendarRevision, setCalendarRevision] = useState(0);
  const [dispatchRevision, setDispatchRevision] = useState(0);
  const revision = useRef(0);
  const refresh = useCallback(async () => {
    const id = ++revision.current;
    const entries = await Promise.allSettled([
      api.overview(), api.setup(),
    ]);
    if (revision.current !== id) return;
    const [board, preferences] = entries;
    if (board.status === "fulfilled") { setOverview(board.value); setError(""); }
    else setError(board.reason.message);
    if (preferences.status === "fulfilled") setSetup(preferences.value);
  }, []);
  const liveRevision = useRef(0);
  const refreshDispatch = useCallback(async () => {
    const id = ++liveRevision.current;
    try {
      const result = await api.sessions();
      if (id !== liveRevision.current) return;
      setSessions(result.sessions);
      setLiveError("");
    } catch (error) {
      if (id === liveRevision.current) setLiveError(error instanceof Error ? error.message : String(error));
    }
  }, []);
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
    let pending: ReturnType<typeof setTimeout> | undefined;
    let pendingStore: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const read = () => {
      if (pending) return;
      pending = setTimeout(() => { pending = undefined; void refreshDispatch(); }, 250);
    };
    // Store writes (cards, steps, categories, calendar entries, candidates) arrive as store_change.
    const readStore = () => {
      if (pendingStore) return;
      pendingStore = setTimeout(() => { pendingStore = undefined; void refresh(); }, 250);
    };
    const receive = (message: MessageEvent) => {
      let event: { type?: string; scope?: string; entity?: string } = {};
      try { event = JSON.parse(String(message.data)) as typeof event; } catch { /* not JSON: treat as dispatch */ }
      // 内置执行器的事件由派单页自己的订阅处理；结束与提问在任何页面都弹浏览器通知。
      if (event.type === "run_notice") { notifyRun(event as unknown as RunNotice); return; }
      if (event.type === "run_state" || event.type === "agent_event") return;
      if (event.type === "store_change" || (event.type === "resync" && event.scope === "store")) {
        if (event.entity === "dispatch" || event.type === "resync") setDispatchRevision(value => value + 1);
        if (event.entity === "calendar_entry" || event.entity === "card" || event.entity === "verification" || event.type === "resync") setCalendarRevision(value => value + 1);
        readStore();
      }
      else read();
    };
    const connect = () => {
      socket = api.eventsSocket();
      socket.onopen = () => {
        setLive(true);
        read();
        setCalendarRevision(value => value + 1);
        setDispatchRevision(value => value + 1);
      };
      socket.onmessage = receive;
      socket.onclose = () => {
        if (stopped) return;
        setLive(false);
        reconnect = setTimeout(connect, 3000);
      };
    };
    void refreshDispatch();
    connect();
    const polling = setInterval(refreshDispatch, 15000);
    return () => {
      stopped = true;
      clearInterval(polling);
      clearTimeout(reconnect);
      clearTimeout(pending);
      clearTimeout(pendingStore);
      socket?.close();
    };
  }, [refresh, refreshDispatch]);
  return { overview, setup, sessions, error, live, liveError, refresh, refreshDispatch, calendarRevision, dispatchRevision };
}
