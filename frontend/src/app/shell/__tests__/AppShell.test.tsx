import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { AppShell } from "../AppShell";

describe("AppShell", () => {
  it("toggles right-edge sidebar rail and switches low-glare themes", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <AppShell>
            <div>main-content</div>
          </AppShell>
        </MemoryRouter>
      </QueryClientProvider>
    );

    const rail = screen.getByTestId("sidebar-rail");
    const toggle = screen.getByTestId("sidebar-edge-toggle");
    expect(rail.getAttribute("data-collapsed")).toBe("false");
    fireEvent.click(toggle);
    expect(rail.getAttribute("data-collapsed")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "暖炭护眼" }));
    expect(document.body.getAttribute("data-theme")).toBe("charcoal");
  });
});
