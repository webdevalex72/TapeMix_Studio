// static/js/domain/jcard.js
// Чистый генератор текста вкладыша J-card для печати / заметок.

import { APP_CONFIG } from "../config.js";
import { fmtTime } from "./tape.js";

function padTrackLine(index, title, duration, width) {
    const left = `${String(index + 1).padStart(2, "0")}. ${title}`;
    const gap = Math.max(2, width - left.length - duration.length);
    return `${left}${" ".repeat(gap)}${duration}`;
}

function buildYearLegend(rows) {
    const byYear = new Map();
    rows.forEach((row, idx) => {
        const year = row?.track?.year;
        if (!year) return;
        if (!byYear.has(year)) {
            byYear.set(year, []);
        }
        byYear.get(year).push(String(idx + 1).padStart(2, "0"));
    });

    return [...byYear.entries()]
        .sort((a, b) => a[0].localeCompare(b[0]))
        .map(([year, nums]) => `[${nums.join(",")}] ${year}`)
        .join(" · ");
}

/**
 * Формирует текстовый шаблон J-card по текущим сторонам A и B.
 * @param {{ sideA?: Array<object>, sideB?: Array<object>, artist?: string, subtitle?: string, config?: typeof APP_CONFIG.jcard }} params
 * @returns {string}
 */
export function buildJCardText({
    sideA = [],
    sideB = [],
    artist = "",
    subtitle = "",
    config = APP_CONFIG.jcard,
} = {}) {
    const firstArtist =
        sideA.find((r) => r?.track)?.track?.artist ||
        sideB.find((r) => r?.track)?.track?.artist ||
        config.defaultArtist;

    const effArtist = String(artist || firstArtist).trim();
    const effSubtitle = String(subtitle || config.defaultSubtitle).trim();

    const allYears = [
        ...sideA.filter((r) => r?.track?.year).map((r) => r.track.year),
        ...sideB.filter((r) => r?.track?.year).map((r) => r.track.year),
    ].sort();

    const span = allYears.length
        ? allYears[0] === allYears[allYears.length - 1]
            ? allYears[0]
            : `${allYears[0]}–${allYears[allYears.length - 1]}`
        : "";

    const durA = sideA.reduce((acc, r) => acc + Number(r?.track?.duration_sec || 0), 0);
    const durB = sideB.reduce((acc, r) => acc + Number(r?.track?.duration_sec || 0), 0);
    const durAStr = fmtTime(durA);
    const durBStr = fmtTime(durB);
    const width = config.lineWidth || 40;

    const headerA = `SIDE A${" ".repeat(Math.max(2, width - 6 - durAStr.length))}${durAStr}`;
    const headerB = `SIDE B${" ".repeat(Math.max(2, width - 6 - durBStr.length))}${durBStr}`;

    const lines = [
        "[SPINE]",
        `${effArtist.toUpperCase()}${span ? " — " + span : ""}              C-90`,
        "",
        "[FRONT]",
        effArtist.toUpperCase(),
        span ? `${effSubtitle} (${span})` : effSubtitle,
        `C-90  |  ${fmtTime(durA + durB)}`,
        "",
        headerA,
        ...sideA.map((r, i) =>
            padTrackLine(i, r?.track?.title || r?.title_hint || r?.raw || "", r?.track?.duration || "?:??", width),
        ),
        "",
        headerB,
        ...sideB.map((r, i) =>
            padTrackLine(i, r?.track?.title || r?.title_hint || r?.raw || "", r?.track?.duration || "?:??", width),
        ),
        "",
        `Source: ${config.sourceLabel}`,
        `Chain:  ${config.chainLabel}`,
        "Tape:   __________________  Type: I / II / IV",
        "NR:     Dolby Off / B / C   Level: _____ dB",
        "Date:   ____-__-__",
    ];

    const legendA = buildYearLegend(sideA);
    const legendB = buildYearLegend(sideB);
    if (legendA) lines.push("", `A: ${legendA}`);
    if (legendB) lines.push(`B: ${legendB}`);

    return lines.join("\n");
}