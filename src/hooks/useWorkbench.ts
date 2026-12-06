import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, openSocket } from "@/lib/api";
import type { Overview, Session, Setup, Wave } from "@/lib/model";

export function useWorkbench() {
  const [overview, setOverview] = useState<Overview>();
  const [setup, setSetup] = useState<Setup>();
  const [health, setHealth] = useState<{ google: { enabled: boolean }; drive: { enabled: boolean } }>();
  const [sessions, setSessions] = useState<Session[]>([]);
  const [waves, setWaves] = useState<Wave[]>([]);
  const [error, setError] = useState("");
  const [live, setLive] = useState(false);
  const [liveError, setLiveError] = useState("");
  const revision = useRef(0);
  const refresh = useCallback(async () => {
    const id = ++revision.current;
    const entries = await Promise.allSettled([
      apiGet<Overview>("/api/overview"), apiGet<Setup>("/api/setup"), apiGet<typeof health>("/api/health"),
    ]);
    if (revision.current !== id) return;
    const [board, preferences, status] = entries;
    if (board.status === "fulfilled") { setOverview(board.value); setError(""); }
    else setError(board.reason.message);
    if (preferences.status === "fulfilled") setSetup(preferences.value);
    if (status.status === "fulfilled") setHealth(status.value);
  }, []);
  const liveRevision = useRef(0);
  const refreshDispatch = useCallback(async () => {
    const id = ++liveRevision.current;
    const [sessionData, waveData] = await Promise.allSettled([
      apiGet<{ sessions: Session[] }>("/api/sessions?include_closed=1"), apiGet<{ waves: Wave[] }>("/api/waves"),
    ]);
    if (id !== liveRevision.current) return;
    if (sessionData.status === "fulfilled") setSessions(sessionData.value.sessions);
    if (waveData.status === "fulfilled") setWaves(waveData.value.waves);
    setLiveError(sessionData.status === "rejected" ? sessionData.reason.message :
      waveData.status === "rejected" ? waveData.reason.message : "");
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
    let stopped = false;
    const read = () => {
      if (pending) return;
      pending = setTimeout(() => { pending = undefined; void refreshDispatch(); }, 250);
    };
    const connect = () => {
      socket = openSocket("/ws/events");
      socket.onopen = () => { setLive(true); read(); };
      socket.onmessage = event => {
        const type = JSON.parse(event.data).type;
        if (type !== "pty_output") read();
        if (type === "receipt" || type === "resync" || type === "artifacts_found") void refresh();
      };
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
      socket?.close();
    };
  }, [refresh, refreshDispatch]);
  return { overview, setup, health, sessions, waves, error, live, liveError, refresh, refreshDispatch };
}
