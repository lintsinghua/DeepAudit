import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { LogEntry } from "../components/LogEntry";
import { emptyTrace, reduceTrace } from "../trace";

afterEach(cleanup);

it("expands and copies each full block independently of its 2,000-character preview", async () => {
  const user = userEvent.setup();
  const copy = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  const input = "input ".repeat(500);
  const output = "output ".repeat(500);
  const payload = { explanation: "detail ".repeat(500) };
  const { rows } = reduceTrace(emptyTrace(), [
    { type: "tool_call", tool_name: "read", tool_input: input },
    { type: "tool_result", tool_name: "read", tool_output: output },
    { type: "info", message: "event", payload },
  ]);
  const props = { agentId: "", agentName: "", onAgent: vi.fn(), onFinding: vi.fn() };
  const [tool, event] = rows;
  render(<ol>
    <LogEntry {...props} row={tool} call={tool.kind === "tools" ? tool.calls[0] : undefined} />
    <LogEntry {...props} row={event} />
  </ol>);
  expect(document.querySelector("pre")).toBeNull();
  await user.click(screen.getByRole("button", { name: "展开 read" }));
  await user.click(screen.getByRole("button", { name: "展开 event" }));
  const contents = [input, output, JSON.stringify(payload, null, 2)];
  const blocks = Array.from(document.querySelectorAll("pre"));
  expect(blocks.map(block => block.textContent)).toEqual(contents.map(text => text.slice(0, 2_000)));
  for (const [index, block] of blocks.entries()) {
    const actions = within(block.parentElement!);
    await user.click(actions.getByRole("button", { name: "复制" }));
    expect(copy).toHaveBeenLastCalledWith(contents[index]);
    await user.click(actions.getByRole("button", { name: "显示完整内容" }));
    expect(block.textContent).toBe(contents[index]);
    await user.click(actions.getByRole("button", { name: "收起" }));
    expect(block.textContent).toBe(contents[index].slice(0, 2_000));
  }
});
