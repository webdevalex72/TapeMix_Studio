// static/js/store.js
// Единый Pub/Sub Store приложения (Humble Object + однонаправленный поток данных).
// Вкладки НЕ вызывают методы друг друга напрямую: они вызывают actions у store
// и подписываются на нужные причины обновлений (slices).

import { APP_CONFIG } from "./config.js";
import { buildSideFilename } from "./domain/naming.js";

function makeRowId(sideKey) {
    return `${sideKey}-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
}

function makeManualRow(sideKey, track) {
    return {
        row_id: makeRowId(sideKey),
        raw: track.title,
        album_hint: track.folder || track.album || "",
        disc_hint: track.disc ?? null,
        track_hint: track.track ?? null,
        title_hint: track.title,
        status: "exact",
        track,
        alternatives: [track],
        score: 100,
    };
}

/**
 * Создаёт экземпляр хранилища состояния TapeMix Studio.
 * @param {object} [initialPrefs]
 */
export function createStore(initialPrefs = {}) {
    const listeners = new Set();

    const state = {
        activeTab: "builder",

        // Конфигурация бэкенда и шары
        roots: [],
        root: "",
        rel: initialPrefs.rel || "",
        browseRel: "",
        extensions: [],
        catalogStatus: null,

        // Медиатека текущей папки
        library: [],
        libraryMeta: null,
        cueOnlyDirs: [],
        lastMd: "",

        // Конструктор A/B
        tapePreset: initialPrefs.tapePreset || APP_CONFIG.defaultTapePreset,
        customLimit: initialPrefs.customLimit || APP_CONFIG.defaultCustomLimit,
        gapSec: Number.isFinite(Number(initialPrefs.gapSec))
            ? Number(initialPrefs.gapSec)
            : APP_CONFIG.defaultGapSec,
        sideA: [],
        sideB: [],
        fileA: initialPrefs.fileA || "",
        fileB: initialPrefs.fileB || "",
        autoFileA: typeof initialPrefs.autoFileA === "boolean" ? initialPrefs.autoFileA : true,
        autoFileB: typeof initialPrefs.autoFileB === "boolean" ? initialPrefs.autoFileB : true,

        // Вкладка «Плейлисты»
        playlists: [],
        playlistScanMeta: null,
        selectedPl: new Set(),
    };

    function notify(reason) {
        for (const listener of listeners) {
            listener(state, reason);
        }
    }

    function syncAutoFilenames() {
        const ctxBase = {
            sideA: state.sideA,
            sideB: state.sideB,
            library: state.library,
            rel: state.rel,
        };
        if (state.autoFileA) {
            state.fileA = buildSideFilename("A", { ...ctxBase, rows: state.sideA });
        }
        if (state.autoFileB) {
            state.fileB = buildSideFilename("B", { ...ctxBase, rows: state.sideB });
        }
    }

    function sideArray(sideKey) {
        return sideKey === "A" ? state.sideA : state.sideB;
    }

    return {
        getState() {
            return state;
        },

        subscribe(listener) {
            listeners.add(listener);
            return () => listeners.delete(listener);
        },

        setActiveTab(tabName) {
            if (state.activeTab === tabName) return;
            state.activeTab = tabName;
            notify("tab");
        },

        applyServerConfig(cfg) {
            state.roots = Array.isArray(cfg?.roots) ? cfg.roots : [];
            state.root = cfg?.active_root || state.roots[0] || "";
            state.extensions = Array.isArray(cfg?.extensions) ? cfg.extensions : [];
            state.catalogStatus = cfg?.catalog || null;
            if (!state.rel && cfg?.make_m3u_rel_root) {
                state.rel = cfg.make_m3u_rel_root;
            }
            syncAutoFilenames();
            notify("config");
        },

        setRoot(root) {
            state.root = root || "";
            state.rel = "";
            state.library = [];
            state.libraryMeta = null;
            state.cueOnlyDirs = [];
            syncAutoFilenames();
            notify("folder");
        },

        setRel(rel) {
            state.rel = rel || "";
            syncAutoFilenames();
            notify("folder");
        },

        setBrowseRel(rel) {
            state.browseRel = rel || "";
            notify("browse");
        },

        setLibraryScanResult(data) {
            state.library = Array.isArray(data?.tracks) ? data.tracks : [];
            state.cueOnlyDirs = Array.isArray(data?.cue_only_dirs) ? data.cue_only_dirs : [];
            state.libraryMeta = {
                albumCount: data?.album_count ?? 0,
                trackCount: data?.track_count ?? state.library.length,
                totalDuration: data?.total_duration || "0:00",
                formats: Array.isArray(data?.formats) ? data.formats : [],
                cached: Boolean(data?.cached),
            };
            syncAutoFilenames();
            notify("library");
        },

        setLastMarkdown(mdText) {
            state.lastMd = mdText || "";
            notify("export");
        },

        setTapeSettings({ tapePreset, customLimit, gapSec }) {
            if (tapePreset !== undefined) state.tapePreset = String(tapePreset);
            if (customLimit !== undefined) state.customLimit = String(customLimit);
            if (gapSec !== undefined) state.gapSec = Number(gapSec || 0);
            notify("settings");
        },

        setFilename(sideKey, filename, { manual = true } = {}) {
            if (sideKey === "A") {
                state.fileA = filename;
                if (manual) state.autoFileA = !String(filename || "").trim();
            } else {
                state.fileB = filename;
                if (manual) state.autoFileB = !String(filename || "").trim();
            }
            if (manual && !String(filename || "").trim()) {
                syncAutoFilenames();
            }
            notify("filename");
        },

        setSides(sideA, sideB) {
            state.sideA = Array.isArray(sideA) ? [...sideA] : [];
            state.sideB = Array.isArray(sideB) ? [...sideB] : [];
            syncAutoFilenames();
            notify("sides");
        },

        addTrack(sideKey, track) {
            sideArray(sideKey).push(makeManualRow(sideKey, track));
            syncAutoFilenames();
            notify("sides");
        },

        removeTrack(sideKey, idx) {
            const arr = sideArray(sideKey);
            if (idx < 0 || idx >= arr.length) return;
            arr.splice(idx, 1);
            syncAutoFilenames();
            notify("sides");
        },

        reorderTrack(sideKey, idx, delta) {
            const arr = sideArray(sideKey);
            const targetIdx = idx + delta;
            if (idx < 0 || idx >= arr.length || targetIdx < 0 || targetIdx >= arr.length) {
                return;
            }
            [arr[idx], arr[targetIdx]] = [arr[targetIdx], arr[idx]];
            notify("sides");
        },

        moveTrackToOtherSide(sideKey, idx) {
            const src = sideArray(sideKey);
            if (idx < 0 || idx >= src.length) return;
            const [item] = src.splice(idx, 1);
            sideArray(sideKey === "A" ? "B" : "A").push(item);
            syncAutoFilenames();
            notify("sides");
        },

        replaceRowTrack(sideKey, idx, track) {
            const arr = sideArray(sideKey);
            if (idx < 0 || idx >= arr.length || !track) return;
            arr[idx] = {
                ...arr[idx],
                track,
                status: "exact",
            };
            syncAutoFilenames();
            notify("sides");
        },

        clearSides() {
            state.sideA = [];
            state.sideB = [];
            state.autoFileA = true;
            state.autoFileB = true;
            syncAutoFilenames();
            notify("sides");
        },

        setPlaylistsScanResult(data) {
            state.playlists = Array.isArray(data?.items) ? data.items : [];
            state.playlistScanMeta = {
                count: data?.count ?? state.playlists.length,
                totalSize: data?.total_size || "0 Б",
                scanDir: data?.scan_dir || "",
            };
            state.selectedPl = new Set();
            notify("playlists");
        },

        togglePlaylistSelection(relPath, checked) {
            if (checked) {
                state.selectedPl.add(relPath);
            } else {
                state.selectedPl.delete(relPath);
            }
            notify("playlist-selection");
        },

        setPlaylistSelection(relPaths) {
            state.selectedPl = new Set(relPaths || []);
            notify("playlist-selection");
        },

        removeDeletedPlaylists(deletedPaths) {
            const removed = new Set(deletedPaths || []);
            state.playlists = state.playlists.filter((item) => !removed.has(item.rel_path));
            for (const p of removed) {
                state.selectedPl.delete(p);
            }
            notify("playlists");
        },
    };
}