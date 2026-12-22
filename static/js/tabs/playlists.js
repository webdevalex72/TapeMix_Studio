// static/js/tabs/playlists.js
// Вкладка «Плейлисты»: сканирование, предпросмотр и безопасное удаление через clean_playlists.py.

import { api } from "../services/api.js";
import { $, esc } from "../ui/dom.js";
import { askConfirm, openModal } from "../ui/modal.js";
import { toast } from "../ui/toast.js";

/**
 * Инициализирует вкладку управления найденными файлами плейлистов.
 * @param {{ store: ReturnType<import("../store.js").createStore> }} deps
 */
export function initPlaylistsTab({ store }) {
    const scopeSel = $("plScope");
    const searchInput = $("plSearch");
    const extWrap = $("extChecks");
    const btnDeleteSelected = $("btnPlDeleteSelected");
    const summaryEl = $("plSummary");
    const countPill = $("plCountPill");
    const tbody = $("plTableBody");

    /**
     * Отрисовывает чекбоксы расширений плейлистов из конфигурации сервера.
     * @param {Array<string>} extensions
     */
    function renderExtCheckboxes(extensions) {
        if (!extWrap) return;
        extWrap.innerHTML = "";
        for (const ext of extensions) {
            const label = document.createElement("label");
            label.innerHTML = `<input type="checkbox" value="${esc(ext)}" checked /> <span>${esc(ext)}</span>`;
            extWrap.appendChild(label);
        }
    }

    /**
     * Возвращает список отмеченных пользователем расширений файлов.
     * @returns {Array<string>}
     */
    function getSelectedExtensions() {
        if (!extWrap) return [];
        return [...extWrap.querySelectorAll('input[type="checkbox"]:checked')].map((el) => el.value);
    }

    /**
     * Фильтрует список плейлистов по строке поиска.
     * @param {Array<object>} playlists
     * @returns {Array<object>}
     */
    function getFilteredItems(playlists) {
        const q = (searchInput?.value || "").toLowerCase().trim();
        if (!q) return playlists;
        return playlists.filter((p) => (p.rel_path || "").toLowerCase().includes(q));
    }

    /**
     * Синхронизирует состояние чекбоксов и кнопки массового удаления.
     * @param {object} state
     */
    function syncSelectionUI(state) {
        const count = state.selectedPl.size;
        if (btnDeleteSelected) {
            btnDeleteSelected.disabled = count === 0;
            btnDeleteSelected.textContent = `Удалить выбранные (${count})`;
        }
        tbody?.querySelectorAll('input[type="checkbox"][data-rel]').forEach((cb) => {
            cb.checked = state.selectedPl.has(cb.dataset.rel);
        });
    }

    /**
     * Обновляет сводку и счётчик во вкладке «Плейлисты».
     * @param {object} state
     */
    function renderSummaryAndPill(state) {
        if (!state.playlistScanMeta) {
            if (countPill) countPill.textContent = "–";
            return;
        }
        if (countPill) countPill.textContent = String(state.playlists.length);
        if (summaryEl) {
            summaryEl.textContent =
                `Область: ${state.playlistScanMeta.scanDir} · ` +
                `Найдено файлов: ${state.playlists.length} (${state.playlistScanMeta.totalSize})`;
        }
    }

    /**
     * Перерисовывает таблицу найденных плейлистов.
     * @param {object} state
     */
    function renderTable(state) {
        if (!tbody) return;
        const items = getFilteredItems(state.playlists);
        if (!items.length) {
            const text = state.playlistScanMeta
                ? "Файлы плейлистов не найдены."
                : "Сканирование ещё не запускалось.";
            tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:22px;">${text}</td></tr>`;
            syncSelectionUI(state);
            return;
        }

        tbody.innerHTML = "";
        for (const p of items) {
            const tr = document.createElement("tr");
            const checked = state.selectedPl.has(p.rel_path);
            const adBadge = p.has_appledouble
                ? `<span class="badge warn">+ ._*</span>`
                : `<span style="color:var(--muted);">—</span>`;

            tr.innerHTML = `
                <td><input type="checkbox" data-rel="${esc(p.rel_path)}" ${checked ? "checked" : ""} /></td>
                <td class="mono" style="font-size:12px;">${esc(p.rel_path)}</td>
                <td class="mono">${p.entry_count ?? "н/д"}</td>
                <td class="mono">${esc(p.size)}</td>
                <td class="mono" style="color:var(--muted);">${esc(p.mtime)}</td>
                <td>${adBadge}</td>
                <td class="actions">
                    <button class="sm" data-act="prev">Просмотр</button>
                    <button class="sm danger" data-act="del">Удалить</button>
                </td>`;

            tr.querySelector('input[type="checkbox"]')?.addEventListener("change", (ev) => {
                store.togglePlaylistSelection(p.rel_path, ev.target.checked);
            });
            tr.querySelector('[data-act="prev"]')?.addEventListener("click", () => previewPlaylist(p.rel_path));
            tr.querySelector('[data-act="del"]')?.addEventListener("click", () => confirmDelete([p.rel_path]));
            tbody.appendChild(tr);
        }
        syncSelectionUI(state);
    }

    /**
     * Запускает поиск файлов плейлистов на SMB-шаре.
     */
    async function scanPlaylists() {
        const { root, rel } = store.getState();
        if (!root) {
            toast("Папка Music не найдена.", "err");
            return;
        }
        const scopeRel = scopeSel?.value === "current" ? rel : "";
        if (summaryEl) summaryEl.textContent = "Сканирование каталогов…";
        try {
            const data = await api.scanPlaylists({
                root,
                rel: scopeRel,
                extensions: getSelectedExtensions(),
            });
            store.setPlaylistsScanResult(data);
        } catch (err) {
            if (summaryEl) summaryEl.textContent = `Ошибка: ${err.message}`;
            toast(`Ошибка сканирования плейлистов: ${err.message}`, "err");
        }
    }

    /**
     * Открывает модальное окно предпросмотра содержимого плейлиста.
     * @param {string} relPath
     */
    async function previewPlaylist(relPath) {
        const { root } = store.getState();
        try {
            const data = await api.previewPlaylist({ root, relPath });
            const titleEl = $("previewTitle");
            const metaEl = $("previewMeta");
            const contentEl = $("previewContent");

            if (titleEl) titleEl.textContent = data.name;
            const tail = data.truncated ? " (показано начало файла)" : "";
            if (metaEl) {
                metaEl.textContent = `${data.rel_path} · ${data.size} · записей: ${data.entry_count ?? "н/д"}${tail}`;
            }
            if (contentEl) contentEl.textContent = data.content || "(файл пуст)";
            openModal("previewModal");
        } catch (err) {
            toast(`Ошибка предпросмотра: ${err.message}`, "err");
        }
    }

    /**
     * Запрашивает подтверждение и удаляет выбранные плейлисты (вместе с `._*`).
     * @param {Array<string>} relPaths
     */
    function confirmDelete(relPaths) {
        if (!relPaths.length) return;
        const listHtml = relPaths.slice(0, 20).map((p) => `<li><code>${esc(p)}</code></li>`).join("");
        const extra = relPaths.length > 20 ? `<li>…и ещё ${relPaths.length - 20}</li>` : "";

        askConfirm(
            `Удалить плейлистов: ${relPaths.length}`,
            `<p>Файлы будут безвозвратно удалены (вместе с парными <code>._*</code>, если они есть рядом):</p>` +
            `<ul style="margin:8px 0 0 18px;font-size:12px;">${listHtml}${extra}</ul>`,
            `Удалить (${relPaths.length})`,
            async () => {
                try {
                    const res = await api.deletePlaylists({
                        root: store.getState().root,
                        relPaths,
                        confirmed: true,
                    });
                    const deleted = Array.isArray(res.deleted) ? res.deleted : [];
                    const errors = Array.isArray(res.errors) ? res.errors : [];
                    toast(
                        `Удалено: ${deleted.length}` +
                        (res.sidecars_deleted ? ` (AppleDouble ._* — ${res.sidecars_deleted})` : "") +
                        (errors.length ? ` · ошибок: ${errors.length}` : "") +
                        ". Для обновления списка на Pioneer N-50A перезапустите Media Server на Keenetic.",
                        errors.length ? "err" : "ok",
                    );
                    if (errors.length) {
                        await scanPlaylists();
                    } else {
                        store.removeDeletedPlaylists(deleted);
                    }
                } catch (err) {
                    toast(`Ошибка удаления: ${err.message}`, "err");
                }
            },
            true,
        );
    }

    $("btnScanPlaylists")?.addEventListener("click", scanPlaylists);
    searchInput?.addEventListener("input", () => renderTable(store.getState()));
    $("btnPlSelectAll")?.addEventListener("click", () => {
        const items = getFilteredItems(store.getState().playlists);
        store.setPlaylistSelection(items.map((p) => p.rel_path));
    });
    $("btnPlClearSel")?.addEventListener("click", () => store.setPlaylistSelection([]));
    btnDeleteSelected?.addEventListener("click", () => confirmDelete([...store.getState().selectedPl]));

    store.subscribe((state, reason) => {
        if (reason === "config") {
            renderExtCheckboxes(state.extensions);
        }
        if (reason === "playlists") {
            renderSummaryAndPill(state);
            renderTable(state);
        }
        if (reason === "playlist-selection") {
            syncSelectionUI(state);
        }
    });
}