// static/js/ui/folder_modal.js
// Модальное окно выбора папки на SMB-шаре.

import { api } from "../services/api.js";
import { $, esc } from "./dom.js";
import { closeModal, openModal } from "./modal.js";
import { toast } from "./toast.js";

/**
 * Инициализирует диалог обзора папок Music.
 * @param {{ store: ReturnType<import("../store.js").createStore>, onScanFolder: (force?: boolean) => Promise<boolean> }} deps
 */
export function initFolderModal({ store, onScanFolder }) {
    const btnPick = $("btnPickFolder");
    const btnUp = $("btnBrowseUp");
    const btnUse = $("btnUseCurrentDir");

    async function loadDir(rel) {
        const { root } = store.getState();
        if (!root) return;
        try {
            const qs = new URLSearchParams({ root, rel: rel || "" });
            const data = await api(`/api/browse?${qs}`);
            store.setBrowseRel(data.rel || "");

            $("browsePathLabel").textContent = `${data.root}${data.rel ? "/" + data.rel : ""}`;
            btnUp.disabled = data.parent_rel === null;
            btnUp.dataset.parent = data.parent_rel ?? "";

            const hints = [];
            if (data.has_audio_files) hints.push("в этой папке есть аудиофайлы");
            if (data.has_cue_files) hints.push("найдены .cue");
            if (data.has_tracklists_json) hints.push("есть tracklists.json");
            $("browseHint").textContent = hints.length
                ? hints.join(" · ")
                : "Выберите подпапку или откройте текущую.";

            const box = $("dirList");
            box.innerHTML = "";
            if (!data.dirs?.length) {
                box.innerHTML = `<div class="hint" style="padding:10px 0;">Подпапок нет.</div>`;
                return;
            }
            for (const dir of data.dirs) {
                const el = document.createElement("div");
                el.className = "dir-item";
                el.innerHTML = `<span>📁 ${esc(dir.name)}</span><span class="hint" style="margin:0;">открыть →</span>`;
                el.addEventListener("click", () => loadDir(dir.rel));
                box.appendChild(el);
            }
        } catch (err) {
            toast(`Ошибка обзора: ${err.message}`, "err");
        }
    }

    btnPick?.addEventListener("click", async () => {
        const { root, rel } = store.getState();
        if (!root) {
            toast("Сначала выберите доступную папку Music.", "err");
            return;
        }
        await loadDir(rel || "");
        openModal("folderModal");
    });

    btnUp?.addEventListener("click", () => loadDir(btnUp.dataset.parent || ""));

    btnUse?.addEventListener("click", async () => {
        store.setRel(store.getState().browseRel || "");
        closeModal("folderModal");
        await onScanFolder(false);
    });
}
