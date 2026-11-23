/**
 * Bulk-cancel open tasks in a note or a folder (recursively), e.g. to clean
 * up an archive folder. The text rewriting lives in core/cancelTasks.ts.
 */
import {
	App,
	FuzzySuggestModal,
	Modal,
	Notice,
	Setting,
	TAbstractFile,
	TFile,
	TFolder,
	Vault,
	moment,
} from "obsidian";
import { cancelOpenTasks } from "../core/cancelTasks";

interface ScanEntry {
	file: TFile;
	count: number;
}

function markdownFiles(target: TAbstractFile): TFile[] {
	if (target instanceof TFile) {
		return target.extension === "md" ? [target] : [];
	}
	const files: TFile[] = [];
	if (target instanceof TFolder) {
		Vault.recurseChildren(target, (child) => {
			if (child instanceof TFile && child.extension === "md") {
				files.push(child);
			}
		});
	}
	return files;
}

async function scan(app: App, files: TFile[], dateISO: string): Promise<ScanEntry[]> {
	const entries: ScanEntry[] = [];
	for (const file of files) {
		const { count } = cancelOpenTasks(await app.vault.cachedRead(file), dateISO);
		if (count > 0) {
			entries.push({ file, count });
		}
	}
	return entries.sort((a, b) => a.file.path.localeCompare(b.file.path));
}

class ConfirmCancelModal extends Modal {
	constructor(
		app: App,
		private readonly targetPath: string,
		private readonly entries: ScanEntry[],
		private readonly onConfirm: () => void
	) {
		super(app);
	}

	onOpen(): void {
		const { contentEl } = this;
		const total = this.entries.reduce((n, e) => n + e.count, 0);
		this.titleEl.setText("Cancel open tasks");
		contentEl.createEl("p", {
			text:
				`Mark ${total} open task${total === 1 ? "" : "s"} in ` +
				`${this.entries.length} note${this.entries.length === 1 ? "" : "s"} ` +
				`under "${this.targetPath}" as cancelled ("- [ ]" → "- [-] … ❌ date")?`,
		});
		const list = contentEl.createEl("ul", { cls: "aww-cancel-tasks-list" });
		list.style.maxHeight = "240px";
		list.style.overflowY = "auto";
		for (const e of this.entries) {
			list.createEl("li", { text: `${e.file.path} (${e.count})` });
		}
		contentEl.createEl("p", {
			cls: "setting-item-description",
			text: "Notes are edited in place; use File recovery or Sync history to undo.",
		});
		new Setting(contentEl)
			.addButton((b) => b.setButtonText("Keep tasks").onClick(() => this.close()))
			.addButton((b) =>
				b
					.setButtonText(`Cancel ${total} task${total === 1 ? "" : "s"}`)
					.setWarning()
					.onClick(() => {
						this.close();
						this.onConfirm();
					})
			);
	}

	onClose(): void {
		this.contentEl.empty();
	}
}

/** Scan the target, ask for confirmation, then cancel its open tasks. */
export async function cancelTasksIn(app: App, target: TAbstractFile): Promise<void> {
	const dateISO = moment().format("YYYY-MM-DD");
	const entries = await scan(app, markdownFiles(target), dateISO);
	if (entries.length === 0) {
		new Notice(`No open tasks in "${target.path}".`);
		return;
	}
	new ConfirmCancelModal(app, target.path, entries, () => {
		void (async () => {
			let tasks = 0;
			let notes = 0;
			for (const { file } of entries) {
				let count = 0;
				await app.vault.process(file, (content) => {
					const result = cancelOpenTasks(content, dateISO);
					count = result.count;
					return result.content;
				});
				if (count > 0) {
					tasks += count;
					notes++;
				}
			}
			new Notice(`Cancelled ${tasks} task${tasks === 1 ? "" : "s"} in ${notes} note${notes === 1 ? "" : "s"}.`);
		})().catch((e) => {
			new Notice(`Failed to cancel tasks: ${e instanceof Error ? e.message : e}`);
		});
	}).open();
}

export class FolderSuggestModal extends FuzzySuggestModal<TFolder> {
	constructor(app: App, private readonly onChoose: (folder: TFolder) => void) {
		super(app);
		this.setPlaceholder("Folder whose open tasks will be cancelled…");
	}

	getItems(): TFolder[] {
		return this.app.vault
			.getAllLoadedFiles()
			.filter((f): f is TFolder => f instanceof TFolder);
	}

	getItemText(folder: TFolder): string {
		return folder.isRoot() ? "/" : folder.path;
	}

	onChooseItem(folder: TFolder): void {
		this.onChoose(folder);
	}
}
