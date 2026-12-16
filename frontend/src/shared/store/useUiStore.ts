import { create } from "zustand";
import { apiRequest } from "../api/client";
import type { LayoutMode, ThemeMode } from "../types/domain";

export type StockResearchTab = "financial" | "news" | "chips" | "lhb" | "ai";

interface UiState {
  theme: ThemeMode;
  layout: LayoutMode;
  sidebarCollapsed: boolean;
  cmdOpen: boolean;
  stockDrawerOpen: boolean;
  activeStockCode: string | null;
  activeStockName: string | null;
  stockSubTab: StockResearchTab;
  copilotOpen: boolean;
  copilotSeedPrompt: string | null;
  activeChatSessionId: string | null;
  pageTitle: string;
  unreadAnomalies: number;
  toastMessage: string | null;

  setTheme: (theme: ThemeMode, persist?: boolean) => void;
  setLayout: (layout: LayoutMode, persist?: boolean) => void;
  toggleSidebar: () => void;
  setCmdOpen: (open: boolean) => void;
  openStockDrawer: (tsCode: string, tab?: StockResearchTab, stockName?: string) => void;
  closeStockDrawer: () => void;
  setStockSubTab: (tab: StockResearchTab) => void;
  setActiveStockName: (name: string | null) => void;
  setCopilotOpen: (open: boolean) => void;
  toggleCopilot: () => void;
  openCopilotWithPrompt: (prompt: string) => void;
  clearCopilotSeedPrompt: () => void;
  setActiveChatSessionId: (sid: string | null) => void;
  setPageTitle: (title: string) => void;
  incrementUnreadAnomalies: () => void;
  clearUnreadAnomalies: () => void;
  showToast: (msg: string) => void;
  hydratePreferences: () => Promise<void>;
}

function readLocal<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function applyThemeAttr(theme: ThemeMode): void {
  if (typeof document !== "undefined") {
    document.body.setAttribute("data-theme", theme);
  }
}

const initialTheme = readLocal<ThemeMode>("alpha_theme", "graphite");
applyThemeAttr(initialTheme);

export const useUiStore = create<UiState>((set, get) => ({
  theme: initialTheme,
  layout: readLocal<LayoutMode>("alpha_layout", "compact"),
  sidebarCollapsed: readLocal<boolean>("alpha_sidebar_collapsed", false),
  cmdOpen: false,
  stockDrawerOpen: false,
  activeStockCode: null,
  activeStockName: null,
  stockSubTab: "financial",
  copilotOpen: false,
  copilotSeedPrompt: null,
  activeChatSessionId: null,
  pageTitle: "大盘概览",
  unreadAnomalies: 0,
  toastMessage: null,

  setTheme: (theme, persist = true) => {
    applyThemeAttr(theme);
    try { localStorage.setItem("alpha_theme", JSON.stringify(theme)); } catch { /* noop */ }
    set({ theme });
    if (persist) {
      apiRequest("/api/preferences", { method: "PUT", body: JSON.stringify({ theme }) }).catch(() => {});
    }
  },

  setLayout: (layout, persist = true) => {
    try { localStorage.setItem("alpha_layout", JSON.stringify(layout)); } catch { /* noop */ }
    set({ layout });
    if (persist) {
      apiRequest("/api/preferences", { method: "PUT", body: JSON.stringify({ layout }) }).catch(() => {});
    }
  },

  toggleSidebar: () => {
    const next = !get().sidebarCollapsed;
    try { localStorage.setItem("alpha_sidebar_collapsed", JSON.stringify(next)); } catch { /* noop */ }
    set({ sidebarCollapsed: next });
    apiRequest("/api/preferences", { method: "PUT", body: JSON.stringify({ sidebar_collapsed: next }) }).catch(() => {});
  },

  setCmdOpen: (open) => set({ cmdOpen: open }),

  openStockDrawer: (tsCode, tab = "financial", stockName) =>
    set({
      stockDrawerOpen: true,
      activeStockCode: tsCode,
      activeStockName: stockName ?? null,
      stockSubTab: tab,
    }),

  closeStockDrawer: () => set({ stockDrawerOpen: false, activeStockCode: null, activeStockName: null }),

  setStockSubTab: (tab) => set({ stockSubTab: tab }),

  setActiveStockName: (name) => set({ activeStockName: name }),

  setCopilotOpen: (open) => set({ copilotOpen: open }),

  toggleCopilot: () => set((s) => ({ copilotOpen: !s.copilotOpen })),

  openCopilotWithPrompt: (prompt) => set({ copilotOpen: true, copilotSeedPrompt: prompt }),

  clearCopilotSeedPrompt: () => set({ copilotSeedPrompt: null }),

  setActiveChatSessionId: (sid) => set({ activeChatSessionId: sid }),

  setPageTitle: (title) => set({ pageTitle: title }),

  incrementUnreadAnomalies: () => set((s) => ({ unreadAnomalies: s.unreadAnomalies + 1 })),

  clearUnreadAnomalies: () => set({ unreadAnomalies: 0 }),

  showToast: (msg) => {
    set({ toastMessage: msg });
    window.setTimeout(() => {
      if (get().toastMessage === msg) set({ toastMessage: null });
    }, 2600);
  },

  hydratePreferences: async () => {
    try {
      const pref = await apiRequest<{ theme?: ThemeMode; layout?: LayoutMode; sidebar_collapsed?: boolean }>(
        "/api/preferences"
      );
      if (pref.theme) {
        applyThemeAttr(pref.theme);
        set({ theme: pref.theme });
      }
      if (pref.layout) set({ layout: pref.layout });
      if (typeof pref.sidebar_collapsed === "boolean") set({ sidebarCollapsed: pref.sidebar_collapsed });
    } catch {
      // keep local fallback
    }
  },
}));
