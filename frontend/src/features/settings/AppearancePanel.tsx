import React from "react";
import { Check } from "lucide-react";
import { useUiStore } from "../../shared/store/useUiStore";
import type { LayoutMode, ThemeMode } from "../../shared/types/domain";

const THEME_OPTIONS: Array<{
  id: ThemeMode;
  name: string;
  desc: string;
  bg: string;
  surface: string;
  accent: string;
  text: string;
}> = [
  {
    id: "graphite",
    name: "暗夜石墨",
    desc: "低眩光深空灰阶配柔蓝点缀，适合长时间高密度盯盘",
    bg: "#101216",
    surface: "#171a22",
    accent: "#6c93f4",
    text: "#dcdfe6",
  },
  {
    id: "charcoal",
    name: "暖炭护眼",
    desc: "温和炭褐底色与琥珀强调色，减少夜间蓝光视觉疲劳",
    bg: "#161513",
    surface: "#201e1b",
    accent: "#d49464",
    text: "#e2ddd4",
  },
  {
    id: "paper",
    name: "雾白纸感",
    desc: "柔和米白阅读纸面，适合日间研报阅读与长文复盘",
    bg: "#f4f4f1",
    surface: "#ffffff",
    accent: "#355fb8",
    text: "#272b33",
  },
];

const LAYOUT_OPTIONS: Array<{
  id: LayoutMode;
  name: string;
  desc: string;
}> = [
  {
    id: "compact",
    name: "紧凑盯盘驾驶舱（默认）",
    desc: "单行指数脉冲带 + 并排热力图与资金流，一屏直览盘面全貌",
  },
  {
    id: "editorial",
    name: "舒展阅读布局",
    desc: "宽大卡片留白与分层结构，适合盘后从容复盘与研报分析",
  },
];

export const AppearancePanel: React.FC = () => {
  const theme = useUiStore((s) => s.theme);
  const layout = useUiStore((s) => s.layout);
  const setTheme = useUiStore((s) => s.setTheme);
  const setLayout = useUiStore((s) => s.setLayout);
  const showToast = useUiStore((s) => s.showToast);

  return (
    <div className="space-y-5">
      <div className="t-card p-4 space-y-3">
        <div>
          <h2 className="text-sm font-semibold t-strong">视觉主题</h2>
          <p className="text-xs t-muted mt-0.5">三套低眩光护眼调色，自动同步至服务端偏好配置</p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {THEME_OPTIONS.map((opt) => {
            const active = theme === opt.id;
            return (
              <button
                key={opt.id}
                onClick={() => {
                  setTheme(opt.id);
                  showToast(`已切换主题：${opt.name}`);
                }}
                className={`text-left rounded-xl p-3 border transition ${
                  active ? "border-[var(--t-accent)]" : "border-[var(--t-border)] hover:border-[var(--t-border-strong)]"
                }`}
                style={{ background: active ? "var(--t-accent-soft)" : "var(--t-elevated)" }}
              >
                {/* Mini preview swatch */}
                <div
                  className="h-14 rounded-lg p-2 flex flex-col justify-between mb-2.5 border border-black/15"
                  style={{ background: opt.bg }}
                >
                  <div className="flex items-center justify-between">
                    <span className="h-1.5 w-10 rounded-full" style={{ background: opt.text, opacity: 0.7 }} />
                    <span className="h-2 w-2 rounded-full" style={{ background: opt.accent }} />
                  </div>
                  <div className="grid grid-cols-3 gap-1.5">
                    <div className="h-5 rounded" style={{ background: opt.surface }} />
                    <div className="h-5 rounded" style={{ background: opt.surface }} />
                    <div className="h-5 rounded" style={{ background: opt.accent, opacity: 0.75 }} />
                  </div>
                </div>

                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold t-strong">{opt.name}</span>
                  {active && <Check className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />}
                </div>
                <p className="text-[11px] t-muted mt-1 leading-relaxed">{opt.desc}</p>
              </button>
            );
          })}
        </div>
      </div>

      <div className="t-card p-4 space-y-3">
        <div>
          <h2 className="text-sm font-semibold t-strong">大盘信息密度</h2>
          <p className="text-xs t-muted mt-0.5">控制大盘概览页的默认排版紧凑度，也可在盘面顶部随时切换</p>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {LAYOUT_OPTIONS.map((opt) => {
            const active = layout === opt.id;
            return (
              <button
                key={opt.id}
                onClick={() => {
                  setLayout(opt.id);
                  showToast(`已切换布局：${opt.name}`);
                }}
                className={`text-left rounded-xl p-3.5 border transition ${
                  active ? "border-[var(--t-accent)]" : "border-[var(--t-border)] hover:border-[var(--t-border-strong)]"
                }`}
                style={{ background: active ? "var(--t-accent-soft)" : "var(--t-elevated)" }}
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold t-strong">{opt.name}</span>
                  {active && <Check className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />}
                </div>
                <p className="text-[11px] t-muted mt-1 leading-relaxed">{opt.desc}</p>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
};
