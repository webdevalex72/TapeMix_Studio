// static/js/ui/toast.js
// Всплывающие уведомления (toast).

import { $ } from "./dom.js";

/**
 * Показывает временное уведомление в правом нижнем углу.
 * @param {string} msg
 * @param {"" | "ok" | "err"} [kind=""]
 * @param {number} [durationMs=4600]
 */
export function toast(msg, kind = "", durationMs = 4600) {
    const box = $("toasts");
    if (!box) return;

    const el = document.createElement("div");
    el.className = kind ? `toast ${kind}` : "toast";
    el.textContent = msg;
    box.appendChild(el);
    window.setTimeout(() => el.remove(), durationMs);
}
