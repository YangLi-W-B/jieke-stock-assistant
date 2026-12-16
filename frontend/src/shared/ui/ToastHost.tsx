import React from "react";
import { useUiStore } from "../store/useUiStore";

export const ToastHost: React.FC = () => {
  const message = useUiStore((s) => s.toastMessage);
  if (!message) return null;
  return (
    <div className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 px-4 py-2 t-card text-xs flex items-center gap-2 shadow-xl">
      <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: "var(--t-accent)" }} />
      <span>{message}</span>
    </div>
  );
};
