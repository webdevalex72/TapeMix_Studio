// static/js/services/api.js
// Единый HTTP-клиент к FastAPI-бэкенду TapeMix Studio с типизированными ошибками ApiError.

/**
 * Типизированная ошибка HTTP- или сетевого запроса к бэкенду.
 */
export class ApiError extends Error {
    /**
     * @param {string} message
     * @param {{ status?: number, code?: string }} [meta]
     */
    constructor(message, { status = 0, code = "" } = {}) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.code = code;
    }
}

/**
 * Базовая обёртка над `fetch()` с разбором JSON-ошибок (`detail`, `code`).
 * @param {string} url
 * @param {RequestInit} [opts]
 * @returns {Promise<any>}
 */
async function requestJson(url, opts = {}) {
    let response;
    try {
        response = await fetch(url, {
            ...opts,
            headers: {
                "Content-Type": "application/json",
                ...(opts.headers || {}),
            },
        });
    } catch (networkErr) {
        throw new ApiError(
            networkErr?.message || "Сервер недоступен или нет сети.",
            { status: 0, code: "NetworkError" },
        );
    }

    // Безопасно разбираем JSON: на ошибках прокси или пустом теле вернётся пустой объект
    let data = {};
    try {
        data = await response.json();
    } catch (_) {
        data = {};
    }

    if (!response.ok) {
        const message = data?.detail || `HTTP ${response.status}`;
        throw new ApiError(message, {
            status: response.status,
            code: data?.code || "",
        });
    }

    return data;
}

/** Именованные вызовы всех эндпоинтов TapeMix Studio. */
export const api = Object.freeze({
    // --- Конфигурация и обзор папок / медиатеки ---
    getConfig() {
        return requestJson("/api/config");
    },

    browseFolder(root, rel = "") {
        const qs = new URLSearchParams({ root, rel });
        return requestJson(`/api/browse?${qs}`);
    },

    scanLibrary({ root, rel = "", force = false }) {
        return requestJson("/api/scan", {
            method: "POST",
            body: JSON.stringify({ root, rel, force }),
        });
    },

    exportTracklist({ root, rel = "" }) {
        return requestJson("/api/export-tracklist", {
            method: "POST",
            body: JSON.stringify({ root, rel }),
        });
    },

    // --- Конструктор A/B и запись .m3u ---
    importMakeM3U() {
        return requestJson("/api/import-make-m3u");
    },

    parseAndMatch({ root, rel = "", textA = "", textB = "" }) {
        return requestJson("/api/parse-and-match", {
            method: "POST",
            body: JSON.stringify({
                root,
                rel,
                text_a: textA,
                text_b: textB,
            }),
        });
    },

    saveM3U({
        root,
        rel = "",
        filename,
        trackRels,
        tracksFromRoot = false,
        saveInCommonParent = true,
        overwrite = false,
    }) {
        return requestJson("/api/save-m3u", {
            method: "POST",
            body: JSON.stringify({
                root,
                rel,
                filename,
                track_rels: trackRels,
                tracks_from_root: tracksFromRoot,
                save_in_common_parent: saveInCommonParent,
                overwrite,
            }),
        });
    },

    // --- Каталог SQLite FTS5 ---
    getCatalogStatus() {
        return requestJson("/api/catalog/status");
    },

    searchCatalog({ q, category = "", hiresOnly = false, limit = 100 }) {
        const qs = new URLSearchParams({
            q,
            category,
            hires_only: String(Boolean(hiresOnly)),
            limit: String(limit),
        });
        return requestJson(`/api/catalog/search?${qs}`);
    },

    resolveCatalog({ text, category = "", hiresOnly = false, gapSec = 2 }) {
        return requestJson("/api/catalog/resolve", {
            method: "POST",
            body: JSON.stringify({
                text,
                category,
                hires_only: Boolean(hiresOnly),
                gap_sec: Number(gapSec || 0),
            }),
        });
    },

    locateCatalogTrack({
        root,
        relPath = "",
        folder = "",
        artist = "",
        album = "",
        title = "",
        trackNum = "",
        disc = "",
        fileRelPath = null,
    }) {
        return requestJson("/api/catalog/locate-track", {
            method: "POST",
            body: JSON.stringify({
                root,
                rel_path: relPath,
                folder,
                artist,
                album,
                title,
                track_num: String(trackNum || ""),
                disc: String(disc || ""),
                file_rel_path: fileRelPath || null,
            }),
        });
    },

    // --- Управление плейлистами на шаре ---
    scanPlaylists({ root, rel = "", extensions = null }) {
        return requestJson("/api/playlists/scan", {
            method: "POST",
            body: JSON.stringify({ root, rel, extensions }),
        });
    },

    previewPlaylist({ root, relPath }) {
        return requestJson("/api/playlists/preview", {
            method: "POST",
            body: JSON.stringify({ root, rel_path: relPath }),
        });
    },

    deletePlaylists({ root, relPaths, confirmed = false }) {
        return requestJson("/api/playlists/delete", {
            method: "POST",
            body: JSON.stringify({
                root,
                rel_paths: relPaths,
                confirmed: Boolean(confirmed),
            }),
        });
    },
});