// static/js/ui/dom.js
// Минимальные DOM-хелперы и реэкспорт ключа трека из доменного слоя.

export { trackKey } from "../domain/tape.js";

/** @param {string} id */
export const $ = (id) => document.getElementById(id);

/**
 * Экранирует строку перед вставкой в HTML-шаблон.
 * @param {unknown} value
 * @returns {string}
 */
export function esc(value) {
    return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}
