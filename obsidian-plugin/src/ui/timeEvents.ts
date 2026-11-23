/**
 * Obsidian commands to record and stop journal time events in today's
 * daily note. The edit planning lives in core/record.ts.
 */
import { App, Editor, MarkdownView, Notice, TFile, moment } from "obsidian";
import { findSection } from "../core/events";
import { dailyJournalPath } from "../core/paths";
import {
	EditPlan,
	applyPlanToContent,
	formatClock,
	isPlanError,
	planRecord,
	planStop,
} from "../core/record";
import type { AwwRetroSettings } from "../settings";

/** Commands that create (from template) and open today's daily note. */
const DAILY_NOTE_COMMANDS = ["periodic-notes:open-daily-note", "daily-notes"];
const CREATE_POLL_MS = 200;
const CREATE_TIMEOUT_MS = 10_000;

interface AppWithCommands extends App {
	commands: {
		commands: Record<string, unknown>;
		executeCommandById(id: string): boolean;
	};
}

export function todayPath(settings: AwwRetroSettings): string {
	return dailyJournalPath(moment().format("YYYY-MM-DD"), settings.journalDir);
}

function getFile(app: App, path: string): TFile | null {
	const file = app.vault.getAbstractFileByPath(path);
	return file instanceof TFile ? file : null;
}

/**
 * Return today's daily note, creating it through the daily-note plugin so
 * its template (and Templater) applies. Waits until the configured section
 * shows up in the new note.
 */
async function ensureTodayNote(
	app: App,
	settings: AwwRetroSettings
): Promise<TFile | null> {
	const path = todayPath(settings);
	const existing = getFile(app, path);
	if (existing) {
		return existing;
	}

	const { commands } = app as AppWithCommands;
	const commandId = DAILY_NOTE_COMMANDS.find((id) => id in commands.commands);
	if (!commandId) {
		new Notice(
			`No journal page for today (${path}), and no daily-notes plugin to create it.`
		);
		return null;
	}
	commands.executeCommandById(commandId);

	const deadline = Date.now() + CREATE_TIMEOUT_MS;
	while (Date.now() < deadline) {
		await sleep(CREATE_POLL_MS);
		const file = getFile(app, path);
		if (file) {
			const content = await app.vault.read(file);
			if (findSection(content, settings.journalSection)) {
				return file;
			}
		}
	}
	new Notice(
		`Today's journal page (${path}) was not created with a "${settings.journalSection}" section.`
	);
	return null;
}

function findOpenView(app: App, file: TFile): MarkdownView | null {
	for (const leaf of app.workspace.getLeavesOfType("markdown")) {
		const view = leaf.view;
		if (view instanceof MarkdownView && view.file?.path === file.path) {
			return view;
		}
	}
	return null;
}

/** Open the file in an editable markdown view and return its editor. */
async function openInEditor(app: App, file: TFile): Promise<Editor> {
	let view = findOpenView(app, file);
	if (!view) {
		const leaf = app.workspace.getLeaf(false);
		await leaf.openFile(file, { active: true });
		view = leaf.view as MarkdownView;
	}
	const leaf = view.leaf;
	app.workspace.setActiveLeaf(leaf, { focus: true });
	if (view.getMode() !== "source") {
		const state = leaf.getViewState();
		await leaf.setViewState({
			...state,
			state: { ...state.state, mode: "source" },
		});
	}
	return view.editor;
}

/**
 * Apply a plan as a single editor change (one undo step). The edited lines
 * and the insertion are folded into one replacement of the affected block,
 * so overlapping edits on the same line stay consistent.
 */
function applyPlanToEditor(editor: Editor, plan: EditPlan): void {
	const touched = plan.edits.map((e) => e.line);
	if (plan.insert) {
		touched.push(plan.insert.afterLine);
	}
	if (touched.length > 0) {
		const first = Math.min(...touched);
		const last = Math.max(...touched);
		const original = editor.getRange(
			{ line: first, ch: 0 },
			{ line: last, ch: editor.getLine(last).length }
		);
		const relative: EditPlan = {
			edits: plan.edits.map((e) => ({ line: e.line - first, text: e.text })),
			insert: plan.insert && {
				afterLine: plan.insert.afterLine - first,
				text: plan.insert.text,
			},
		};
		editor.transaction({
			changes: [
				{
					from: { line: first, ch: 0 },
					to: { line: last, ch: editor.getLine(last).length },
					text: applyPlanToContent(original, relative),
				},
			],
		});
	}
	if (plan.cursor) {
		editor.setCursor(plan.cursor);
		editor.scrollIntoView({ from: plan.cursor, to: plan.cursor }, true);
	}
	editor.focus();
}

export async function recordEvent(
	app: App,
	settings: AwwRetroSettings
): Promise<void> {
	try {
		const file = await ensureTodayNote(app, settings);
		if (!file) {
			return;
		}
		const editor = await openInEditor(app, file);
		const plan = planRecord(
			editor.getValue(),
			settings.journalSection,
			formatClock(new Date())
		);
		if (isPlanError(plan)) {
			new Notice(plan.error);
			return;
		}
		applyPlanToEditor(editor, plan);
	} catch (e) {
		new Notice(`Failed to record event: ${e instanceof Error ? e.message : e}`);
	}
}

export async function stopEvent(
	app: App,
	settings: AwwRetroSettings
): Promise<void> {
	try {
		const path = todayPath(settings);
		const file = getFile(app, path);
		if (!file) {
			new Notice(`No journal page for today (${path}).`);
			return;
		}
		const now = formatClock(new Date());
		const view = findOpenView(app, file);

		let plan: EditPlan | null = null;
		if (view && view.getMode() === "source") {
			const result = planStop(view.editor.getValue(), settings.journalSection, now);
			if (isPlanError(result)) {
				new Notice(result.error);
				return;
			}
			applyPlanToEditor(view.editor, result);
			plan = result;
		} else {
			let error: string | null = null;
			await app.vault.process(file, (content) => {
				const result = planStop(content, settings.journalSection, now);
				if (isPlanError(result)) {
					error = result.error;
					return content;
				}
				plan = result;
				return applyPlanToContent(content, result);
			});
			if (error) {
				new Notice(error);
				return;
			}
		}
		const stopped = (plan as EditPlan | null)?.edits[0]?.text;
		if (stopped) {
			new Notice(`Stopped: ${stopped}`);
		}
	} catch (e) {
		new Notice(`Failed to stop event: ${e instanceof Error ? e.message : e}`);
	}
}
