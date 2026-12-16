import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { WorkflowGraph } from "../../../shared/types/domain";
import { NodeConfigInspector } from "../NodeConfigInspector";
import { WorkflowCanvas } from "../WorkflowCanvas";

if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

describe("WorkflowCanvas & NodeConfigInspector", () => {
  it("renders 7-node palette, adds nodes, and configures agent debate rounds in inspector", () => {
    const graph: WorkflowGraph = {
      nodes: [
        { id: "t1", type: "trigger", label: "盘前触发", position: { x: 0, y: 0 }, config: {} },
        {
          id: "a1",
          type: "agent",
          label: "投研主编",
          position: { x: 240, y: 0 },
          config: { agent_id: "chief_research_editor", debate_rounds: 0, prompt_template: "分析" },
        },
      ],
      edges: [{ id: "e1", source: "t1", target: "a1" }],
    };

    const onGraphChange = vi.fn();
    render(
      <WorkflowCanvas
        graph={graph}
        selectedNodeId="a1"
        nodeStates={{}}
        onSelectNode={vi.fn()}
        onGraphChange={onGraphChange}
      />,
    );

    // Palette exposes all 7 research node types
    expect(screen.getByRole("button", { name: /\+ 触发器/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /\+ 数据获取/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /\+ 策略选股/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /\+ 智能体/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /\+ 条件分支/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /\+ 数据变换/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /\+ 输出推送/ })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /\+ 数据获取/ }));
    expect(onGraphChange).toHaveBeenCalledTimes(1);
    const updatedGraph = onGraphChange.mock.calls[0][0] as WorkflowGraph;
    expect(updatedGraph.nodes.length).toBe(3);

    // Inspector edits debate_rounds on selected agent node
    const onUpdateNode = vi.fn();
    render(
      <NodeConfigInspector
        node={graph.nodes[1]}
        agents={[{ agent_id: "chief_research_editor", name: "投研决策主编" } as never]}
        strategies={[]}
        onChange={onUpdateNode}
        onDelete={vi.fn()}
      />,
    );
    const debateSelect = screen.getByLabelText(/多空对抗辩论轮次/);
    fireEvent.change(debateSelect, { target: { value: "2" } });
    expect(onUpdateNode).toHaveBeenCalled();
    expect(onUpdateNode.mock.calls[0][0].config.debate_rounds).toBe(2);
  });
});
