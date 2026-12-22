// static/js/ui/modal.js
// Управление модалками и переиспользуемый диалог подтверждения.

import { $ } from "./dom.js";

let confirmCallback = null;

/** @param {string} id */
export function openModal(id) {
    const el = $(id);
    if (el) el.classList.add("open");
}

/** @param {string} id */
export function closeModal(id) {
    const el = $(id);
    if (el) el.classList.remove("open");
    if (id === "confirmModal") {
        confirmCallback = null;
    }
}

/**
 * Открывает модальное окно подтверждения действия.
 * @param {string} title
 * @param {string} htmlBody - уже экранированный HTML
 * @param {string} okLabel
 * @param {() => (void | Promise<void>)} onOk
 * @param {boolean} [isDanger=true]
 */
export function askConfirm(title, htmlBody, okLabel, onOk, isDanger = true) {
    $("confirmTitle").textContent = title;
    $("confirmBody").innerHTML = htmlBody;
    const btn = $("btnConfirmOk");
    btn.textContent = okLabel;
    btn.className = isDanger ? "danger" : "primary";
    confirmCallback = onOk;
    openModal("confirmModal");
}

/** Подключает закрытие модалок по крестику, фону, Esc и кнопке OK. */
export function bindModalEvents() {
    document.querySelectorAll("[data-close]").forEach((btn) => {
        btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });

    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
        backdrop.addEventListener("click", (ev) => {
            if (ev.target === backdrop) {
                closeModal(backdrop.id);
            }
        });
    });

    document.addEventListener("keydown", (ev) => {
        if (ev.key !== "Escape") return;
        const openModals = document.querySelectorAll(".modal-backdrop.open");
        const top = openModals[openModals.length - 1];
        if (top) closeModal(top.id);
    });

    $("btnConfirmOk")?.addEventListener("click", async () => {
        const cb = confirmCallback;
        confirmCallback = null;
        closeModal("confirmModal");
        if (cb) await cb();
    });
}
