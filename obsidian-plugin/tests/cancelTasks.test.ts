import { describe, it, expect } from "vitest";
import { cancelOpenTasks, cancelTaskLine } from "../src/core/cancelTasks";

const D = "2026-11-23";

describe("cancelTaskLine", () => {
	it("cancels an open task and stamps the cancelled date", () => {
		expect(cancelTaskLine("- [ ] #todo call Bob", D)).toBe(
			"- [-] #todo call Bob ❌ 2026-11-23"
		);
	});

	it("keeps indentation and other list markers", () => {
		expect(cancelTaskLine("\t\t* [ ] nested", D)).toBe("\t\t* [-] nested ❌ 2026-11-23");
		expect(cancelTaskLine("+ [ ] plus", D)).toBe("+ [-] plus ❌ 2026-11-23");
		expect(cancelTaskLine("1. [ ] numbered", D)).toBe("1. [-] numbered ❌ 2026-11-23");
	});

	it("keeps other task fields and trims trailing spaces", () => {
		expect(cancelTaskLine("- [ ] pay bill 📅 2024-01-02  ", D)).toBe(
			"- [-] pay bill 📅 2024-01-02 ❌ 2026-11-23"
		);
	});

	it("keeps a block id at the end", () => {
		expect(cancelTaskLine("- [ ] linked task ^abc-1", D)).toBe(
			"- [-] linked task ❌ 2026-11-23 ^abc-1"
		);
	});

	it("cancels an empty task", () => {
		expect(cancelTaskLine("- [ ]", D)).toBe("- [-] ❌ 2026-11-23");
	});

	it("ignores non-open tasks and non-tasks", () => {
		for (const line of [
			"- [x] done ✅ 2024-01-01",
			"- [-] already cancelled",
			"- [/] in progress",
			"- [1] footnote-ish",
			"[ ] no list marker",
			"-[ ] no space",
			"some text - [ ] inline",
		]) {
			expect(cancelTaskLine(line, D)).toBeNull();
		}
	});
});

describe("cancelOpenTasks", () => {
	it("cancels all open tasks and counts them", () => {
		const content = "# Note\n- [ ] a\n- [x] b\n\t- [ ] c\ntext";
		const r = cancelOpenTasks(content, D);
		expect(r.count).toBe(2);
		expect(r.content).toBe(
			"# Note\n- [-] a ❌ 2026-11-23\n- [x] b\n\t- [-] c ❌ 2026-11-23\ntext"
		);
	});

	it("skips fenced code blocks, including Tasks queries", () => {
		const content = "```tasks\n- [ ] not a task\n```\n~~~\n- [ ] x\n```\n- [ ] y\n~~~\n- [ ] real";
		const r = cancelOpenTasks(content, D);
		expect(r.count).toBe(1);
		expect(r.content.split("\n").pop()).toBe("- [-] real ❌ 2026-11-23");
	});

	it("skips frontmatter", () => {
		const content = "---\nnote: - [ ] weird\n---\n- [ ] a";
		const r = cancelOpenTasks(content, D);
		expect(r.count).toBe(1);
		expect(r.content).toBe("---\nnote: - [ ] weird\n---\n- [-] a ❌ 2026-11-23");
	});

	it("returns the content unchanged when there is nothing to cancel", () => {
		const content = "- [x] done\n";
		expect(cancelOpenTasks(content, D)).toEqual({ content, count: 0 });
	});
});
