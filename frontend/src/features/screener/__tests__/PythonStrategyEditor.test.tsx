import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PythonStrategyEditor } from "../PythonStrategyEditor";

describe("PythonStrategyEditor", () => {
  it("shows explicit human-review gate for AI-generated Python drafts and never auto-runs", () => {
    const onRun = vi.fn();
    const onChange = vi.fn();
    const onValidate = vi.fn();
    render(
      <PythonStrategyEditor
        code={"def select(ctx):\n    return []"}
        aiDraftPendingReview={true}
        validation={null}
        onChange={onChange}
        onValidate={onValidate}
        onConfirmAndRun={onRun}
      />,
    );
    expect(screen.getByText(/尚未自动执行/)).toBeTruthy();
    expect(onRun).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /确认代码并运行/ }));
    expect(onRun).toHaveBeenCalledTimes(1);
  });
});
