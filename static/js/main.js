// static/js/main.js
// Composition Root фронтенда: сборка store, сервисов, UI-примитивов и 4 вкладок.

import { APP_CONFIG } from "./config.js";
import { isLegacyMixtapeName } from "./domain/naming.js";
import { api } from "./services/api.js";
import { loadPrefs, savePrefs } from "./services/prefs.js";
import { createStore } from "./store.js";
import { initBuilderTab } from "./tabs/builder.js";
import { initCatalogTab } from "./tabs/catalog.js";
import { initLibraryTab } from "./tabs/library.js";
import { initPlaylistsTab } from "./tabs/playlists.js";
import { $, esc } from "./ui/dom.js";
import { initFolderModal } from "./ui/folder_modal.js";
import { initJCardModal } from "./ui/jcard_modal.js";
import { bindModalEvents } from "./ui/modal.js";
import { toast } from "./ui/toast.js";

/**
 * Сбрасывает устаревшие автозаголовки `00A/00B - Mixtape ...` из старых настроек.
 * @param {object} [raw]
 * @returns {object}
 */
function sanitizeInitialPrefs(raw = {}) {
    const prefs = { ...raw };
    if (prefs.fileA && isLegacyMixtapeName(prefs.fileA)) {
        prefs.fileA = "";
        prefs.autoFileA = true;
    }
    if (prefs.fileB && isLegacyMixtapeName(prefs.fileB)) {
        prefs.fileB = "";
        prefs.autoFileB = true;
    }
    return prefs;
}

/**
 * Сохраняет актуальную часть состояния конструктора в localStorage.
 * @param {object} state
 */
function persistPrefs(state) {
    savePrefs({
        rel: state.rel,
        fileA: state.fileA,
        fileB: state.fileB,
        autoFileA: state.autoFileA,
        autoFileB: state.autoFileB,
        tapePreset: state.tapePreset,
        customLimit: state.customLimit,
        gapSec: state.gapSec,
    });
}

/**
 * Переключает активную кнопку и панель вкладки по `data-tab`.
 * @param {string} activeTab
 */
function renderTabs(activeTab) {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.tab === activeTab);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
        panel.classList.toggle("active", panel.id === `tab-${activeTab}`);
    });
}

/**
 * Обновляет бейдж текущей рабочей папки в шапке.
 * @param {object} state
 */
function renderTargetChip(state) {
    const label = state.rel || "(корень Music)";
    const chip = $("targetChip");
    if (chip) chip.innerHTML = `Папка: <strong>${esc(label)}</strong>`;
}

/**
 * Подставляет URL и подпись роутера Keenetic из единого конфига.
 */
function applyKeeneticLink() {
    const link = document.querySelector('[data-keenetic-link], a[href*="192.168.1.1"]');
    if (!link) return;
    link.href = APP_CONFIG.keeneticUrl;
    link.textContent = APP_CONFIG.keeneticLabel;
}

/**
 * Заполняет выпадающий список доступных корней SMB-шары Music.
 * @param {object} state
 */
function renderRootSelect(state) {
    const rs = $("rootSelect");
    if (!rs) return;
    if (state.roots.length) {
        rs.innerHTML = state.roots
            .map((r) => `<option value="${esc(r)}">${esc(r)}</option>`)
            .join("");
        rs.value = state.root;
    } else {
        rs.innerHTML = `<option value="">Шара Music не подключена</option>`;
        toast("Не найден ни /Volumes/MediaServer/Music, ни /Volumes/MediaServer-1/Music.", "err");
    }
}

/**
 * Точка входа: инициализирует хранилище, модалки, вкладки и запрашивает `/api/config`.
 */
async function bootstrap() {
    const store = createStore(sanitizeInitialPrefs(loadPrefs()));
    let libraryView = null;

    /**
     * Сканирует выбранную папку Music и записывает результат в store.
     * @param {boolean} [force=false] - игнорировать серверный кэш сканирования
     * @returns {Promise<boolean>}
     */
    async function scanCurrentTarget(force = false) {
        const { root, rel } = store.getState();
        if (!root) return false;
        libraryView?.setStatus("Сканирование аудиофайлов…");
        try {
            const data = await api.scanLibrary({ root, rel, force });
            store.setLibraryScanResult(data);
            return true;
        } catch (err) {
            libraryView?.setStatus(`Ошибка: ${err.message}`);
            toast(`Не удалось просканировать папку: ${err.message}`, "err");
            return false;
        }
    }

    // Инициализация UI-примитивов и вкладок
    bindModalEvents();
    applyKeeneticLink();

    initFolderModal({ store, onScanFolder: scanCurrentTarget });
    initJCardModal({ store });
    initBuilderTab({ store, onScanTarget: scanCurrentTarget });
    libraryView = initLibraryTab({ store, onScanTarget: scanCurrentTarget });
    initCatalogTab({ store });
    initPlaylistsTab({ store });

    // Навигация по вкладкам
    document.querySelectorAll(".tab-btn").forEach((btn) => {
        btn.addEventListener("click", () => store.setActiveTab(btn.dataset.tab));
    });

    // Смена корневой папки Music
    $("rootSelect")?.addEventListener("change", async (ev) => {
        store.setRoot(ev.target.value);
        await scanCurrentTarget(false);
    });

    // Глобальные подписки на изменения состояния
    store.subscribe((state, reason) => {
        if (reason === "tab") renderTabs(state.activeTab);
        if (reason === "config" || reason === "folder") renderTargetChip(state);
        if (["config", "folder", "library", "settings", "filename", "sides"].includes(reason)) {
            persistPrefs(state);
        }
    });

    // Первичная отрисовка оболочки до ответа сервера
    renderTabs(store.getState().activeTab);
    renderTargetChip(store.getState());

    // Загрузка конфигурации сервера и автосканирование последней папки
    try {
        const cfg = await api.getConfig();
        store.applyServerConfig(cfg);
        renderRootSelect(store.getState());

        const importBtn = $("btnImportMakeM3U");
        if (importBtn) importBtn.disabled = !cfg.has_make_m3u;

        const { root, rel } = store.getState();
        if (root && rel) {
            await scanCurrentTarget(false);
        }
    } catch (err) {
        toast(`Ошибка инициализации: ${err.message}`, "err");
    }
}

bootstrap();