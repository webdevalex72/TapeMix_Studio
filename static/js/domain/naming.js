// static/js/domain/naming.js
// Чистые правила формирования имён плейлистов вида `00A - Artist C90.m3u`.

/**
 * Определяет устаревший автозаголовок `00A - Mixtape ...` из старых версий настроек.
 * @param {string} name
 * @returns {boolean}
 */
export function isLegacyMixtapeName(name) {
    return /^00[AB]\s*-\s*Mixtape\b/i.test(String(name || "").trim());
}

/**
 * Очищает фрагмент имени файла от символов, запрещённых на macOS/SMB/FAT.
 * @param {string} name
 * @returns {string}
 */
export function sanitizeFilenamePart(name) {
    return String(name || "")
        .replace(/[\\/:*?"<>|]/g, " ")
        .replace(/\s+,/g, ",")
        .replace(/\s+/g, " ")
        .trim();
}

/**
 * Находит наиболее часто встречающегося исполнителя в списке треков или строк конструктора.
 * @param {Array<object>} items
 * @returns {{ name: string, ratio: number }}
 */
export function getDominantArtist(items) {
    const counts = new Map();
    let total = 0;

    for (const item of items || []) {
        const track = item?.track || item;
        const raw = sanitizeFilenamePart(track?.artist);
        if (!raw) continue;

        total += 1;
        const key = raw.toLowerCase();
        const entry = counts.get(key) || { name: raw, count: 0 };
        entry.count += 1;
        counts.set(key, entry);
    }

    if (!counts.size) {
        return { name: "", ratio: 0 };
    }

    const top = [...counts.values()].sort((a, b) => b.count - a.count)[0];
    return {
        name: top.name,
        ratio: total > 0 ? top.count / total : 0,
    };
}

/**
 * Выводит подходящее имя исполнителя для имени файла плейлиста по приоритету источников.
 * @param {{ rows?: Array<object>, sideA?: Array<object>, sideB?: Array<object>, library?: Array<object>, rel?: string }} ctx
 * @returns {string}
 */
export function inferArtistName({
    rows = [],
    sideA = [],
    sideB = [],
    library = [],
    rel = "",
} = {}) {
    const fromRows = getDominantArtist(rows);
    if (fromRows.name) return fromRows.name;

    const fromSides = getDominantArtist([...sideA, ...sideB]);
    if (fromSides.name) return fromSides.name;

    const fromLib = getDominantArtist(library);
    if (fromLib.name && fromLib.ratio >= 0.6) return fromLib.name;

    if (rel) {
        const lastDir = String(rel).split("/").filter(Boolean).pop();
        if (lastDir) return sanitizeFilenamePart(lastDir);
    }

    if (fromLib.name) return fromLib.name;
    return "";
}

/**
 * Строит имя плейлиста с префиксом `00A` / `00B` (для подъёма в начале списка на Keenetic).
 * @param {"A" | "B"} sideKey
 * @param {{ rows?: Array<object>, sideA?: Array<object>, sideB?: Array<object>, library?: Array<object>, rel?: string }} ctx
 * @returns {string}
 */
export function buildSideFilename(sideKey, ctx = {}) {
    const artist = inferArtistName(ctx);
    return artist ? `00${sideKey} - ${artist} C90.m3u` : `00${sideKey} - C90.m3u`;
}