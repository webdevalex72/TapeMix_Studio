// static/js/domain/duplicates.js
// Чистый поиск дубликатов треков между сторонами A и B кассеты.

import { trackKey } from "./tape.js";

/**
 * Нормализует название для точного сравнения без учёта регистра и типографики.
 * @param {string | null | undefined} value
 * @returns {string}
 */
export function normTitleKey(value) {
    return String(value || "")
        .toLowerCase()
        .replace(/[’‘`]/g, "'")
        .replace(/\s+/g, " ")
        .trim();
}

/**
 * Выделяет базовое название трека (отбрасывая суффикс в скобках, например `(Remaster)`).
 * @param {string | null | undefined} value
 * @returns {string}
 */
export function coreTitleKey(value) {
    return normTitleKey(value).replace(/\s*\([^)]*\)\s*$/, "").trim();
}

/**
 * Подсчитывает частоту совпадений файлов, точных названий и базовых названий.
 * @param {Array<object>} sideA
 * @param {Array<object>} sideB
 */
export function computeDuplicates(sideA, sideB) {
    const byFile = new Map();
    const byTitle = new Map();
    const byCore = new Map();

    const allRows = [...(sideA || []), ...(sideB || [])];
    for (const row of allRows) {
        const track = row?.track;
        if (!track) continue;

        const fp = trackKey(track);
        const tk = normTitleKey(track.title);
        const ck = coreTitleKey(track.title);

        if (fp) byFile.set(fp, (byFile.get(fp) || 0) + 1);
        if (tk) byTitle.set(tk, (byTitle.get(tk) || 0) + 1);
        if (ck) byCore.set(ck, (byCore.get(ck) || 0) + 1);
    }

    let fileDupCount = 0;
    for (const count of byFile.values()) {
        if (count > 1) fileDupCount += count - 1;
    }

    let titleDupCount = 0;
    for (const count of byTitle.values()) {
        if (count > 1) titleDupCount += count - 1;
    }

    return {
        byFile,
        byTitle,
        byCore,
        hardDupCount: Math.max(fileDupCount, titleDupCount),
    };
}

/**
 * Определяет тип дубликата для конкретного трека.
 * @param {object | null | undefined} track
 * @param {{ byFile: Map<string, number>, byTitle: Map<string, number>, byCore: Map<string, number> }} dups
 * @returns {{ kind: "none" | "file" | "title" | "core", label: string, isHard: boolean }}
 */
export function classifyTrackDuplicate(track, dups) {
    if (!track || !dups) {
        return { kind: "none", label: "", isHard: false };
    }
    const fp = trackKey(track);
    const tk = normTitleKey(track.title);
    const ck = coreTitleKey(track.title);

    if (fp && (dups.byFile.get(fp) || 0) > 1) {
        return { kind: "file", label: "Дубль файла", isHard: true };
    }
    if (tk && (dups.byTitle.get(tk) || 0) > 1) {
        return { kind: "title", label: "Дубль названия", isHard: true };
    }
    if (ck && (dups.byCore.get(ck) || 0) > 1) {
        return { kind: "core", label: "Похожее название", isHard: false };
    }
    return { kind: "none", label: "", isHard: false };
}