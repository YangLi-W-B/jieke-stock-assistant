import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus, Send, Trash2 } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { NotificationChannel } from "../../shared/types/domain";

const CHANNEL_LABELS: Record<NotificationChannel["channel_type"], string> = {
  feishu: "飞书机器人",
  wecom: "企业微信机器人",
  dingtalk: "钉钉机器人",
  webhook: "自定义 JSON Webhook",
  telegram: "Telegram Bot",
  email: "邮件（SMTP）",
};

export const NotificationPanel: React.FC = () => {
  const showToast = useUiStore((s) => s.showToast);
  const [name, setName] = useState("");
  const [channelType, setChannelType] = useState<NotificationChannel["channel_type"]>("feishu");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [botToken, setBotToken] = useState("");
  const [chatId, setChatId] = useState("");
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState("465");
  const [smtpUser, setSmtpUser] = useState("");
  const [smtpPass, setSmtpPass] = useState("");
  const [smtpTo, setSmtpTo] = useState("");
  const [saving, setSaving] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);

  const query = useQuery({
    queryKey: ["notifications", "channels"],
    queryFn: () => apiRequest<{ items: NotificationChannel[] }>("/api/notifications/channels"),
  });

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      showToast("请填写渠道名称");
      return;
    }
    const payload: Record<string, unknown> = {
      name: name.trim(),
      channel_type: channelType,
      enabled: true,
    };
    if (channelType === "telegram") {
      if (!botToken.trim() || !chatId.trim()) {
        showToast("请填写 Telegram Bot Token 与 Chat ID");
        return;
      }
      payload.extra = { bot_token: botToken.trim(), chat_id: chatId.trim() };
    } else if (channelType === "email") {
      if (!smtpHost.trim() || !smtpUser.trim() || !smtpPass.trim() || !smtpTo.trim()) {
        showToast("请填写完整的 SMTP 主机、账号、密码与收件邮箱");
        return;
      }
      payload.extra = {
        smtp_host: smtpHost.trim(),
        smtp_port: Number(smtpPort) || 465,
        smtp_user: smtpUser.trim(),
        smtp_pass: smtpPass.trim(),
        smtp_to: smtpTo.trim(),
      };
    } else {
      if (!webhookUrl.trim()) {
        showToast("请填写 Webhook URL");
        return;
      }
      payload.webhook_url = webhookUrl.trim();
    }

    setSaving(true);
    try {
      await apiRequest("/api/notifications/channels", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setName("");
      setWebhookUrl("");
      setBotToken("");
      setChatId("");
      setSmtpHost("");
      setSmtpUser("");
      setSmtpPass("");
      setSmtpTo("");
      showToast("推送渠道已加密保存");
      query.refetch();
    } catch {
      showToast("保存渠道失败");
    } finally {
      setSaving(false);
    }
  };

  const handleTest = async (ch: NotificationChannel) => {
    setTestingId(ch.channel_id);
    try {
      const res = await apiRequest<{ ok: boolean; latency_ms: number; message: string }>(
        `/api/notifications/channels/${encodeURIComponent(ch.channel_id)}/test`,
        { method: "POST" },
      );
      showToast(res.ok ? `测试消息已送达（${res.latency_ms} ms）` : `推送失败：${res.message}`);
    } catch {
      showToast("推送测试请求异常");
    } finally {
      setTestingId(null);
    }
  };

  const handleToggle = async (ch: NotificationChannel) => {
    try {
      await apiRequest(`/api/notifications/channels/${encodeURIComponent(ch.channel_id)}`, {
        method: "PUT",
        body: JSON.stringify({ name: ch.name, channel_type: ch.channel_type, enabled: !ch.enabled }),
      });
      query.refetch();
    } catch {
      showToast("更新状态失败");
    }
  };

  const handleDelete = async (ch: NotificationChannel) => {
    try {
      await apiRequest(`/api/notifications/channels/${encodeURIComponent(ch.channel_id)}`, { method: "DELETE" });
      query.refetch();
    } catch {
      showToast("删除渠道失败");
    }
  };

  const renderChannelDetail = (ch: NotificationChannel): string => {
    const ex = ch.extra_masked ?? {};
    if (ch.channel_type === "telegram") {
      return `Bot: ${ex.bot_token || "已加密"} · Chat ID: ${ex.chat_id || "--"}`;
    }
    if (ch.channel_type === "email") {
      return `SMTP: ${ex.smtp_host || "--"}:${ex.smtp_port || 465} · 收件: ${ex.smtp_to || "--"}`;
    }
    return `Webhook: ${ch.webhook_url_masked || "已加密"}`;
  };

  return (
    <div className="space-y-4">
      <div className="t-card p-4 space-y-3">
        <div>
          <h2 className="text-sm font-semibold t-strong">消息通知与外部推送渠道</h2>
          <p className="text-xs t-muted mt-0.5">
            盘中异动与定时 AI 工作流复盘研报可同步推送至飞书、企业微信、钉钉、Telegram、邮件（SMTP）或自定义 Webhook（全部凭据加密落盘）
          </p>
        </div>

        <form onSubmit={handleCreate} className="t-subtle p-3 space-y-2.5">
          <div className="grid grid-cols-1 md:grid-cols-12 gap-2 items-center">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="渠道名称，如：盘中盯盘群 / 复盘邮箱"
              className="md:col-span-3 t-card px-2.5 py-1.5 text-xs focus:outline-none"
            />
            <select
              value={channelType}
              onChange={(e) => setChannelType(e.target.value as NotificationChannel["channel_type"])}
              className="md:col-span-3 t-card px-2 py-1.5 text-xs"
            >
              {(Object.entries(CHANNEL_LABELS) as Array<[NotificationChannel["channel_type"], string]>).map(([k, lbl]) => (
                <option key={k} value={k}>
                  {lbl}
                </option>
              ))}
            </select>

            {channelType !== "telegram" && channelType !== "email" && (
              <input
                type="password"
                value={webhookUrl}
                onChange={(e) => setWebhookUrl(e.target.value)}
                placeholder="粘贴机器人 Webhook URL"
                className="md:col-span-4 t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
            )}

            <button
              type="submit"
              disabled={saving}
              className="md:col-span-2 md:col-start-11 t-btn-primary px-3 py-1.5 text-xs flex items-center justify-center gap-1 whitespace-nowrap shrink-0 disabled:opacity-50"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>添加渠道</span>
            </button>
          </div>

          {channelType === "telegram" && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
              <input
                type="password"
                value={botToken}
                onChange={(e) => setBotToken(e.target.value)}
                placeholder="Telegram Bot Token（如 123456:ABC...）"
                className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
              <input
                value={chatId}
                onChange={(e) => setChatId(e.target.value)}
                placeholder="目标 Chat ID（群组通常以 -100 开头）"
                className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
            </div>
          )}

          {channelType === "email" && (
            <div className="grid grid-cols-1 md:grid-cols-5 gap-2">
              <input
                value={smtpHost}
                onChange={(e) => setSmtpHost(e.target.value)}
                placeholder="SMTP 主机（如 smtp.qq.com）"
                className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
              <input
                value={smtpPort}
                onChange={(e) => setSmtpPort(e.target.value)}
                placeholder="端口（465/587）"
                className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
              <input
                value={smtpUser}
                onChange={(e) => setSmtpUser(e.target.value)}
                placeholder="发件账号"
                className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
              <input
                type="password"
                value={smtpPass}
                onChange={(e) => setSmtpPass(e.target.value)}
                placeholder="密码 / 授权码"
                className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
              <input
                value={smtpTo}
                onChange={(e) => setSmtpTo(e.target.value)}
                placeholder="收件邮箱"
                className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
              />
            </div>
          )}
        </form>

        <div className="space-y-2">
          {(query.data?.items ?? []).length === 0 ? (
            <div className="t-subtle p-5 text-center text-xs t-muted">暂无外部推送渠道</div>
          ) : (
            (query.data?.items ?? []).map((ch) => (
              <div key={ch.channel_id} className="t-subtle px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="font-semibold t-strong">{ch.name}</span>
                    <span className="t-badge-accent px-1.5 py-0.5 rounded text-[10px]">
                      {CHANNEL_LABELS[ch.channel_type] ?? ch.channel_type}
                    </span>
                  </div>
                  <div className="mono text-[11px] t-muted">{renderChannelDetail(ch)}</div>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => handleTest(ch)}
                    disabled={testingId === ch.channel_id}
                    className="t-btn-soft px-2.5 py-1 text-xs flex items-center gap-1"
                  >
                    <Send className="w-3 h-3" />
                    <span>{testingId === ch.channel_id ? "发送中..." : "测试推送"}</span>
                  </button>
                  <button
                    onClick={() => handleToggle(ch)}
                    className={`px-2.5 py-1 rounded text-xs ${
                      ch.enabled ? "t-btn-primary" : "t-btn-soft t-muted"
                    }`}
                  >
                    {ch.enabled ? "已开启" : "已关闭"}
                  </button>
                  <button onClick={() => handleDelete(ch)} className="t-btn-soft p-1 hover:t-up" title="删除">
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
