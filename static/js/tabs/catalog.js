// static/js/tabs/catalog.js
// Вкладка «Каталог БД» (SQLite FTS5): поиск + кнопки +A / +B через /api/catalog/locate-track.

import { APP_CONFIG } from "../config.js";
import { api } from "../services/api.js";
import { $, esc, trackKey } from "../ui/dom.js";
import { toast } from "../ui/toast.js";

/**
 * Инициализирует вкладку глобального поиска по `music_catalog.db`.
 * @param {{ store: ReturnType<import("../store.js").createStore> }} deps
 */
export function initCatalogTab({ store }) {
    const searchInput = $("catSearch");
    const catSelect = $("catCategoryFilter");
    const hiresCheck = $("catHiresOnly");
    const btnSearch = $("btnCatSearch");
    const metaLine = $("catMetaLine");
    const countPill = $("catCountPill");
    const tbody = $("catTableBody");

    /**
     * Обновляет статус подключения SQLite-каталога, счётчик треков и список категорий.
     * @param {object | null | undefined} cat
     */
    function updateStatus(cat) {
        if (!cat || !cat.available) {
            if (countPill) countPill.textContent = "off";
            if (metaLine) {
                metaLine.textContent =
                    "music_catalog.db не найден рядом с app.py. Положите файл БД и перезапустите сервер.";
            }
            if (btnSearch) btnSearch.disabled = true;
            return;
        }

        if (btnSearch) btnSearch.disabled = false;
        if (countPill) countPill.textContent = String(cat.tracks ?? "0");
        if (metaLine) {
            metaLine.textContent =
                `music_catalog.db подключена · Исполнителей: ${cat.artists} · ` +
                `Релизов: ${cat.releases} · Треков: ${cat.tracks}`;
        }

        // Пересобираем фильтр категорий с сохранением текущего выбора пользователя
        if (catSelect) {
            const prev = catSelect.value;
            const cats = Array.isArray(cat.categories) ? cat.categories : [];
            catSelect.innerHTML =
                `<option value="">Все категории</option>` +
                cats.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
            if (cats.includes(prev)) catSelect.value = prev;
        }
    }

    /**
     * Находит реальный файл трека из БД на SMB-шаре и добавляет его на сторону A или B.
     * @param {"A" | "B"} sideKey
     * @param {object} item - запись трека из `/api/catalog/search`
     * @param {HTMLButtonElement} btn - нажатая кнопка для отображения состояния загрузки
     */
    async function locateAndAdd(sideKey, item, btn) {
        const { root } = store.getState();
        if (!root) {
            toast("Сначала выберите доступную папку Music.", "err");
            return;
        }

        const prevLabel = btn.textContent;
        btn.disabled = true;
        btn.textContent = "…";
        try {
            const res = await api.locateCatalogTrack({
                root,
                relPath: item.rel_path || "",
                folder: item.folder || "",
                artist: item.artist || "",
                album: item.album || "",
                title: item.title || "",
                trackNum: item.track_num ?? "",
                disc: item.disc ?? "",
                fileRelPath: item.file_rel_path || null,
            });
            const located = res?.track || res;
            if (!located || !trackKey(located)) {
                throw new Error("Файл найден некорректно: отсутствует путь относительно корня Music.");
            }
            store.addTrack(sideKey, located);
            toast(`Добавлено на сторону ${sideKey}: ${located.title}`, "ok");
        } catch (err) {
            toast(`Не удалось найти трек на шаре: ${err.message}`, "err");
        } finally {
            btn.disabled = false;
            btn.textContent = prevLabel;
        }
    }

    /**
     * Выполняет FTS5-поиск по каталогу и отрисовывает результаты с кнопками `+ A` / `+ B`.
     */
    async function runSearch() {
        const q = (searchInput?.value || "").trim();
        if (!q) {
            toast("Введите слово для поиска по каталогу БД.", "err");
            return;
        }
        if (!tbody) return;

        tbody.innerHTML = `<tr><td colspan="9" style="text-align:center;color:var(--muted);padding:20px;">Поиск…</td></tr>`;
        try {
            const data = await api.searchCatalog({
                q,
                category: catSelect?.value || "",
                hiresOnly: Boolean(hiresCheck?.checked),
                limit: APP_CONFIG.catalogSearchLimit,
            });
            const items = Array.isArray(data.items) ? data.items : [];
            if (!items.length) {
                tbody.innerHTML = `<tr><td colspan="9" style="text-align:center;color:var(--muted);padding:20px;">По запросу «${esc(q)}» ничего не найдено.</td></tr>`;
                return;
            }

            tbody.innerHTML = "";
            for (const t of items) {
                const tr = document.createElement("tr");
                const hasDisc = t.disc && String(t.disc) !== "1";
                const num = hasDisc ? `D${t.disc}-${t.track_num || ""}` : (t.track_num || "–");

                tr.innerHTML = `
                    <td class="mono">${esc(num)}</td>
                    <td>${esc(t.artist || "–")}</td>
                    <td><strong>${esc(t.title)}</strong></td>
                    <td style="color:var(--muted);" title="${esc(t.rel_path || t.folder || "")}">${esc(t.album || "–")}</td>
                    <td class="mono">${esc(t.year || "–")}</td>
                    <td class="mono">${esc(t.duration || "–")}</td>
                    <td class="mono" style="font-size:11px;color:var(--muted);">${esc(t.format || "–")}</td>
                    <td style="font-size:11px;color:var(--amber);">${esc(t.categories || "")}</td>
                    <td class="actions">
                        <button class="sm" data-add="A">+ A</button>
                        <button class="sm" data-add="B">+ B</button>
                    </td>`;

                const btnA = tr.querySelector('[data-add="A"]');
                const btnB = tr.querySelector('[data-add="B"]');
                btnA?.addEventListener("click", () => locateAndAdd("A", t, btnA));
                btnB?.addEventListener("click", () => locateAndAdd("B", t, btnB));
                tbody.appendChild(tr);
            }
        } catch (err) {
            tbody.innerHTML = `<tr><td colspan="9" style="text-align:center;color:var(--red);padding:20px;">Ошибка поиска: ${esc(err.message)}</td></tr>`;
        }
    }

    btnSearch?.addEventListener("click", runSearch);
    searchInput?.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
            ev.preventDefault();
            runSearch();
        }
    });

    store.subscribe((state, reason) => {
        if (reason === "config") {
            updateStatus(state.catalogStatus);
        }
    });
}