// static/js/tabs/builder.js
// Humble View вкладки «Конструктор»: вставка списков, стороны A/B, сохранение .m3u.

import { APP_CONFIG } from "../config.js";
import { classifyTrackDuplicate, computeDuplicates } from "../domain/duplicates.js";
import { buildSideFilename } from "../domain/naming.js";
import { computeSideTiming, fmtTime, resolveTapeLimitSec, trackKey } from "../domain/tape.js";
import { api } from "../services/api.js";
import { $, esc } from "../ui/dom.js";
import { askConfirm } from "../ui/modal.js";
import { toast } from "../ui/toast.js";

function formatTrackBadge(status) {
    if (status === "exact") return `<span class="badge ok">OK</span>`;
    if (status === "ambiguous") return `<span class="badge warn">Уточнить</span>`;
    return `<span class="badge err">Не найден</span>`;
}

function formatDupBadge(dup) {
    if (dup.kind === "none") return "";
    const cls = dup.isHard ? "err" : "warn";
    return `<span class="badge ${cls}">${esc(dup.label)}</span>`;
}

function formatTrackNum(track) {
    return track.disc_raw ? `${track.disc_raw}-${track.track_raw || ""}` : (track.track_raw || "–");
}

/**
 * @param {{ store: ReturnType<import("../store.js").createStore>, onScanTarget: (force?: boolean) => Promise<boolean> }} deps
 */
export function initBuilderTab({ store, onScanTarget }) {
    const presetSel = $("tapePreset");
    const customInput = $("customLimit");
    const gapSel = $("gapEstimate");
    const pasteBody = $("pasteBody");
    const pasteA = $("pasteA");
    const pasteB = $("pasteB");
    const fileA = $("fileA");
    const fileB = $("fileB");
    const cueWarning = $("cueWarning");

    function syncControls(state) {
        if (presetSel) presetSel.value = state.tapePreset;
        if (customInput) {
            customInput.style.display = state.tapePreset === "custom" ? "inline-block" : "none";
            if (document.activeElement !== customInput) {
                customInput.value = state.customLimit;
            }
        }
        if (gapSel) gapSel.value = String(state.gapSec);
    }

    function syncFilenameInput(inputEl, value, reason) {
        if (!inputEl) return;
        if (reason === "filename" && document.activeElement === inputEl) return;
        inputEl.value = value || "";
    }

    function renderCueWarning(state) {
        if (!cueWarning) return;
        if (state.cueOnlyDirs.length) {
            cueWarning.style.display = "block";
            cueWarning.textContent =
                `Внимание: в папках с однофайловыми .cue-образами (${state.cueOnlyDirs.join(", ")}) ` +
                "MiniDLNA/.m3u не делит образ на отдельные треки.";
        } else {
            cueWarning.style.display = "none";
        }
    }

    function buildAltSelect(sideKey, row, idx, library) {
        const candidates = Array.isArray(row.alternatives) ? row.alternatives : [];
        if (candidates.length <= 1 && row.status === "exact") return null;

        const sel = document.createElement("select");
        sel.className = "t-alt-select";
        if (!row.track) {
            const ph = document.createElement("option");
            ph.value = "";
            ph.textContent = candidates.length
                ? "— Выберите совпадение —"
                : "— Выберите трек из медиатеки —";
            sel.appendChild(ph);
        }

        const pool = candidates.length ? candidates : library;
        const currentKey = trackKey(row.track);
        for (const item of pool) {
            const opt = document.createElement("option");
            const key = trackKey(item);
            opt.value = key;
            const yearPart = item.year ? ` (${item.year})` : "";
            opt.textContent = `${item.title} — ${item.album}${yearPart} [№${formatTrackNum(item)}, ${item.duration}]`;
            if (row.track && key === currentKey) opt.selected = true;
            sel.appendChild(opt);
        }

        sel.addEventListener("change", () => {
            const chosen = pool.find((x) => trackKey(x) === sel.value);
            if (chosen) store.replaceRowTrack(sideKey, idx, chosen);
        });
        return sel;
    }

    function renderSide(sideKey, rows, state, dups, limitSec) {
        const listEl = $(sideKey === "A" ? "listA" : "listB");
        const metaEl = $(sideKey === "A" ? "metaA" : "metaB");
        const remEl = $(sideKey === "A" ? "remA" : "remB");
        const fillEl = $(sideKey === "A" ? "fillA" : "fillB");

        const stats = computeSideTiming(
            rows,
            limitSec,
            state.gapSec,
            APP_CONFIG.nearLimitThresholdSec,
        );

        const gapNote = state.gapSec > 0 && stats.estGapSec > 0 ? ` (+${stats.estGapSec} с расчёт)` : "";
        metaEl.textContent = `${stats.count} поз. · ${fmtTime(stats.totalSec)}${gapNote}`;
        if (stats.diffSec >= 0) {
            remEl.textContent = `запас ${fmtTime(stats.diffSec)}`;
            remEl.style.color = stats.state === "near" ? "var(--warn)" : "var(--green)";
        } else {
            remEl.textContent = `перебор +${fmtTime(-stats.diffSec)}`;
            remEl.style.color = "var(--red)";
        }

        fillEl.style.width = `${stats.fillPct.toFixed(1)}%`;
        fillEl.className = `meter-fill${stats.state === "ok" ? "" : " " + stats.state}`;

        listEl.innerHTML = "";
        if (!rows.length) {
            listEl.innerHTML =
                `<div class="track-empty">Пусто — вставьте список выше или добавьте треки из «Медиатеки» / «Каталога БД».</div>`;
            return stats;
        }

        rows.forEach((row, idx) => {
            const tr = row.track;
            const dup = classifyTrackDuplicate(tr, dups);
            const el = document.createElement("div");
            el.className = `t-row status-${row.status}${dup.isHard ? " has-dup" : ""}`;

            let mainHtml = "";
            if (tr) {
                const brWarn = tr.bitrate_kbps >= 1000
                    ? ` · <span style="color:var(--warn);">${tr.bitrate_kbps} kbps</span>`
                    : (tr.bitrate_kbps ? ` · ${tr.bitrate_kbps} kbps` : "");
                const yearPart = tr.year ? ` (${esc(tr.year)})` : "";
                mainHtml = `
                    <div class="t-title"><span>${esc(tr.title)}</span>${formatTrackBadge(row.status)}${formatDupBadge(dup)}</div>
                    <div class="t-sub" title="${esc(trackKey(tr))}">${esc(tr.album)}${yearPart} · №${esc(formatTrackNum(tr))} · ${esc(tr.format)}${brWarn}</div>
                `;
            } else {
                mainHtml = `
                    <div class="t-title"><span>${esc(row.title_hint || row.raw)}</span>${formatTrackBadge(row.status)}</div>
                    <div class="t-sub">Исходная строка: ${esc(row.raw)}</div>
                `;
            }

            el.innerHTML = `
                <div class="t-num">${String(idx + 1).padStart(2, "0")}</div>
                <div class="t-body">${mainHtml}</div>
                <div class="t-right">
                    <div class="t-dur">${tr ? esc(tr.duration) : "–:–"}</div>
                    <div class="t-actions">
                        <button title="Вверх" data-act="up" ${idx === 0 ? "disabled" : ""}>↑</button>
                        <button title="Вниз" data-act="down" ${idx === rows.length - 1 ? "disabled" : ""}>↓</button>
                        <button title="Перенести на другую сторону" data-act="move">${sideKey === "A" ? "→B" : "←A"}</button>
                        <button title="Убрать" data-act="del">✕</button>
                    </div>
                </div>`;

            const altSel = buildAltSelect(sideKey, row, idx, state.library);
            if (altSel) el.querySelector(".t-body").appendChild(altSel);

            el.querySelector('[data-act="up"]').addEventListener("click", () => store.reorderTrack(sideKey, idx, -1));
            el.querySelector('[data-act="down"]').addEventListener("click", () => store.reorderTrack(sideKey, idx, 1));
            el.querySelector('[data-act="move"]').addEventListener("click", () => store.moveTrackToOtherSide(sideKey, idx));
            el.querySelector('[data-act="del"]').addEventListener("click", () => store.removeTrack(sideKey, idx));
            listEl.appendChild(el);
        });

        return stats;
    }

    function renderSides(state) {
        const limitSec = resolveTapeLimitSec(state.tapePreset, state.customLimit);
        const dups = computeDuplicates(state.sideA, state.sideB);
        const resA = renderSide("A", state.sideA, state, dups, limitSec);
        const resB = renderSide("B", state.sideB, state, dups, limitSec);

        const missing = [...state.sideA, ...state.sideB].filter((r) => !r.track).length;
        const dupColor = dups.hardDupCount ? "var(--red)" : "var(--green)";
        const missNote = missing ? ` · <span style="color:var(--red);">не найдено: ${missing}</span>` : "";

        $("cassetteSummary").innerHTML =
            `Итого: <strong>${resA.count + resB.count} треков</strong> · ` +
            `<strong>${fmtTime(resA.totalSec + resB.totalSec)}</strong> · ` +
            `дублей: <strong style="color:${dupColor};">${dups.hardDupCount}</strong>${missNote}`;
    }

    async function parseAndMatch() {
        const state = store.getState();
        if (!state.root) {
            toast("Папка Music не найдена.", "err");
            return;
        }
        const textA = pasteA.value;
        const textB = pasteB.value;
        if (!textA.trim() && !textB.trim()) {
            toast("Вставьте список хотя бы для одной стороны.", "err");
            return;
        }
        try {
            if (!state.library.length) await onScanTarget(false);
            const cur = store.getState();
            const data = await api.parseAndMatch({ root: cur.root, rel: cur.rel, textA, textB });
            if (data.detected_split) {
                pasteA.value = data.split_text_a || "";
                pasteB.value = data.split_text_b || "";
                toast("Автоматически разделил вставленный текст на Сторону A и Сторону B.", "ok");
            }
            const nextA = data.side_a || [];
            const nextB = data.side_b || [];
            store.setSides(nextA, nextB);

            const all = [...nextA, ...nextB];
            const amb = all.filter((r) => r.status === "ambiguous").length;
            const nf = all.filter((r) => r.status === "not_found").length;
            toast(
                `Сопоставлено: A=${nextA.length}, B=${nextB.length}` +
                (amb ? ` · уточнить: ${amb}` : "") +
                (nf ? ` · не найдено: ${nf}` : ""),
                nf ? "err" : "ok"
            );
        } catch (err) {
            toast(`Ошибка сопоставления: ${err.message}`, "err");
        }
    }

    async function importFromMakeM3U() {
        try {
            const data = await api.importMakeM3U();
            if (data.rel_from_root && store.getState().root) {
                store.setRel(data.rel_from_root);
                await onScanTarget(false);
            }
            pasteA.value = data.text_a || "";
            pasteB.value = data.text_b || "";
            await parseAndMatch();
        } catch (err) {
            toast(`Не удалось загрузить make_m3u.py: ${err.message}`, "err");
        }
    }

    async function saveSide(sideKey, forceOverwrite = false) {
        const state = store.getState();
        if (!state.root) {
            toast("Папка Music не найдена.", "err");
            return false;
        }
        const rows = sideKey === "A" ? state.sideA : state.sideB;
        if (!rows.length) {
            toast(`Сторона ${sideKey} пуста.`, "err");
            return false;
        }
        const missing = rows.filter((r) => !r.track || !trackKey(r.track));
        if (missing.length) {
            toast(`На стороне ${sideKey} есть ненайденные треки (${missing.length}). Уточните или удалите их.`, "err");
            return false;
        }

        const rawName = (sideKey === "A" ? state.fileA : state.fileB).trim();
        const filename = rawName || buildSideFilename(sideKey, {
            rows,
            sideA: state.sideA,
            sideB: state.sideB,
            library: state.library,
            rel: state.rel,
        });
        store.setFilename(sideKey, filename, { manual: false });

        const trackRels = rows.map((r) => trackKey(r.track));
        const tracksFromRoot = rows.every((r) => Boolean(r.track?.rel_from_root));

        try {
            const res = await api.saveM3U({
                root: state.root,
                rel: state.rel,
                filename,
                trackRels,
                tracksFromRoot,
                saveInCommonParent: true,
                overwrite: forceOverwrite,
            });
            if (res.filename) {
                store.setFilename(sideKey, res.filename, { manual: false });
            }
            const target = res.save_rel ? `${res.save_rel}/${res.filename}` : (res.path || res.filename);
            const moved = res.moved_to_common_parent ? " (в общую родительскую папку)" : "";
            toast(
                `Сохранено: ${target}${moved} (${res.track_count} треков, ${res.total_duration}). ` +
                "Если Pioneer N-50A не обновил список — перезапустите Media Server на Keenetic.",
                "ok"
            );
            return true;
        } catch (err) {
            if (err.status === 409 && !forceOverwrite) {
                askConfirm(
                    "Файл уже существует",
                    `<p>${esc(err.message || `Перезаписать существующий плейлист «${filename}»?`)}</p>`,
                    "Перезаписать",
                    async () => { await saveSide(sideKey, true); },
                    false
                );
                return false;
            }
            toast(`Ошибка сохранения: ${err.message}`, "err");
            return false;
        }
    }

    $("btnTogglePaste")?.addEventListener("click", () => {
        const hidden = pasteBody.style.display === "none";
        pasteBody.style.display = hidden ? "block" : "none";
        $("btnTogglePaste").textContent = hidden ? "Свернуть" : "Развернуть";
    });

    presetSel?.addEventListener("change", () => store.setTapeSettings({ tapePreset: presetSel.value }));
    customInput?.addEventListener("input", () => store.setTapeSettings({ customLimit: customInput.value }));
    gapSel?.addEventListener("change", () => store.setTapeSettings({ gapSec: Number(gapSel.value || 0) }));

    fileA?.addEventListener("input", () => store.setFilename("A", fileA.value, { manual: true }));
    fileB?.addEventListener("input", () => store.setFilename("B", fileB.value, { manual: true }));
    fileA?.addEventListener("blur", () => { fileA.value = store.getState().fileA; });
    fileB?.addEventListener("blur", () => { fileB.value = store.getState().fileB; });

    $("btnParseMatch")?.addEventListener("click", parseAndMatch);
    $("btnImportMakeM3U")?.addEventListener("click", importFromMakeM3U);
    $("btnClearSides")?.addEventListener("click", () => store.clearSides());
    $("btnSaveA")?.addEventListener("click", () => saveSide("A"));
    $("btnSaveB")?.addEventListener("click", () => saveSide("B"));
    $("btnSaveBoth")?.addEventListener("click", async () => {
        const { sideA, sideB } = store.getState();
        if (!sideA.length && !sideB.length) {
            toast("Обе стороны пусты.", "err");
            return;
        }
        if (sideA.length) {
            const okA = await saveSide("A");
            if (!okA) return;
        }
        if (sideB.length) {
            await saveSide("B");
        }
    });

    document.querySelectorAll("[data-goto-lib]").forEach((btn) => {
        btn.addEventListener("click", () => store.setActiveTab("library"));
    });

    store.subscribe((state, reason) => {
        if (["config", "folder", "library", "settings", "sides"].includes(reason)) {
            syncControls(state);
            renderSides(state);
        }
        if (["config", "folder", "library", "sides", "filename"].includes(reason)) {
            syncFilenameInput(fileA, state.fileA, reason);
            syncFilenameInput(fileB, state.fileB, reason);
        }
        if (["folder", "library"].includes(reason)) {
            renderCueWarning(state);
        }
    });

    const initial = store.getState();
    syncControls(initial);
    syncFilenameInput(fileA, initial.fileA, "init");
    syncFilenameInput(fileB, initial.fileB, "init");
    renderCueWarning(initial);
    renderSides(initial);
}