// static/js/domain/tape.js
// Чистые функции работы со временем, ключом трека и заполнением стороны кассеты.
// НЕ обращается к DOM, localStorage или fetch.

/**
 * Возвращает стабильный идентификатор трека (приоритет у пути от корня Music).
 * @param {object | null | undefined} track
 * @returns {string}
 */
export function trackKey(track) {
    return track?.rel_from_root || track?.rel_from_target || "";
}

/**
 * Форматирует секунды в строку `M:SS` или `H:MM:SS`.
 * @param {number | null | undefined} seconds
 * @returns {string}
 */
export function fmtTime(seconds) {
    const total = Math.max(0, Math.round(seconds || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const ss = String(s).padStart(2, "0");
    if (h > 0) {
        return `${h}:${String(m).padStart(2, "0")}:${ss}`;
    }
    return `${m}:${ss}`;
}

/**
 * Разбирает строку `MM:SS` или `H:MM:SS` в секунды.
 * При некорректном вводе возвращает безопасное значение по умолчанию.
 * @param {string} raw
 * @param {number} [fallbackSec=2790]
 * @returns {number}
 */
export function parseMMSS(raw, fallbackSec = 2790) {
    const text = String(raw || "").trim();
    const hms = text.match(/^(\d+):(\d{2}):(\d{2})$/);
    if (hms) {
        return Number(hms[1]) * 3600 + Number(hms[2]) * 60 + Number(hms[3]);
    }
    const ms = text.match(/^(\d+):(\d{2})$/);
    if (ms) {
        return Number(ms[1]) * 60 + Number(ms[2]);
    }
    return fallbackSec;
}

/**
 * Возвращает эффективный лимит стороны кассеты в секундах.
 * @param {string} tapePreset
 * @param {string} customLimit
 * @param {number} [fallbackSec=2790]
 * @returns {number}
 */
export function resolveTapeLimitSec(tapePreset, customLimit, fallbackSec = 2790) {
    if (tapePreset === "custom") {
        return parseMMSS(customLimit, fallbackSec);
    }
    const parsed = Number(tapePreset);
    return Number.isFinite(parsed) && parsed > 0 ? parsed : fallbackSec;
}

/**
 * Вычисляет хронометраж и состояние индикатора одной стороны кассеты.
 * @param {Array<object>} rows
 * @param {number} limitSec
 * @param {number} [gapSec=0]
 * @param {number} [nearThresholdSec=45]
 */
export function computeSideTiming(rows, limitSec, gapSec = 0, nearThresholdSec = 45) {
    const safeRows = Array.isArray(rows) ? rows : [];
    const matched = safeRows.filter((r) => Boolean(r?.track));
    const musicSec = matched.reduce((acc, r) => acc + Number(r.track.duration_sec || 0), 0);
    const estGap = Math.max(0, Number(gapSec || 0));
    const estGapSec = matched.length > 1 ? (matched.length - 1) * estGap : 0;
    const totalSec = musicSec + estGapSec;
    const safeLimit = Math.max(0, Number(limitSec || 0));
    const diffSec = safeLimit - totalSec;
    const fillPct = safeLimit > 0 ? Math.min(100, (totalSec / safeLimit) * 100) : 0;

    let state = "ok";
    if (diffSec < 0) {
        state = "over";
    } else if (diffSec < nearThresholdSec) {
        state = "near";
    }

    return {
        count: safeRows.length,
        matchedCount: matched.length,
        musicSec,
        estGapSec,
        totalSec,
        diffSec,
        fillPct,
        state,
    };
}