import { useEffect, useRef, useState } from "react";
import { Maximize2, Minimize2, Send, Square, Terminal as TerminalIcon } from "lucide-react";
import { Terminal as Emulator } from "@xterm/headless";
import { apiPost, openSocket, resource } from "@/lib/api";
import { sessionStates, type Session } from "@/lib/model";
import { cn } from "@/lib/utils";
import { Badge, Button, Checkbox, Input, ScrollArea } from "./ui/controls";
import { useToast } from "./ui/toast";
import { Notice, useAction } from "./shared";

export default function SessionTerminal({ session, projectId, reload }: { session: Session; projectId?: string; reload: () => Promise<void> }) {
  const action = useAction();
  const path = resource("sessions", session.session_id);
  const viewport = useRef<HTMLPreElement>(null);
  const socketRef = useRef<WebSocket>(null);
  const [screen, setScreen] = useState("");
  const [connected, setConnected] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState("");
  const [streamError, setStreamError] = useState("");
  const [paths, setPaths] = useState<string[]>([]);
  const toast = useToast();
  const active = session.mode === "pty" && ["running", "idle", "waiting_input"].includes(session.state);
  useEffect(() => {
    const terminal = new Emulator({ cols: 96, rows: 22, scrollback: 300, allowProposedApi: true });
    let socket: WebSocket;
    let stopped = false;
    let offset: number | undefined;
    let cols = 96;
    let retry: ReturnType<typeof setTimeout>;
    const paint = () => {
      if (stopped) return;
      const buffer = terminal.buffer.active;
      const output = Array.from({ length: buffer.length }, (_, index) => buffer.getLine(index)?.translateToString(true) || "");
      setScreen(output.join("\n").trimEnd());
    };
    const connect = () => {
      terminal.reset();
      offset = undefined;
      socket = openSocket(`/ws/sessions/${encodeURIComponent(session.session_id)}?replay=1`);
      socketRef.current = socket;
      socket.onopen = () => {
        setConnected(true);
        setStreamError("");
        if (active) socket.send(JSON.stringify({ type: "resize", cols, rows: 22 }));
      };
      socket.onmessage = ({ data }) => {
        const event = JSON.parse(data);
        if (event.type === "resync") { socket.close(); return; }
        if (event.type === "error") { setStreamError(event.error); return; }
        if (event.type !== "pty_output") return;
        const bytes = Uint8Array.from(atob(event.data), char => char.charCodeAt(0));
        if (offset !== undefined && event.offset > offset) { socket.close(); return; }
        const overlap = Math.max(0, (offset ?? event.offset) - event.offset);
        if (overlap >= bytes.length) return;
        offset = event.offset + bytes.length;
        terminal.write(bytes.subarray(overlap), paint);
      };
      socket.onclose = () => {
        if (stopped) return;
        setConnected(false);
        retry = setTimeout(connect, 2500);
      };
    };
    connect();
    const resize = new ResizeObserver(([entry]) => {
      cols = Math.max(20, Math.floor(entry.contentRect.width / 8));
      terminal.resize(cols, 22);
      const socket = socketRef.current;
      if (socket?.readyState === WebSocket.OPEN && active) socket.send(JSON.stringify({ type: "resize", cols, rows: 22 }));
      paint();
    });
    if (viewport.current) resize.observe(viewport.current);
    return () => { stopped = true; clearTimeout(retry); socket?.close(); resize.disconnect(); terminal.dispose(); };
  }, [session.session_id, active]);
  useEffect(() => { if (viewport.current) viewport.current.scrollTop = viewport.current.scrollHeight; }, [screen]);
  const send = (data: string) => action.run(async () => {
    await apiPost(path + "/input", { data });
    setInput("");
  });
  const closeSession = () => action.run(async () => {
    try { await apiPost(path + "/close"); }
    catch { await apiPost(path + "/cancel"); }
    toast("会话已结束", "info");
    await reload();
  });
  return <section className={cn("grid gap-3 rounded-card border border-[var(--border-hairline)] bg-secondary p-4",
    expanded && "fixed inset-4 z-[80] flex flex-col bg-card shadow-dock")} aria-label="实时终端">
    <div className="flex flex-wrap items-center gap-2"><TerminalIcon className="size-4" />
      <h3 className="font-semibold">{session.agent} · 实时终端</h3>
      <Badge tone={connected ? "sage" : "amber"}>{connected ? sessionStates[session.state] || session.state : "正在连接"}</Badge>
      <div className="ml-auto flex items-center gap-1.5">
        <Button size="sm" variant="ghost" aria-label={expanded ? "还原终端尺寸" : "放大终端"} onClick={() => setExpanded(!expanded)}>
          {expanded ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}{expanded ? "还原" : "放大"}
        </Button>
        {(active || session.orphaned || session.state === "running") && <Button size="sm" variant="secondary" disabled={action.busy}
          onClick={() => void closeSession()}><Square className="size-3" />结束会话</Button>}
      </div>
    </div>
    {(action.error || streamError || session.error) && <Notice error>{action.error || streamError || session.error}</Notice>}
    <pre ref={viewport} tabIndex={0} aria-label="终端输出" className={cn("overflow-auto rounded-input bg-foreground p-3.5 font-mono text-xs leading-relaxed text-primary-foreground", expanded ? "min-h-0 flex-1" : "h-[460px]")}>{screen || "等待终端输出…"}</pre>
    {active && <form className="flex flex-wrap gap-2" onSubmit={event => { event.preventDefault(); void send(input + "\r"); }}>
      <Input className="flex-1 bg-card" value={input} onChange={event => setInput(event.target.value)} placeholder="输入指令并回车发送给助手…" aria-label="终端输入" />
      <Button type="submit" size="sm" disabled={action.busy}><Send className="size-3" />发送</Button>
      <Button size="sm" variant="secondary" disabled={action.busy} onClick={() => void send("\u0003")}>Ctrl+C</Button>
    </form>}
    {!!session.artifacts?.length && <div className="grid gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-semibold">本轮产物</h4>
        <span className="text-xs text-muted-foreground">显示当前工作区本轮全部变动文件，仅勾选与本卡相关的文件绑定</span>
      </div>
      <ScrollArea className="grid max-h-32 gap-2">{session.artifacts.map(artifact => <Checkbox key={artifact.path} label={artifact.path}
        checked={paths.includes(artifact.path)} onChange={checked => setPaths(current => checked ? [...current, artifact.path] : current.filter(path => path !== artifact.path))} />)}</ScrollArea>
      {(projectId || session.project_id) && <Button className="justify-self-start" size="sm" disabled={action.busy || !paths.length}
        onClick={() => void action.run(async () => {
          await apiPost(path + "/artifacts/attach", { paths, project_id: projectId || session.project_id });
          setPaths([]);
          toast("已绑定所选产物");
          await reload();
        })}>绑定所选产物</Button>}
    </div>}
  </section>;
}

