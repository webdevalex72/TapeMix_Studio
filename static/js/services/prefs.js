// static/js/services/prefs.js
// Версионированное чтение и запись пользовательских настроек в localStorage.

import { APP_CONFIG } from "../config.js";
import { isLegacyMixtapeName } from "../domain/naming.js";

/**
 * Читает сохранённые настройки; плавно мигрирует старый формат без `version`.
 * @returns {{ rel: string, fileA: string, fileB: string, autoFileA: boolean, autoFileB: boolean, tapePreset: string, customLimit: string, gapSec: number }}
 */
export function loadPrefs() {
    const defaults = {
        rel: "",
        fileA: "",
        fileB: "",
        autoFileA: true,
        autoFileB: true,
        tapePreset: APP_CONFIG.defaultTapePreset,
        customLimit: APP_CONFIG.defaultCustomLimit,
        gapSec: APP_CONFIG.defaultGapSec,
    };

    try {
        const raw = localStorage.getItem(APP_CONFIG.prefsStorageKey);
        if (!raw) return defaults;

        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== "object") return defaults;

        const fileA = typeof parsed.fileA === "string" ? parsed.fileA : "";
        const fileB = typeof parsed.fileB === "string" ? parsed.fileB : "";

        // Миграция со старых настроек без флагов autoFileA/autoFileB
        const autoFileA =
            typeof parsed.autoFileA === "boolean"
                ? parsed.autoFileA
                : !fileA || isLegacyMixtapeName(fileA);
        const autoFileB =
            typeof parsed.autoFileB === "boolean"
                ? parsed.autoFileB
                : !fileB || isLegacyMixtapeName(fileB);

        return {
            rel: typeof parsed.rel === "string" ? parsed.rel : "",
            fileA: isLegacyMixtapeName(fileA) ? "" : fileA,
            fileB: isLegacyMixtapeName(fileB) ? "" : fileB,
            autoFileA,
            autoFileB,
            tapePreset:
                typeof parsed.tapePreset === "string" && parsed.tapePreset
                    ? parsed.tapePreset
                    : defaults.tapePreset,
            customLimit:
                typeof parsed.customLimit === "string" && parsed.customLimit
                    ? parsed.customLimit
                    : defaults.customLimit,
            gapSec: Number.isFinite(Number(parsed.gapSec))
                ? Number(parsed.gapSec)
                : defaults.gapSec,
        };
    } catch (_) {
        return defaults;
    }
}

/**
 * Сохраняет снимок настроек с меткой версии схемы.
 * @param {object} state
 */
export function savePrefs(state) {
    try {
        const payload = {
            version: APP_CONFIG.prefsVersion,
            rel: state.rel || "",
            fileA: state.fileA || "",
            fileB: state.fileB || "",
            autoFileA: Boolean(state.autoFileA),
            autoFileB: Boolean(state.autoFileB),
            tapePreset: state.tapePreset || APP_CONFIG.defaultTapePreset,
            customLimit: state.customLimit || APP_CONFIG.defaultCustomLimit,
            gapSec: Number(state.gapSec || 0),
        };
        localStorage.setItem(APP_CONFIG.prefsStorageKey, JSON.stringify(payload));
    } catch (_) {
        // Игнорируем ошибку квоты / приватного режима браузера.
    }
}