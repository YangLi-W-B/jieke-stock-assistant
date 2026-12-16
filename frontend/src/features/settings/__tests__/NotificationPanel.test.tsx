import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { NotificationPanel } from "../NotificationPanel";

vi.mock("../../../shared/api/client", () => ({
  apiRequest: vi.fn(async (path: string) => {
    if (path === "/api/notifications/channels") {
      return {
        items: [
          {
            channel_id: "ch_tg_1",
            name: "盘后 Telegram",
            channel_type: "telegram",
            enabled: true,
            webhook_url_masked: "",
            has_secret: true,
            extra_masked: { bot_token: "9876****XYZ", chat_id: "-100123456" },
          },
        ],
      };
    }
    return {};
  }),
}));

describe("NotificationPanel", () => {
  it("supports Telegram Bot and Email SMTP channels with masked credentials", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <NotificationPanel />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("盘后 Telegram")).toBeTruthy();
    expect(screen.getByText(/9876\*\*\*\*XYZ/)).toBeTruthy();

    const typeSelect = screen.getByRole("combobox");
    fireEvent.change(typeSelect, { target: { value: "telegram" } });
    expect(screen.getByPlaceholderText(/Bot Token/)).toBeTruthy();
    expect(screen.getByPlaceholderText(/Chat ID/)).toBeTruthy();

    fireEvent.change(typeSelect, { target: { value: "email" } });
    expect(screen.getByPlaceholderText(/SMTP 主机/)).toBeTruthy();
    expect(screen.getByPlaceholderText(/收件邮箱/)).toBeTruthy();
  });
});
