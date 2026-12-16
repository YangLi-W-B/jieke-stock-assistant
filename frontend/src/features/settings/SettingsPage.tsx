import React from "react";
import { useSearchParams } from "react-router-dom";
import { Bell, Cpu, Database, Palette, Plug } from "lucide-react";
import { AppearancePanel } from "./AppearancePanel";
import { DataProvidersPanel } from "./DataProvidersPanel";
import { SyncPanel } from "./SyncPanel";
import { LlmProvidersPanel } from "./LlmProvidersPanel";
import { NotificationPanel } from "./NotificationPanel";

type SettingsTab = "appearance" | "providers" | "sync" | "llm" | "notify";

const TABS: Array<{ id: SettingsTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "appearance", label: "外观与布局", icon: Palette },
  { id: "providers", label: "数据源插件", icon: Plug },
  { id: "llm", label: "大模型网关", icon: Cpu },
  { id: "sync", label: "数据同步与回填", icon: Database },
  { id: "notify", label: "消息通知渠道", icon: Bell },
];

export const SettingsPage: React.FC = () => {
  const [params, setParams] = useSearchParams();
  const rawTab = params.get("tab") as SettingsTab | null;
  const activeTab: SettingsTab =
    rawTab && TABS.some((t) => t.id === rawTab) ? rawTab : "providers";

  const selectTab = (id: SettingsTab) => {
    setParams({ tab: id }, { replace: true });
  };

  return (
    <div className="max-w-5xl space-y-4">
      <div>
        <h1 className="text-[15px] font-semibold t-strong">系统设置</h1>
        <p className="text-xs t-muted mt-0.5">
          统一管理视觉外观、数据源插件优先级与连通性、本地行情同步及大模型接入
        </p>
      </div>

      <div className="flex flex-wrap gap-1.5 t-hl-b pb-3">
        {TABS.map((t) => {
          const Icon = t.icon;
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              onClick={() => selectTab(t.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition ${
                active ? "t-btn-primary" : "t-btn-soft t-muted"
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {activeTab === "appearance" && <AppearancePanel />}
      {activeTab === "providers" && <DataProvidersPanel />}
      {activeTab === "sync" && <SyncPanel />}
      {activeTab === "llm" && <LlmProvidersPanel />}
      {activeTab === "notify" && <NotificationPanel />}
    </div>
  );
};
