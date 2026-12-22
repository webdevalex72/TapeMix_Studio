// static/js/tabs/library.js
// Вкладка «Медиатека»: таблица текущей папки, фильтр, экспорт tracklists и добавление в микс.

import { api } from "../services/api.js";
import { $, esc, trackKey } from "../ui/dom.js";
import { toast } from "../ui/toast.js";

/**
 * Инициализирует вкладку «Медиатека» и возвращает интерфейс обновления статуса.
 * @param {{ store: ReturnType<import("../store.js").createStore>, onScanTarget: (force?: boolean) => Promise<boolean> }} deps
 * @returns {{ setStatus: (text: string) => void }}
 */
export function initLibraryTab({ store, onScanTarget }) {
    const searchInput = $("libSearch");
    const albumFilter = $("libAlbumFilter");
    const metaLine = $("libMetaLine");
    const countPill = $("libCountPill");
    const tbody = $("libTableBody");
    const btnCopyMd = $("btnCopyMd");

    /**
     * Обновляет список альбомов/папок в выпадающем фильтре, сохраняя выбранное значение.
     * @param {Array<object>} library
     */
    function updateAlbumOptions(library) {
        if (!albumFilter) return;
        const albumSet = [...new Set(library.map((t) => t.rel_dir || t.album))].sort();
        const prev = albumFilter.value;
        albumFilter.innerHTML =
            `<option value="">Все альбомы / папки (${albumSet.length})</option>` +
            albumSet.map((a) => `<option value="${esc(a)}">${esc(a)}</option>`).join("");
        albumFilter.value = albumSet.includes(prev) ? prev : "";
    }

    /**
     * Отображает сводную статистику по текущей отсканированной папке.
     * @param {object} state
     */
    function renderMeta(state) {
        const meta = state.libraryMeta;
        if (!meta) {
            if (countPill) countPill.textContent = "0";
            if (metaLine) metaLine.textContent = "Выберите папку исполнителя/сборника.";
            return;
        }
        if (countPill) countPill.textContent = String(meta.trackCount);
        const fmt = meta.formats.join(", ") || "—";
        if (metaLine) {
            metaLine.textContent =
                `Альбомов/папок: ${meta.albumCount} · Треков: ${meta.trackCount} · ` +
                `Общее время: ${meta.totalDuration} · Форматы: ${fmt}` +
                (meta.cached ? " (из кэша)" : "");
        }
    }

    /**
     * Фильтрует треки по поисковой строке и альбому и перерисовывает таблицу.
     */
    function renderTable() {
        if (!tbody) return;
        const { library } = store.getState();
        const q = (searchInput?.value || "").toLowerCase().trim();
        const selectedAlbum = albumFilter?.value || "";

        const rows = library.filter((t) => {
            if (selectedAlbum && (t.rel_dir || t.album) !== selectedAlbum) return false;
            if (!q) return true;
            return (
                (t.title || "").toLowerCase().includes(q) ||
                (t.artist || "").toLowerCase().includes(q) ||
                (t.album || "").toLowerCase().includes(q) ||
                (t.folder || "").toLowerCase().includes(q) ||
                (t.year || "").includes(q)
            );
        });

        if (!rows.length) {
            const msg = library.length ? "Ничего не найдено." : "Папка не загружена.";
            tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:24px;">${msg}</td></tr>`;
            return;
        }

        tbody.innerHTML = "";
        for (const t of rows) {
            const tr = document.createElement("tr");
            const num = t.disc_raw ? `${t.disc_raw}-${t.track_raw || ""}` : (t.track_raw || "–");
            const br = t.bitrate_kbps ? ` · ${t.bitrate_kbps}k` : "";
            tr.innerHTML = `
                <td class="mono">${esc(num)}</td>
                <td><strong>${esc(t.title)}</strong></td>
                <td style="color:var(--muted);" title="${esc(trackKey(t))}">${esc(t.album)}</td>
                <td class="mono">${esc(t.year || "–")}</td>
                <td class="mono">${esc(t.duration)}</td>
                <td class="mono" style="font-size:11px;color:var(--muted);">${esc(t.format)}${esc(br)}</td>
                <td class="actions">
                    <button class="sm" data-add="A">+ A</button>
                    <button class="sm" data-add="B">+ B</button>
                </td>`;

            tr.querySelector('[data-add="A"]')?.addEventListener("click", () => {
                store.addTrack("A", t);
                toast(`Добавлено на сторону A: ${t.title}`, "ok");
            });
            tr.querySelector('[data-add="B"]')?.addEventListener("click", () => {
                store.addTrack("B", t);
                toast(`Добавлено на сторону B: ${t.title}`, "ok");
            });
            tbody.appendChild(tr);
        }
    }

    searchInput?.addEventListener("input", renderTable);
    albumFilter?.addEventListener("change", renderTable);
    $("btnRescanLib")?.addEventListener("click", () => onScanTarget(true));

    // Экспорт tracklists.json / tracklists.md через бэкенд-адаптер export_tracklist.py
    $("btnExportTracklist")?.addEventListener("click", async () => {
        const { root, rel } = store.getState();
        if (!root) {
            toast("Сначала выберите папку Music.", "err");
            return;
        }
        try {
            const res = await api.exportTracklist({ root, rel });
            store.setLastMarkdown(res.md_text || "");
            const firstLine = String(res.stdout || "").split("\n")[0] || "";
            toast(`Экспортировано в tracklists.json и tracklists.md. ${firstLine}`.trim(), "ok");
        } catch (err) {
            toast(`Ошибка export_tracklist.py: ${err.message}`, "err");
        }
    });

    btnCopyMd?.addEventListener("click", async () => {
        const { lastMd } = store.getState();
        if (!lastMd) return;
        try {
            await navigator.clipboard.writeText(lastMd);
            toast("Содержимое tracklists.md скопировано.", "ok");
        } catch (err) {
            toast(`Не удалось скопировать: ${err.message}`, "err");
        }
    });

    store.subscribe((state, reason) => {
        if (reason === "library" || reason === "folder") {
            renderMeta(state);
            updateAlbumOptions(state.library);
            renderTable();
        }
        if (reason === "export" && btnCopyMd) {
            btnCopyMd.disabled = !state.lastMd;
        }
    });

    return {
        setStatus(text) {
            if (metaLine) metaLine.textContent = text;
        },
    };
}