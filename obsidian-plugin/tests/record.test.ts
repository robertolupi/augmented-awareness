import { describe, it, expect } from "vitest";
import { findSection } from "../src/core/events";
import {
	EditPlan,
	applyPlanToContent,
	closeEventLine,
	formatClock,
	isPlanError,
	planRecord,
	planStop,
} from "../src/core/record";

const SECTION = "Journal and events";

function plan(p: EditPlan | { error: string }): EditPlan {
	if (isPlanError(p)) {
		throw new Error(`unexpected plan error: ${p.error}`);
	}
	return p;
}

describe("formatClock", () => {
	it("zero-pads hours and minutes", () => {
		expect(formatClock(new Date(2025, 0, 1, 7, 5))).toBe("07:05");
		expect(formatClock(new Date(2025, 0, 1, 23, 59))).toBe("23:59");
	});
});

describe("closeEventLine", () => {
	it("closes an event with text", () => {
		expect(closeEventLine("09:00 #work coding", "10:15")).toBe(
			"09:00 - 10:15 #work coding"
		);
	});

	it("closes an event without text", () => {
		expect(closeEventLine("09:00", "10:15")).toBe("09:00 - 10:15");
		expect(closeEventLine("09:00 ", "10:15")).toBe("09:00 - 10:15");
	});

	it("collapses extra spaces after the start time", () => {
		expect(closeEventLine("09:00    lunch  ", "10:15")).toBe(
			"09:00 - 10:15 lunch"
		);
	});
});

describe("findSection", () => {
	it("ends at the next heading", () => {
		const content = "# Day\n## Journal and events\n08:00 a\n## Notes\nx";
		expect(findSection(content, SECTION)).toEqual({ headingLine: 1, endLine: 3 });
	});

	it("runs to EOF when the heading is the last line", () => {
		const content = "# Day\n## Journal and events";
		expect(findSection(content, SECTION)).toEqual({ headingLine: 1, endLine: 2 });
	});

	it("skips frontmatter and returns absolute line indices", () => {
		const content = "---\nmood: 3\n---\n## Journal and events\n08:00 a";
		expect(findSection(content, SECTION)).toEqual({ headingLine: 3, endLine: 5 });
	});

	it("returns null for a missing section or empty name", () => {
		expect(findSection("# Day\ntext", SECTION)).toBeNull();
		expect(findSection("## Journal and events", "  ")).toBeNull();
	});
});

describe("planStop", () => {
	it("closes the last open event", () => {
		const content = "## Journal and events\n08:00 - 09:00 a\n09:00 b\n\n## Notes";
		const p = plan(planStop(content, SECTION, "10:30"));
		expect(p.edits).toEqual([{ line: 2, text: "09:00 - 10:30 b" }]);
		expect(applyPlanToContent(content, p)).toBe(
			"## Journal and events\n08:00 - 09:00 a\n09:00 - 10:30 b\n\n## Notes"
		);
	});

	it("uses absolute lines when the page has frontmatter", () => {
		const content = "---\na: 1\n---\n## Journal and events\n09:00 b";
		const p = plan(planStop(content, SECTION, "10:00"));
		expect(p.edits).toEqual([{ line: 4, text: "09:00 - 10:00 b" }]);
	});

	it("errors when the last event already ended", () => {
		const content = "## Journal and events\n08:00 a\n09:00 - 09:30 b";
		const p = planStop(content, SECTION, "10:00");
		expect(isPlanError(p) && p.error).toBe("Last event already ended at 09:30");
	});

	it("errors when the section has no events", () => {
		const p = planStop("## Journal and events\nsome text", SECTION, "10:00");
		expect(isPlanError(p) && p.error).toMatch(/No events/);
	});

	it("errors when the section is missing", () => {
		const p = planStop("# Day\n09:00 b", SECTION, "10:00");
		expect(isPlanError(p) && p.error).toMatch(/not found/);
	});
});

describe("planRecord", () => {
	it("closes the open event and inserts a new one after it", () => {
		const content = "## Journal and events\n09:00 b\n\n## Notes";
		const p = plan(planRecord(content, SECTION, "10:30"));
		expect(p.edits).toEqual([{ line: 1, text: "09:00 - 10:30 b" }]);
		expect(p.insert).toEqual({ afterLine: 1, text: "10:30 " });
		expect(p.cursor).toEqual({ line: 2, ch: 6 });
		expect(applyPlanToContent(content, p)).toBe(
			"## Journal and events\n09:00 - 10:30 b\n10:30 \n\n## Notes"
		);
	});

	it("does not close an already closed event", () => {
		const content = "## Journal and events\n08:00 - 09:00 a\n## Notes";
		const p = plan(planRecord(content, SECTION, "10:30"));
		expect(p.edits).toEqual([]);
		expect(applyPlanToContent(content, p)).toBe(
			"## Journal and events\n08:00 - 09:00 a\n10:30 \n## Notes"
		);
	});

	it("inserts right after the heading when the section is empty", () => {
		const content = "## Journal and events\n\n\n## Notes";
		const p = plan(planRecord(content, SECTION, "07:00"));
		expect(p.insert).toEqual({ afterLine: 0, text: "07:00 " });
		expect(p.cursor).toEqual({ line: 1, ch: 6 });
		expect(applyPlanToContent(content, p)).toBe(
			"## Journal and events\n07:00 \n\n\n## Notes"
		);
	});

	it("appends after trailing non-event text in the section", () => {
		const content = "## Journal and events\n09:00 b\n- a note\n\n## Notes";
		const p = plan(planRecord(content, SECTION, "10:00"));
		expect(p.insert?.afterLine).toBe(2);
		expect(p.edits).toEqual([{ line: 1, text: "09:00 - 10:00 b" }]);
	});

	it("works when the section runs to the end of the file", () => {
		const content = "## Journal and events\n09:00 b\n";
		const p = plan(planRecord(content, SECTION, "10:00"));
		expect(applyPlanToContent(content, p)).toBe(
			"## Journal and events\n09:00 - 10:00 b\n10:00 \n"
		);
	});

	it("errors when the section is missing", () => {
		const p = planRecord("# Day", SECTION, "10:00");
		expect(isPlanError(p)).toBe(true);
	});
});
