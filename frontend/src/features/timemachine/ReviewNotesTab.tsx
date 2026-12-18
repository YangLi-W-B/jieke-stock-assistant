import React, { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { EChartsCoreOption } from "echarts";
import {
  Award,
  BookOpen,
  Download,
  Plus,
  Save,
  Search,
  Sparkles,
  Trash2,
} from "lucide-react";
import { formatPct } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import { EChartBox } from "../../shared/ui/EChartBox";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import {
  createReviewNote,
  deleteReviewNote,
  exportReviewNotesMarkdown,
  fetchTimeMachineStats,
  listReviewNotes,
  parseTimeMachineError,
  updateReviewNote,
} from "./api";
import type { NoteType, ReviewNoteRecord } from "./types";

const NOTE_TYPE_LABELS: Record<NoteType, string> = {
  drill: "盲测复盘",
  analog: "分身收藏",
  manual: "手动笔记",
};

function triggerMarkdownDownload(content: string, filename: string) {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export const ReviewNotesTab: React.FC = () => {
  const queryClient = useQueryClient();
  const showToast = useUiStore((s) => s.showToast);
  const theme = useUiStore((s) => s.theme);
  const isLight = theme === "paper";

  const [blindOnly, setBlindOnly] = useState(true);
  const [noteTypeFilter, setNoteTypeFilter] = useState("");
  const [resultFilter, setResultFilter] = useState("");
  const [tagFilter, setTagFilter] = useState("");
  const [searchText, setSearchText] = useState("");

  const [selectedNoteId, setSelectedNoteId] = useState<string | null>(null);
  const [creatingNew, setCreatingNew] = useState(false);
  const [previewMode, setPreviewMode] = useState(false);

  // Editor state
  const [editTitle, setEditTitle] = useState("");
  const [editTags, setEditTags] = useState("");
  const [editContent, setEditContent] = useState("");

  // New manual note state
  const [newTitle, setNewTitle] = useState("");
  const [newCode, setNewCode] = useState("");
  const [newTags, setNewTags] = useState("");
  const [newContent, setNewContent] = useState("");

  const statsQuery = useQuery({
    queryKey: ["timemachine", "stats", blindOnly ? "blind" : "all"],
    queryFn: () => fetchTimeMachineStats(blindOnly),
  });

  const notesQuery = useQuery({
    queryKey: ["timemachine", "notes", noteTypeFilter, resultFilter, tagFilter, searchText],
    queryFn: () =>
      listReviewNotes({
        note_type: noteTypeFilter,
        result: resultFilter,
        tag: tagFilter,
        search: searchText,
        limit: 100,
      }),
  });

  const notes = notesQuery.data?.items ?? [];
  const selectedNote: ReviewNoteRecord | null = useMemo(
    () => notes.find((n) => n.note_id === selectedNoteId) ?? notes[0] ?? null,
    [notes, selectedNoteId]
  );

  useEffect(() => {
    if (selectedNote && !creatingNew) {
      setEditTitle(selectedNote.title);
      setEditTags(selectedNote.tags.join(", "));
      setEditContent(selectedNote.content_md);
    }
  }, [selectedNote, creatingNew]);

  const createMutation = useMutation({
    mutationFn: () =>
      createReviewNote({
        note_type: "manual",
        ts_code: newCode.trim().toUpperCase(),
        title: newTitle.trim(),
        content_md: newContent,
        tags: newTags
          .split(/[,，]/)
          .map((t) => t.trim())
          .filter(Boolean),
      }),
    onSuccess: (created) => {
      showToast("已新建复盘笔记");
      setCreatingNew(false);
      setSelectedNoteId(created.note_id);
      setNewTitle("");
      setNewCode("");
      setNewTags("");
      setNewContent("");
      queryClient.invalidateQueries({ queryKey: ["timemachine", "notes"] });
    },
    onError: (err) => showToast(parseTimeMachineError(err).message),
  });

  const updateMutation = useMutation({
    mutationFn: () => {
      if (!selectedNote) throw new Error("未选择笔记");
      return updateReviewNote(selectedNote.note_id, {
        title: editTitle.trim() || selectedNote.title,
        content_md: editContent,
        tags: editTags
          .split(/[,，]/)
          .map((t) => t.trim())
          .filter(Boolean),
      });
    },
    onSuccess: () => {
      showToast("复盘笔记已保存");
      queryClient.invalidateQueries({ queryKey: ["timemachine", "notes"] });
    },
    onError: (err) => showToast(parseTimeMachineError(err).message),
  });

  const deleteMutation = useMutation({
    mutationFn: (noteId: string) => deleteReviewNote(noteId),
    onSuccess: () => {
      showToast("笔记已删除");
      setSelectedNoteId(null);
      queryClient.invalidateQueries({ queryKey: ["timemachine", "notes"] });
    },
    onError: (err) => showToast(parseTimeMachineError(err).message),
  });

  const handleExport = async (singleNoteId?: string) => {
    try {
      const md = await exportReviewNotesMarkdown(
        singleNoteId
          ? { note_id: singleNoteId }
          : {
              note_type: noteTypeFilter,
              result: resultFilter,
              tag: tagFilter,
              search: searchText,
            }
      );
      const filename = singleNoteId
        ? `alpha-a-note-${singleNoteId.slice(-6)}.md`
        : "alpha-a-review-notes.md";
      triggerMarkdownDownload(md, filename);
      showToast("已导出 Obsidian Markdown 文件");
    } catch (err) {
      showToast(parseTimeMachineError(err).message);
    }
  };

  const stats = statsQuery.data;

  const trendOption = useMemo<EChartsCoreOption>(() => {
    const pts = stats?.accuracy_trend ?? [];
    if (pts.length === 0) return {};
    const axisText = isLight ? "#5b6475" : "#838b9c";
    return {
      animation: false,
      grid: { left: 38, right: 14, top: 14, bottom: 22 },
      tooltip: { trigger: "axis", formatter: "第 {b} 题 · 累计胜率 {c}%" },
      xAxis: {
        type: "category",
        data: pts.map((p) => String(p.index)),
        axisLabel: { color: axisText, fontSize: 10 },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 100,
        axisLabel: { color: axisText, fontSize: 10, formatter: "{value}%" },
        splitLine: { lineStyle: { color: "rgba(131,139,156,0.12)" } },
      },
      series: [
        {
          type: "line",
          data: pts.map((p) => p.cumulative_win_rate),
          smooth: true,
          showSymbol: pts.length <= 20,
          lineStyle: { width: 2, color: "#6c93f4" },
          areaStyle: { color: "rgba(108,147,244,0.14)" },
        },
      ],
    };
  }, [stats, isLight]);

  return (
    <div className="space-y-3">
      {/* Stats Overview + Scope Toggle */}
      <div className="t-card p-3 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Award className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <h3 className="text-sm font-semibold t-strong">个人盲测胜率与形态标签红黑榜</h3>
          </div>
          <div
            className="flex items-center gap-1 p-0.5 rounded-lg text-xs"
            style={{ background: "var(--t-elevated)" }}
          >
            <button
              type="button"
              onClick={() => setBlindOnly(true)}
              className={`px-2.5 py-1 rounded-md font-medium ${
                blindOnly ? "t-btn-primary" : "t-muted hover:t-strong"
              }`}
            >
              仅严格盲测
            </button>
            <button
              type="button"
              onClick={() => setBlindOnly(false)}
              className={`px-2.5 py-1 rounded-md font-medium ${
                !blindOnly ? "t-btn-primary" : "t-muted hover:t-strong"
              }`}
            >
              包含全部练习
            </button>
          </div>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <div className="p-2.5 rounded-lg t-subtle">
            <div className="text-[11px] t-muted">累计完成</div>
            <div className="text-lg font-semibold mono t-strong">
              {stats?.total_drills ?? 0} 题
            </div>
          </div>
          <div className="p-2.5 rounded-lg t-subtle">
            <div className="text-[11px] t-muted">总胜率</div>
            <div className="text-lg font-semibold mono t-strong">
              {stats ? `${stats.win_rate.toFixed(1)}%` : "0.0%"}
            </div>
          </div>
          <div className="p-2.5 rounded-lg t-subtle">
            <div className="text-[11px] t-muted">近 20 题胜率</div>
            <div className="text-lg font-semibold mono t-strong">
              {stats ? `${stats.recent_20_win_rate.toFixed(1)}%` : "0.0%"}
            </div>
          </div>
          <div className="p-2.5 rounded-lg t-subtle">
            <div className="text-[11px] t-muted">当前连胜 / 最高</div>
            <div className="text-lg font-semibold mono t-strong">
              {stats?.current_streak ?? 0} / {stats?.max_streak ?? 0}
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
          {/* Setup-Tag Win-Rate Leaderboard */}
          <div className="lg:col-span-7 p-2.5 rounded-lg t-subtle space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold t-strong">形态/逻辑标签胜率红黑榜</span>
              <span className="text-[11px] t-muted">点击标签可筛选下方笔记</span>
            </div>
            {(stats?.setup_tag_stats ?? []).length === 0 ? (
              <div className="py-6 text-center text-xs t-muted">
                完成带标签的盲测复盘后，这里会自动统计你最赚钱和最易踩坑的 K 线图形
              </div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 max-h-40 overflow-y-auto">
                {stats!.setup_tag_stats.map((t) => {
                  const isGood = t.win_rate >= 60;
                  const isWeak = t.win_rate < 45;
                  return (
                    <button
                      key={t.tag}
                      type="button"
                      onClick={() => setTagFilter((prev) => (prev === t.tag ? "" : t.tag))}
                      className={`px-2.5 py-1.5 rounded-md text-left text-xs flex items-center justify-between transition border ${
                        tagFilter === t.tag
                          ? "t-badge-accent"
                          : "border-transparent hover:opacity-90"
                      }`}
                      style={{ background: "var(--t-surface)" }}
                    >
                      <span className="t-strong font-medium truncate">{t.tag}</span>
                      <span className="mono text-[11px] shrink-0 ml-2 flex items-center gap-2">
                        <span
                          style={{
                            color: isGood ? "#34b588" : isWeak ? "#df5a66" : "var(--t-strong)",
                          }}
                          className="font-semibold"
                        >
                          {t.win_rate.toFixed(0)}%
                        </span>
                        <span className="t-muted">
                          ({t.sample_count}题 · {formatPct(t.avg_return_pct)})
                        </span>
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Cumulative Accuracy Trend */}
          <div className="lg:col-span-5 p-2.5 rounded-lg t-subtle space-y-1">
            <div className="text-xs font-semibold t-strong">累计胜率演变曲线</div>
            {(stats?.accuracy_trend ?? []).length === 0 ? (
              <div className="h-[145px] flex items-center justify-center text-xs t-muted">
                暂无盲测趋势数据
              </div>
            ) : (
              <EChartBox option={trendOption} height={145} />
            )}
          </div>
        </div>
      </div>

      {/* Notes Filter + Split Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        {/* Left: List & Filters */}
        <div className="lg:col-span-5 t-card p-3 space-y-2.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="font-semibold t-strong flex items-center gap-1.5">
              <BookOpen className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
              <span>复盘笔记 ({notesQuery.data?.total ?? 0})</span>
            </h4>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setCreatingNew(true)}
                className="t-btn-primary px-2.5 py-1 rounded-md flex items-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>新建笔记</span>
              </button>
              <button
                type="button"
                onClick={() => handleExport()}
                className="t-btn-soft px-2.5 py-1 rounded-md flex items-center gap-1"
                title="按当前筛选导出为 Obsidian Markdown"
              >
                <Download className="w-3.5 h-3.5" />
                <span>导出 Markdown</span>
              </button>
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            <div className="flex-1 min-w-[140px] flex items-center gap-1.5 px-2 py-1 rounded t-input">
              <Search className="w-3.5 h-3.5 t-muted shrink-0" />
              <input
                aria-label="搜索笔记"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="搜标题、代码或正文..."
                className="w-full bg-transparent focus:outline-none text-xs"
              />
            </div>
            <select
              aria-label="筛选笔记类型"
              value={noteTypeFilter}
              onChange={(e) => setNoteTypeFilter(e.target.value)}
              className="px-2 py-1 rounded t-input text-xs"
            >
              <option value="">全部类型</option>
              <option value="drill">盲测复盘</option>
              <option value="analog">分身收藏</option>
              <option value="manual">手动笔记</option>
            </select>
            <select
              aria-label="筛选命中结果"
              value={resultFilter}
              onChange={(e) => setResultFilter(e.target.value)}
              className="px-2 py-1 rounded t-input text-xs"
            >
              <option value="">全部结果</option>
              <option value="hit">命中</option>
              <option value="miss">失手</option>
            </select>
          </div>

          {tagFilter && (
            <div className="flex items-center gap-2 text-[11px]">
              <span className="t-muted">当前标签筛选：</span>
              <button
                type="button"
                onClick={() => setTagFilter("")}
                className="t-badge-accent px-2 py-0.5 rounded-full"
              >
                {tagFilter} ×
              </button>
            </div>
          )}

          <div className="space-y-1.5 max-h-[440px] overflow-y-auto pr-0.5">
            {notes.length === 0 ? (
              <div className="py-10 text-center t-muted">暂无符合条件的复盘笔记</div>
            ) : (
              notes.map((n) => {
                const active = !creatingNew && selectedNote?.note_id === n.note_id;
                return (
                  <button
                    key={n.note_id}
                    type="button"
                    onClick={() => {
                      setCreatingNew(false);
                      setSelectedNoteId(n.note_id);
                    }}
                    className={`w-full text-left p-2.5 rounded-lg transition border ${
                      active ? "t-badge-accent" : "t-subtle border-transparent hover:opacity-90"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium t-strong truncate">{n.title}</span>
                      <span className="text-[10px] t-badge shrink-0">
                        {NOTE_TYPE_LABELS[n.note_type]}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 mt-1 text-[11px] t-muted mono">
                      <span>
                        {n.stock_name || n.ts_code || "通用"} {n.trade_date}
                      </span>
                      <span>
                        {n.is_correct === true ? "✅ 命中" : n.is_correct === false ? "❌ 失手" : ""}{" "}
                        {n.outcome_pct != null ? formatPct(n.outcome_pct) : ""}
                      </span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Right: Editor / Creator */}
        <div className="lg:col-span-7 t-card p-3 space-y-3 text-xs">
          {creatingNew ? (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <h4 className="font-semibold t-strong">新建手动复盘笔记</h4>
                <button
                  type="button"
                  onClick={() => setCreatingNew(false)}
                  className="t-btn-soft px-2 py-1 rounded text-xs"
                >
                  取消
                </button>
              </div>
              <input
                aria-label="新笔记标题"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder="笔记标题（如：2026-12 缩量回踩五日线规律总结）"
                className="w-full px-2.5 py-1.5 rounded-lg t-input text-xs"
              />
              <div className="grid grid-cols-2 gap-2">
                <input
                  aria-label="关联股票代码"
                  value={newCode}
                  onChange={(e) => setNewCode(e.target.value)}
                  placeholder="可选关联代码（如 300308.SZ）"
                  className="px-2.5 py-1.5 rounded-lg t-input text-xs mono"
                />
                <input
                  aria-label="新笔记标签"
                  value={newTags}
                  onChange={(e) => setNewTags(e.target.value)}
                  placeholder="标签，逗号分隔（如 缩量回踩, 纪律）"
                  className="px-2.5 py-1.5 rounded-lg t-input text-xs"
                />
              </div>
              <textarea
                aria-label="新笔记正文"
                rows={12}
                value={newContent}
                onChange={(e) => setNewContent(e.target.value)}
                placeholder="支持 Markdown 记录盘感、买卖点心得、避坑清单..."
                className="w-full p-2.5 rounded-lg t-input text-xs font-mono"
              />
              <button
                type="button"
                disabled={!newTitle.trim() || createMutation.isPending}
                onClick={() => createMutation.mutate()}
                className="t-btn-primary px-4 py-1.5 rounded-lg font-medium disabled:opacity-50"
              >
                {createMutation.isPending ? "保存中..." : "创建笔记"}
              </button>
            </div>
          ) : !selectedNote ? (
            <div className="py-16 text-center t-muted">
              在左侧选择一条复盘笔记，或点击「新建笔记」开始沉淀你的交易心法
            </div>
          ) : (
            <div className="space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <input
                  aria-label="编辑笔记标题"
                  value={editTitle}
                  onChange={(e) => setEditTitle(e.target.value)}
                  className="flex-1 min-w-[200px] px-2.5 py-1.5 rounded-lg t-input text-sm font-semibold t-strong"
                />
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setPreviewMode((v) => !v)}
                    className="t-btn-soft px-2.5 py-1.5 rounded-md"
                  >
                    {previewMode ? "编辑模式" : "Markdown 预览"}
                  </button>
                  <button
                    type="button"
                    onClick={() => updateMutation.mutate()}
                    disabled={updateMutation.isPending}
                    className="t-btn-primary px-2.5 py-1.5 rounded-md flex items-center gap-1"
                  >
                    <Save className="w-3.5 h-3.5" />
                    <span>保存修改</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => handleExport(selectedNote.note_id)}
                    className="t-btn-soft px-2 py-1.5 rounded-md"
                    title="导出此篇 Markdown"
                  >
                    <Download className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => deleteMutation.mutate(selectedNote.note_id)}
                    className="t-btn-soft px-2 py-1.5 rounded-md"
                    style={{ color: "#df5a66" }}
                    title="删除笔记"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-[11px] t-muted">
                <span className="t-badge">{NOTE_TYPE_LABELS[selectedNote.note_type]}</span>
                {selectedNote.ts_code && (
                  <span className="mono">
                    {selectedNote.stock_name} ({selectedNote.ts_code})
                  </span>
                )}
                {selectedNote.trade_date && <span className="mono">{selectedNote.trade_date}</span>}
                {selectedNote.outcome_pct != null && (
                  <span className="mono font-semibold t-strong">
                    实际 {formatPct(selectedNote.outcome_pct)}
                  </span>
                )}
              </div>

              <input
                aria-label="编辑笔记标签"
                value={editTags}
                onChange={(e) => setEditTags(e.target.value)}
                placeholder="标签，用逗号分隔..."
                className="w-full px-2.5 py-1 rounded t-input text-xs"
              />

              {previewMode ? (
                <div className="p-3 rounded-lg t-subtle min-h-[220px]">
                  <MarkdownRenderer content={editContent} />
                </div>
              ) : (
                <textarea
                  aria-label="编辑笔记正文"
                  rows={11}
                  value={editContent}
                  onChange={(e) => setEditContent(e.target.value)}
                  className="w-full p-2.5 rounded-lg t-input text-xs font-mono leading-relaxed"
                />
              )}

              {selectedNote.ai_summary && (
                <div className="p-2.5 rounded-lg t-subtle space-y-1">
                  <div className="flex items-center gap-1.5 font-semibold t-strong text-xs">
                    <Sparkles className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
                    <span>已保存的 AI 教练点评</span>
                  </div>
                  <MarkdownRenderer content={selectedNote.ai_summary} />
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
