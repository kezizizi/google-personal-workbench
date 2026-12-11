import { lazy, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ToastProvider } from "@/components/ui";
import "./index.css";

// 组件目录页（仅前端路由，不进导航）：#/__next-ui
const NextCatalog = lazy(() => import("@/components/next-ui/NextCatalog").then((m) => ({ default: m.NextCatalog })));
const showCatalog = window.location.hash.startsWith("#/__next-ui");

createRoot(document.getElementById("root")!).render(
  showCatalog ? (
    <Suspense fallback={null}>
      <NextCatalog />
    </Suspense>
  ) : (
    <ToastProvider><App /></ToastProvider>
  ),
);
