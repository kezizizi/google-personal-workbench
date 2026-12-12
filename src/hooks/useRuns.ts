import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { AgentEvent, AgentRun } from "@/lib/apiTypes";

/** 内置执行器的运行列表，以及选中那次运行的事件流：先读已存的，再用 /ws/events 追加。 */
export function useRuns(selectedId: string) {
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const selected = useRef(selectedId);
  selected.current = selectedId;

  const loadRuns = useCallback(async () => {
    try { setRuns((await api.runs()).runs); setError(""); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setLoaded(true); }
  }, []);
  const loadEvents = useCallback(async (id: string) => {
    if (!id.startsWith("run-")) { setEvents([]); return; }
    try {
      const { events: stored } = await api.runEvents(id);
      if (selected.current === id) setEvents(stored);
    } catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
  }, []);

  useEffect(() => { void loadRuns(); }, [loadRuns]);
  useEffect(() => { setEvents([]); void loadEvents(selectedId); }, [selectedId, loadEvents]);
  useEffect(() => {
    let socket: WebSocket;
    let reconnect: ReturnType<typeof setTimeout>;
    let stopped = false;
    const receive = (message: MessageEvent) => {
      let event: { type?: string; run?: AgentRun; run_id?: string; event?: AgentEvent; scope?: string } = {};
      try { event = JSON.parse(String(message.data)) as typeof event; } catch { return; }
      if (event.type === "run_state" && event.run) {
        const run = event.run;
        setRuns(previous => [run, ...previous.filter(item => item.id !== run.id)]
          .sort((a, b) => b.updated_at.localeCompare(a.updated_at)));
      } else if (event.type === "agent_event" && event.event && event.run_id === selected.current) {
        const next = event.event;
        setEvents(previous => previous.some(item => item.seq === next.seq) ? previous : [...previous, next].sort((a, b) => a.seq - b.seq));
      } else if (event.type === "resync") {
        void loadRuns();
        void loadEvents(selected.current);
      }
    };
    const connect = () => {
      socket = api.eventsSocket();
      socket.onmessage = receive;
      socket.onopen = () => { void loadRuns(); void loadEvents(selected.current); };
      socket.onclose = () => { if (!stopped) reconnect = setTimeout(connect, 3000); };
    };
    connect();
    return () => { stopped = true; clearTimeout(reconnect); socket?.close(); };
  }, [loadRuns, loadEvents]);
  return { runs, events, error, loaded, reload: loadRuns };
}
