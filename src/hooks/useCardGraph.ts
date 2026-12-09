import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { Graph, Project } from "@/lib/model";

const emptyGraph: Graph = { version: 1, nodes: [], edges: [] };

export function useCardGraph(card: Project, refresh: () => Promise<void>) {
  const [graph, setGraph] = useState<Graph>(card.action_graph || emptyGraph);
  const [saving, setSaving] = useState(false);
  const [graphError, setGraphError] = useState("");
  const graphQueue = useRef(Promise.resolve());
  const graphFailed = useRef(false);
  const graphRef = useRef(graph);
  const graphRevision = useRef(0);

  useEffect(() => {
    if (saving) return;
    graphRef.current = card.action_graph || emptyGraph;
    setGraph(graphRef.current);
  }, [card.action_graph, saving]);

  function saveGraph(change: (graph: Graph) => Graph) {
    const next = change(graphRef.current);
    graphRef.current = next;
    setGraph(next);
    setSaving(true);
    setGraphError("");
    const revision = ++graphRevision.current;
    graphQueue.current = graphQueue.current.then(async () => {
      try {
        await api.saveProject({ action: "update", id: card.id, action_graph: next });
        graphFailed.current = false;
        if (revision === graphRevision.current) setGraphError("");
      } catch (error) {
        graphFailed.current = true;
        setGraphError(error instanceof Error ? error.message : String(error));
      } finally {
        if (revision === graphRevision.current) {
          await refresh();
          if (revision === graphRevision.current) setSaving(false);
        }
      }
    });
  }

  const waitForSave = () => graphQueue.current;
  const ensureSaved = async () => {
    await waitForSave();
    if (graphFailed.current) throw new Error("步骤保存失败，请先修正步骤再派单。");
  };
  return { graph, saving, graphError, saveGraph, waitForSave, ensureSaved };
}
