import { lazy, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ToastProvider } from "@/components/ui";
import "./index.css";

// 组件目录页（仅前端路由，不进导航）：#/__next-ui
const NextCatalog = lazy(() => import("@/components/next-ui/NextCatalog").then((m) => ({ default: m.NextCatalog })));
const isCatalogHash = () => window.location.hash.startsWith("#/__next-ui");
const showCatalog = isCatalogHash();
// 目录页与主应用是两棵独立的根：hash 在两者之间切换时整页重载，避免停在错误的界面上。
window.addEventListener("hashchange", () => {
  if (isCatalogHash() !== showCatalog) window.location.reload();
});

createRoot(document.getElementById("root")!).render(
  showCatalog ? (
    <Suspense fallback={null}>
      <NextCatalog />
    </Suspense>
  ) : (
    <ToastProvider><App /></ToastProvider>
  ),
);
